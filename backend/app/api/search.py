"""Unified search (local library + TIDAL), TIDAL playback and TIDAL discography."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select

from app.db.models import Album, AlbumArtist, Artist
from app.deps import LMS, PlayerId
from app.lms.client import LMSError
from app.lms.tidal import ALBUM_URL, PLAYABLE_URL, PLAYLIST_URL, TidalClient, TidalItem, TidalUnavailable
from app.lms.tidal_pages import TidalPages
from app.providers.matching import normalize
from app.services.artist_groups import one_per_name

log = logging.getLogger(__name__)
router = APIRouter(tags=["search & tidal"])
_background: set[asyncio.Task] = set()

# "<node>_<search term>.<index>…" – the term is the raw query (spaces, umlauts, "&", "'"), so only
# control characters are refused; the id travels as one JSON-RPC array element, never through a shell.
ITEM_ID_PATTERN = r"^[^\x00-\x1f\x7f]+$"


def get_tidal(request: Request) -> TidalClient:
    return request.app.state.tidal


Tidal = Annotated[TidalClient, Depends(get_tidal)]


async def _mark_library_albums(request: Request, albums: list[TidalItem], artist_id: int | None = None) -> None:
    """Set in_library on TIDAL albums that also exist locally (normalised title [+ artist])."""
    if not albums:
        return
    titles = list({a.title.lower() for a in albums})
    stmt = select(Album.title, Album.artist_credit).where(
        Album.in_library.is_(True), func.lower(Album.title).in_(titles)
    )
    if artist_id is not None:
        stmt = stmt.join(AlbumArtist, AlbumArtist.album_id == Album.id).where(AlbumArtist.artist_id == artist_id)
    async with request.app.state.db_sessionmaker() as session:
        rows = (await session.execute(stmt)).all()
    local = {(normalize(t), normalize(a)) for t, a in rows}
    local_titles = {t for t, _ in local}
    for album in albums:
        if album.subtitle:
            album.in_library = (normalize(album.title), normalize(album.subtitle)) in local
        else:  # artist unknown (plain CLI mode): title-only, or scoped by artist_id
            album.in_library = normalize(album.title) in local_titles


async def _tidal_block(request: Request, tidal: TidalClient, q: str, player_id: str | None, limit: int) -> dict:
    try:
        found = await tidal.search(q, player_id=player_id, limit=limit)
    except TidalUnavailable as exc:
        return {"status": exc.status, "detail": str(exc)}
    except LMSError as exc:
        return {"status": "error", "detail": str(exc)}
    await _mark_library_albums(request, found.get("albums", []))
    return {"status": "ok", **{kind: [i.public() for i in items] for kind, items in found.items()}}


@router.get("/api/search")
async def unified_search(
    request: Request,
    lms: LMS,
    tidal: Tidal,
    q: str = Query(min_length=1, max_length=200),
    limit: int = Query(20, ge=1, le=100),
    player_id: str | None = Query(None, pattern=r"^[0-9A-Za-z:._\-]{1,64}$",
                                  description="player whose TIDAL account is used"),
    include_tidal: bool = True,
) -> dict:
    local_task = lms.search(q, limit)
    if include_tidal and request.app.state.settings.tidal_enabled:
        local, tidal_result = await asyncio.gather(local_task, _tidal_block(request, tidal, q, player_id, limit))
    else:
        local, tidal_result = await local_task, {"status": "disabled"}
    local_out = local.model_dump()
    local_out["artists"] = one_per_name(local_out["artists"], lambda a: a["name"] or "")
    await _fill_album_artists(request, local_out["albums"])
    return {"query": q, "local": local_out, "tidal": tidal_result}


async def _fill_album_artists(request: Request, hits: list[dict]) -> None:
    """LMS `search` returns albums without artist; take it from the synced library."""
    missing = [h["id"] for h in hits if not h.get("artist")]
    if not missing:
        return
    async with request.app.state.db_sessionmaker() as session:
        rows = (await session.execute(
            select(Album.lms_album_id, Album.artist_credit).where(Album.lms_album_id.in_(missing))
        )).all()
    by_id = dict(rows)
    for hit in hits:
        if not hit.get("artist"):
            hit["artist"] = by_id.get(hit["id"])


@router.get("/api/tidal/status")
async def tidal_status(tidal: Tidal, player_id: str | None = None) -> dict:
    try:
        player = await tidal.pick_player(player_id)
        node = await tidal.search_node(player)
    except TidalUnavailable as exc:
        return {"status": exc.status, "detail": str(exc)}
    return {"status": "ok", "player": player, "search_node": node}


@router.get("/api/tidal/browse")
async def tidal_browse(
    tidal: Tidal,
    item_id: str | None = Query(None, pattern=ITEM_ID_PATTERN, max_length=400),
    search: str | None = Query(None, max_length=200),
    menu: bool = Query(True, description="LMS menu mode (artist names, favorites urls)"),
    player_id: str | None = None,
    raw: bool = Query(False, description="include the unparsed LMS items (for debugging)"),
) -> dict:
    """Walk the TIDAL menu like a remote. Without item_id: top level."""
    try:
        # an unknown command makes LMS drop the connection instead of returning an error
        if not await tidal.installed():
            raise TidalUnavailable("not_installed", "TIDAL-Plugin ist in LMS nicht installiert")
        player = await tidal.pick_player(player_id)
    except TidalUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    items = await tidal.items(player, item_id, search=search, menu=menu)
    return {
        "player": player,
        "items": [i.public() | ({"raw": i.raw} if raw else {}) for i in items],
    }


@router.get("/api/tidal/find-album")
async def tidal_find_album(
    tidal: Tidal,
    artist: str = Query(min_length=1, max_length=200),
    title: str = Query(min_length=1, max_length=300),
    player_id: str | None = None,
) -> dict:
    """The TIDAL album for an album page that has neither own files nor a TIDAL link yet."""
    try:
        if not await tidal.installed():
            return {"status": "not_installed", "album": None}
        found = await tidal.find_album(artist, title, player_id=player_id)
    except TidalUnavailable as exc:
        return {"status": exc.status, "album": None}
    except LMSError as exc:
        return {"status": "error", "detail": str(exc), "album": None}
    return {"status": "ok", "album": found.public() if found else None}


SUGGEST_TTL_S = 600
_suggest_cache: dict[str, tuple[float, list[dict]]] = {}


@router.get("/api/suggest/tidal")
async def suggest_tidal(
    request: Request, tidal: Tidal, q: str = Query(min_length=2, max_length=64), limit: int = Query(6, ge=1, le=20)
) -> dict:
    """TIDAL artists for the suggestions while typing ("britney" -> Britney Spears), also those not in the
    library. Slower than /api/suggest (a TIDAL search through LMS), so the page asks for it separately."""
    if not request.app.state.settings.tidal_enabled:
        return {"status": "disabled", "artists": []}
    key = normalize(q)
    cached = _suggest_cache.get(key)
    if cached and time.monotonic() - cached[0] < SUGGEST_TTL_S:
        return {"status": "ok", "artists": cached[1][:limit]}
    try:
        if not await tidal.installed():
            return {"status": "not_installed", "artists": []}
        found = await tidal.search(q, limit=12, kinds=("artists",))
    except TidalUnavailable as exc:
        return {"status": exc.status, "artists": []}
    except LMSError as exc:
        return {"status": "error", "detail": str(exc), "artists": []}
    artists = [{"name": a.title, "image": a.image} for a in found["artists"] if a.title]
    if len(_suggest_cache) > 500:
        _suggest_cache.clear()
    _suggest_cache[key] = (time.monotonic(), artists)
    return {"status": "ok", "artists": artists[:limit]}


@router.get("/api/tidal/mixes")
async def tidal_mixes(request: Request, tidal: Tidal) -> dict:
    """Your personal TIDAL mixes (My Daily Discovery, My Mix 1–8, My New Arrivals) for the home page.
    Without TIDAL (not installed, no account) the list is empty and the page shows nothing."""
    if not request.app.state.settings.tidal_enabled:
        return {"status": "disabled", "items": []}
    try:
        if not await tidal.installed():
            return {"status": "not_installed", "items": []}
        mixes = await tidal.my_mixes()
    except TidalUnavailable as exc:
        return {"status": exc.status, "items": []}
    except LMSError as exc:
        return {"status": "error", "detail": str(exc), "items": []}
    return {"status": "ok", "service": "TIDAL", "items": [m.public() for m in mixes]}


@router.get("/api/tidal/page/{tab}")
async def tidal_page(request: Request, tidal: Tidal, tab: str = Path(pattern="^(news|discover|playlists|collection)$")) -> dict:
    """The TIDAL page of the burger menu: one tab's sections (see app.lms.tidal_pages)."""
    if not request.app.state.settings.tidal_enabled:
        return {"status": "disabled", "tab": tab, "sections": []}
    pages = getattr(request.app.state, "tidal_pages", None)
    if pages is None:
        pages = request.app.state.tidal_pages = TidalPages(tidal)
    try:
        if not await tidal.installed():
            return {"status": "not_installed", "tab": tab, "sections": []}
        return {"status": "ok", **await pages.page(tab)}  # type: ignore[arg-type]
    except TidalUnavailable as exc:
        return {"status": exc.status, "detail": str(exc), "tab": tab, "sections": []}
    except LMSError as exc:
        return {"status": "error", "detail": str(exc), "tab": tab, "sections": []}


def _album_id(url: str) -> str:
    m = ALBUM_URL.match(url)
    if not m:
        raise HTTPException(422, "url must be tidal://album:<id>")
    return m.group(1)


@router.get("/api/tidal/album-favorite")
async def tidal_album_favorite(tidal: Tidal, url: str = Query(max_length=100)) -> dict:
    """Is this TIDAL album in the TIDAL collection, and so in the LMS library?"""
    album_id = _album_id(url)
    try:
        if not await tidal.installed():
            return {"status": "not_installed", "favorite": None}
        return {"status": "ok", "favorite": await tidal.album_favorite(album_id)}
    except TidalUnavailable as exc:
        return {"status": exc.status, "favorite": None}
    except LMSError as exc:
        return {"status": "error", "detail": str(exc), "favorite": None}


class FavoriteBody(BaseModel):
    url: str = Field(max_length=100)
    on: bool = True


@router.post("/api/tidal/album-favorite")
async def tidal_set_album_favorite(body: FavoriteBody, tidal: Tidal, request: Request) -> dict:
    """Add the album to (or remove it from) the TIDAL collection. LMS imports the collection into its
    library when it scans, so a scan for changes is started and, once it has finished, our library
    is synced: the album then shows up under "In deiner Bibliothek"."""
    album_id = _album_id(body.url)
    try:
        await tidal.set_album_favorite(album_id, body.on)
    except TidalUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    except LMSError as exc:
        raise HTTPException(502, str(exc)) from exc
    lms = request.app.state.lms
    sync = request.app.state.library_sync

    async def rescan_then_sync() -> None:
        try:
            status = await lms.server_status()
            if not status.rescan:
                await lms.request(None, ["rescan"])
            for _ in range(180):  # up to 30 min
                await asyncio.sleep(10)
                if not (await lms.server_status()).rescan:
                    break
            await sync.sync()
        except Exception:  # best effort; the hourly sync catches up
            log.warning("rescan/sync after TIDAL favorite failed", exc_info=True)

    task = asyncio.create_task(rescan_then_sync())
    _background.add(task)
    task.add_done_callback(_background.discard)
    return {"ok": True, "favorite": body.on}


def _playlist_id(url: str) -> str:
    m = PLAYLIST_URL.match(url)
    if not m:
        raise HTTPException(422, "url must be tidal://playlist:<id>")
    return m.group(1)


@router.get("/api/tidal/playlist-favorite")
async def tidal_playlist_favorite(tidal: Tidal, url: str = Query(max_length=100)) -> dict:
    """Is this TIDAL playlist saved under "Meine Playlists"?"""
    playlist_id = _playlist_id(url)
    try:
        if not await tidal.installed():
            return {"status": "not_installed", "favorite": None}
        return {"status": "ok", "favorite": await tidal.playlist_favorite(playlist_id)}
    except TidalUnavailable as exc:
        return {"status": exc.status, "favorite": None}
    except LMSError as exc:
        return {"status": "error", "detail": str(exc), "favorite": None}


@router.post("/api/tidal/playlist-favorite")
async def tidal_set_playlist_favorite(body: FavoriteBody, tidal: Tidal, request: Request) -> dict:
    """Save the playlist to (or remove it from) "Meine Playlists" in TIDAL. No rescan: the app reads
    TIDAL's lists live, only its cached TIDAL pages are dropped."""
    playlist_id = _playlist_id(body.url)
    try:
        await tidal.set_playlist_favorite(playlist_id, body.on)
    except TidalUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    except LMSError as exc:
        raise HTTPException(502, str(exc)) from exc
    pages = getattr(request.app.state, "tidal_pages", None)
    if pages is not None:
        pages.forget()
    return {"ok": True, "favorite": body.on}


class TidalPlayBody(BaseModel):
    cmd: Literal["play", "add", "insert"] = "play"
    url: str | None = Field(None, description="tidal://album:<id>, tidal://<track>.flc, …")
    item_id: str | None = Field(None, pattern=ITEM_ID_PATTERN, max_length=400, description="browse id (valid ~1 h)")

    @model_validator(mode="after")
    def _one(self):
        if not (self.url or self.item_id):
            raise ValueError("url or item_id required")
        if self.url and not PLAYABLE_URL.match(self.url):
            raise ValueError("url must be a tidal:// url")
        return self


@router.post("/api/players/{player_id}/tidal")
async def tidal_play(player_id: PlayerId, body: TidalPlayBody, tidal: Tidal) -> dict:
    """Prefers the stable tidal:// url; item_id works for anything browsable (playlists, mixes …)."""
    try:
        await tidal.play(player_id, body.cmd, url=body.url, item_id=None if body.url else body.item_id)
    except TidalUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"ok": True}


@router.get("/api/artists/{artist_id}/tidal")
async def artist_tidal_discography(
    artist_id: int, request: Request, tidal: Tidal, player_id: str | None = None
) -> dict:
    """'Verfügbar via TIDAL' for the artist view; albums owned locally are flagged."""
    async with request.app.state.db_sessionmaker() as session:
        artist = await session.get(Artist, artist_id)
    if artist is None:
        raise HTTPException(404, "artist not found")
    try:
        disco = await tidal.artist_albums(artist.name, player_id=player_id)
    except TidalUnavailable as exc:
        return {"status": exc.status, "detail": str(exc)}
    out: dict = {"status": "ok" if disco["artist"] else "not_found",
                 "artist": disco["artist"].public() if disco["artist"] else None}
    for key in ("albums", "eps_singles", "compilations"):
        await _mark_library_albums(request, disco[key], artist_id=artist_id)
        out[key] = [i.public() for i in disco[key]]
    return out
