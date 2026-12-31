from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import (
    audiobooks,
    autoplay,
    concert_settings,
    covers,
    editorial,
    favorites,
    genres,
    health,
    home,
    labels,
    later,
    library,
    library_cleanup,
    listenbrainz,
    live,
    lms,
    me,
    mixes,
    offline,
    phone,
    players,
    playlists,
    podcasts,
    radio,
    saved_concerts,
    search,
    server_settings,
    suggest,
    voice,
)
from app.config import APP_NAME, APP_VERSION, Settings, get_settings
from app.db.migrate import upgrade
from app.db.session import create_engine, create_sessionmaker
from app.guard import Guard
from app.lms.apps import AppSources
from app.lms.client import LMSClient, LMSError, LMSUnavailable
from app.lms.events import LMSCliListener
from app.lms.tidal import TidalClient
from app.providers import build_providers
from app.providers.http import ProviderHttp
from app.providers.public_only import SLOW_TO_CONNECT, PublicOnly
from app.providers.warm import KeepWarm, NoticePages
from app.services.access_key import load_or_create
from app.services.artist_groups import ArtistGroups
from app.services.audiobook_files import AudiobookFiles
from app.services.audiobooks import AudiobookService
from app.services.bandcamp import BandcampNews
from app.services.concerts import ConcertService
from app.services.enrichment import OPENED_AT_ONCE, EnrichmentService
from app.services.events import EventBus
from app.services.favorites import FavoriteService
from app.services.genre_discovery import GenreDiscovery
from app.services.label_catalog import LabelCatalog
from app.services.library_sync import LibrarySync
from app.services.phone_player import PhoneClock, Relays
from app.services.podcasts import PodcastService
from app.services.releases import NewReleaseService
from app.services.scrobbler import Scrobbler
from app.services.tidal_photos import TidalPhotos
from app.services.user_stats import UserStatsService
from app.services.wishes import WishReader
from app.services.zones import ZoneSettingsService
from app.static import mount_frontend

log = logging.getLogger(__name__)


async def _dispatch_events(
    bus: EventBus, zones: ZoneSettingsService, enrichment: EnrichmentService, podcasts: PodcastService,
    audiobook_service: AudiobookService, scrobbler: Scrobbler,
) -> None:
    """Route LMS events to services that react to them (fixed volume, now-playing enrichment)."""
    queue = bus.subscribe(maxsize=1000)
    while True:
        event = await queue.get()
        for handler in (zones.handle_event, enrichment.handle_event, podcasts.handle_event,
                        audiobook_service.handle_event, scrobbler.handle_event):
            enrichment.spawn(handler(event))


def create_app(
    settings: Settings | None = None,
    *,
    lms_transport: httpx.AsyncBaseTransport | None = None,
    provider_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # logs whole addresses, with the keys some of them carry

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = create_engine(settings.database_url)
        await upgrade(engine)
        sessionmaker = create_sessionmaker(engine)
        lms_client = LMSClient(
            settings.lms_url,
            username=settings.lms_username,
            password=settings.lms_password.get_secret_value() if settings.lms_password else None,
            timeout=settings.lms_timeout_s,
            transport=lms_transport,
        )
        own = {urlsplit(u).hostname or "" for u in (settings.nominatim_url, settings.overpass_url)}
        http = ProviderHttp(settings.user_agent, transport=provider_transport or PublicOnly(allowed=own, keep=SLOW_TO_CONNECT))
        providers = build_providers(settings, http)
        bus = EventBus()
        zones = ZoneSettingsService(sessionmaker, lms_client)
        await zones.load()
        phone_relays = Relays()
        phone_clock = PhoneClock(lms_client, phone_relays)
        lms_client.adjust_status = phone_clock.adjust
        lms_client.after_pause = phone_clock.insist_on_pause
        enrichment = EnrichmentService(sessionmaker, providers, lms_client, settings)
        library_sync = LibrarySync(sessionmaker, lms_client, enrichment, settings)
        enrichment.library_sync = library_sync
        releases = NewReleaseService(sessionmaker, providers)

        app.state.settings = settings
        app.state.voice_key = load_or_create(settings.data_dir)
        app.state.db_engine = engine
        app.state.db_sessionmaker = sessionmaker
        app.state.lms = lms_client
        app.state.http = http
        app.state.keep_warm = KeepWarm(http)
        app.state.providers = providers
        app.state.bus = bus
        app.state.zones = zones
        app.state.phone_relays = phone_relays
        app.state.phone_clock = phone_clock
        app.state.enrichment = enrichment
        app.state.library_sync = library_sync
        app.state.releases = releases
        app.state.user_stats = UserStatsService(http, settings.listenbrainz_user, settings.data_dir)
        app.state.concerts = ConcertService(sessionmaker, http, settings, app.state.user_stats)
        app.state.app_sources = AppSources(lms_client)
        app.state.label_catalog = LabelCatalog(http, settings.data_dir)
        app.state.genre_discovery = GenreDiscovery(sessionmaker, lambda: app.state.providers, settings.data_dir)
        app.state.tidal = TidalClient(lms_client, default_player=settings.tidal_player_id)
        app.state.bandcamp = BandcampNews(app.state.app_sources, app.state.tidal.pick_player, settings.data_dir)
        app.state.artist_groups = ArtistGroups(sessionmaker, lms_client)
        podcast_service = PodcastService(sessionmaker, lms_client, settings.data_dir,
                                         transport=provider_transport or PublicOnly())
        app.state.podcasts = podcast_service
        audiobook_service = AudiobookService(sessionmaker, lms_client)
        app.state.audiobooks = audiobook_service
        app.state.favorites = FavoriteService(sessionmaker, lms_client)
        app.state.audiobook_files = AudiobookFiles(lms_client)
        app.state.wish_reader = None
        if settings.ollama_url:
            app.state.wish_reader = WishReader(settings.ollama_url, settings.ollama_model, settings.ollama_timeout_s)
            app.state.wish_reader.warm_soon()


        def use_token(token: str | None) -> None:  # the same token opens ListenBrainz' most played albums
            providers.context.token = token or settings.listenbrainz_token

        scrobbler = Scrobbler(http, lms_client, audiobook_service, settings.data_dir, use_token)
        app.state.scrobbler = scrobbler

        tasks: list[asyncio.Task] = []
        if settings.lms_events_enabled:
            listener = LMSCliListener(
                settings.lms_host, settings.lms_cli_port, bus,
                username=settings.lms_username,
                password=settings.lms_password.get_secret_value() if settings.lms_password else None,
            )
            tasks.append(asyncio.create_task(listener.run(), name="lms-cli"))
            tasks.append(asyncio.create_task(_dispatch_events(bus, zones, enrichment, podcast_service, audiobook_service, scrobbler), name="events"))
            tasks.append(asyncio.create_task(podcast_service.track_loop(), name="podcast-positions"))
            tasks.append(asyncio.create_task(audiobook_service.track_loop(), name="audiobook-places"))
            tasks.append(asyncio.create_task(phone_clock.run(bus), name="phone-clock"))
            tasks.append(asyncio.create_task(phone_clock.watch(), name="phones-gone"))
            tasks.append(asyncio.create_task(scrobbler.track_loop(), name="listening-along"))
            tasks.append(asyncio.create_task(scrobbler.send_loop(), name="listenbrainz"))
        if settings.background_enabled:
            tasks.append(asyncio.create_task(enrichment.run_worker(), name="enrichment"))
            tasks.append(asyncio.create_task(app.state.keep_warm.run(), name="keep-warm"))
            for n in range(OPENED_AT_ONCE):
                tasks.append(asyncio.create_task(enrichment.run_worker(enrichment.opened), name=f"opened-{n}"))
            tasks.append(asyncio.create_task(app.state.genre_discovery.run_loop(), name="genres-ahead"))
            tasks.append(asyncio.create_task(enrichment.backfill_artist_photos(), name="artist-photos"))
            tasks.append(asyncio.create_task(library_sync.run_loop(), name="library-sync"))
            if settings.tidal_enabled:
                photos = TidalPhotos(sessionmaker, app.state.tidal, app.state.artist_groups, library_sync)
                tasks.append(asyncio.create_task(photos.run_loop(), name="tidal-photos"))
            tasks.append(asyncio.create_task(releases.run_loop(), name="new-releases"))
            tasks.append(asyncio.create_task(app.state.concerts.run_loop(), name="concerts"))
            tasks.append(asyncio.create_task(app.state.concerts.venues.run_loop(), name="venues"))
            tasks.append(asyncio.create_task(podcast_service.run_loop(), name="podcasts"))
            tasks.append(asyncio.create_task(app.state.bandcamp.run_loop(), name="bandcamp"))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
            await app.state.genre_discovery.aclose()
            if app.state.wish_reader:
                await app.state.wish_reader.aclose()
            await app.state.audiobook_files.aclose()
            await audiobook_service.aclose()
            await lms_client.aclose()
            await http.aclose()
            await podcast_service.aclose()
            await engine.dispose()

    app = FastAPI(title=APP_NAME, version=APP_VERSION, lifespan=lifespan)

    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    app.add_middleware(NoticePages)
    app.add_middleware(Guard, hosts=settings.allowed_host_list, origins=settings.cors_origin_list)

    @app.exception_handler(LMSUnavailable)
    async def _lms_unavailable(_: Request, exc: LMSUnavailable):
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(LMSError)
    async def _lms_error(_: Request, exc: LMSError):
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    for module in (health, players, live, autoplay, lms, library, labels, later, search, suggest, genres, editorial, home, covers, me, mixes, phone, offline, radio, podcasts, audiobooks, saved_concerts, concert_settings, server_settings, listenbrainz, library_cleanup, playlists, favorites, voice):
        app.include_router(module.router)

    mount_frontend(app, settings.frontend_dir)
    return app


app = create_app()
