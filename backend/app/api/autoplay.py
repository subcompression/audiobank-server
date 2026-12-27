"""Keep the music going: "similar music afterwards", artist radio, and playing an album by name.

* Autoplay uses LMS' own "Don't Stop The Music" with the TIDAL plugin's provider
  (PLUGIN_TIDAL_DSTM): when a zone's queue runs out, LMS appends TIDAL track radio seeded from
  the last tracks played. It is a per-player pref; in a sync group LMS reads the master's, so
  every member gets the same value.
* Artist radio plays TIDAL's artist mix ("Interpretenmix") of the artist.
* Playing by name serves the long-press menu: the own copy if there is one, else TIDAL.
"""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.players import play_if_book
from app.api.search import Tidal
from app.db.models import Album
from app.deps import LMS, PlayerId
from app.lms.client import LMSClient
from app.lms.tidal import TidalUnavailable
from app.providers.matching import normalize, similarity

router = APIRouter(prefix="/api/players", tags=["autoplay"])

PREF = "plugin.dontstopthemusic:provider"
TIDAL_PROVIDER = "PLUGIN_TIDAL_DSTM"


class AutoplayBody(BaseModel):
    enabled: bool


class ArtistRadioBody(BaseModel):
    name: str = Field(min_length=1, max_length=512)


class AlbumByNameBody(BaseModel):
    artist: str = Field(min_length=1, max_length=512)
    title: str = Field(min_length=1, max_length=512)
    cmd: Literal["load", "add", "insert"] = "load"


async def _members(lms: LMSClient, player_id: str) -> list[str]:
    groups = await lms.sync_groups()
    return next((g.member_ids for g in groups if player_id in g.member_ids), [player_id])


async def _provider(lms: LMSClient, player_id: str) -> str | None:
    res = await lms.request(player_id, ["playerpref", PREF, "?"])
    value = res.get("_p2")
    return None if value in (None, "", "0", 0) else str(value)


@router.get("/{player_id}/autoplay")
async def get_autoplay(player_id: PlayerId, lms: LMS) -> dict:
    provider = await _provider(lms, player_id)
    return {"enabled": provider is not None, "provider": provider, "similar": provider == TIDAL_PROVIDER}


@router.put("/{player_id}/autoplay")
async def put_autoplay(player_id: PlayerId, body: AutoplayBody, lms: LMS, tidal: Tidal) -> dict:
    if body.enabled and not await tidal.installed():
        raise HTTPException(409, "Dafür braucht LMS das TIDAL-Plugin")
    value = TIDAL_PROVIDER if body.enabled else 0
    members = await _members(lms, player_id)
    await asyncio.gather(*(lms.request(m, ["playerpref", PREF, value]) for m in members))
    return await get_autoplay(player_id, lms)


@router.post("/{player_id}/artist-radio")
async def artist_radio(player_id: PlayerId, body: ArtistRadioBody, tidal: Tidal) -> dict:
    try:
        url = await tidal.artist_mix(body.name)
        if url is None:
            raise HTTPException(404, f"Kein TIDAL-Radio für „{body.name}“ gefunden")
        await tidal.play(player_id, "play", url=url)
    except TidalUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"ok": True, "url": url}


def best_local(rows: list[tuple[int, str, str | None]], artist: str, title: str) -> int | None:
    """lms_album_id of the owned album with this title whose artist matches best."""
    want = normalize(title)
    best, best_score = None, 0.0
    for lms_id, t, credit in rows:
        if normalize(t) != want:
            continue
        s = 1.0 if credit and normalize(artist) in normalize(credit) else similarity(credit or "", artist)
        if s > best_score:
            best, best_score = lms_id, s
    return best if best_score >= 0.6 else None


@router.post("/{player_id}/album")
async def play_album_by_name(player_id: PlayerId, body: AlbumByNameBody, request: Request, lms: LMS, tidal: Tidal) -> dict:
    async with request.app.state.db_sessionmaker() as session:
        rows = (await session.execute(
            select(Album.lms_album_id, Album.title, Album.artist_credit).where(
                Album.in_library.is_(True), Album.lms_album_id.is_not(None),
            )
        )).all()
    lms_id = best_local([(r[0], r[1], r[2]) for r in rows], body.artist, body.title)
    if lms_id is not None:
        if not await play_if_book(request.app.state.audiobooks, player_id, lms_id, body.cmd):
            await lms.queue_control(player_id, body.cmd, album_id=lms_id)
        return {"ok": True, "source": "library", "lms_album_id": lms_id}
    try:
        album = await tidal.find_album(body.artist, body.title)
        if album is None:
            raise HTTPException(404, "Album weder in der Bibliothek noch bei TIDAL gefunden")
        cmd = "play" if body.cmd == "load" else body.cmd
        await tidal.play(player_id, cmd, url=album.url, item_id=None if album.url else album.item_id)
    except TidalUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"ok": True, "source": "tidal", "url": album.url}
