"""Covers from the Cover Art Archive for things that are not in the library
(new releases, recommended artists), downloaded once and served from the local cache.

The client never loads third-party images. Misses are remembered for a while (a file
"<key>.none"), so a tile without cover does not cost a request on every page view;
upcoming releases often get their cover only days before release, hence the short TTL.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import shutil
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import FileResponse

from app.deps import SettingsDep
from app.lms.client import LMSError
from app.lms.tidal import TidalUnavailable
from app.providers.base import ProviderError
from app.providers.podcasts import PodcastError
from app.services.tidal_photos import larger, picture_of

router = APIRouter(tags=["covers"])
log = logging.getLogger(__name__)

CAA = "https://coverartarchive.org/release-group/{mbid}/front-250"
CAA_RELEASE = "https://coverartarchive.org/release/{mbid}/front-250"
MBID = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
MISS_TTL_S = 2 * 24 * 3600
TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
HEADERS = {"Cache-Control": "public, max-age=604800"}
_locks: dict[str, asyncio.Lock] = {}
_tidal_turn = asyncio.Semaphore(2)  # Lyrion answers one request at a time: leave it room for playback


def _cached(cache_dir: Path, key: str) -> Path | None:
    """The cached image, or None; raises 404 while a remembered miss is fresh."""
    for suffix in TYPES.values():
        if (p := cache_dir / f"{key}{suffix}").exists():
            return p
    miss = cache_dir / f"{key}.none"
    if miss.exists():
        if time.time() - miss.stat().st_mtime < MISS_TTL_S:
            raise HTTPException(404, "no cover")
        miss.unlink(missing_ok=True)
    return None


async def _download_rg(request: Request, cache_dir: Path, rg_mbid: str, key: str, url: str = CAA) -> Path | None:
    """Fetch the release group's (or, with url=CAA_RELEASE, release's) front cover into <key>.<ext>;
    None if it has none."""
    try:
        resp = await request.app.state.http.get("coverartarchive", url.format(mbid=rg_mbid), min_interval_s=0.2)
    except ProviderError as exc:
        raise HTTPException(502, "cover unavailable") from exc
    if resp.status_code == 404:
        return None
    ctype = resp.headers.get("content-type", "").split(";")[0].strip()
    if resp.status_code != 200 or ctype not in TYPES:
        raise HTTPException(502, "cover unavailable")
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{key}{TYPES[ctype]}"
    tmp = path.with_suffix(".part")
    tmp.write_bytes(resp.content)
    tmp.replace(path)
    return path


def _remember_miss(cache_dir: Path, key: str) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / f"{key}.none").touch()


async def _serve(request: Request, settings, key: str, resolve) -> FileResponse:
    cache_dir = Path(settings.data_dir) / "covers"
    if path := _cached(cache_dir, key):
        return FileResponse(path, headers=HEADERS)
    lock = _locks.setdefault(key, asyncio.Lock())
    try:
        async with lock:
            path = _cached(cache_dir, key) or await resolve(cache_dir)
            if path is None:
                _remember_miss(cache_dir, key)
                raise HTTPException(404, "no cover")
    finally:
        _locks.pop(key, None)
    return FileResponse(path, headers=HEADERS)


async def _tidal_photo(request: Request, cache_dir: Path, name: str, key: str) -> Path | None:
    """TIDAL's picture of the artist of exactly this name, stored as <key>.<ext>; None without one."""
    state = request.app.state
    if not state.settings.tidal_enabled:
        return None
    try:
        async with _tidal_turn:
            picture = await picture_of(state.tidal, name)
            if picture is None:
                return None
            resp = await state.lms.get_path(larger(picture))
    except (TidalUnavailable, LMSError) as exc:
        log.info("no TIDAL photo of %s: %s", name, exc)
        return None
    ctype = resp.headers.get("content-type", "").split(";")[0].strip()
    if resp.status_code != 200 or ctype not in TYPES:
        return None
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{key}{TYPES[ctype]}"
    path.write_bytes(resp.content)
    return path


@router.get("/api/covers/release-group/{mbid}")
async def release_group_cover(request: Request, settings: SettingsDep, mbid: str = PathParam(pattern=MBID)):
    key = f"rg-{mbid}"
    return await _serve(request, settings, key, lambda d: _download_rg(request, d, mbid, key))


@router.get("/api/covers/release/{mbid}")
async def release_cover(request: Request, settings: SettingsDep, mbid: str = PathParam(pattern=MBID)):
    """Cover of one release (top tracks name the release they were heard from)."""
    key = f"rel-{mbid}"
    return await _serve(request, settings, key, lambda d: _download_rg(request, d, mbid, key, CAA_RELEASE))


@router.get("/api/covers/search")
async def searched_cover(
    request: Request,
    settings: SettingsDep,
    artist: str = Query(min_length=1, max_length=300),
    album: str = Query(min_length=1, max_length=300),
):
    """Last resort for an album without cover in Lyrion or the Cover Art Archive (a new
    announcement, a rip without artwork): Apple's artwork of the same album, if there is one.
    Fetched by the podcast client, which has a neutral User-Agent."""
    pods = getattr(request.app.state, "podcasts", None)
    if pods is None:
        raise HTTPException(404, "no cover")
    key = "search-" + hashlib.sha1(f"{artist.strip().casefold()}\n{album.strip().casefold()}".encode()).hexdigest()

    async def resolve(cache_dir: Path) -> Path | None:
        try:
            url = await pods.album_artwork(artist, album)
        except PodcastError as exc:
            raise HTTPException(502, "cover unavailable") from exc
        if url is None:
            return None
        if (src := await pods.image(url)) is None:
            raise HTTPException(502, "cover unavailable")
        cache_dir.mkdir(parents=True, exist_ok=True)
        path = cache_dir / f"{key}{src.suffix}"
        shutil.copyfile(src, path)
        return path

    return await _serve(request, settings, key, resolve)


@router.get("/api/covers/artist/{mbid}")
async def artist_cover(
    request: Request, settings: SettingsDep, mbid: str = PathParam(pattern=MBID),
    name: str | None = Query(None, min_length=1, max_length=300),
):
    """Cover of the artist's best-known album – the tile picture for a recommendation. With the artist's `name`,
    TIDAL's photo comes first: MusicBrainz allows one search a second, so a page full of covers takes long."""
    key = f"artist-{mbid}"

    async def resolve(cache_dir: Path) -> Path | None:
        try:
            albums = await request.app.state.providers.credits.best_known_albums(mbid)
        except ProviderError as exc:
            raise HTTPException(502, "cover unavailable") from exc
        for rg in albums:  # the best-known album sometimes has no scan yet
            if path := await _download_rg(request, cache_dir, rg, key):
                return path
        return None

    if name is None:
        return await _serve(request, settings, key, resolve)

    async def photo(cache_dir: Path) -> Path | None:
        if path := await _tidal_photo(request, cache_dir, name, f"face-{mbid}"):
            return path
        if (cover := _cached(cache_dir, key) or await resolve(cache_dir)) is None:
            return None
        path = cache_dir / f"face-{mbid}{cover.suffix}"
        shutil.copyfile(cover, path)
        return path

    return await _serve(request, settings, f"face-{mbid}", photo)
