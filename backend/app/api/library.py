"""Cached editorial views: album (reviews, credits, studios) and artist (bio, tags, similar, credits).

Reads never block on external services unless `wait=true`: missing or stale
data is queued for the enrichment worker and the response says which sources
are still pending, so the PWA can show placeholders and re-fetch.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Album,
    AlbumArtist,
    AlbumPlace,
    Artist,
    ArtistAppearance,
    ArtistBio,
    ArtistSimilar,
    ArtistStats,
    ArtistTag,
    Credit,
    FetchState,
    Review,
)
from app.deps import LMS, Bus, Enrichment, Groups, LibrarySyncDep, SettingsDep, get_artist_groups
from app.providers.base import ProviderError
from app.providers.wikipedia import IMAGE_HOSTS, allowed_thumb, is_wiki_error
from app.services.enrichment import PRIO_CREDITS, PRIO_USER, as_utc, now_utc
from app.services.tidal_photos import PICTURE
from app.services.tidal_photos import SOURCE as TIDAL_PHOTO

router = APIRouter(tags=["library"])

MBID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
_image_locks: dict[str, asyncio.Lock] = {}

WAIT_TIMEOUT_S = 30.0
ROLE_ORDER = [
    "producer", "composer", "lyricist", "arranger", "conductor", "performer", "vocal", "instrument",
    "engineer", "mix", "mastering", "programming", "remixer",
]
ALBUM_SOURCES = ["musicbrainz", "musicbrainz_credits", "pitchfork", "uncut", "wikipedia_album"]
ARTIST_SOURCES = ["musicbrainz_appearances", "musicbrainz_artist", "wikipedia", "listenbrainz"]


def _sm(request: Request):
    return request.app.state.db_sessionmaker


def _role_rank(role: str) -> int:
    return ROLE_ORDER.index(role) if role in ROLE_ORDER else len(ROLE_ORDER)


async def _sources(
    session: AsyncSession, etype: str, eid: int, names: list[str], disabled: set[str]
) -> dict:
    states = (
        await session.scalars(
            select(FetchState).where(FetchState.entity_type == etype, FetchState.entity_id == eid)
        )
    ).all()
    by_provider = {s.provider: s for s in states}
    now = now_utc()
    out: dict[str, dict] = {}
    for name in names:
        s = by_provider.get(name)
        if s is not None:
            out[name] = {"status": s.status, "fetched_at": as_utc(s.fetched_at), "stale": as_utc(s.expires_at) <= now}
        elif name in disabled:
            out[name] = {"status": "disabled"}
        else:
            out[name] = {"status": "pending"}
    # credits need an identified release group; artist lookups need an MBID
    if out.get("musicbrainz", {}).get("status") == "not_found" and out["musicbrainz_credits"]["status"] == "pending":
        out["musicbrainz_credits"] = {"status": "skipped"}
    return out


def _needs_work(sources: dict) -> bool:
    return any(v["status"] == "pending" or v.get("stale") for v in sources.values())


def _artist_ref(a: Artist) -> dict:
    return {"id": a.id, "name": a.name, "mbid": a.mbid, "in_library": a.in_library}


# ================================================================== albums


async def album_view(session: AsyncSession, album_id: int, disabled: set[str] = frozenset()) -> dict | None:
    album = await session.get(Album, album_id)
    if album is None:
        return None

    artists = (
        await session.execute(
            select(Artist).join(AlbumArtist, AlbumArtist.artist_id == Artist.id)
            .where(AlbumArtist.album_id == album_id).order_by(AlbumArtist.position)
        )
    ).scalars().all()
    reviews = (await session.scalars(select(Review).where(Review.album_id == album_id))).all()
    places = (await session.scalars(select(AlbumPlace).where(AlbumPlace.album_id == album_id))).all()
    credit_rows = (
        await session.execute(
            select(Credit, Artist).join(Artist, Credit.artist_id == Artist.id).where(Credit.album_id == album_id)
        )
    ).all()

    # aggregate per person+role: release-wide or list of tracks
    grouped: dict[tuple, dict] = {}
    for credit, person in credit_rows:
        key = (person.id, credit.role, credit.role_detail)
        entry = grouped.setdefault(
            key,
            {"artist": _artist_ref(person), "role": credit.role, "role_detail": credit.role_detail,
             "release_wide": False, "tracks": set()},
        )
        if credit.scope == "release":
            entry["release_wide"] = True
        elif credit.track_number is not None:
            entry["tracks"].add((credit.disc_number or 1, credit.track_number))
    credits = sorted(
        grouped.values(), key=lambda c: (_role_rank(c["role"]), c["role_detail"] or "", c["artist"]["name"])
    )
    for c in credits:
        c["tracks"] = [{"disc": d, "track": t} for d, t in sorted(c["tracks"])]

    return {
        "id": album.id,
        "title": album.title,
        "artist_credit": album.artist_credit,
        "artists": [_artist_ref(a) for a in artists],
        "year": album.first_release_year,
        "primary_type": album.primary_type,
        "label": album.label,
        "catalog_number": album.catalog_number,
        "mbid_release_group": album.mbid_release_group,
        "lms_album_id": album.lms_album_id,
        "in_library": album.in_library,
        "reviews": sorted(
            (
                {
                    "source": r.source, "url": r.url, "headline": r.headline, "author": r.author,
                    "published_at": as_utc(r.published_at), "score": r.score, "score_max": r.score_max,
                    "score_normalized": r.score_normalized, "accolade": r.accolade, "excerpt": r.excerpt,
                    "ratings": r.ratings,
                }
                for r in reviews
            ),
            key=lambda r: r["source"],
        ),
        "credits": credits,
        "studios": [
            {"name": p.place_name, "role": p.role, "begin": p.begin_date, "end": p.end_date, "mbid": p.place_mbid}
            for p in places
        ],
        "sources": await _sources(session, "album", album_id, ALBUM_SOURCES, disabled),
    }


async def _serve_album(request: Request, enrichment, album_id: int, wait: bool) -> dict:
    async with _sm(request)() as session:
        view = await album_view(session, album_id, enrichment.disabled_providers())
    if view is None:
        raise HTTPException(404, "album not found")
    if _needs_work(view["sources"]):
        if wait:
            try:
                await asyncio.wait_for(enrichment.enrich_album(album_id), WAIT_TIMEOUT_S)
            except TimeoutError:
                enrichment.request("album", album_id, PRIO_USER)
            async with _sm(request)() as session:
                view = await album_view(session, album_id, enrichment.disabled_providers())
        else:
            enrichment.request("album", album_id, PRIO_USER)
    stats = getattr(request.app.state, "user_stats", None)
    view["my_listens"] = (
        stats.album_listens(view["mbid_release_group"], view["title"], view["artist_credit"]) if stats else None
    )
    return view


@router.get("/api/albums/lms/{lms_album_id}")
async def album_by_lms_id(
    lms_album_id: int, request: Request, enrichment: Enrichment, sync: LibrarySyncDep,
    wait: bool = Query(False, description="fetch missing data before answering (max ~30 s)"),
) -> dict:
    album = await sync.ensure_album(lms_album_id)
    if album is None:
        raise HTTPException(404, "album not found in LMS")
    return await _serve_album(request, enrichment, album.id, wait)


@router.get("/api/albums/by-name")
async def album_by_name(
    request: Request, enrichment: Enrichment, sync: LibrarySyncDep,
    artist: str = Query(min_length=1, max_length=300),
    title: str = Query(min_length=1, max_length=300),
    wait: bool = Query(False, description="fetch missing data before answering (max ~30 s)"),
) -> dict:
    """Album view for streams (TIDAL tracks have no LMS album id); reuses the local album if owned."""
    album = await sync.ensure_album_by_name(artist, title)
    return await _serve_album(request, enrichment, album.id, wait)


@router.get("/api/albums/{album_id}")
async def album_by_id(album_id: int, request: Request, enrichment: Enrichment, wait: bool = False) -> dict:
    return await _serve_album(request, enrichment, album_id, wait)


@router.post("/api/albums/{album_id}/refresh", status_code=202)
async def album_refresh(album_id: int, enrichment: Enrichment) -> dict:
    enrichment.spawn(enrichment.enrich_album(album_id, force=True))
    return {"queued": True}


# ================================================================= artists


async def artist_view(
    session: AsyncSession, artist_id: int, langs: list[str], disabled: set[str] = frozenset(),
    row_ids: list[int] | None = None,
) -> dict | None:
    """row_ids: all rows of this artist (one per spelling of the name) whose albums and credits count."""
    rows = row_ids or [artist_id]
    artist = await session.get(Artist, artist_id)
    if artist is None:
        return None

    bios = (await session.scalars(select(ArtistBio).where(ArtistBio.artist_id == artist_id))).all()
    bios = sorted(bios, key=lambda b: langs.index(b.lang) if b.lang in langs else len(langs))
    # a Wikimedia photo first, TIDAL's (a row with nothing but the picture) only without one
    image_bio = next((b for b in sorted(bios, key=lambda b: b.source == TIDAL_PHOTO) if b.image_url), None)
    bios = [b for b in bios if b.source != TIDAL_PHOTO]
    tags = (
        await session.scalars(
            select(ArtistTag).where(ArtistTag.artist_id == artist_id).order_by(ArtistTag.weight.desc())
        )
    ).all()
    similar = (
        await session.execute(
            select(ArtistSimilar, Artist)
            .outerjoin(Artist, ArtistSimilar.similar_artist_id == Artist.id)
            .where(ArtistSimilar.artist_id == artist_id)
            .order_by(ArtistSimilar.match.desc())
        )
    ).all()
    stats = await session.get(ArtistStats, artist_id)

    own_albums = (
        await session.scalars(
            select(Album).join(AlbumArtist, AlbumArtist.album_id == Album.id)
            .where(AlbumArtist.artist_id.in_(rows)).distinct()
            .order_by(Album.first_release_year, Album.title)
        )
    ).all()

    # "appears on": albums where this person has credits, grouped by role
    credit_rows = (
        await session.execute(
            select(Credit.role, Credit.role_detail, Album)
            .join(Album, Credit.album_id == Album.id)
            .where(Credit.artist_id.in_(rows))
        )
    ).all()
    by_role: dict[str, dict[int, dict]] = defaultdict(dict)
    for role, detail, album in credit_rows:
        entry = by_role[role].setdefault(album.id, {**_album_ref(album), "details": set()})
        if detail:
            entry["details"].add(detail)
    credits = [
        {
            "role": role,
            "albums": sorted(
                ({**a, "details": sorted(a["details"])} for a in albums.values()),
                key=lambda a: (a["year"] or 0, a["title"]),
            ),
        }
        for role, albums in sorted(by_role.items(), key=lambda kv: _role_rank(kv[0]))
    ]

    # "appears on" across MusicBrainz – linked to a local album row where we know the release group
    app_rows = (
        await session.scalars(select(ArtistAppearance).where(ArtistAppearance.artist_id == artist_id))
    ).all()
    rg_ids = [a.release_group_mbid for a in app_rows]
    known: dict[str, Album] = {}
    if rg_ids:
        for album in (await session.scalars(select(Album).where(Album.mbid_release_group.in_(rg_ids)))).all():
            best = known.get(album.mbid_release_group)
            if best is None or (album.in_library, -album.id) > (best.in_library, -best.id):
                known[album.mbid_release_group] = album
    appearances = sorted(
        (
            {
                "release_group_mbid": a.release_group_mbid,
                "title": a.title,
                "artist_credit": a.artist_credit,
                "year": a.year,
                "primary_type": a.primary_type,
                "secondary_types": [t for t in a.secondary_types.split(",") if t],
                "roles": [
                    {"role": role, "details": details}
                    for role, details in sorted(json.loads(a.roles or "{}").items(), key=lambda kv: _role_rank(kv[0]))
                ],
                "track_count": a.track_count,
                "release_wide": a.release_wide,
                "album": _album_ref(known[a.release_group_mbid]) if a.release_group_mbid in known else None,
            }
            for a in app_rows
        ),
        key=lambda a: (a["year"] is None, a["year"] or 0, a["title"].lower()),
    )

    return {
        "id": artist.id,
        "name": artist.name,
        "mbid": artist.mbid,
        "disambiguation": artist.disambiguation,
        "in_library": artist.in_library,
        "lms_contributor_id": artist.lms_contributor_id,
        "bio": (
            {"lang": bios[0].lang, "title": bios[0].title, "summary": bios[0].summary,
             "html": bios[0].content_html, "source_url": bios[0].source_url, "license": bios[0].license,
             "paragraphs": _clean_paragraphs(bios[0].paragraphs)}
            if bios else None
        ),
        "image": (
            {"url": f"/api/artists/{artist.id}/image", "credit_url": image_bio.image_page}
            if image_bio else None
        ),
        "tags": [t.tag for t in tags],
        "similar": [
            {"name": s.similar_name, "mbid": s.similar_mbid, "match": s.match,
             "artist": _artist_ref(a) if a else None}
            for s, a in similar
        ],
        "stats": {"listeners": stats.listeners, "playcount": stats.playcount} if stats else None,
        "albums_in_library": [_album_ref(a) for a in own_albums if a.in_library],
        "albums_other": [_album_ref(a) for a in own_albums if not a.in_library],
        "credits": credits,
        "appearances": appearances,
        "sources": await _sources(session, "artist", artist_id, ARTIST_SOURCES, disabled),
    }


def _clean_paragraphs(raw: str | None) -> list | None:
    """Stored lead paragraphs without MediaWiki error notices (bios fetched before they were filtered)."""
    if not raw:
        return None
    paragraphs = [p for p in json.loads(raw) if not is_wiki_error("".join(s.get("t", "") for s in p))]
    return paragraphs or None


def _album_ref(a: Album) -> dict:
    return {"id": a.id, "title": a.title, "artist_credit": a.artist_credit, "year": a.first_release_year,
            "lms_album_id": a.lms_album_id, "in_library": a.in_library,
            "mbid_release_group": a.mbid_release_group}


async def _serve_artist(request: Request, enrichment, settings, artist_id: int, wait: bool) -> dict:
    langs = settings.wikipedia_lang_list
    group = await get_artist_groups(request).of_row(artist_id)
    row_ids = None
    if group and group.artist_id is not None:
        artist_id, row_ids = group.artist_id, group.row_ids
    async with _sm(request)() as session:
        view = await artist_view(session, artist_id, langs, enrichment.disabled_providers(), row_ids)
    if view is None:
        raise HTTPException(404, "artist not found")
    if _needs_work(view["sources"]):
        if wait:
            try:
                await asyncio.wait_for(enrichment.enrich_artist(artist_id), WAIT_TIMEOUT_S)
            except TimeoutError:
                enrichment.request("artist", artist_id, PRIO_USER)
            async with _sm(request)() as session:
                view = await artist_view(session, artist_id, langs, enrichment.disabled_providers(), row_ids)
        else:
            enrichment.request("artist", artist_id, PRIO_USER)
    if group:
        view["lms_contributor_id"] = group.main.id
    stats = getattr(request.app.state, "user_stats", None)
    view["my_listens"] = stats.artist_listens(view["mbid"], view["name"]) if stats else None
    return view


@router.get("/api/artists/lms/{contributor_id}")
async def artist_by_lms_id(
    contributor_id: int, request: Request, enrichment: Enrichment, settings: SettingsDep, sync: LibrarySyncDep,
    groups: Groups, wait: bool = False,
) -> dict:
    group = await groups.of_lms(contributor_id)
    artist = await sync.ensure_artist_by_lms(group.main.id if group else contributor_id)
    if artist is None:
        raise HTTPException(404, "artist not found in LMS")
    return await _serve_artist(request, enrichment, settings, artist.id, wait)


@router.get("/api/artists/by-name")
async def artist_by_name(
    request: Request, enrichment: Enrichment, settings: SettingsDep, sync: LibrarySyncDep,
    name: str = Query(min_length=1, max_length=300),
    mbid: str | None = Query(None, pattern=MBID_PATTERN),
    wait: bool = False,
) -> dict:
    """Artist page for any name shown in the app (track artists, TIDAL, guests, bio links)."""
    artist = await sync.ensure_artist_by_name(name, mbid)
    return await _serve_artist(request, enrichment, settings, artist.id, wait)


POPULAR_TTL_S = 7 * 24 * 3600
_popular_cache: dict[str, tuple[float, str, list[dict]]] = {}


async def _popular(request: Request, mbid: str) -> tuple[str, list[dict]]:
    """Most-listened albums from ListenBrainz when a token is set, else (or when that fails or knows
    too little) the best-known studio albums from MusicBrainz (most editions and reissues)."""
    providers = request.app.state.providers
    top_albums = getattr(providers.context, "top_albums", None)
    if top_albums is not None:
        try:
            albums = await top_albums(mbid, 10)
        except ProviderError:
            albums = None
        if albums and len(albums) >= 2:
            return "listenbrainz", albums
    return "musicbrainz", await providers.credits.popular_albums(mbid, 10)


NO_MBID_RETRY_S = 7 * 24 * 3600
_no_mbid: dict[int, float] = {}  # artist id -> when a name lookup last found nothing


def name_variants(name: str) -> list[str]:
    """How a library name may be written in MusicBrainz: "Black Keys, The" -> "The Black Keys"."""
    out = [name.strip()]
    for article in ("The", "Die", "Les", "La", "Le"):
        if out[0].endswith(f", {article}"):
            out.append(f"{article} {out[0][: -len(article) - 2]}")
    return out


async def _resolve_mbid(request: Request, artist_id: int, name: str) -> str | None:
    """MBID for an artist the library knows only by name (no credit carried it): looked up once,
    stored when no other artist row has it, remembered as unknown for a week otherwise."""
    if time.monotonic() - _no_mbid.get(artist_id, -NO_MBID_RETRY_S) < NO_MBID_RETRY_S:
        return None
    if "," in name and not any(name.endswith(f", {a}") for a in ("The", "Die", "Les", "La", "Le")):
        _no_mbid[artist_id] = time.monotonic()  # "Bill Evans, Jim Hall": several people, no one artist
        return None
    search = getattr(request.app.state.providers.credits, "search_artist", None)
    if search is None:
        return None
    mbid = None
    for variant in name_variants(name):
        try:
            mbid = await search(variant)
        except ProviderError:
            return None
        if mbid:
            break
    if not mbid:
        _no_mbid[artist_id] = time.monotonic()
        return None
    async with _sm(request)() as session, session.begin():
        taken = await session.scalar(select(Artist.id).where(Artist.mbid == mbid))
        if taken is None and (artist := await session.get(Artist, artist_id)) is not None and not artist.mbid:
            artist.mbid = mbid
    return mbid


@router.get("/api/artists/{artist_id}/popular")
async def artist_popular(artist_id: int, request: Request) -> dict:
    """The artist's popular albums for the "Empfohlene Alben" band; each linked to the album in the
    database when there is one."""
    async with _sm(request)() as session:
        artist = await session.get(Artist, artist_id)
        if artist is None:
            raise HTTPException(404, "artist not found")
        mbid = artist.mbid
        name = artist.name
    if not mbid:
        mbid = await _resolve_mbid(request, artist_id, name)
    if not mbid:
        return {"status": "no_mbid", "albums": []}
    cached = _popular_cache.get(mbid)
    if cached and time.monotonic() - cached[0] < POPULAR_TTL_S:
        _, source, albums = cached
    else:
        try:
            source, albums = await _popular(request, mbid)
        except ProviderError:
            return {"status": "unavailable", "albums": []}
        _popular_cache[mbid] = (time.monotonic(), source, albums)
    async with _sm(request)() as session:
        known = {
            a.mbid_release_group: a for a in (await session.scalars(
                select(Album).where(Album.mbid_release_group.in_([a["mbid"] for a in albums]))
            )).all()
        } if albums else {}
    return {
        "status": "ok",
        "source": source,
        "albums": [
            {**a, "album": _album_ref(known[a["mbid"]]) if a["mbid"] in known else None}
            for a in albums
        ],
    }


@router.post("/api/albums/{album_id}/people")
async def album_people(album_id: int, request: Request, enrichment: Enrichment) -> dict:
    """Photos for the album's "Mitwirkende" tab. Everyone credited on the album whose Wikipedia
    entry was never looked up (or was throttled) is queued for it; the answer says who already has
    a photo and who is still pending, so the page can ask again until nothing is pending."""
    async with _sm(request)() as session:
        ids = list(dict.fromkeys(
            (await session.scalars(select(Credit.artist_id).where(Credit.album_id == album_id))).all()
        ))
        if not ids:
            return {"with_image": [], "pending": []}
        with_image = set((await session.scalars(
            select(ArtistBio.artist_id).where(ArtistBio.artist_id.in_(ids), ArtistBio.image_url.is_not(None))
        )).all())
        done = set((await session.scalars(
            select(FetchState.entity_id).where(
                FetchState.provider == "wikipedia", FetchState.entity_type == "artist",
                FetchState.entity_id.in_(ids), FetchState.status.in_(("ok", "not_found", "error")),
            )
        )).all())
    pending = [i for i in ids if i not in done and i not in with_image]
    for artist_id in pending:
        enrichment.request("artist", artist_id, PRIO_CREDITS)
    return {"with_image": [i for i in ids if i in with_image], "pending": pending}


@router.get("/api/library/artists")
async def library_artists(groups: Groups) -> list[dict]:
    """All album artists in the library, A–Z as Lyrion sorts them ("Beatles, The" under B), one entry
    per artist whatever the spelling. `also`: the other spellings and joint credits, so the filter finds them."""
    out = []
    for g in await groups.all(fresh=True):
        letter = (g.main.textkey or g.main.artist[:1] or "#").upper()
        out.append({
            "lms_id": g.main.id, "name": g.main.artist, "image": g.image_id is not None,
            "artist_id": g.image_id if g.image_id is not None else g.artist_id,
            "letter": letter if "A" <= letter <= "Z" else "#",
            "also": sorted({a.artist for a in (*g.members, *g.joint)} - {g.main.artist}),
        })
    return out


@router.get("/api/artists/{artist_id}/image")
async def artist_image(artist_id: int, request: Request, settings: SettingsDep, lms: LMS) -> Response:
    """Artist photo from Wikimedia Commons, downloaded once and served from the local cache, or TIDAL's
    picture through Lyrion, which caches it (the client never loads third-party images)."""
    async with _sm(request)() as session:
        url = await session.scalar(
            select(ArtistBio.image_url).where(ArtistBio.artist_id == artist_id, ArtistBio.image_url.is_not(None))
            .order_by(ArtistBio.source == TIDAL_PHOTO).limit(1)
        )
    if url and PICTURE.match(url):
        resp = await lms.get_path(re.sub(r"/image\.\w+$", "/image_600x600_o.jpg", url))
        if resp.status_code != 200 or not resp.headers.get("content-type", "").startswith("image/"):
            raise HTTPException(404, "no image")
        return Response(resp.content, media_type=resp.headers["content-type"],
                        headers={"Cache-Control": "public, max-age=604800"})
    if not url or urlsplit(url).hostname not in IMAGE_HOSTS:
        raise HTTPException(404, "no image")
    url = allowed_thumb(url)
    cache_dir = Path(settings.data_dir) / "artist-images"
    suffix = Path(urlsplit(url).path).suffix.lower()
    path = cache_dir / (hashlib.sha1(url.encode()).hexdigest() + (suffix if suffix in IMAGE_SUFFIXES else ".img"))
    if not path.exists():
        lock = _image_locks.setdefault(url, asyncio.Lock())
        async with lock:
            if not path.exists():
                try:
                    resp = await request.app.state.http.get("wikipedia", url, min_interval_s=0.5)
                except ProviderError as exc:
                    raise HTTPException(502, "image unavailable") from exc
                if resp.status_code != 200 or not resp.headers.get("content-type", "").startswith("image/"):
                    raise HTTPException(502, "image unavailable")
                cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".part")
                tmp.write_bytes(resp.content)
                tmp.replace(path)
        _image_locks.pop(url, None)
    return FileResponse(path, headers={"Cache-Control": "public, max-age=604800"})


@router.get("/api/artists/{artist_id}")
async def artist_by_id(
    artist_id: int, request: Request, enrichment: Enrichment, settings: SettingsDep, wait: bool = False
) -> dict:
    return await _serve_artist(request, enrichment, settings, artist_id, wait)


@router.post("/api/artists/{artist_id}/refresh", status_code=202)
async def artist_refresh(artist_id: int, enrichment: Enrichment) -> dict:
    enrichment.spawn(enrichment.enrich_artist(artist_id, force=True))
    return {"queued": True}


# ============================================================ sync/status


@router.post("/api/library/sync", status_code=202)
async def library_sync(sync: LibrarySyncDep, enrichment: Enrichment, force: bool = True) -> dict:
    enrichment.spawn(sync.sync(force=force))
    return {"started": True}


@router.get("/api/library/status")
async def library_status(sync: LibrarySyncDep, enrichment: Enrichment, bus: Bus) -> dict:
    return {
        "last_sync": sync.last_run,
        "last_result": sync.last_result,
        "enrichment_queue": enrichment.queue.qsize(),
        "enrichment_current": enrichment.current,
        "lms_events_connected": bus.connected,
    }
