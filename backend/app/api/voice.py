"""Music by voice, for Home Assistant: "was wie Nick Drake im Wohnzimmer".

POST /api/voice/play {"artist": "Nick Drake", "room": "Wohnzimmer"}
Header: Authorization: Bearer <key from data/…/voice_key.txt>

A volume in the wish ("in der Küche auf 20 %") is set before the music starts, in all rooms grouped with it. When the answer asks
for the room, POST /api/voice/room {"room": "Küche"} within two minutes plays the open wish there.

The answer is always 200 with `ok` and a sentence to speak in `say`, also when nothing was found –
a voice assistant has to say something in either case. Only a wrong key (401) and an invalid request
(422) are errors. Without a volume in the wish it is left alone.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.mixes import MIX_ARTISTS, MIX_MIN_ARTISTS, draw_tracks, mix_artists
from app.api.phone import is_phone
from app.api.players import group_members
from app.api.search import Tidal
from app.db.models import Artist, ArtistSimilar
from app.deps import LMS, Zones
from app.lms.client import LMSClient, LMSError
from app.lms.models import Player
from app.lms.tidal import TidalClient, TidalUnavailable
from app.providers.matching import normalize
from app.services import access_key, voice
from app.services.artist_groups import artist_key
from app.services.zones import VolumeLockedError, ZoneSettingsService

router = APIRouter(prefix="/api/voice", tags=["voice"])
log = logging.getLogger(__name__)

TIDAL_EXACT_MIN = 5  # shorter names exist on TIDAL in any spelling ("Kann")

OPEN_FOR_S = 120  # how long a question back ("In welchem Raum …?") can be answered
ASKS_ROOM = {"room_missing", "room_unknown", "room_unsure", "room_offline"}


@dataclass(slots=True)
class OpenWish:
    """A wish that only lacks the room; the last one counts."""

    asked_at: float
    wish: str
    volume: int | None
    play: bool


def _require_key(request: Request, authorization: Annotated[str, Header()] = "") -> None:
    scheme, _, given = authorization.partition(" ")
    if scheme.lower() != "bearer" or not access_key.matches(request.app.state.voice_key, given.strip()):
        raise HTTPException(401, "Zugangsschlüssel fehlt oder ist falsch", headers={"WWW-Authenticate": "Bearer"})


class VoicePlayBody(BaseModel):
    artist: str = Field(min_length=1, max_length=200, description="the artist, or the whole wish")
    room: str | None = Field(None, max_length=100, description="empty: taken from the end of `artist`")
    volume: int | None = Field(None, ge=0, le=100, description="empty: taken from the wish; else left alone")
    play: bool = Field(True, description="false: only say what would be played")


class VoiceRoomBody(BaseModel):
    room: str = Field(min_length=1, max_length=100, description="the answer to the question for the room")


class VoiceAnswer(BaseModel):
    ok: bool
    say: str
    reason: Literal["artist_unsure", "artist_unknown", "no_music", "room_missing", "room_unknown",
                    "room_unsure", "room_offline", "volume_fixed", "nothing_open", "lyrion"] | None = None
    artist: str | None = None
    room: str | None = None
    player_id: str | None = None
    source: Literal["library", "tidal"] | None = None
    artists: list[str] = []
    tracks: int = 0
    volume: int | None = None  # set before the music started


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


async def _find_room(wish: str, room: str, lms: LMSClient, zones: ZoneSettingsService) -> tuple[str, Player | VoiceAnswer]:
    """-> (the wish without the room, the player or what to answer instead)"""
    players = [p for p in (await lms.server_status()).players if not zones.get(p.playerid).hidden]
    found: list[Player] = []
    if room:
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
    wish, volume = voice.split_volume(body.artist)
    room, room_volume = voice.split_volume(body.room or "")
    volume = next((v for v in (body.volume, room_volume, volume) if v is not None), None)
    return await _answer(voice.clean_wish(wish), room, volume, body.play, request, lms, zones, tidal)


@router.post("/room", dependencies=[Depends(_require_key)])
async def voice_room(body: VoiceRoomBody, request: Request, lms: LMS, zones: Zones, tidal: Tidal) -> VoiceAnswer:
    """The answer to a question for the room."""
    open_wish: OpenWish | None = getattr(request.app.state, "voice_open", None)
    if open_wish is None or time.monotonic() - open_wish.asked_at > OPEN_FOR_S:
        return _no("nothing_open", "Gerade ist kein Musikwunsch offen. Sag zum Beispiel: Spiel was wie Nick Drake in der Küche.")
    room, volume = voice.split_volume(body.room)
    return await _answer(open_wish.wish, room, open_wish.volume if volume is None else volume, open_wish.play,
                         request, lms, zones, tidal)


async def _answer(wish: str, room: str, volume: int | None, play: bool, request: Request, lms: LMSClient,
                  zones: ZoneSettingsService, tidal: TidalClient) -> VoiceAnswer:
    try:
        artist, player = await _find_room(wish, room, lms, zones)
        answer = player if isinstance(player, VoiceAnswer) else await _play(
            artist, player, volume, play, request, lms, zones, tidal)
    except LMSError as exc:
        log.warning("voice: %s", exc)
        artist, answer = wish, _no("lyrion", "Der Musikserver antwortet gerade nicht.")
    asks = answer.reason in ASKS_ROOM
    request.app.state.voice_open = OpenWish(time.monotonic(), artist, volume, play) if asks else None
    log.info("voice: %r in %r at %s -> %s %s", wish, room, volume, answer.reason or answer.source, answer.artist or "")
    return answer


async def _play(wish: str, player: Player, volume: int | None, play: bool, request: Request, lms: LMSClient,
                zones: ZoneSettingsService, tidal: TidalClient) -> VoiceAnswer:
    on_device = is_phone(player.playerid)  # its volume is not Lyrion's to set
    target = None
    if volume is not None and not on_device:
        try:
            target = await zones.target_volume(player.playerid, volume=volume, delta=None)
        except VolumeLockedError as exc:  # it may be far louder than what was asked for: play nothing
            return _no("volume_fixed", f"{exc}. Ich spiele deshalb nichts. Lass die Lautstärke im Satz weg.",
                       room=player.name)
    names = await group_members(lms, player.playerid)
    names.setdefault(player.playerid, player.name)
    targets: dict[str, int] = {}  # rooms grouped with this one play the same: the volume is meant for all
    stays = ""
    if target is not None:
        for member in names:
            try:
                targets[member] = await zones.target_volume(member, volume=volume, delta=None)
            except VolumeLockedError as exc:
                if not zones.get(member).hidden:
                    stays += f" {voice.room_name(names[member])} bleibt fest auf {exc.fixed_volume} Prozent."
    rooms = [player.name, *(n for m, n in names.items() if m != player.playerid and not zones.get(m).hidden)]
    where = " und ".join(dict.fromkeys(voice.in_room(n) for n in rooms))
    async with request.app.state.db_sessionmaker() as session:
        # the comparison takes a moment for some thousand names: not in the event loop
        known = await _known_artists(session)
        match = await asyncio.to_thread(voice.match_artist, wish, known)
        if match.sure is None and (split := voice.split_room(wish)):  # "Low im Keller": a room that isn't there
            shorter = await asyncio.to_thread(voice.match_artist, split[0], known)
            if shorter.sure:
                wish, match = split[0], shorter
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
    loud = "" if target is None else f" Lautstärke {target} Prozent.{stays}"
    if volume is not None and on_device:
        loud = " Die Lautstärke stellst du am Gerät selbst ein."

    async def set_volume() -> None:  # before the music, or it starts at the old volume
        # Lyrion may copy each change to the whole group: the lowest limit comes last and holds
        for member, level in sorted(targets.items(), key=lambda t: t[1], reverse=True):
            await lms.set_volume(member, level)

    if radio is None:
        tracks = await draw_tracks(lms, members, random.Random(), await request.app.state.audiobooks.album_ids(),
                                   await request.app.state.ratings.by_album())
        if not tracks:
            return _no("no_music", f"Zu {name} habe ich keine Musik gefunden.", **found)
        if play:
            await set_volume()
            await lms.queue_control(player.playerid, "load", track_id=",".join(str(t.id) for t in tracks))
        only_own = len(members) == 1 and members[0].id in match.sure.spellings
        say = (f"Ähnliches zu {name} habe ich nicht, ich spiele Titel von {name} {where}." if only_own
               else f"Ich spiele Musik wie {name} {where}.")
        return VoiceAnswer(ok=True, say=say + loud, volume=target, source="library", artists=[a.name for a in members],
                           tracks=len(tracks), **found)
    if play:
        await set_volume()
        await tidal.play(player.playerid, "play", url=radio[1])
    return VoiceAnswer(ok=True, say=f"Ich spiele das TIDAL-Radio zu {name} {where}.{loud}", volume=target, source="tidal", **found)
