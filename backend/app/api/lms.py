"""Library access and a read-only LMS JSON-RPC proxy."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Annotated, Any, Literal
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.db.models import Album as DbAlbum
from app.db.models import PlayHistory
from app.deps import LMS, Groups
from app.lms.client import LMSError
from app.lms.models import Album, Artist, SearchResult, Track
from app.lms.tidal import TidalUnavailable
from app.providers.matching import normalize
from app.services.album_versions import format_label, group_albums, source_of, version_key, version_ref
from app.services.artist_groups import ArtistGroups, one_per_name

router = APIRouter(prefix="/api/lms", tags=["lms"])
log = logging.getLogger(__name__)
TIDAL_LOOKUP_TIMEOUT_S = 8.0


class AlbumVersion(BaseModel):
    id: int
    source: str
    title: str
    year: int | None = None
    artwork_track_id: str | None = None


class GroupedAlbum(Album):
    source: str = "local"
    group_key: str | None = None
    versions: list[AlbumVersion] = Field(default_factory=list)
    stars: int | None = None  # only in the list by stars

READ_ONLY_COMMANDS = frozenset(
    {
        "serverstatus",
        "players",
        "status",
        "syncgroups",
        "search",
        "artists",
        "albums",
        "titles",
        "songinfo",
        "info",
        "rescanprogress",
        "genres",
        "years",
        "can",
    }
)


@router.get("/search", response_model=SearchResult, response_model_by_alias=False)
async def search(lms: LMS, q: str = Query(min_length=1, max_length=200), limit: int = Query(20, le=100)):
    return await lms.search(q, limit)


@router.get("/artists", response_model=list[Artist], response_model_by_alias=False)
async def artists(
    lms: LMS,
    q: str | None = Query(None, max_length=200),
    start: int = Query(0, ge=0),
    limit: int = Query(100, le=500),
):
    return one_per_name(await lms.artists(query=q, start=start, limit=limit), lambda a: a.artist)


async def artist_albums(lms: LMS, groups: ArtistGroups, artist_id: int, sort: str = "album") -> list[Album]:
    """The artist's albums under every spelling of the name, joint records included."""
    group = await groups.of_lms(artist_id)
    ids = group.lms_ids if group else [artist_id]
    per_id = await asyncio.gather(*(lms.albums(artist_id=i, sort=sort, limit=500) for i in ids))
    found = list({a.id: a for albums in per_id for a in albums}.values())
    if len(ids) > 1:
        if sort == "yearalbum":
            found.sort(key=lambda a: (a.year or 0, a.album.lower()))
        else:
            found.sort(key=lambda a: a.album.lower())
    return found


@router.get("/albums", response_model=list[GroupedAlbum], response_model_by_alias=False)
async def albums(
    request: Request,
    lms: LMS,
    groups: Groups,
    artist_id: int | None = None,
    q: str | None = Query(None, max_length=200),
    sort: Literal["artistalbum", "album", "yearalbum", "yearartistalbum", "new", "random", "rated", "unrated"] = "artistalbum",
    start: int = Query(0, ge=0),
    limit: int = Query(100, le=500),
    group: bool = Query(True, description="files and streamed copies of one album as one entry with `versions`"),
    desc: bool = Query(False, description="the same order backwards (Lyrion itself only sorts one way)"),
):
    if sort in ("rated", "unrated"):  # the app's own stars, unknown to Lyrion; the whole library, no audiobooks
        books = await request.app.state.audiobooks.album_ids()
        ratings = request.app.state.ratings
        rows = await ratings.rated() if sort == "rated" else [(a, None) for a in await ratings.unrated()]
        rows = [r for r in rows if r[0].id not in books]
        if desc:
            rows.reverse()
        rows = rows[start:start + limit]
        stars = {a.id: s for a, s in rows}
        return [a | {"stars": stars[a["id"]]} for a in group_albums([a for a, _ in rows])]
    if artist_id is not None and not q:
        found = await artist_albums(lms, groups, artist_id, sort)
        if desc:
            found.reverse()
        found = found[start:start + limit]
    elif desc and sort != "random":
        # page from the end of Lyrion's order and turn each page around
        end = await lms.album_count(artist_id=artist_id, query=q) - start
        if end <= 0:
            return []
        begin = max(0, end - limit)
        found = await lms.albums(artist_id=artist_id, query=q, sort=sort, start=begin, limit=end - begin)
        found.reverse()
    else:
        found = await lms.albums(artist_id=artist_id, query=q, sort=sort, start=start, limit=limit)
    if sort == "random":  # rediscovering music; the other orders keep every album
        books = await request.app.state.audiobooks.album_ids()
        found = [a for a in found if a.id not in books]
    if not group:
        return [a.model_dump() | {"source": source_of(a), "group_key": version_key(a), "versions": [version_ref(a)]}
                for a in found]
    return group_albums(found)


class PlayedAlbum(GroupedAlbum):
    plays: int = 0


@router.get("/albums/played", response_model=list[PlayedAlbum], response_model_by_alias=False)
async def most_played_albums(request: Request, lms: LMS, desc: bool = True, limit: int = Query(200, le=500)):
    """Library albums by how often their titles were played, from the app's own play history
    (Lyrion counts no plays of streamed titles). `desc=false`: least played first."""
    # the album's current Lyrion id where the app knows the album (ids change after a full rescan)
    key = func.coalesce(DbAlbum.lms_album_id, PlayHistory.lms_album_id)
    plays = func.count(PlayHistory.id)
    books = await request.app.state.audiobooks.album_ids()
    async with request.app.state.db_sessionmaker() as session:
        rows = (await session.execute(
            select(key, plays).select_from(PlayHistory)
            .outerjoin(DbAlbum, DbAlbum.id == PlayHistory.album_id)
            .where(key.is_not(None), key.not_in(books)).group_by(key)
            .order_by(plays.desc() if desc else plays.asc(), func.max(PlayHistory.played_at).desc())
            .limit(limit)
        )).all()
    sem = asyncio.Semaphore(6)

    async def one(album_id: int) -> Album | None:
        async with sem:
            try:
                return await lms.album(album_id)
            except LMSError:
                return None

    found = await asyncio.gather(*(one(int(a)) for a, _ in rows))
    out: list[PlayedAlbum] = []
    seen: dict[str, PlayedAlbum] = {}
    for album, (_, n) in zip(found, rows, strict=True):
        if album is None:  # no longer in the library
            continue
        grouped = PlayedAlbum.model_validate(group_albums([album])[0] | {"plays": n})
        # a file and its streamed copy are one album: add their plays up
        if grouped.group_key and grouped.group_key in seen:
            seen[grouped.group_key].plays += n
            continue
        if grouped.group_key:
            seen[grouped.group_key] = grouped
        out.append(grouped)
    return sorted(out, key=lambda a: -a.plays if desc else a.plays)


@router.get("/albums/{album_id}/versions")
async def album_versions(album_id: int, lms: LMS, groups: Groups, request: Request, tidal: bool = True) -> dict:
    """All versions of an album in the library (files, TIDAL collection …) with their audio format;
    if none is from TIDAL, the matching TIDAL album (search) as `tidal` – to listen there."""
    album = await lms.album(album_id)
    if album is None:
        raise HTTPException(404, "album not found in LMS")
    key = version_key(album)
    siblings: list[Album] = [album]
    if album.artist_id:
        first_artist = int(str(album.artist_id).split(",")[0])
        same_artist = await artist_albums(lms, groups, first_artist)
        siblings = [a for a in same_artist if version_key(a) == key] or [album]

    async def describe(a: Album) -> dict:
        try:
            tracks = await lms.album_tracks(a.id)
        except LMSError:
            tracks = []
        return version_ref(a) | {"format": format_label(tracks[0] if tracks else None), "tracks": len(tracks)}

    versions = sorted(await asyncio.gather(*(describe(a) for a in siblings)),
                      key=lambda v: (v["source"] != "local", v["source"], v["id"]))
    out: dict = {"versions": versions, "tidal": None}
    if tidal and request.app.state.settings.tidal_enabled and all(v["source"] != "tidal" for v in versions):
        out["tidal"] = await _tidal_match(request, album)
    return out


async def _tidal_match(request: Request, album: Album) -> dict | None:
    """The same album on TIDAL (outside the collection), found by search; None if not found."""
    title, artist = normalize(album.album), normalize(album.artist or "")
    try:
        found = await asyncio.wait_for(
            request.app.state.tidal.search(f"{album.artist or ''} {album.album}".strip(), limit=10),
            TIDAL_LOOKUP_TIMEOUT_S,
        )
    except (TidalUnavailable, LMSError, TimeoutError) as exc:
        log.info("tidal version lookup for %s failed: %r", album.id, exc)
        return None
    for item in found.get("albums", []):
        if normalize(item.title) == title and (not item.subtitle or normalize(item.subtitle) == artist):
            return item.public()
    return None


@router.get("/albums/{album_id}/tracks", response_model=list[Track], response_model_by_alias=False)
async def album_tracks(album_id: int, lms: LMS):
    return await lms.album_tracks(album_id)


@router.get("/artwork/{coverid}")
async def artwork(
    coverid: Annotated[str, Path(pattern=r"^[0-9A-Za-z\-]{1,64}$")],
    lms: LMS,
    size: int = Query(600, ge=50, le=2000),
):
    resp = await lms.artwork(coverid, size)
    if resp.status_code != 200:
        raise HTTPException(404, "artwork not found")
    return Response(
        content=resp.content,
        media_type=resp.headers.get("content-type", "image/jpeg"),
        headers={"Cache-Control": "public, max-age=604800"},
    )


@router.get("/image")
async def image(
    lms: LMS,
    path: str = Query(pattern=r"^/(imageproxy|music|plugins|html)/\S+$", max_length=2000, description="LMS-relative image path"),
    size: int = Query(600, ge=50, le=1600, description="square size; LMS scales the image"),
):
    """Proxy for LMS-relative image paths (e.g. TIDAL covers: /imageproxy/…).

    An unsized `/imageproxy/<url>/image.jpg` only 301-redirects to the original (1280 px at
    TIDAL); the sized variant `image_<w>x<h>_o.jpg` is scaled and served by LMS itself
    (verified live: 80 KB instead of 285 KB, no redirect)."""
    if ".." in unquote(unquote(path)):
        raise HTTPException(400, "invalid path")
    if path.startswith("/imageproxy/"):
        path = re.sub(r"/image(_\d+x\d+_\w)?(\.\w+)?$", f"/image_{size}x{size}_o.jpg", path)
    resp = await lms.get_path(path)
    if resp.status_code != 200 or not resp.headers.get("content-type", "").startswith("image/"):
        raise HTTPException(404, "image not found")
    return Response(
        content=resp.content,
        media_type=resp.headers["content-type"],
        headers={"Cache-Control": "public, max-age=604800"},
    )


class QueryBody(BaseModel):
    player_id: str | None = Field(None, pattern=r"^[0-9A-Za-z:._\-]{1,64}$")
    command: list[str | int | float] = Field(min_length=1, max_length=20)


@router.post("/query")
async def query(body: QueryBody, lms: LMS) -> dict[str, Any]:
    """Raw read-only JSON-RPC passthrough for debugging and not-yet-typed views."""
    cmd = str(body.command[0])
    if cmd not in READ_ONLY_COMMANDS:
        raise HTTPException(403, f"command '{cmd}' is not in the read-only allowlist")
    return await lms.request(body.player_id, body.command)
