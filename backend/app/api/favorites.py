"""Hearts: favourite albums and titles, the page that lists them, and playing them."""

from __future__ import annotations

import logging
import random

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from app.api.later import COVER, HREF
from app.api.playlists import IMAGE, TRACK_URL, ItemIn, _expand
from app.api.search import ITEM_ID_PATTERN, Tidal
from app.db.models import Favorite
from app.deps import LMS, PlayerId
from app.lms.client import LMSClient, LMSError
from app.lms.models import Album
from app.lms.tidal import TidalUnavailable
from app.services.album_versions import group_albums
from app.services.enrichment import as_utc
from app.services.favorites import FavoriteService, album_key, title_key

router = APIRouter(tags=["favorites"])
log = logging.getLogger(__name__)

PLAY_MAX = 100  # titles queued at once when the favourites are played shuffled
FILE_URL = "file:"


def _service(request: Request) -> FavoriteService:
    return request.app.state.favorites


class AlbumRef(BaseModel):
    """An album of the library by its Lyrion id, any other (TIDAL) by artist and title."""

    lms_album_id: int | None = None
    artist: str = Field("", max_length=1024)
    title: str = Field("", max_length=512)

    @model_validator(mode="after")
    def _named(self):
        if self.lms_album_id is None and not self.title.strip():
            raise ValueError("an album needs its id or a title")
        return self


class AlbumHeart(AlbumRef):
    on: bool
    href: str | None = Field(None, max_length=1600)
    image: str | None = Field(None, max_length=1600)
    tidal_item_id: str | None = Field(None, max_length=400, pattern=ITEM_ID_PATTERN)


class TitleRef(BaseModel):
    artist: str = Field("", max_length=1024)
    title: str = Field(min_length=1, max_length=512)
    lms_track_id: int | None = None
    url: str | None = Field(None, max_length=200)
    lms_album_id: int | None = Field(None, description="for the running title, whose artist a player may name differently")


class TitleHeart(TitleRef):
    on: bool
    album: str | None = Field(None, max_length=512)
    image: str | None = Field(None, max_length=2000)


class CheckBody(BaseModel):
    titles: list[TitleRef] = Field(max_length=1000)


async def _album(ref: AlbumRef, lms: LMSClient) -> Album:
    if ref.lms_album_id is None:
        return Album(id=0, album=ref.title.strip(), artist=ref.artist.strip())
    album = await lms.album(ref.lms_album_id)
    if album is None:
        raise HTTPException(404, "Dieses Album gibt es nicht mehr")
    return album


async def _no_book(request: Request, album_id: int | None) -> None:
    if album_id is not None and album_id in await request.app.state.audiobooks.album_ids():
        raise HTTPException(409, "Hörbücher gehören nicht zu den Lieblingen")


@router.post("/api/favorites/album/check")
async def check_album(body: AlbumRef, request: Request, lms: LMS) -> dict:
    return {"on": bool(await _service(request).having([album_key(await _album(body, lms))]))}


@router.put("/api/favorites/album")
async def set_album(body: AlbumHeart, request: Request, lms: LMS, tidal: Tidal) -> dict:
    album = await _album(body, lms)
    key = album_key(album)
    if not body.on:
        await _service(request).remove(key)
        return {"on": False}
    await _no_book(request, body.lms_album_id)
    tracks = None
    if body.lms_album_id is None and body.tidal_item_id:
        try:  # its titles, so that the album can be played with the favourites later on
            tracks = [r["url"] for r in await _expand([ItemIn(tidal_item_id=body.tidal_item_id)], lms, tidal)]
        except (HTTPException, LMSError, TidalUnavailable) as exc:  # the heart itself does not need them
            log.info("titles of favourite %r not read: %r", album.album, exc)
    await _service(request).add(Favorite(
        key=key, kind="album", artist=album.artist or "", title=album.album,
        href=body.href if body.href and HREF.match(body.href) else None,
        image=body.image if body.image and COVER.match(body.image) else None, tracks=tracks or None))
    return {"on": True}


async def _artist(ref: TitleRef, lms: LMSClient) -> str:
    """The artist as album pages and mixes name them. For a title with several people, Lyrion's player
    status can name another one than its library does, and the heart hangs on that name."""
    if ref.lms_album_id is not None:
        try:
            for t in await lms.album_tracks(ref.lms_album_id):
                if (ref.lms_track_id is not None and t.id == ref.lms_track_id) or (ref.url and t.url == ref.url):
                    return t.artist or ""
        except LMSError as exc:
            log.info("artist of %r not read: %r", ref.title, exc)
    return ref.artist


@router.post("/api/favorites/titles/check")
async def check_titles(body: CheckBody, request: Request, lms: LMS) -> dict:
    """For each title of a list, in its order: does it have a heart?"""
    keys = [title_key(await _artist(t, lms), t.title) for t in body.titles]
    having = await _service(request).having(list(dict.fromkeys(keys)))
    return {"on": [k in having for k in keys]}


@router.put("/api/favorites/title")
async def set_title(body: TitleHeart, request: Request, lms: LMS, tidal: Tidal) -> dict:
    artist = await _artist(body, lms)
    key = title_key(artist, body.title)
    if not body.on:
        await _service(request).remove(key)
        return {"on": False}
    if body.lms_track_id is not None:
        row = (await _expand([ItemIn(lms_track_id=body.lms_track_id)], lms, tidal))[0]
        await _no_book(request, row["lms_album_id"])
    elif body.url and TRACK_URL.match(body.url):
        row = {"url": body.url, "album": body.album, "duration": None,
               "image": body.image if body.image and IMAGE.match(body.image) else None}
    else:
        raise HTTPException(422, "Dieser Titel lässt sich nicht als Liebling merken")
    await _service(request).add(Favorite(
        key=key, kind="title", artist=artist, title=body.title,
        album=row["album"], url=row["url"], image=row["image"], duration=row["duration"]))
    return {"on": True}


@router.get("/api/favorites")
async def favorites(request: Request) -> dict:
    """All hearts, newest first."""
    service = _service(request)
    rows = await service.all("album")
    library = await service.library_albums(r.key for r in rows)
    albums = []
    for r in rows:
        own = group_albums(library[r.key])[0] if r.key in library else None
        albums.append({"artist": r.artist, "title": r.title, "href": r.href, "image": r.image, "library": own})
    titles = [{"artist": t.artist, "title": t.title, "album": t.album, "image": t.image, "duration": t.duration,
               "url": t.url, "streamed": not (t.url or "").startswith(FILE_URL), "added_at": as_utc(t.added_at)}
              for t in await service.all("title")]
    return {"albums": albums, "titles": titles}


class PlayFavorites(BaseModel):
    start: int | None = Field(None, ge=0, description="the titles in their order from this one; null: everything shuffled")


async def _shuffled(request: Request, lms: LMSClient, titles: list[Favorite]) -> list[tuple[int | None, str]]:
    """Titles with a heart and those of albums with one. If there are too many, titles go first."""
    service = _service(request)
    rows = await service.all("album")
    library = await service.library_albums(r.key for r in rows)
    books = await request.app.state.audiobooks.album_ids()
    single = {t.key for t in titles}
    picks: list[tuple[int | None, str]] = [(None, t.url) for t in titles if t.url]
    others: list[tuple[int | None, str]] = []
    for r in random.sample(rows, len(rows)):
        if len(others) >= PLAY_MAX * 5:  # enough to choose from
            break
        if r.key in library:
            album_id = group_albums(library[r.key])[0]["id"]
            if album_id not in books:
                others += [(int(t.id), t.url or "") for t in await lms.album_tracks(album_id)
                           if t.id is not None and title_key(t.artist, t.title) not in single]
        else:
            others += [(None, u) for u in r.tracks or [] if (None, u) not in picks]
    picks = random.sample(picks, min(len(picks), PLAY_MAX))
    picks += random.sample(others, min(len(others), PLAY_MAX - len(picks)))
    random.shuffle(picks)
    return picks


@router.post("/api/players/{player_id}/favorites")
async def play_favorites(player_id: PlayerId, body: PlayFavorites, request: Request, lms: LMS) -> dict:
    titles = [t for t in await _service(request).all("title") if t.url]
    items = await _shuffled(request, lms, titles) if body.start is None else [(None, t.url) for t in titles]
    if not items:
        raise HTTPException(409, "Noch keine Lieblinge, die sich abspielen lassen")
    await lms.request(player_id, ["playlist", "clear"])
    for track_id, url in items:
        if track_id is not None:
            await lms.request(player_id, ["playlistcontrol", "cmd:add", f"track_id:{track_id}"])
        else:  # by address: it stays the same when Lyrion gives its titles new numbers
            await lms.request(player_id, ["playlist", "add", url])
    await lms.request(player_id, ["playlist", "index", min(body.start or 0, len(items) - 1)])
    await lms.request(player_id, ["play"])
    return {"ok": True, "tracks": len(items)}
