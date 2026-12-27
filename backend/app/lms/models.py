"""Pydantic models for LMS JSON-RPC results.

LMS returns many numbers as strings and uses keys with spaces ("mixer volume"),
so models coerce leniently and use aliases. Unknown keys are ignored.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, computed_field


def _blank_to_none(v: Any) -> Any:
    return None if v in ("", None) else v


OptInt = Annotated[int | None, BeforeValidator(_blank_to_none)]
OptFloat = Annotated[float | None, BeforeValidator(_blank_to_none)]
OptStr = Annotated[str | None, BeforeValidator(lambda v: None if v in ("", None) else str(v))]
# LMS reports year 0 for streams (seen live with TIDAL)
OptYear = Annotated[int | None, BeforeValidator(lambda v: None if v in ("", None, 0, "0") else v)]

LOSSLESS_CODECS = {"flc", "flac", "alc", "wav", "wvp", "aif", "aiff", "ape", "dsf", "dff", "pcm"}


class LMSModel(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class Player(LMSModel):
    playerid: str
    name: str
    model: OptStr = None
    modelname: OptStr = None
    ip: OptStr = None
    connected: bool = False
    power: bool = False
    isplaying: bool = False
    canpoweroff: bool = True


class ServerStatus(LMSModel):
    version: str
    uuid: OptStr = None
    lastscan: OptInt = None
    rescan: bool = False
    player_count: int = Field(0, alias="player count")
    players: list[Player] = Field(default_factory=list, alias="players_loop")


class SyncGroup(LMSModel):
    member_ids: list[str]
    member_names: list[str]


class SignalPath(LMSModel):
    codec: str | None
    sample_rate: int | None
    bit_depth: int | None
    bitrate: str | None
    lossless: bool
    hires: bool


class Track(LMSModel):
    id: int | str | None = None
    playlist_index: OptInt = Field(None, alias="playlist index")
    title: OptStr = None
    artist: OptStr = None
    albumartist: OptStr = None
    composer: OptStr = None
    album: OptStr = None
    album_id: OptInt = None
    artist_id: OptStr = None  # may be a comma separated list
    tracknum: OptInt = None
    disc: OptInt = None
    year: OptYear = None
    duration: OptFloat = None
    type: OptStr = None  # codec: flc, mp3, ...
    bitrate: OptStr = None
    samplerate: OptInt = None
    samplesize: OptInt = None
    replay_gain: OptFloat = None
    album_replay_gain: OptFloat = None
    coverid: OptStr = None
    artwork_url: OptStr = None
    artwork_track_id: OptStr = None
    url: OptStr = None
    remote: bool = False
    remote_title: OptStr = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def source(self) -> str:
        if self.url and self.url.startswith("tidal://"):
            return "tidal"
        return "remote" if self.remote else "local"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def signal(self) -> SignalPath:
        codec = (self.type or "").lower() or None
        lossless = codec in LOSSLESS_CODECS if codec else False
        hires = lossless and ((self.samplerate or 0) > 48000 or (self.samplesize or 0) > 16)
        return SignalPath(
            codec=codec,
            sample_rate=self.samplerate,
            bit_depth=self.samplesize,
            bitrate=self.bitrate,
            lossless=lossless,
            hires=hires,
        )


class PlayerStatus(LMSModel):
    player_name: OptStr = None
    player_connected: bool = False
    power: bool = False
    mode: str = "stop"
    time: OptFloat = None
    duration: OptFloat = None
    volume: OptInt = Field(None, alias="mixer volume")
    repeat: OptInt = Field(None, alias="playlist repeat")
    shuffle: OptInt = Field(None, alias="playlist shuffle")
    playlist_cur_index: OptInt = None
    playlist_tracks: int = 0
    sync_master: OptStr = None
    sync_slaves: OptStr = None
    remote: bool = False
    can_seek: bool = False  # radio cannot, podcasts can
    playlist: list[Track] = Field(default_factory=list, alias="playlist_loop")
    replay_gain_mode: OptInt = None  # filled separately from playerpref
    volume_fixed: bool = False  # filled from zone settings
    volume_max: OptInt = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def muted(self) -> bool:
        return self.volume is not None and self.volume < 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def current(self) -> Track | None:
        if not self.playlist:
            return None
        if self.playlist_cur_index is not None:
            for t in self.playlist:
                if t.playlist_index == self.playlist_cur_index:
                    return t
        return self.playlist[0]


class SearchHit(LMSModel):
    id: int | str
    name: str
    kind: str  # artist | album | track
    artist: str | None = None
    coverid: str | None = None


class SearchResult(LMSModel):
    artists: list[SearchHit] = Field(default_factory=list)
    albums: list[SearchHit] = Field(default_factory=list)
    tracks: list[SearchHit] = Field(default_factory=list)


class Album(LMSModel):
    id: int
    album: str
    artist: OptStr = None
    artist_id: OptStr = None
    year: OptYear = None
    artwork_track_id: OptStr = None
    album_replay_gain: OptFloat = None
    compilation: OptInt = None
    extid: OptStr = None  # e.g. "tidal:album:58990510" for an album of the TIDAL collection


class Artist(LMSModel):
    id: int
    artist: str
    textkey: OptStr = None  # first letter of Lyrion's sort name ("Beatles, The" -> "B")
