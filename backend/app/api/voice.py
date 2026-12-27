"""Music by voice, for Home Assistant: "was wie Nick Drake im Wohnzimmer".

POST /api/voice/play {"artist": "Nick Drake", "room": "Wohnzimmer"}
Header: Authorization: Bearer <key from data/…/voice_key.txt>

The answer is always 200 with `ok` and a sentence to speak in `say`, also when nothing was found –
a voice assistant has to say something in either case. Only a wrong key (401) and an invalid request
(422) are errors. The volume is left alone.
"""

from __future__ import annotations

import asyncio
import logging
import random
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.mixes import MIX_ARTISTS, MIX_MIN_ARTISTS, draw_tracks, mix_artists
from app.api.search import Tidal
from app.db.models import Artist, ArtistSimilar
from app.deps import LMS, Zones
from app.lms.client import LMSClient, LMSError
from app.lms.models import Player
from app.lms.tidal import TidalClient, TidalUnavailable
from app.providers.matching import normalize
from app.services import access_key, voice
from app.services.artist_groups import artist_key
from app.services.zones import ZoneSettingsService

router = APIRouter(prefix="/api/voice", tags=["voice"])
log = logging.getLogger(__name__)

TIDAL_EXACT_MIN = 5  # shorter names exist on TIDAL in any spelling ("Kann")


def _require_key(request: Request, authorization: Annotated[str, Header()] = "") -> None:
    scheme, _, given = authorization.partition(" ")
    if scheme.lower() != "bearer" or not access_key.matches(request.app.state.voice_key, given.strip()):
        raise HTTPException(401, "Zugangsschlüssel fehlt oder ist falsch", headers={"WWW-Authenticate": "Bearer"})


class VoicePlayBody(BaseModel):
    artist: str = Field(min_length=1, max_length=200, description="the artist, or the whole wish")
    room: str | None = Field(None, max_length=100, description="empty: taken from the end of `artist`")
    play: bool = Field(True, description="false: only say what would be played")


class VoiceAnswer(BaseModel):
    ok: bool
    say: str
    reason: Literal["artist_unsure", "artist_unknown", "no_music", "room_missing", "room_unknown",
                    "room_unsure", "room_offline", "lyrion"] | None = None
    artist: str | None = None
    room: str | None = None
    player_id: str | None = None
    source: Literal["library", "tidal"] | None = None
    artists: list[str] = []
    tracks: int = 0


def _no(reason: str, say: str, **more) -> VoiceAnswer:
    return VoiceAnswer(ok=False, reason=reason, say=say, **more)


async def _known_artists(session) -> list[voice.Known]:
    """The library's artists and those with stored similar artists."""
    links = dict((await session.execute(
        select(ArtistSimilar.artist_id, func.count()).group_by(ArtistSimilar.artist_id))).all())
    named = set((await session.scalars(
        select(ArtistSimilar.similar_artist_id).where(ArtistSimilar.similar_artist_id.is_not(None)).distinct())).all())
    rows = (await session.execute(
        select(Artist.id, Artist.name, Artist.in_library, Artist.lms_contributor_id)
        .where(or_(Artist.in_library.is_(True), Artist.id.in_(select(ArtistSimilar.similar_artist_id)),
                   Artist.id.in_(select(ArtistSimilar.artist_id))))
    )).all()
    return [voice.Known(i, n, bool(lib and lms), links.get(i, 0) + (i in named)) for i, n, lib, lms in rows]


async def _members(session, wanted: voice.Known) -> list[Artist]:
    """The artist and similar ones, all with music in the library. Similar artists may be stored with
    another spelling of the name than the music ("The Clash", "Clash, The")."""
    out: dict[str, Artist] = {}
    for i in [wanted.id, *(i for i in wanted.spellings if i != wanted.id)]:
        for a in await mix_artists(session, await session.get(Artist, i)):
            if a.in_library and a.lms_contributor_id:
                out.setdefault(artist_key(a.name), a)
    return list(out.values())[:MIX_ARTISTS]


async def _find_room(body: VoicePlayBody, lms: LMSClient, zones: ZoneSettingsService) -> tuple[str, Player | VoiceAnswer]:
    """-> (the wish without the room, the player or what to answer instead)"""
    wish = voice.clean_wish(body.artist)
    players = [p for p in (await lms.server_status()).players if not zones.get(p.playerid).hidden]
    found: list[Player] = []
    if room := (body.room or "").strip():
        found = voice.match_rooms(room, players)
        if not found:
            return wish, _no("room_unknown", f"Den Raum {room} kenne ich nicht.")
    elif split := voice.split_room(wish):
        found = voice.match_rooms(split[1], players)
        if found:
            wish = split[0]
    if not found:
        connected = [p for p in players if p.connected]
        if len(connected) != 1:
            return wish, _no("room_missing", "In welchem Raum soll ich das spielen?")
        found = connected
    if len(found) > 1:
        names = " oder ".join(dict.fromkeys(p.name for p in found[:3]))
        return wish, _no("room_unsure", f"Welchen Raum meinst du: {names}?")
    player = found[0]
    if not player.connected:
        name = voice.room_name(player.name)
        return wish, _no("room_offline", f"{name} ist gerade nicht erreichbar. Ist das Gerät eingeschaltet?", room=player.name)
    return wish, player


async def _tidal_radio(tidal: TidalClient, name: str, *, exact: bool = False) -> tuple[str, str] | None:
    """(artist name, tidal:// url) of the artist radio; None without TIDAL or when it has none."""
    try:
        artist = await tidal.best_artist(await tidal.pick_player(), name)
        if artist is None or (exact and normalize(artist.title) != normalize(name)):
            return None
        url = await tidal.artist_mix(artist.title)
    except (TidalUnavailable, LMSError) as exc:
        log.info("voice: no TIDAL radio for %r: %s", name, exc)
        return None
    return (artist.title, url) if url else None


@router.post("/play", dependencies=[Depends(_require_key)])
async def voice_play(body: VoicePlayBody, request: Request, lms: LMS, zones: Zones, tidal: Tidal) -> VoiceAnswer:
    try:
        answer = await _play(body, request, lms, zones, tidal)
    except LMSError as exc:
        log.warning("voice: %s", exc)
        answer = _no("lyrion", "Der Musikserver antwortet gerade nicht.")
    log.info("voice: %r in %r -> %s %s", body.artist, body.room, answer.reason or answer.source, answer.artist or "")
    return answer


async def _play(body: VoicePlayBody, request: Request, lms: LMSClient, zones: ZoneSettingsService,
                tidal: TidalClient) -> VoiceAnswer:
    wish, player = await _find_room(body, lms, zones)
    if isinstance(player, VoiceAnswer):
        return player
    where = voice.in_room(player.name)
    async with request.app.state.db_sessionmaker() as session:
        # the comparison takes a moment for some thousand names: not in the event loop
        match = await asyncio.to_thread(voice.match_artist, wish, await _known_artists(session))
        members: list[Artist] = []
        if match.sure:
            members = await _members(session, match.sure)

    if match.sure is None:
        radio = None
        if not match.maybe or len(normalize(wish)) >= TIDAL_EXACT_MIN:
            radio = await _tidal_radio(tidal, wish, exact=bool(match.maybe))
        if radio is None:
            if match.maybe:
                names = " oder ".join(a.spoken for a in match.maybe)
                return _no("artist_unsure", f"{wish} finde ich nicht. Meintest du {names}?")
            return _no("artist_unknown", f"Ich kenne keinen Künstler namens {wish}.")
        name = radio[0]
    else:
        name = match.sure.spoken
        radio = await _tidal_radio(tidal, name) if len(members) < MIX_MIN_ARTISTS else None

    found = {"artist": name, "room": player.name, "player_id": player.playerid}
    if radio is None:
        tracks = await draw_tracks(lms, members, random.Random(), await request.app.state.audiobooks.album_ids())
        if not tracks:
            return _no("no_music", f"Zu {name} habe ich keine Musik gefunden.", **found)
        if body.play:
            await lms.queue_control(player.playerid, "load", track_id=",".join(str(t.id) for t in tracks))
        only_own = len(members) == 1 and members[0].id in match.sure.spellings
        say = (f"Ähnliches zu {name} habe ich nicht, ich spiele Titel von {name} {where}." if only_own
               else f"Ich spiele Musik wie {name} {where}.")
        return VoiceAnswer(ok=True, say=say, source="library", artists=[a.name for a in members],
                           tracks=len(tracks), **found)
    if body.play:
        await tidal.play(player.playerid, "play", url=radio[1])
    return VoiceAnswer(ok=True, say=f"Ich spiele das TIDAL-Radio zu {name} {where}.", source="tidal", **found)
