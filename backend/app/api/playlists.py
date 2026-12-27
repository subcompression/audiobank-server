"""The user's own playlists, kept by audiobank and played through Lyrion's queue.

Items are library tracks (played by Lyrion track id) or streamed titles (played by url, e.g.
tidal://123.flc). Whole albums and TIDAL playlists/mixes can be added at once; they are expanded
into their titles when added, so a playlist never changes behind the user's back."""

from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.search import ITEM_ID_PATTERN, Tidal
from app.db.models import Playlist, PlaylistItem, utcnow
from app.deps import LMS
from app.lms.client import LMSClient
from app.lms.tidal import PLAYABLE_URL, TidalUnavailable

router = APIRouter(prefix="/api/playlists", tags=["playlists"])

MAX_ITEMS = 2000
TRACK_URL = re.compile(r"^tidal://\d+\.\w+$")
IMAGE = re.compile(r"^(cover:[0-9A-Za-z-]{1,64}|/(imageproxy|music)/.{1,1900})$")


class ItemIn(BaseModel):
    """One of: a library track, a library album (all its titles), a streamed title (url + what
    to show), or a TIDAL album/playlist/mix by browse id (all its titles)."""

    lms_track_id: int | None = None
    lms_album_id: int | None = None
    url: str | None = Field(None, max_length=200)
    tidal_item_id: str | None = Field(None, max_length=400, pattern=ITEM_ID_PATTERN)
    title: str | None = Field(None, max_length=512)
    artist: str | None = Field(None, max_length=512)
    album: str | None = Field(None, max_length=512)
    image: str | None = Field(None, max_length=2000)
    duration: float | None = None

    @model_validator(mode="after")
    def _one(self):
        given = [self.lms_track_id is not None, self.lms_album_id is not None and self.lms_track_id is None,
                 bool(self.url), bool(self.tidal_item_id)]
        if not any(given):
            raise ValueError("lms_track_id, lms_album_id, url or tidal_item_id required")
        if self.url and not TRACK_URL.match(self.url):
            raise ValueError("url must be a streamed title, e.g. tidal://123.flc")
        if self.url and not self.title:
            raise ValueError("a streamed title needs its title")
        if self.image and not IMAGE.match(self.image):
            self.image = None  # only LMS-relative pictures, never a third-party url
        return self


class CreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    items: list[ItemIn] = Field(default_factory=list, max_length=500)


class RenameBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class AddBody(BaseModel):
    items: list[ItemIn] = Field(min_length=1, max_length=500)


class MoveBody(BaseModel):
    item_id: int
    to: int = Field(ge=0)


class PlayBody(BaseModel):
    player_id: str = Field(pattern=r"^[0-9A-Za-z:._\-]{1,64}$")
    cmd: str = Field("load", pattern="^(load|insert|add)$")
    start: int = Field(0, ge=0)


def _sm(request: Request):
    return request.app.state.db_sessionmaker


def _cover(track) -> str | None:
    if track.artwork_url and IMAGE.match(track.artwork_url):
        return track.artwork_url
    cid = track.coverid or track.artwork_track_id
    return f"cover:{cid}" if cid and re.fullmatch(r"[0-9A-Za-z-]{1,64}", str(cid)) else None


def _from_track(track) -> dict:
    return {
        "url": track.url or f"lms:{track.id}", "lms_track_id": int(track.id) if str(track.id).isdigit() else None,
        "lms_album_id": track.album_id, "title": track.title or "?", "artist": track.artist,
        "album": track.album, "image": _cover(track), "duration": track.duration,
    }


async def _expand(items: list[ItemIn], lms: LMSClient, tidal) -> list[dict]:
    out: list[dict] = []
    for it in items:
        if it.lms_track_id is not None:
            track = await lms.track(it.lms_track_id)
            if track is None:
                raise HTTPException(404, f"Titel {it.lms_track_id} ist nicht in der Bibliothek")
            out.append(_from_track(track))
        elif it.lms_album_id is not None:
            out.extend(_from_track(t) for t in await lms.album_tracks(it.lms_album_id))
        elif it.url:
            out.append({"url": it.url, "lms_track_id": None, "lms_album_id": None, "title": it.title,
                        "artist": it.artist, "album": it.album, "image": it.image, "duration": it.duration})
        elif it.tidal_item_id:
            try:
                player = await tidal.pick_player(None)
                found = await tidal.items(player, it.tidal_item_id, count=500)
            except TidalUnavailable as exc:
                raise HTTPException(409, str(exc)) from exc
            for t in found:
                if t.type == "audio" and t.url and TRACK_URL.match(t.url):
                    image = t.image if t.image and IMAGE.match(t.image) else None
                    out.append({"url": t.url, "lms_track_id": None, "lms_album_id": None, "title": t.title,
                                "artist": t.subtitle, "album": it.album, "image": image, "duration": None})
    return out


def _summary(p: Playlist, count: int, duration: float, images: list[str]) -> dict:
    return {"id": p.id, "name": p.name, "count": count, "duration": round(duration or 0),
            "images": images, "updated_at": p.updated_at.isoformat() if isinstance(p.updated_at, datetime) else None}


def _item_out(i: PlaylistItem) -> dict:
    return {"id": i.id, "position": i.position, "title": i.title, "artist": i.artist, "album": i.album,
            "image": i.image, "duration": i.duration, "lms_track_id": i.lms_track_id,
            "lms_album_id": i.lms_album_id, "streamed": i.lms_track_id is None}


async def _get(session, playlist_id: int) -> Playlist:
    p = await session.scalar(select(Playlist).where(Playlist.id == playlist_id).options(selectinload(Playlist.items)))
    if p is None:
        raise HTTPException(404, "Playlist nicht gefunden")
    return p


def _renumber(p: Playlist) -> None:
    for n, item in enumerate(p.items):
        item.position = n


@router.get("")
async def list_playlists(request: Request) -> list[dict]:
    async with _sm(request)() as session:
        playlists = (await session.scalars(select(Playlist).order_by(Playlist.updated_at.desc()))).all()
        stats = {
            pid: (n, d) for pid, n, d in (await session.execute(
                select(PlaylistItem.playlist_id, func.count(), func.sum(PlaylistItem.duration))
                .group_by(PlaylistItem.playlist_id))).all()
        }
        out = []
        for p in playlists:
            images = (await session.scalars(
                select(PlaylistItem.image).where(PlaylistItem.playlist_id == p.id, PlaylistItem.image.is_not(None))
                .order_by(PlaylistItem.position).limit(40))).all()
            distinct = list(dict.fromkeys(images))[:4]  # a 2×2 collage of different covers
            n, d = stats.get(p.id, (0, 0))
            out.append(_summary(p, n, d or 0, distinct))
        return out


@router.post("", status_code=201)
async def create_playlist(body: CreateBody, request: Request, lms: LMS, tidal: Tidal) -> dict:
    rows = await _expand(body.items, lms, tidal) if body.items else []
    async with _sm(request)() as session, session.begin():
        p = Playlist(name=body.name.strip())
        p.items = [PlaylistItem(position=n, **r) for n, r in enumerate(rows[:MAX_ITEMS])]
        session.add(p)
        await session.flush()
        return {"id": p.id, "name": p.name, "added": len(p.items)}


@router.get("/{playlist_id}")
async def get_playlist(playlist_id: int, request: Request) -> dict:
    async with _sm(request)() as session:
        p = await _get(session, playlist_id)
        images = list(dict.fromkeys(i.image for i in p.items if i.image))[:4]
        out = _summary(p, len(p.items), sum(i.duration or 0 for i in p.items), images)
        out["items"] = [_item_out(i) for i in p.items]
        return out


@router.patch("/{playlist_id}")
async def rename_playlist(playlist_id: int, body: RenameBody, request: Request) -> dict:
    async with _sm(request)() as session, session.begin():
        p = await _get(session, playlist_id)
        p.name = body.name.strip()
        p.updated_at = utcnow()
        return {"id": p.id, "name": p.name}


@router.delete("/{playlist_id}")
async def delete_playlist(playlist_id: int, request: Request) -> dict:
    async with _sm(request)() as session, session.begin():
        p = await _get(session, playlist_id)
        await session.delete(p)
    return {"ok": True}


@router.post("/{playlist_id}/items")
async def add_items(playlist_id: int, body: AddBody, request: Request, lms: LMS, tidal: Tidal) -> dict:
    rows = await _expand(body.items, lms, tidal)
    async with _sm(request)() as session, session.begin():
        p = await _get(session, playlist_id)
        room = MAX_ITEMS - len(p.items)
        start = len(p.items)
        for n, r in enumerate(rows[:max(0, room)]):
            p.items.append(PlaylistItem(position=start + n, **r))
        p.updated_at = utcnow()
        return {"ok": True, "added": min(len(rows), max(0, room)), "count": len(p.items)}


@router.delete("/{playlist_id}/items/{item_id}")
async def remove_item(playlist_id: int, item_id: int, request: Request) -> dict:
    async with _sm(request)() as session, session.begin():
        p = await _get(session, playlist_id)
        item = next((i for i in p.items if i.id == item_id), None)
        if item is None:
            raise HTTPException(404, "Titel nicht in der Playlist")
        p.items.remove(item)
        _renumber(p)
        p.updated_at = utcnow()
    return {"ok": True}


@router.post("/{playlist_id}/items/move")
async def move_item(playlist_id: int, body: MoveBody, request: Request) -> dict:
    async with _sm(request)() as session, session.begin():
        p = await _get(session, playlist_id)
        item = next((i for i in p.items if i.id == body.item_id), None)
        if item is None:
            raise HTTPException(404, "Titel nicht in der Playlist")
        p.items.remove(item)
        p.items.insert(min(body.to, len(p.items)), item)
        _renumber(p)
        p.updated_at = utcnow()
    return {"ok": True}


@router.post("/{playlist_id}/play")
async def play_playlist(playlist_id: int, body: PlayBody, request: Request, lms: LMS) -> dict:
    """load: replace the queue and start at `start`; insert: play next; add: append."""
    async with _sm(request)() as session:
        p = await _get(session, playlist_id)
        items = [(i.lms_track_id, i.url) for i in p.items]
    if not items:
        raise HTTPException(409, "Die Playlist ist leer")
    pid = body.player_id

    async def put(cmd: str, track_id: int | None, url: str) -> None:
        if track_id is not None:
            await lms.request(pid, ["playlistcontrol", f"cmd:{cmd}", f"track_id:{track_id}"])
        elif PLAYABLE_URL.match(url):
            await lms.request(pid, ["playlist", cmd, url])

    if body.cmd == "load":
        await lms.request(pid, ["playlist", "clear"])
        for track_id, url in items:
            await put("add", track_id, url)
        await lms.request(pid, ["playlist", "index", min(body.start, len(items) - 1)])
        await lms.request(pid, ["play"])
    elif body.cmd == "insert":
        for track_id, url in reversed(items):  # each insert lands right after the current title
            await put("insert", track_id, url)
    else:
        for track_id, url in items:
            await put("add", track_id, url)
    return {"ok": True, "count": len(items)}
