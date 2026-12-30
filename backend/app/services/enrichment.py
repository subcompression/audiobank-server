"""Enrichment: run providers, persist results, maintain fetch_state (TTL + negative cache).

Pipeline per album:
  musicbrainz (identify release group) -> musicbrainz_credits -> reviews (pitchfork, uncut)
  -> queue the album's artists
Pipeline per artist:
  musicbrainz_artist (wikidata id) -> wikipedia -> listenbrainz (similar artists, listeners, genres)

A priority queue feeds one worker: now playing (0) > opened by the user (1) > background library (5).
Artists the user opens have a queue and a few workers of their own, so a page never waits for the one
before it. External services still see one polite client: the pace per host is kept in ProviderHttp.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import (
    Album,
    AlbumArtist,
    AlbumPlace,
    AppState,
    Artist,
    ArtistAppearance,
    ArtistBio,
    ArtistSimilar,
    ArtistStats,
    ArtistTag,
    Credit,
    FetchState,
    PlayHistory,
    Review,
)
from app.lms.client import LMSClient, LMSError
from app.providers import Providers
from app.providers.base import (
    AlbumCredits,
    AlbumQuery,
    ArtistContext,
    ArtistInfo,
    ArtistQuery,
    BioResult,
    ProviderDisabledError,
    ProviderError,
    RateLimitedError,
    ReleaseGroupMatch,
    ReviewResult,
)
from app.providers.matching import normalize, similarity
from app.providers.musicbrainz import AppearancesResult
from app.services.artist_merge import merge_artists, same_artist
from app.services.events import LMSEvent

log = logging.getLogger(__name__)

PRIO_NOW_PLAYING = 0
PRIO_USER = 1
PRIO_CREDITS = 2  # people on an album page the user opened: bio + photo, not their whole "appears on"
PRIO_BACKGROUND = 5
OPENED_AT_ONCE = 3  # artist pages looked up side by side
PHOTO_BACKFILL_KEY = "artist_photos_v2"  # app_state: start time of the one-off photo lookup, then "done"

DAY = timedelta(days=1)
TTL_OK = {
    "musicbrainz": 180 * DAY,
    "musicbrainz_credits": 90 * DAY,
    "musicbrainz_artist": 90 * DAY,
    "musicbrainz_appearances": 30 * DAY,
    "wikipedia": 30 * DAY,
    "listenbrainz": 14 * DAY,
}
TTL_NOT_FOUND = {
    "musicbrainz": 14 * DAY,
    "musicbrainz_credits": 14 * DAY,
    "musicbrainz_artist": 30 * DAY,
    "musicbrainz_appearances": 30 * DAY,
    "wikipedia": 30 * DAY,
    "listenbrainz": 3 * DAY,  # = no MusicBrainz id yet; album matching may find it soon
}
TTL_REVIEW_OK = 365 * DAY
TTL_REVIEW_NOT_FOUND = 14 * DAY  # new albums are often reviewed weeks later


def now_utc() -> datetime:
    return datetime.now(UTC)


def as_utc(dt: datetime | None) -> datetime | None:
    # SQLite returns naive datetimes even for timezone-aware columns.
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def next_expiry(provider: str, status: str, attempts: int, now: datetime) -> datetime:
    review = provider not in TTL_OK
    if status == "ok":
        return now + (TTL_REVIEW_OK if review else TTL_OK[provider])
    if status == "not_found":
        return now + (TTL_REVIEW_NOT_FOUND if review else TTL_NOT_FOUND[provider])
    if status == "rate_limited":
        # MusicBrainz "server busy" passes within minutes: 5, 10, 20 … min, max 1 day
        return now + min(timedelta(minutes=5 * 2 ** max(attempts - 1, 0)), DAY)
    # error: exponential back-off 1h, 2h, 4h ... max 7 days
    return now + min(timedelta(hours=2 ** max(attempts - 1, 0)), 7 * DAY)


def pick_release_group(query: AlbumQuery, matches: list[ReleaseGroupMatch]) -> ReleaseGroupMatch | None:
    def rank(m: ReleaseGroupMatch) -> float:
        score = m.score / 100
        score += similarity(m.title, query.title) + similarity(m.artist_credit, query.artist)
        if m.primary_type == "Album":
            score += 0.1
        if query.year and m.first_release_year == query.year:
            score += 0.2
        return score

    candidates = [
        m
        for m in matches
        if m.score >= 80
        and similarity(m.title, query.title) >= 0.85
        and similarity(m.artist_credit, query.artist) >= 0.6
    ]
    return max(candidates, key=rank) if candidates else None


Apply = Callable[[AsyncSession, Any], Awaitable[None]]


class EnrichmentService:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        providers: Providers,
        lms: LMSClient,
        settings: Settings,
    ) -> None:
        self.sm = sessionmaker
        self.providers = providers
        self.lms = lms
        self.settings = settings
        self.queue: asyncio.PriorityQueue[tuple[int, int, str, int]] = asyncio.PriorityQueue()
        self.opened: asyncio.PriorityQueue[tuple[int, int, str, int]] = asyncio.PriorityQueue()
        # queued key -> best (lowest) priority it was requested with
        self._pending: dict[tuple[str, int], int] = {}
        self._seq = itertools.count()
        self._locks: dict[tuple[str, int], asyncio.Lock] = {}
        self.current: tuple[str, int] | None = None
        self.library_sync = None  # set by app wiring (for now-playing album lookups)
        self._tasks: set[asyncio.Task] = set()
        self._play_lock = asyncio.Lock()  # synced players report the same song at once

    def disabled_providers(self) -> set[str]:
        disabled: set[str] = set()
        if not self.settings.scrapers_enabled:
            disabled |= {p.name for p in self.providers.reviews}
        # sources switched off by configuration (Wikipedia reception without CONTACT)
        disabled |= {p.name for p in self.providers.reviews if not getattr(p, "enabled", True)}
        return disabled

    def spawn(self, coro) -> None:
        """Fire-and-forget with a strong reference (asyncio only keeps weak ones)."""
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ============================================================ queueing

    def request(self, kind: str, entity_id: int, prio: int = PRIO_BACKGROUND) -> bool:
        """Queue an entity. A request with better priority than an already queued one
        (user opens an album the library sync queued earlier) jumps the queue; the
        stale low-priority entry is skipped when it comes up."""
        key = (kind, entity_id)
        queued = self._pending.get(key)
        if queued is not None and queued <= prio:
            return False
        self._pending[key] = prio
        queue = self.opened if kind == "artist" and prio <= PRIO_USER else self.queue
        queue.put_nowait((prio, next(self._seq), kind, entity_id))
        return True

    async def run_worker(self, queue: asyncio.PriorityQueue | None = None) -> None:
        queue = queue or self.queue
        while True:
            if queue is self.queue and queue.empty() and await self._background_step():
                continue
            prio, _, kind, entity_id = await queue.get()
            if (kind, entity_id) not in self._pending:
                continue  # stale duplicate, already handled with higher priority
            self.current = (kind, entity_id)
            try:
                if kind == "album":
                    reviews = prio <= PRIO_USER or self.settings.background_reviews
                    await self.enrich_album(entity_id, reviews=reviews)
                elif kind == "artist":
                    # the full "appears on" list costs several MusicBrainz requests: only on demand
                    await self.enrich_artist(entity_id, appearances=prio <= PRIO_USER)
            except Exception:
                log.exception("enrichment of %s %s failed", kind, entity_id)
            finally:
                self._pending.pop((kind, entity_id), None)
                self.current = None

    async def _background_step(self) -> bool:
        for provider in self.providers.reviews:
            step = getattr(provider, "background_step", None)
            if step is None:
                continue
            try:
                if await step():
                    return True
            except Exception as exc:  # noqa: BLE001 - index building is best effort
                log.warning("%s background step failed: %r", provider.name, exc)
        return False

    async def handle_event(self, event: LMSEvent) -> None:
        """Enrich the now-playing album with top priority."""
        if event.player_id is None or event.command[:2] != ("playlist", "newsong"):
            return
        try:
            status = await self.lms.player_status(event.player_id)
        except LMSError:
            return
        track = status.current
        if not track or self.library_sync is None:
            return
        album = None
        if track.album_id is not None:
            album = await self.library_sync.ensure_album(track.album_id)
        elif track.album and (track.albumartist or track.artist):  # stream (TIDAL): no LMS album id
            album = await self.library_sync.ensure_album_by_name(track.albumartist or track.artist, track.album)
        if album:
            self.request("album", album.id, PRIO_NOW_PLAYING)
        await self._record_play(event.player_id, status, track, album.id if album else None)

    async def _record_play(self, player_id: str, status, track, album_id: int | None) -> None:
        """Play history for "Zuletzt gehört". Synced players report the same song once each:
        a song already recorded by a group member within a minute is not stored again."""
        if not (track.title or track.album):
            return
        group = {player_id, *(status.sync_master or "").split(","), *(status.sync_slaves or "").split(",")}
        async with self._play_lock, self.sm() as session, session.begin():
            last = await session.scalar(
                select(PlayHistory).where(PlayHistory.played_at > now_utc() - timedelta(minutes=1))
                .where(PlayHistory.title == track.title, PlayHistory.album == track.album)
                .order_by(PlayHistory.played_at.desc()).limit(1)
            )
            if last is not None and last.player_id in group:
                return
            session.add(PlayHistory(
                player_id=player_id, title=track.title, artist=track.artist,
                album=track.album, album_id=album_id, lms_album_id=track.album_id,
                coverid=track.coverid or track.artwork_track_id, artwork_url=track.artwork_url,
                remote=track.remote, url=(track.url or "")[:2048] or None,
            ))

    # ======================================================== fetch_state

    @staticmethod
    async def _get_state(session: AsyncSession, provider: str, etype: str, eid: int) -> FetchState | None:
        return await session.scalar(
            select(FetchState).where(
                FetchState.provider == provider, FetchState.entity_type == etype, FetchState.entity_id == eid
            )
        )

    async def _record(
        self, session: AsyncSession, provider: str, etype: str, eid: int, status: str, error: str | None = None
    ) -> None:
        state = await self._get_state(session, provider, etype, eid)
        if state is None:
            state = FetchState(provider=provider, entity_type=etype, entity_id=eid, attempts=0)
            session.add(state)
        state.attempts = 0 if status in ("ok", "not_found") else (state.attempts or 0) + 1
        state.status = status
        state.last_error = error
        state.fetched_at = now_utc()
        state.expires_at = next_expiry(provider, status, state.attempts, state.fetched_at)

    async def _run(
        self,
        provider: str,
        etype: str,
        eid: int,
        call: Callable[[], Awaitable[Any]],
        apply: Apply,
        *,
        force: bool = False,
    ) -> str:
        if not force:
            async with self.sm() as session:
                state = await self._get_state(session, provider, etype, eid)
                if state and as_utc(state.expires_at) > now_utc():
                    return "fresh"
        error: str | None = None
        try:
            result = await call()
            status = "not_found" if result is None or result == [] else "ok"
        except ProviderDisabledError:
            return "disabled"
        except RateLimitedError as exc:
            status, error, result = "rate_limited", str(exc), None
        except ProviderError as exc:
            status, error, result = "error", str(exc), None
        except Exception as exc:
            log.exception("%s failed for %s %s", provider, etype, eid)
            status, error, result = "error", repr(exc), None

        async with self.sm() as session, session.begin():
            if status == "ok":
                await apply(session, result)
            await self._record(session, provider, etype, eid, status, error)
        log.info("%s %s %s -> %s", provider, etype, eid, status)
        return status

    def _lock(self, kind: str, eid: int) -> asyncio.Lock:
        return self._locks.setdefault((kind, eid), asyncio.Lock())

    # ============================================================ artists

    @staticmethod
    async def upsert_artist(
        session: AsyncSession,
        *,
        mbid: str | None,
        name: str,
        sort_name: str | None = None,
        disambiguation: str | None = None,
        cache: dict[str, Artist] | None = None,
    ) -> Artist:
        if mbid and cache is not None and mbid in cache:
            return cache[mbid]
        artist = None
        if mbid:
            artist = await session.scalar(select(Artist).where(Artist.mbid == mbid))
            if artist is None:
                # adopt a library artist of the same name that has no mbid yet
                artist = await session.scalar(
                    select(Artist).where(Artist.mbid.is_(None), func.lower(Artist.name) == name.lower()).limit(1)
                )
                if artist:
                    artist.mbid = mbid
        else:
            artist = await session.scalar(
                select(Artist).where(func.lower(Artist.name) == name.lower()).limit(1)
            )
        if artist is None:
            artist = Artist(mbid=mbid, name=name)
            session.add(artist)
        artist.sort_name = artist.sort_name or sort_name
        artist.disambiguation = artist.disambiguation or disambiguation
        await session.flush()
        if mbid and cache is not None:
            cache[mbid] = artist
        return artist

    # ============================================================== album

    async def enrich_album(self, album_id: int, *, force: bool = False, reviews: bool = True) -> None:
        async with self._lock("album", album_id):
            async with self.sm() as session:
                album = await session.get(Album, album_id)
                if album is None:
                    return
                query = AlbumQuery(
                    artist=album.artist_credit,
                    title=album.title,
                    year=album.first_release_year,
                    mbid_release_group=album.mbid_release_group,
                )

            if not query.mbid_release_group:
                await self._run(
                    "musicbrainz", "album", album_id,
                    lambda: self._identify(query),
                    lambda s, m: self._apply_identify(s, album_id, m),
                    force=force,
                )

            async with self.sm() as session:
                album = await session.get(Album, album_id)
                rg = album.mbid_release_group if album else None
                year = album.first_release_year if album else None
            if rg:
                await self._run(
                    "musicbrainz_credits", "album", album_id,
                    lambda: self.providers.credits.get_album_credits(rg),
                    lambda s, c: self._apply_credits(s, album_id, c),
                    force=force,
                )

            if reviews:
                review_query = AlbumQuery(query.artist, query.title, year, rg)
                for provider in self.providers.reviews:
                    await self._run(
                        provider.name, "album", album_id,
                        lambda p=provider: p.find_review(review_query),
                        lambda s, r: self._apply_review(s, album_id, r),
                        force=force,
                    )

            async with self.sm() as session:
                artist_ids = (
                    await session.scalars(select(AlbumArtist.artist_id).where(AlbumArtist.album_id == album_id))
                ).all()
        for artist_id in artist_ids:
            self.request("artist", artist_id, PRIO_BACKGROUND)

    async def _identify(self, query: AlbumQuery) -> ReleaseGroupMatch | None:
        matches = await self.providers.credits.search_release_groups(query)
        return pick_release_group(query, matches)

    async def _apply_identify(self, session: AsyncSession, album_id: int, match: ReleaseGroupMatch) -> None:
        album = await session.get(Album, album_id)
        if album is None:
            return
        album.mbid_release_group = match.mbid
        album.primary_type = match.primary_type
        album.first_release_year = match.first_release_year or album.first_release_year
        if match.artists:
            # the album's library artists (as tagged); one of them may be this MusicBrainz artist
            library = (
                await session.scalars(
                    select(Artist).join(AlbumArtist, AlbumArtist.artist_id == Artist.id)
                    .where(AlbumArtist.album_id == album_id, Artist.lms_contributor_id.is_not(None))
                )
            ).all()
            await session.execute(delete(AlbumArtist).where(AlbumArtist.album_id == album_id))
            for pos, info in enumerate(match.artists):
                own = next(
                    (a for a in library if a.mbid in (None, info.mbid) and same_artist(a.name, info.name, info.credited_as)),
                    None,
                )
                if own is not None:
                    other = await session.scalar(select(Artist).where(Artist.mbid == info.mbid))
                    if other is not None and other.id != own.id:
                        await merge_artists(session, keep=own, drop=other)
                    own.mbid = info.mbid
                    own.sort_name = own.sort_name or info.sort_name
                    own.disambiguation = own.disambiguation or info.disambiguation
                    artist = own
                else:
                    artist = await self.upsert_artist(
                        session, mbid=info.mbid, name=info.name, sort_name=info.sort_name,
                        disambiguation=info.disambiguation,
                    )
                artist.in_library = artist.in_library or album.in_library
                session.add(AlbumArtist(album_id=album_id, artist_id=artist.id, position=pos))

    async def _apply_credits(self, session: AsyncSession, album_id: int, credits: AlbumCredits) -> None:
        album = await session.get(Album, album_id)
        if album is None:
            return
        album.mbid_release = credits.release_mbid
        album.label = credits.label
        album.catalog_number = credits.catalog_number
        await session.execute(delete(Credit).where(Credit.album_id == album_id))
        await session.execute(delete(AlbumPlace).where(AlbumPlace.album_id == album_id))
        cache: dict[str, Artist] = {}
        seen: set[tuple] = set()
        for c in credits.credits:
            person = await self.upsert_artist(session, mbid=c.artist_mbid, name=c.artist_name, cache=cache)
            key = (person.id, c.role, c.role_detail, c.recording_mbid)
            if key in seen:
                continue
            seen.add(key)
            session.add(
                Credit(
                    album_id=album_id, artist_id=person.id, role=c.role, role_detail=c.role_detail,
                    scope=c.scope, recording_mbid=c.recording_mbid, recording_title=c.recording_title,
                    disc_number=c.disc_number, track_number=c.track_number,
                )
            )
        for p in credits.places:
            session.add(
                AlbumPlace(
                    album_id=album_id, place_name=p.name, place_mbid=p.mbid, role=p.role,
                    begin_date=p.begin_date, end_date=p.end_date,
                )
            )

    async def _apply_review(self, session: AsyncSession, album_id: int, r: ReviewResult) -> None:
        review = await session.scalar(
            select(Review).where(Review.album_id == album_id, Review.source == r.source)
        )
        if review is None:
            review = Review(album_id=album_id, source=r.source)
            session.add(review)
        review.url = r.url
        review.headline = r.headline
        review.author = r.author
        review.published_at = r.published_at
        review.score = r.score
        review.score_max = r.score_max
        review.score_normalized = r.score_normalized
        review.accolade = r.accolade
        review.excerpt = r.excerpt
        review.match_confidence = r.match_confidence
        review.ratings = r.ratings
        review.fetched_at = now_utc()

    # ============================================================= artist

    async def enrich_artist(self, artist_id: int, *, force: bool = False, appearances: bool = True) -> None:
        """Photo, biography, genres and similar artists first: they are at the top of the page and quick.
        "Appears on" can take a minute; it goes first only when it has to find out who the artist is."""
        async with self._lock("artist", artist_id):
            async with self.sm() as session:
                artist = await session.get(Artist, artist_id)
                if artist is None:
                    return
                identified = artist.mbid is not None
            if appearances and not identified:
                await self._find_appearances(artist_id, force=force)

            async with self.sm() as session:
                artist = await session.get(Artist, artist_id)
                mbid, wikidata = artist.mbid, artist.wikidata_id

            async def info() -> None:
                if mbid and not wikidata:
                    await self._run(
                        "musicbrainz_artist", "artist", artist_id,
                        lambda: self.providers.credits.lookup_artist(mbid),
                        lambda s, found: self._apply_artist_info(s, artist_id, found),
                        force=force,
                    )

            identity = asyncio.create_task(info())
            query = ArtistQuery(name=artist.name, mbid=mbid, wikidata_id=wikidata)

            async def bio() -> BioResult | None:
                """Wikidata knows most artists by their MusicBrainz id and answers quickly; only for the
                others the biography waits for MusicBrainz."""
                item = wikidata
                item_of = getattr(self.providers.bio, "item_of", None)
                if mbid and not item and item_of is not None:
                    try:
                        item = await item_of(mbid)
                    except ProviderError as exc:
                        log.info("wikidata item of %s: %r", mbid, exc)
                if not item:
                    await identity
                    async with self.sm() as session:
                        item = (await session.get(Artist, artist_id)).wikidata_id
                return await self.providers.bio.get_bio(replace(query, wikidata_id=item))

            await asyncio.gather(
                identity,
                self._run(
                    "wikipedia", "artist", artist_id, bio,
                    lambda s, found: self._apply_bio(s, artist_id, found),
                    force=force,
                ),
                self._run(
                    "listenbrainz", "artist", artist_id,
                    lambda: self.providers.context.get_artist_context(query),
                    lambda s, ctx: self._apply_context(s, artist_id, ctx),
                    force=force,
                ),
            )
            if appearances and identified:
                await self._find_appearances(artist_id, force=force)

    async def _find_appearances(self, artist_id: int, *, force: bool) -> None:
        finder = getattr(self.providers.credits, "artist_appearances", None)
        if finder is None:
            return
        async with self.sm() as session:
            artist = await session.get(Artist, artist_id)
            mbid, name = artist.mbid, artist.name
        outcome: dict[str, bool] = {}

        async def apply(s: AsyncSession, res: AppearancesResult) -> None:
            outcome["complete"] = res.complete
            await self._apply_appearances(s, artist_id, res)

        status = await self._run(
            "musicbrainz_appearances", "artist", artist_id,
            lambda: finder(mbid, name), apply, force=force,
        )
        if status == "ok" and outcome.get("complete") is False:
            # stored what MusicBrainz delivered before it got busy; fetch the rest soon
            async with self.sm() as session, session.begin():
                await self._record(session, "musicbrainz_appearances", "artist", artist_id, "rate_limited")

    async def backfill_artist_photos(self, *, pause_s: float = 0.0) -> int:
        """Once: look up again the library's album artists that have no photo, since the lookup now also
        takes Wikidata's image and understands "Band, The". Remembers when it started, so a restart
        continues with those not yet redone; marks itself done at the end. Returns how many were redone."""
        async with self.sm() as session:
            state = await session.get(AppState, PHOTO_BACKFILL_KEY)
            if state is not None and state.value == "done":
                return 0
            started = datetime.fromisoformat(state.value) if state is not None else now_utc()
        if state is None:
            async with self.sm() as session, session.begin():
                session.add(AppState(key=PHOTO_BACKFILL_KEY, value=started.isoformat()))

        async with self.sm() as session:
            with_photo = select(ArtistBio.artist_id).where(ArtistBio.image_url.is_not(None))
            redone = select(FetchState.entity_id).where(
                FetchState.provider == "wikipedia", FetchState.entity_type == "artist", FetchState.fetched_at >= started
            )
            ids = (await session.scalars(
                select(Artist.id).where(
                    Artist.id.in_(select(AlbumArtist.artist_id)),
                    Artist.id.not_in(with_photo),
                    Artist.id.not_in(redone),
                ).order_by(Artist.id)
            )).all()
        log.info("artist photo backfill: %d artists to look up again", len(ids))
        done = 0
        for artist_id in ids:
            async with self._lock("artist", artist_id):
                async with self.sm() as session:
                    artist = await session.get(Artist, artist_id)
                    if artist is None:
                        continue
                    query = ArtistQuery(name=artist.name, mbid=artist.mbid, wikidata_id=artist.wikidata_id)
                status = await self._run(
                    "wikipedia", "artist", artist_id,
                    lambda q=query: self.providers.bio.get_bio(q),
                    lambda s, bio, a=artist_id: self._apply_bio(s, a, bio),
                    force=True,
                )
            done += 1
            if status == "rate_limited":
                await asyncio.sleep(60)  # Wikimedia asked to slow down
            elif pause_s:
                await asyncio.sleep(pause_s)
        async with self.sm() as session, session.begin():
            state = await session.get(AppState, PHOTO_BACKFILL_KEY)
            if state is not None:
                state.value = "done"
        log.info("artist photo backfill finished: %d looked up", done)
        return done

    async def _apply_appearances(self, session: AsyncSession, artist_id: int, res: AppearancesResult) -> None:
        artist = await session.get(Artist, artist_id)
        if artist is None:
            return
        if res.resolved_mbid and artist.mbid is None:
            taken = await session.scalar(select(Artist.id).where(Artist.mbid == res.artist_mbid))
            if taken is None:
                artist.mbid = res.artist_mbid
        await session.execute(delete(ArtistAppearance).where(ArtistAppearance.artist_id == artist_id))
        for app in res.appearances:
            session.add(ArtistAppearance(
                artist_id=artist_id,
                release_group_mbid=app.release_group_mbid,
                title=app.title[:512],
                artist_credit=app.artist_credit[:1024],
                year=app.year,
                primary_type=app.primary_type,
                secondary_types=",".join(app.secondary_types)[:256],
                roles=json.dumps({role: sorted(details) for role, details in app.roles.items()}),
                track_count=len(app.recordings),
                release_wide=app.release_wide,
            ))

    async def _apply_artist_info(self, session: AsyncSession, artist_id: int, info: ArtistInfo) -> None:
        artist = await session.get(Artist, artist_id)
        if artist:
            artist.wikidata_id = info.wikidata_id
            artist.sort_name = artist.sort_name or info.sort_name
            artist.disambiguation = artist.disambiguation or info.disambiguation

    async def _apply_bio(self, session: AsyncSession, artist_id: int, bio: BioResult) -> None:
        row = await session.scalar(
            select(ArtistBio).where(
                ArtistBio.artist_id == artist_id, ArtistBio.source == bio.source, ArtistBio.lang == bio.lang
            )
        )
        if row is None:
            row = ArtistBio(artist_id=artist_id, source=bio.source, lang=bio.lang)
            session.add(row)
        row.title = bio.title
        row.summary = bio.summary
        row.content_html = bio.content_html
        row.paragraphs = json.dumps(bio.paragraphs, ensure_ascii=False) if bio.paragraphs else None
        row.image_url = bio.image_url
        row.image_page = bio.image_page
        row.source_url = bio.source_url
        row.license = bio.license
        row.fetched_at = now_utc()
        artist = await session.get(Artist, artist_id)
        if artist and bio.wikidata_id and not artist.wikidata_id:
            artist.wikidata_id = bio.wikidata_id

    async def _apply_context(self, session: AsyncSession, artist_id: int, ctx: ArtistContext) -> None:
        await session.execute(delete(ArtistTag).where(ArtistTag.artist_id == artist_id, ArtistTag.source == ctx.source))
        await session.execute(
            delete(ArtistSimilar).where(ArtistSimilar.artist_id == artist_id, ArtistSimilar.source == ctx.source)
        )
        seen_tags: set[str] = set()
        for tag in ctx.tags:
            if tag.name not in seen_tags:
                seen_tags.add(tag.name)
                session.add(ArtistTag(artist_id=artist_id, tag=tag.name, weight=tag.weight, source=ctx.source))

        names = [s.name.lower() for s in ctx.similar]
        mbids = [s.mbid for s in ctx.similar if s.mbid]
        candidates = (
            await session.scalars(select(Artist).where((func.lower(Artist.name).in_(names)) | (Artist.mbid.in_(mbids))))
        ).all()
        known = {normalize(a.name): a for a in candidates}
        by_mbid = {a.mbid: a for a in candidates if a.mbid}
        seen_similar: set[str] = set()
        for s in ctx.similar:
            if s.name in seen_similar:
                continue
            seen_similar.add(s.name)
            match = by_mbid.get(s.mbid) if s.mbid else None
            match = match or known.get(normalize(s.name))
            session.add(
                ArtistSimilar(
                    artist_id=artist_id, similar_name=s.name, similar_mbid=s.mbid,
                    similar_artist_id=match.id if match else None, match=s.match, source=ctx.source,
                )
            )

        stats = await session.get(ArtistStats, artist_id)
        if stats is None:
            stats = ArtistStats(artist_id=artist_id, source=ctx.source)
            session.add(stats)
        stats.listeners = ctx.listeners
        stats.playcount = ctx.playcount
        stats.fetched_at = now_utc()
