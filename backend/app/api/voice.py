"""Music by voice, for Home Assistant: "was wie Nick Drake im Wohnzimmer".

POST /api/voice/play {"artist": "Nick Drake", "room": "Wohnzimmer"}
Header: Authorization: Bearer <key from data/…/voice_key.txt>

A volume in the wish ("in der Küche auf 20 %") is set before the music starts, in all rooms grouped with it. When the answer asks
for the room, POST /api/voice/room {"room": "Küche"} within two minutes plays the open wish there.

POST /api/voice/wish {"wish": "Leg mal was Jazziges aus den Sechzigern in der Küche auf"} takes a whole sentence.
Plain wishes (an artist, an album, "was wie …") are answered as above; the rest is read by a language model on
your own computer (app.services.wishes, off without OLLAMA_URL).

POST /api/voice/control {"command": "Mach die Musik aus"} stops, goes on, skips, changes the volume (app.services.controls).
/wish understands these commands as well, /control never starts new music.

The answer is always 200 with `ok` and a sentence to speak in `say`, also when nothing was found –
a voice assistant has to say something in either case. Only a wrong key (401) and an invalid request
(422) are errors. Without a volume in the wish it is left alone.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.mixes import MIX_ARTISTS, MIX_MIN_ARTISTS, _similar, draw_tracks, mix_artists
from app.api.phone import is_phone
from app.api.players import _volume_of, group_members
from app.api.search import Tidal
from app.db.models import Album, AlbumArtist, Artist, ArtistSimilar, ArtistTag
from app.deps import LMS, Zones
from app.lms.client import LMSClient, LMSError
from app.lms.models import Player
from app.lms.tidal import TidalClient, TidalUnavailable
from app.providers.matching import normalize, spoken_similarity, strip_edition
from app.services import access_key, controls, voice, wishes
from app.services.album_versions import SOURCE_ORDER, source_of
from app.services.artist_groups import artist_key
from app.services.zones import VolumeLockedError, ZoneSettingsService

router = APIRouter(prefix="/api/voice", tags=["voice"])
log = logging.getLogger(__name__)

TIDAL_EXACT_MIN = 5  # shorter names exist on TIDAL in any spelling ("Kann")

OPEN_FOR_S = 120  # how long a question back ("In welchem Raum …?") can be answered
PAUSED_FOR_S = 3600  # "weiter" goes on where a spoken "Stopp" was, for this long
ASKS_ROOM = {"room_missing", "room_unknown", "room_unsure", "room_offline"}


@dataclass(slots=True)
class OpenWish:
    """A wish that only lacks the room; the last one counts."""

    asked_at: float
    wish: str
    volume: int | None
    play: bool
    free: bool = False  # a whole sentence, see voice_wish
    control: controls.Control | None = None  # a command instead of a wish: "leiser"


def _require_key(request: Request, authorization: Annotated[str, Header()] = "") -> None:
    scheme, _, given = authorization.partition(" ")
    if scheme.lower() != "bearer" or not access_key.matches(request.app.state.voice_key, given.strip()):
        raise HTTPException(401, "Zugangsschlüssel fehlt oder ist falsch", headers={"WWW-Authenticate": "Bearer"})


class VoicePlayBody(BaseModel):
    artist: str = Field(min_length=1, max_length=200, description="the artist, or the whole wish")
    room: str | None = Field(None, max_length=100, description="empty: taken from the end of `artist`")
    volume: int | None = Field(None, ge=0, le=100, description="empty: taken from the wish; else left alone")
    play: bool = Field(True, description="false: only say what would be played")


class VoiceWishBody(BaseModel):
    wish: str = Field(min_length=1, max_length=300, description="the whole sentence, room and volume included")
    room: str | None = Field(None, max_length=100, description="empty: taken from the sentence")
    volume: int | None = Field(None, ge=0, le=100, description="empty: taken from the sentence; else left alone")
    play: bool = Field(True, description="false: only say what would be played")


class VoiceControlBody(BaseModel):
    command: str = Field(min_length=1, max_length=200, description="the whole sentence: 'Musik in der Küche leiser'")
    play: bool = Field(True, description="false: only say what would be done")


class VoiceRoomBody(BaseModel):
    room: str = Field(min_length=1, max_length=100, description="the answer to the question for the room")


class VoiceAnswer(BaseModel):
    ok: bool
    say: str
    reason: Literal["artist_unsure", "artist_unknown", "no_music", "room_missing", "room_unknown",
                    "room_unsure", "room_offline", "volume_fixed", "nothing_open", "lyrion", "album_unknown", "genre_unknown",
                    "nothing_fits", "not_understood", "wishes_off", "model_silent", "nothing_plays", "nothing_paused"] | None = None
    artist: str | None = None
    room: str | None = None
    player_id: str | None = None
    source: Literal["library", "tidal"] | None = None
    artists: list[str] = []
    tracks: int = 0
    volume: int | None = None  # set before the music started
    album: str | None = None
    understood: str | None = None  # a free wish, in short: "Jazz aus den Sechzigern"
    action: controls.Action | None = None  # a command was carried out, no new music
    player_ids: list[str] = []  # … in these rooms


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


@router.post("/wish", dependencies=[Depends(_require_key)])
async def voice_wish(body: VoiceWishBody, request: Request, lms: LMS, zones: Zones, tidal: Tidal) -> VoiceAnswer:
    """A whole sentence in free words. Room and volume are read here, never by the model."""
    if done := await _control(body.wish, body.play, request, lms, zones):
        return done
    if request.app.state.wish_reader is None:
        return _no("wishes_off", "Freie Musikwünsche sind in audiobank nicht eingeschaltet.")
    wish, volume = voice.split_volume(voice.plain_verb(body.wish))
    room, room_volume = voice.split_volume(body.room or "")
    volume = next((v for v in (body.volume, room_volume, volume) if v is not None), None)
    if not room:
        try:
            players = [p for p in (await lms.server_status()).players if not zones.get(p.playerid).hidden]
        except LMSError:
            players = []  # _answer says so
        room, wish = next(((r, rest) for r, rest in wishes.places(wish) if voice.match_rooms(r, players)), ("", wish))
    return await _answer(wishes.bare_wish(wish), room, volume, body.play, request, lms, zones, tidal, free=True)


@router.post("/room", dependencies=[Depends(_require_key)])
async def voice_room(body: VoiceRoomBody, request: Request, lms: LMS, zones: Zones, tidal: Tidal) -> VoiceAnswer:
    """The answer to a question for the room."""
    open_wish: OpenWish | None = getattr(request.app.state, "voice_open", None)
    if open_wish is None or time.monotonic() - open_wish.asked_at > OPEN_FOR_S:
        if voice.split_volume(body.room)[1] is not None and (done := await _control(body.room, True, request, lms, zones)):
            return done  # "in der Küche auf 20 Prozent" without a question before
        return _no("nothing_open", "Gerade ist kein Musikwunsch offen. Sag zum Beispiel: Spiel was wie Nick Drake in der Küche.")
    room, volume = voice.split_volume(body.room)
    if open_wish.control:
        return await _carry_out(replace(open_wish.control, room=room), open_wish.play, request, lms, zones)
    return await _answer(open_wish.wish, room, open_wish.volume if volume is None else volume, open_wish.play,
                         request, lms, zones, tidal, free=open_wish.free)


@router.post("/control", dependencies=[Depends(_require_key)])
async def voice_control(body: VoiceControlBody, request: Request, lms: LMS, zones: Zones) -> VoiceAnswer:
    """Stop, go on, skip, louder, softer. Anything else is not understood, never a wish for music."""
    return await _control(body.command, body.play, request, lms, zones) or _no("not_understood", "Das habe ich nicht verstanden.")


async def _answer(wish: str, room: str, volume: int | None, play: bool, request: Request, lms: LMSClient,
                  zones: ZoneSettingsService, tidal: TidalClient, *, free: bool = False) -> VoiceAnswer:
    try:
        artist, player = await _find_room(wish, room, lms, zones)
        answer = player if isinstance(player, VoiceAnswer) else await (_play_free if free else _play)(
            artist, player, volume, play, request, lms, zones, tidal)
    except LMSError as exc:
        log.warning("voice: %s", exc)
        artist, answer = wish, _no("lyrion", "Der Musikserver antwortet gerade nicht.")
    asks = answer.reason in ASKS_ROOM
    request.app.state.voice_open = OpenWish(time.monotonic(), artist, volume, play, free) if asks else None
    log.info("voice: %r in %r at %s -> %s %s", wish, room, volume, answer.reason or answer.source, answer.artist or "")
    return answer


@dataclass(slots=True)
class Place:
    """Where a wish is played, and how loud."""

    player: Player
    where: str  # "in der Küche und im Bad"
    loud: str  # what to say about the volume
    volume: int | None
    set_volume: Callable[[], Awaitable[None]]  # before the music, or it starts at the old volume


async def _prepare(player: Player, volume: int | None, lms: LMSClient, zones: ZoneSettingsService) -> Place | VoiceAnswer:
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
    spoken = voice.spoken_names(p for p in (await lms.server_status()).players if not zones.get(p.playerid).hidden)
    targets: dict[str, int] = {}  # rooms grouped with this one play the same: the volume is meant for all
    stays = ""
    if target is not None:
        for member in names:
            try:
                targets[member] = await zones.target_volume(member, volume=volume, delta=None)
            except VolumeLockedError as exc:
                if not zones.get(member).hidden:
                    stays += f" {spoken.get(member) or voice.room_name(names[member])} bleibt fest auf {exc.fixed_volume} Prozent."
    rooms = [spoken.get(player.playerid, player.name), *(spoken.get(m, n) for m, n in names.items() if m != player.playerid and not zones.get(m).hidden)]
    where = voice.listed(voice.in_room(n) for n in rooms)
    loud = "" if target is None else f" Lautstärke {target} Prozent.{stays}"
    if volume is not None and on_device:
        loud = " Die Lautstärke stellst du am Gerät selbst ein."

    async def set_volume() -> None:
        # Lyrion may copy each change to the whole group: the lowest limit comes last and holds
        for member, level in sorted(targets.items(), key=lambda t: t[1], reverse=True):
            await lms.set_volume(member, level)

    return Place(player, where, loud, target, set_volume)


async def _play(wish: str, player: Player, volume: int | None, play: bool, request: Request, lms: LMSClient,
                zones: ZoneSettingsService, tidal: TidalClient) -> VoiceAnswer:
    place = await _prepare(player, volume, lms, zones)
    if isinstance(place, VoiceAnswer):
        return place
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
    if radio is None:
        tracks = await draw_tracks(lms, members, random.Random(), await request.app.state.audiobooks.album_ids(),
                                   await request.app.state.favorites.hearts())
        if not tracks:
            return _no("no_music", f"Zu {name} habe ich keine Musik gefunden.", **found)
        if play:
            await place.set_volume()
            await lms.queue_control(player.playerid, "load", track_id=",".join(str(t.id) for t in tracks))
        only_own = len(members) == 1 and members[0].id in match.sure.spellings
        say = (f"Ähnliches zu {name} habe ich nicht, ich spiele Titel von {name} {place.where}." if only_own
               else f"Ich spiele Musik wie {name} {place.where}.")
        return VoiceAnswer(ok=True, say=say + place.loud, volume=place.volume, source="library", artists=[a.name for a in members],
                           tracks=len(tracks), **found)
    if play:
        await place.set_volume()
        await tidal.play(player.playerid, "play", url=radio[1])
    return VoiceAnswer(ok=True, say=f"Ich spiele das TIDAL-Radio zu {name} {place.where}.{place.loud}", volume=place.volume, source="tidal", **found)


# ---------------------------------------------------------------- free wishes


async def _play_free(text: str, player: Player, volume: int | None, play: bool, request: Request, lms: LMSClient,
                     zones: ZoneSettingsService, tidal: TidalClient) -> VoiceAnswer:
    like = voice.clean_wish(text)
    if like != text and not text.lower().startswith("wie ") and not wishes.has_more(like):  # "was wie Nick Drake": no model needed
        return await _play(like, player, volume, play, request, lms, zones, tidal)
    place = await _prepare(player, volume, lms, zones)
    if isinstance(place, VoiceAnswer):
        return place
    async with request.app.state.db_sessionmaker() as session:
        known = await _known_artists(session)
        tags = list((await session.scalars(select(func.lower(ArtistTag.tag)).distinct())).all())
        albums = await _own_albums(session, await request.app.state.audiobooks.album_ids())
    own = [k for k in known if k.in_library]
    wish, artist = await asyncio.to_thread(_plain_wish, text, own, tags, albums)
    if wish is None:
        try:
            raw = await request.app.state.wish_reader.read(text)
        except wishes.WishReaderError as exc:
            log.warning("voice: %s", exc)
            return _no("model_silent", "Das Sprachmodell antwortet gerade nicht. Einfache Wünsche gehen trotzdem, "
                                       "zum Beispiel: Spiel was wie Nick Drake.", room=player.name)
        wish = await asyncio.to_thread(wishes.checked, raw, text, tags)
        log.info("voice: %r -> %s -> %s", text, raw, wish)
        if wish.empty:
            return _no("not_understood", "Das habe ich nicht verstanden. Nenn mir einen Künstler, ein Album, "
                                         "eine Musikrichtung oder eine Stimmung.", room=player.name)
        if wish.artist:
            match = await asyncio.to_thread(voice.match_artist, wish.artist, known if wish.similar else own)
            if match.sure is None and not (wish.similar and not wish.mood):
                if match.maybe:
                    names = " oder ".join(a.spoken for a in match.maybe)
                    return _no("artist_unsure", f"{wish.artist} finde ich nicht. Meintest du {names}?", room=player.name)
                return _no("artist_unknown", f"{wish.artist} ist nicht in deiner Sammlung.", room=player.name)
            artist = match.sure
    if wish.artist and wish.similar and not wish.mood:
        return await _play(wish.artist, player, volume, play, request, lms, zones, tidal)
    if wish.album:
        return await _play_album(wish, artist, albums, place, play, lms)
    return await _play_choice(wish, artist, place, play, request, lms)


@dataclass(slots=True)
class OwnAlbum:
    lms_id: int
    title: str
    artist_id: int
    artist: str
    year: int | None
    kind: str | None


async def _own_albums(session, books: set[int]) -> list[OwnAlbum]:
    rows = (await session.execute(
        select(Album.lms_album_id, Album.title, Artist.id, Artist.name, Album.first_release_year, Album.primary_type)
        .join(AlbumArtist, AlbumArtist.album_id == Album.id).join(Artist, Artist.id == AlbumArtist.artist_id)
        .where(Album.in_library.is_(True), Album.lms_album_id.is_not(None), AlbumArtist.position == 0)
    )).all()
    return [OwnAlbum(*r) for r in rows if r[0] not in books]


def _find_albums(title: str, artist: voice.Known | None, albums: list[OwnAlbum]) -> list[OwnAlbum]:
    """The album in all its versions, or nothing. Without an artist the title has to be nearly right."""
    own = [a for a in albums if artist is None or a.artist_id in artist.spellings]
    scored = [(spoken_similarity(title, strip_edition(a.title)), a) for a in own]
    top = max((s for s, _ in scored), default=0.0)
    if top < (voice.SURE if artist else voice.SURE_FOREIGN):
        return []
    best = sorted((a for s, a in scored if s == top), key=lambda a: len(a.title))  # the plain edition first
    return [a for a in best if artist_key(a.artist) == artist_key(best[0].artist)
            and normalize(a.title) == normalize(best[0].title)]


def _newest(artist: voice.Known, albums: list[OwnAlbum]) -> list[OwnAlbum]:
    own = [a for a in albums if a.artist_id in artist.spellings and a.year]
    own = [a for a in own if a.kind == "Album"] or own  # rather than a single or an EP
    top = max((a.year for a in own), default=None)
    best = [a for a in own if a.year == top]
    return [a for a in best if normalize(a.title) == normalize(best[0].title)]


def _plain_wish(text: str, known: list[voice.Known], tags: list[str], albums: list[OwnAlbum],
                ) -> tuple[wishes.Wish | None, voice.Known | None]:
    """Wishes that need no model: an artist, an album. None: not that plain."""
    def sure(name: str, limit: float) -> voice.Known | None:
        match = voice.match_artist(name, known)
        return match.sure if match.sure and spoken_similarity(name, match.sure.spoken) >= limit else None

    if name := wishes.like_whom(text):  # "in Richtung Slint, aber ruhiger"
        match = voice.match_artist(name, known)
        mood = wishes.spoken_mood(text.replace(name, " "))
        if match.sure and (mood or not wishes.has_more(text)):
            return wishes.Wish(artist=match.sure.spoken, similar=True, mood=mood), match.sure
    if (name := wishes.newest_of(text)) and (artist := sure(name, voice.SURE)):
        return wishes.Wish(artist=artist.spoken, album=wishes.NEWEST), artist
    if (parts := wishes.album_by(text)) and (artist := sure(parts[1], voice.SURE)) and _find_albums(parts[0], artist, albums):
        return wishes.Wish(artist=artist.spoken, album=parts[0]), artist
    name = wishes.music_of(text)
    if wishes.names_genre_or_mood(name, tags):  # "Soul" is not the band of that name
        exact = next((k for k in known if normalize(k.spoken) == normalize(name)), None)
        if exact is None or len(normalize(name).split()) < 2:
            return None, None
    if artist := sure(name, voice.SURE_FOREIGN):
        return wishes.Wish(artist=artist.spoken), artist
    if len(normalize(text)) >= 4 and _find_albums(text, None, albums):
        return wishes.Wish(album=text), None
    return None, None


async def _play_album(wish: wishes.Wish, artist: voice.Known | None, albums: list[OwnAlbum], place: Place, play: bool,
                      lms: LMSClient) -> VoiceAnswer:
    if wish.album == wishes.NEWEST:
        found = _newest(artist, albums) if artist else []
        missing = (f"Von {artist.spoken} habe ich kein Album in deiner Sammlung." if artist
                   else "Von wem das neue Album sein soll, habe ich nicht verstanden.")
    else:
        found = await asyncio.to_thread(_find_albums, wish.album, artist, albums)
        missing = f"Das Album {wish.album}{f' von {artist.spoken}' if artist else ''} ist nicht in deiner Sammlung."
    if not found:
        return _no("album_unknown", missing, room=place.player.name, artist=artist.spoken if artist else None)
    versions = [a for a in await asyncio.gather(*(lms.album(f.lms_id) for f in found[:5])) if a]
    if not versions:
        return _no("album_unknown", missing, room=place.player.name)
    album = min(versions, key=lambda a: SOURCE_ORDER.get(source_of(a), 9))  # files before streams
    by = artist.spoken if artist else voice.Known(0, found[0].artist, True).spoken
    tracks = await lms.album_tracks(album.id)
    if not tracks:
        return _no("no_music", f"Zu {album.album} habe ich keine Titel gefunden.", room=place.player.name)
    if play:
        await place.set_volume()
        await lms.queue_control(place.player.playerid, "load", album_id=album.id)
    which = f"das neueste Album von {by} in deiner Sammlung: {album.album}," if wish.album == wishes.NEWEST else f"{album.album} von {by}"
    return VoiceAnswer(ok=True, say=f"Ich spiele {which} {place.where}.{place.loud}", artist=by, album=album.album,
                       room=place.player.name, player_id=place.player.playerid, source="library", artists=[by],
                       tracks=len(tracks), volume=place.volume, understood=f"Album {album.album}")


NOBODY = {"various artists", "various", "diverse", "diverse interpreten", "verschiedene interpreten", "unknown artist"}


async def _candidates(session) -> list[wishes.Candidate]:
    rows = (await session.execute(
        select(Artist.id, Artist.name).where(Artist.in_library.is_(True), Artist.lms_contributor_id.is_not(None)))).all()
    found = {i: wishes.Candidate(i, n, {}, {}) for i, n in rows if normalize(n) not in NOBODY}
    for i, tag, weight in (await session.execute(select(ArtistTag.artist_id, func.lower(ArtistTag.tag), ArtistTag.weight))).all():
        if i in found:
            found[i].tags[tag] = max(found[i].tags.get(tag, 0), weight or 1)
    for album, artist, year in (await session.execute(
            select(Album.lms_album_id, AlbumArtist.artist_id, Album.first_release_year)
            .join(AlbumArtist, AlbumArtist.album_id == Album.id)
            .where(Album.in_library.is_(True), Album.lms_album_id.is_not(None)))).all():
        if artist in found:
            found[artist].albums[album] = year
    return list(found.values())


async def _by_file_genre(lms: LMSClient, wish: wishes.Wish, candidates: list[wishes.Candidate]) -> dict[int, set[int]]:
    """For artists without tags: their albums whose files name the genre."""
    tags = {wishes.plain_tag(t) for tags in wish.genres.values() for t in tags}
    ids = [i for i, name in (await lms.genres()).items()  # "Pop, Indie Pop/Folk": several in one
           if any(wishes.plain_tag(part) in tags for part in name.replace("/", ",").replace("&", ",").split(","))]
    albums = {a for found in await asyncio.gather(*(lms.genre_album_ids(i) for i in ids)) for a in found}
    return {c.id: hits for c in candidates if not c.tags and (hits := albums & set(c.albums))}


async def _play_choice(wish: wishes.Wish, artist: voice.Known | None, place: Place, play: bool, request: Request,
                       lms: LMSClient) -> VoiceAnswer:
    """An artist's own titles, or a draw from genre, mood and decade."""
    room = {"room": place.player.name, "player_id": place.player.playerid}
    if wish.unknown_genres and not wish.genres:
        return _no("genre_unknown", f"Zu {' und '.join(wish.unknown_genres)} habe ich nichts in deiner Sammlung.", **room)
    only: set[int] | None = None
    hint = ""
    async with request.app.state.db_sessionmaker() as session:
        if artist and wish.similar:  # "wie Slint, aber ruhiger"
            near: dict[int, None] = {}
            for i in artist.spellings:
                near |= dict.fromkeys(a.id for _, a in await _similar(session, await session.get(Artist, i), in_library=True) if a)
            by_id = {c.id: c for c in await _candidates(session)}
            fits = [i for i in near if i in by_id and i not in artist.spellings
                    and wishes.mood_score(wish.mood, by_id[i].tags) >= wishes.MOOD_SCORE]
            picked = [by_id[i] for i in fits[:MIX_ARTISTS]]
            what = f"{wishes.MOODS[wish.mood].music} Musik in der Art von {artist.spoken}"
        elif artist:  # a mood says nothing about single titles: all of the artist counts
            by_id = {c.id: c for c in await _candidates(session)}
            picked = [by_id[i] for i in artist.spellings if i in by_id]
            what = f"Musik von {artist.spoken}"
            if wish.mood:
                hint = f" Einzelne {wishes.MOODS[wish.mood].music} Titel kann ich noch nicht heraussuchen."
            if wish.decade is not None:
                only = {a for c in picked for a, y in c.albums.items() if y and wish.decade <= y < wish.decade + 10}
                what += f" {wishes.decade_name(wish.decade)}"
        else:
            candidates = await _candidates(session)
            by_genre = await _by_file_genre(lms, wish, candidates) if wish.genres else {}
            picked, only = wishes.choose(candidates, wish, by_genre, random.Random())
            what = wishes.described(wish)
        members = [a for c in picked if (a := await session.get(Artist, c.id))]
    tracks = await draw_tracks(lms, members, random.Random(), await request.app.state.audiobooks.album_ids(),
                               await request.app.state.favorites.hearts(), only=only) if members else []
    if not tracks:
        return _no("nothing_fits", f"Ich habe {what} verstanden, finde dazu aber nichts in deiner Sammlung.", understood=what, **room)
    if play:
        await place.set_volume()
        await lms.queue_control(place.player.playerid, "load", track_id=",".join(str(t.id) for t in tracks))
    return VoiceAnswer(ok=True, say=f"Ich spiele {what} {place.where}.{place.loud}{hint}", understood=what, volume=place.volume,
                       artist=artist.spoken if artist else None, source="library", artists=[a.name for a in members],
                       tracks=len(tracks), **room)


# ---------------------------------------------------------------- commands


@dataclass(slots=True)
class Group:
    """Rooms that play the same; often just one."""

    ids: list[str]  # all of them, hidden ones too
    rooms: list[str]  # those to talk about: "in der Küche"
    plays: bool

    @property
    def phone(self) -> bool:
        return all(is_phone(i) for i in self.ids)


async def _groups(lms: LMSClient, zones: ZoneSettingsService) -> tuple[list[Player], list[Group]]:
    """-> (all rooms, also those that are off; the connected ones by group)"""
    status, synced = await asyncio.gather(lms.server_status(), lms.sync_groups())
    on = {p.playerid: p for p in status.players if p.connected}
    together = [[i for i in g.member_ids if i in on] for g in synced]
    together += [[i] for i in on if not any(i in g for g in together)]
    visible = [p for p in status.players if not zones.get(p.playerid).hidden]
    names = voice.spoken_names(visible)
    groups = [Group(g, [voice.in_room(names[i]) for i in g if i in names], any(on[i].isplaying for i in g)) for g in together]
    return visible, [g for g in groups if g.rooms]


def _rooms_first(groups: list[Group]) -> list[Group]:
    """Somebody may listen on the phone meanwhile: it is meant only when no room is."""
    return [g for g in groups if not g.phone] or groups


async def _control(text: str, act: bool, request: Request, lms: LMSClient, zones: ZoneSettingsService) -> VoiceAnswer | None:
    """None: not a command."""
    try:
        names = [p for p in (await lms.server_status()).players if not zones.get(p.playerid).hidden]
    except LMSError:
        names = []
    found = controls.read(text, lambda room: bool(voice.match_rooms(room, names)))
    if found is None:
        return _no("not_understood", "Das habe ich nicht verstanden.") if controls.nearly(text) else None
    return await _carry_out(found, act, request, lms, zones)


async def _carry_out(control: controls.Control, act: bool, request: Request, lms: LMSClient, zones: ZoneSettingsService) -> VoiceAnswer:
    try:
        answer = await _controlled(control, act, request, lms, zones)
    except LMSError as exc:
        log.warning("voice: %s", exc)
        answer = _no("lyrion", "Der Musikserver antwortet gerade nicht.")
    asks = answer.reason in ASKS_ROOM
    request.app.state.voice_open = OpenWish(time.monotonic(), "", None, act, control=control) if asks else None
    log.info("voice: %s -> %s", control, answer.reason or answer.say)
    return answer


async def _controlled(control: controls.Control, act: bool, request: Request, lms: LMSClient, zones: ZoneSettingsService) -> VoiceAnswer:
    players, groups = await _groups(lms, zones)
    names = voice.spoken_names(players)
    named: Player | None = None
    if control.room:
        found = voice.match_rooms(control.room, players)
        if not found:
            return _no("room_unknown", f"Den Raum {control.room} kenne ich nicht.")
        if len(found) > 1:
            return _no("room_unsure", f"Welchen Raum meinst du: {' oder '.join(dict.fromkeys(p.name for p in found[:3]))}?")
        named = found[0]
        if not named.connected:
            return _no("room_offline", f"{names[named.playerid]} ist gerade nicht erreichbar.", room=named.name)
        groups = [g for g in groups if named.playerid in g.ids]

    action = control.action
    if action == "resume":
        chosen = await _paused(groups, voice.in_room(names[named.playerid]) if named else "", request, lms)
        if isinstance(chosen, VoiceAnswer):
            return chosen
    elif action in ("change", "volume") and named:
        chosen = groups  # also before the music starts
    else:
        chosen = _rooms_first([g for g in groups if g.plays])
        if not chosen:
            where = voice.in_room(names[named.playerid]) if named else ""
            return _no("nothing_plays", f"{where[0].upper()}{where[1:]} läuft gerade nichts." if named else "Gerade läuft nichts.")
        if len(chosen) > 1 and action != "pause":
            return _no("room_missing", "In welchem Raum?")

    if action in ("change", "volume"):
        only = [named.playerid] if named else chosen[0].ids  # a room named is this room alone, not the whole group
        return await _set_level(control, only, players, act, lms, zones)

    if act:
        for group in chosen:
            match action:
                case "pause":
                    await lms.pause(group.ids[0], True)
                case "resume":
                    await lms.pause(group.ids[0], False)
                case "next":
                    await lms.next(group.ids[0])
                case "previous":
                    await lms.previous(group.ids[0])
        if action == "pause":
            request.app.state.voice_paused = (time.monotonic(), {i for g in chosen for i in g.ids})
        elif action == "resume":
            request.app.state.voice_paused = None
    where = voice.listed(room for g in chosen for room in g.rooms)
    say = {"pause": f"Pause {where}.", "resume": f"Es geht weiter {where}.", "next": f"Nächster Titel {where}.",
           "previous": f"Vorheriger Titel {where}."}[action]
    return VoiceAnswer(ok=True, say=say, action=action, player_ids=[i for g in chosen for i in g.ids])


async def _paused(groups: list[Group], where: str, request: Request, lms: LMSClient) -> list[Group] | VoiceAnswer:
    """What "weiter" goes on with: what was stopped by voice last, else the only music that is paused."""
    modes = await asyncio.gather(*(lms.player_status(g.ids[0]) for g in groups), return_exceptions=True)
    paused = [g for g, s in zip(groups, modes, strict=True) if not isinstance(s, BaseException) and s.mode == "pause"]
    since, ids = getattr(request.app.state, "voice_paused", None) or (0.0, set())
    if ids and time.monotonic() - since < PAUSED_FOR_S and (last := [g for g in paused if ids & set(g.ids)]):
        return last
    if any(g.plays for g in _rooms_first(groups)):  # never start another room, maybe a loud one, on top
        return _no("nothing_paused", f"{where[0].upper()}{where[1:]} läuft die Musik schon." if where else "Die Musik läuft schon.")
    paused = _rooms_first(paused)
    if not paused:
        return _no("nothing_paused", "Es ist nichts angehalten. Sag einfach, was du hören möchtest, zum Beispiel: Spiel was wie Nick Drake.")
    if len(paused) > 1 and not where:
        return _no("room_missing", "In welchem Raum soll es weitergehen?")
    return paused


async def _set_level(control: controls.Control, ids: list[str], players: list[Player], act: bool, lms: LMSClient,
                     zones: ZoneSettingsService) -> VoiceAnswer:
    """Each room from where it is, so the balance between grouped rooms stays."""
    names = voice.spoken_names(players)
    targets: dict[str, int] = {}
    stays: list[str] = []
    for i in ids:
        if is_phone(i):
            stays.append("Die Lautstärke am Handy stellst du dort selbst ein.")
            continue
        try:
            if control.volume is not None:
                targets[i] = await zones.target_volume(i, volume=control.volume, delta=None)
                continue
            now = await _volume_of(lms, i)
            target = await zones.target_volume(i, volume=now + control.step(now), delta=None)
            targets[i] = max(target, min(now, controls.NEVER_SILENT)) if control.change < 0 else target
        except VolumeLockedError as exc:
            if i in names:
                stays.append(f"{names[i]} bleibt fest auf {exc.fixed_volume} Prozent.")
    # Lyrion may copy each change to the whole group: the lowest limit comes last and holds
    for i, level in sorted(targets.items(), key=lambda t: t[1], reverse=True) if act else ():
        await lms.set_volume(i, level)
    said = list(dict.fromkeys(f"{names[i]} {level} Prozent" for i, level in targets.items() if i in names))
    say = " ".join([*([", ".join(said) + "."] if said else []), *stays])
    if not targets:
        return _no("volume_fixed", say or "Die Lautstärke lässt sich hier nicht ändern.")
    return VoiceAnswer(ok=True, say=say, action=control.action, player_ids=list(targets), volume=next(iter(targets.values())))
