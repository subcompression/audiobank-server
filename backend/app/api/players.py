"""Zones/players: overview, status, transport, volume, sync, queue, SSE."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator

from app.deps import LMS, Bus, PlayerId, Zones
from app.lms.client import LMSClient, LMSError
from app.lms.models import Player, PlayerStatus, SyncGroup
from app.services.audiobooks import AudiobookService
from app.services.events import EventBus, LMSEvent
from app.services.zones import VolumeLockedError, ZoneConfig, ZoneSettingsService

router = APIRouter(prefix="/api/players", tags=["players"])


class ZoneSettingsBody(BaseModel):
    volume_mode: Literal["variable", "fixed"] = "variable"
    fixed_volume: int = Field(100, ge=0, le=100, description="used when volume_mode=fixed")
    max_volume: int | None = Field(None, ge=0, le=100, description="upper limit when variable")


class ZoneSettingsOut(ZoneSettingsBody):
    player_id: str
    hidden: bool = False
    icon: str | None = None


# ---- the zone settings dialog: Lyrion's own player prefs plus the app's zone settings
ZONE_ICONS = ("streamer", "speaker", "speakers", "headphones", "radio", "tv", "phone", "computer")
REPLAY_GAIN = {"off": 0, "track": 1, "album": 2, "smart": 3}


class ZoneConfigOut(BaseModel):
    player_id: str
    name: str
    model: str | None = None
    ip: str | None = None
    connected: bool = False
    icon: str | None = None
    crossfade_s: int = 0  # 0 = no transition
    replay_gain: Literal["off", "track", "album", "smart"] = "off"
    remote_gain_db: int = -5  # volume for streams without loudness info
    volume_mode: Literal["variable", "fixed"] = "variable"
    fixed_volume: int = 100
    max_volume: int | None = None


class ZoneConfigBody(BaseModel):
    """Only the fields that are sent are changed."""

    name: str | None = Field(None, min_length=1, max_length=60)
    icon: Literal[ZONE_ICONS] | None = None  # type: ignore[valid-type]
    crossfade_s: int | None = Field(None, ge=0, le=15)
    replay_gain: Literal["off", "track", "album", "smart"] | None = None
    remote_gain_db: int | None = Field(None, ge=-20, le=0)


class HiddenBody(BaseModel):
    hidden: bool


class ZoneOverview(BaseModel):
    players: list[Player]
    sync_groups: list[SyncGroup]
    settings: list[ZoneSettingsOut]
    volumes: dict[str, int] = Field(default_factory=dict, description="connected players: volume 0–100")
    muted: list[str] = Field(default_factory=list)


class TransportBody(BaseModel):
    action: Literal["play", "pause", "resume", "toggle", "stop", "next", "previous"]
    # a phone that pauses itself: the stream it has open (see api/phone.py) and the seconds heard of it
    stream: int | None = None
    played: float | None = Field(None, ge=0)


class SeekBody(BaseModel):
    seconds: float = Field(ge=0)


class VolumeBody(BaseModel):
    volume: int | None = Field(None, ge=0, le=100)
    delta: int | None = Field(None, ge=-100, le=100)

    @model_validator(mode="after")
    def _one_of(self):
        if (self.volume is None) == (self.delta is None):
            raise ValueError("set exactly one of 'volume' or 'delta'")
        return self


class MuteBody(BaseModel):
    muted: bool | None = None  # None = toggle


class PowerBody(BaseModel):
    on: bool


class SyncBody(BaseModel):
    player_id: str = Field(pattern=r"^[0-9A-Za-z:._\-]{1,64}$", description="player that joins this zone")


class QueueLoadBody(BaseModel):
    cmd: Literal["load", "add", "insert"] = "load"
    album_id: int | None = None
    track_id: int | None = None
    artist_id: int | None = None
    playlist_id: int | None = None
    start: int = Field(0, ge=0, description="cmd=load: begin with this track")

    @model_validator(mode="after")
    def _has_id(self):
        if not any([self.album_id, self.track_id, self.artist_id, self.playlist_id]):
            raise ValueError("one of album_id, track_id, artist_id, playlist_id is required")
        return self


class QueueJumpBody(BaseModel):
    index: int = Field(ge=0)


class QueueMoveBody(BaseModel):
    from_index: int = Field(ge=0)
    to_index: int = Field(ge=0)


OK = {"ok": True}


async def _overview(lms: LMSClient, zones: ZoneSettingsService) -> ZoneOverview:
    status, groups = await asyncio.gather(lms.server_status(), lms.sync_groups())
    settings = [ZoneSettingsOut(**zones.get(p.playerid).as_dict()) for p in status.players]

    async def volume(player_id: str) -> tuple[str, int | None]:
        try:
            res = await lms.request(player_id, ["mixer", "volume", "?"])
            return player_id, int(float(res.get("_volume", 0)))
        except (LMSError, ValueError, TypeError):
            return player_id, None

    read = await asyncio.gather(*(volume(p.playerid) for p in status.players if p.connected))
    volumes = {pid: abs(v) for pid, v in read if v is not None}
    muted = [pid for pid, v in read if v is not None and v < 0]  # LMS reports a muted player as -volume
    return ZoneOverview(players=status.players, sync_groups=groups, settings=settings, volumes=volumes, muted=muted)


async def _status(lms: LMSClient, zones: ZoneSettingsService, player_id: str, queue: bool) -> PlayerStatus:
    status, rg_mode = await asyncio.gather(
        lms.player_status(player_id, queue=queue), lms.replay_gain_mode(player_id)
    )
    cfg = zones.get(player_id)
    status.replay_gain_mode = rg_mode
    status.volume_fixed = cfg.fixed
    status.volume_max = cfg.fixed_volume if cfg.fixed else cfg.max_volume
    return status


@router.get("", response_model=ZoneOverview, response_model_by_alias=False)
async def list_players(lms: LMS, zones: Zones) -> ZoneOverview:
    return await _overview(lms, zones)


@router.get("/{player_id}/status", response_model=PlayerStatus, response_model_by_alias=False)
async def player_status(player_id: PlayerId, lms: LMS, zones: Zones, queue: bool = False) -> PlayerStatus:
    return await _status(lms, zones, player_id, queue)


@router.get("/{player_id}/settings", response_model=ZoneSettingsOut)
async def get_zone_settings(player_id: PlayerId, zones: Zones) -> ZoneSettingsOut:
    return ZoneSettingsOut(**zones.get(player_id).as_dict())


@router.put("/{player_id}/settings", response_model=ZoneSettingsOut)
async def put_zone_settings(player_id: PlayerId, body: ZoneSettingsBody, zones: Zones) -> ZoneSettingsOut:
    """Switching to `fixed` immediately sets the player to `fixed_volume`!"""
    cfg = await zones.update(ZoneConfig(player_id=player_id, **body.model_dump()))
    return ZoneSettingsOut(**cfg.as_dict())


async def _pref(lms: LMSClient, player_id: str, name: str) -> str | None:
    try:
        value = (await lms.request(player_id, ["playerpref", name, "?"])).get("_p2")
    except LMSError:
        return None
    return None if value in (None, "") else str(value)


def _int(value: str | None, default: int) -> int:
    try:
        return int(float(value)) if value is not None else default
    except ValueError:
        return default


async def _zone_config(lms: LMSClient, zones: ZoneSettingsService, player_id: str) -> ZoneConfigOut:
    status = await lms.server_status()
    player = next((p for p in status.players if p.playerid == player_id), None)
    if player is None:
        raise HTTPException(404, "Zone nicht gefunden")
    t_type, t_dur, rg, remote = await asyncio.gather(*(
        _pref(lms, player_id, p) for p in ("transitionType", "transitionDuration", "replayGainMode", "remoteReplayGain")
    ))
    cfg = zones.get(player_id)
    rg_name = {v: k for k, v in REPLAY_GAIN.items()}.get(_int(rg, 0), "off")
    return ZoneConfigOut(
        player_id=player_id, name=player.name, model=player.modelname or player.model, ip=player.ip,
        connected=player.connected, icon=cfg.icon,
        crossfade_s=_int(t_dur, 0) if _int(t_type, 0) else 0,
        replay_gain=rg_name,  # type: ignore[arg-type]
        remote_gain_db=_int(remote, -5),
        volume_mode=cfg.volume_mode, fixed_volume=cfg.fixed_volume, max_volume=cfg.max_volume,
    )


@router.get("/{player_id}/config", response_model=ZoneConfigOut)
async def get_zone_config(player_id: PlayerId, lms: LMS, zones: Zones) -> ZoneConfigOut:
    """Everything the zone settings dialog shows."""
    return await _zone_config(lms, zones, player_id)


@router.patch("/{player_id}/config", response_model=ZoneConfigOut)
async def patch_zone_config(player_id: PlayerId, body: ZoneConfigBody, lms: LMS, zones: Zones, bus: Bus) -> ZoneConfigOut:
    """Name and playback prefs are Lyrion's own (other Lyrion apps see them too); the symbol is the app's."""
    if body.name is not None:
        await lms.request(player_id, ["name", body.name.strip()])
    if body.crossfade_s is not None:
        # 0 = no transition, otherwise a crossfade of that length
        await lms.request(player_id, ["playerpref", "transitionType", 1 if body.crossfade_s else 0])
        if body.crossfade_s:
            await lms.request(player_id, ["playerpref", "transitionDuration", body.crossfade_s])
    if body.replay_gain is not None:
        await lms.request(player_id, ["playerpref", "replayGainMode", REPLAY_GAIN[body.replay_gain]])
    if body.remote_gain_db is not None:
        await lms.request(player_id, ["playerpref", "remoteReplayGain", body.remote_gain_db])
    if "icon" in body.model_fields_set:
        await zones.set_icon(player_id, body.icon)
    if body.name is not None or "icon" in body.model_fields_set:
        bus.publish(LMSEvent(None, ("client", "rename")))  # zone lists refresh at once
    return await _zone_config(lms, zones, player_id)


@router.put("/{player_id}/hidden", response_model=ZoneSettingsOut)
async def put_zone_hidden(player_id: PlayerId, body: HiddenBody, zones: Zones, bus: Bus) -> ZoneSettingsOut:
    """Hide a zone from the zone list (all devices) or show it again. LMS is not touched."""
    cfg = await zones.set_hidden(player_id, body.hidden)
    bus.publish(LMSEvent(None, ("client", "hidden")))  # zone lists refresh at once
    return ZoneSettingsOut(**cfg.as_dict())


@router.post("/{player_id}/transport")
async def transport(player_id: PlayerId, body: TransportBody, lms: LMS, request: Request) -> dict:
    if body.action == "pause":
        request.app.state.phone_clock.heard_until(player_id, body.stream, body.played)
    match body.action:
        case "play":
            await lms.play(player_id)
        case "pause":
            await lms.pause(player_id, True)
        case "resume":
            await lms.pause(player_id, False)
        case "toggle":
            await lms.pause(player_id)
        case "stop":
            await lms.stop(player_id)
        case "next":
            await lms.next(player_id)
        case "previous":
            await lms.previous(player_id)
    return OK


@router.post("/{player_id}/seek")
async def seek(player_id: PlayerId, body: SeekBody, lms: LMS) -> dict:
    await lms.seek(player_id, body.seconds)
    return OK


@router.post("/{player_id}/volume")
async def volume(player_id: PlayerId, body: VolumeBody, lms: LMS, zones: Zones) -> dict:
    try:
        target = await zones.target_volume(player_id, volume=body.volume, delta=body.delta)
    except VolumeLockedError as exc:
        raise HTTPException(409, str(exc)) from exc
    await lms.set_volume(player_id, target)
    return {"ok": True, "volume": target}


async def group_members(lms: LMSClient, player_id: str) -> dict[str, str]:
    """id -> name of all players in this one's sync group; empty when it plays alone."""
    groups = await lms.sync_groups()
    return next((dict(zip(g.member_ids, g.member_names, strict=False)) for g in groups if player_id in g.member_ids), {})


async def _group_members(lms: LMSClient, player_id: str) -> list[str]:
    return list(await group_members(lms, player_id)) or [player_id]


async def _volume_of(lms: LMSClient, player_id: str) -> int:
    res = await lms.request(player_id, ["mixer", "volume", "?"])
    return abs(int(float(res.get("_volume", 0))))


@router.post("/{player_id}/group/volume")
async def group_volume(player_id: PlayerId, body: VolumeBody, lms: LMS, zones: Zones) -> dict:
    """Volume of the whole group: every adjustable member moves by the same amount (relative,
    so the balance between rooms stays). Fixed members are left alone; each member's max applies.
    `volume` is the new group level = average of the adjustable members."""
    members = [m for m in await _group_members(lms, player_id) if not zones.get(m).fixed]
    if not members:
        raise HTTPException(409, "Alle Lautsprecher dieser Gruppe haben eine feste Lautstärke")
    current = dict(zip(members, await asyncio.gather(*(_volume_of(lms, m) for m in members)), strict=True))
    level = round(sum(current.values()) / len(current))
    delta = body.delta if body.delta is not None else (body.volume or 0) - level
    targets = {m: await zones.target_volume(m, volume=v + delta, delta=None) for m, v in current.items()}
    await asyncio.gather(*(lms.set_volume(m, v) for m, v in targets.items() if v != current[m]))
    return {"ok": True, "volume": round(sum(targets.values()) / len(targets)), "members": targets}


@router.post("/{player_id}/group/power")
async def group_power(player_id: PlayerId, body: PowerBody, lms: LMS) -> dict:
    """Switch every member of the group on or off."""
    members = await _group_members(lms, player_id)
    await asyncio.gather(*(lms.power(m, body.on) for m in members))
    return {"ok": True, "members": members}


@router.post("/{player_id}/mute")
async def mute(player_id: PlayerId, body: MuteBody, lms: LMS) -> dict:
    await lms.mute(player_id, body.muted)
    return OK


@router.post("/{player_id}/power")
async def power(player_id: PlayerId, body: PowerBody, lms: LMS) -> dict:
    await lms.power(player_id, body.on)
    return OK


@router.post("/{player_id}/sync")
async def sync(player_id: PlayerId, body: SyncBody, lms: LMS) -> dict:
    """`body.player_id` joins the zone of `player_id`."""
    await lms.sync(player_id, body.player_id)
    return OK


@router.delete("/{player_id}/sync")
async def unsync(player_id: PlayerId, lms: LMS) -> dict:
    await lms.unsync(player_id)
    return OK


async def play_if_book(service: AudiobookService, player_id: str, album_id: int, cmd: str) -> bool:
    """An album that is an audiobook plays whole, all its CDs, and goes on where it was left."""
    book = (await service.index()).by_album.get(album_id)
    if book is None:
        return False
    if cmd == "load":
        await service.play(player_id, book)
    else:
        await service.queue(player_id, book, cmd)
    return True


@router.post("/{player_id}/queue")
async def queue_load(player_id: PlayerId, body: QueueLoadBody, lms: LMS, request: Request) -> dict:
    if body.album_id and await play_if_book(request.app.state.audiobooks, player_id, body.album_id, body.cmd):
        if body.start and body.cmd == "load":
            await lms.queue_jump(player_id, body.start)
        return OK
    ids = body.model_dump(exclude={"cmd", "start"}, exclude_none=True)
    await lms.queue_control(player_id, body.cmd, start=body.start if body.cmd == "load" else 0, **ids)
    return OK


@router.post("/{player_id}/queue/jump")
async def queue_jump(player_id: PlayerId, body: QueueJumpBody, lms: LMS) -> dict:
    await lms.queue_jump(player_id, body.index)
    return OK


@router.post("/{player_id}/queue/move")
async def queue_move(player_id: PlayerId, body: QueueMoveBody, lms: LMS) -> dict:
    await lms.queue_move(player_id, body.from_index, body.to_index)
    return OK


@router.delete("/{player_id}/queue/{index}")
async def queue_delete(player_id: PlayerId, index: int, lms: LMS) -> dict:
    await lms.queue_delete(player_id, index)
    return OK


@router.delete("/{player_id}/queue")
async def queue_clear(player_id: PlayerId, lms: LMS) -> dict:
    await lms.queue_clear(player_id)
    return OK


# ------------------------------------------------------------------ SSE
#
# With the LMS CLI listener connected, a stream only re-reads LMS after a
# relevant event (plus a resend every FORCE_RESEND_S for progress drift).
# Without it, streams fall back to polling every POLL_INTERVAL_S.

POLL_INTERVAL_S = 1.0
FORCE_RESEND_S = 10.0
HEARTBEAT_S = 15.0
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
ZONE_EVENTS = {"client", "power", "sync", "listener", "play", "pause", "stop", "playlist", "mixer"}


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


async def _wait_for(bus: EventBus, queue: asyncio.Queue[LMSEvent], match, timeout: float) -> bool:
    """Wait until an event satisfies `match` (True) or timeout (False). Polls if bus is offline."""
    if not bus.connected:
        await asyncio.sleep(POLL_INTERVAL_S)
        return True
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            event = await asyncio.wait_for(queue.get(), remaining)
        except TimeoutError:
            return False
        if match(event):
            await asyncio.sleep(0.15)  # coalesce bursts (e.g. playlist newsong + pause + mixer)
            while not queue.empty():
                queue.get_nowait()
            return True
    return False


def _follow(request: Request, bus: EventBus, produce, match, event_name: str) -> AsyncIterator[str]:
    async def gen():
        queue = bus.subscribe()
        last_fp: str | None = None
        last_sent = 0.0
        try:
            while not await request.is_disconnected():
                try:
                    payload, fp = await produce()
                    now = time.monotonic()
                    if fp != last_fp or now - last_sent >= FORCE_RESEND_S:
                        yield _sse(event_name, payload | {"server_ts": time.time()})
                        last_fp, last_sent = fp, now
                except LMSError as exc:
                    yield _sse("error", {"detail": str(exc)})
                    last_fp = None
                    await asyncio.sleep(5)
                    continue
                if not await _wait_for(bus, queue, match, min(FORCE_RESEND_S, HEARTBEAT_S)):
                    yield ": keep-alive\n\n"
        finally:
            bus.unsubscribe(queue)

    return gen()


def zone_events(request: Request, lms: LMSClient, zones: ZoneSettingsService, bus: EventBus) -> AsyncIterator[str]:
    """`zones` for the zone switcher: player list, power, playing state, sync groups."""

    async def produce():
        overview = await _overview(lms, zones)
        return overview.model_dump(mode="json"), overview.model_dump_json()

    return _follow(request, bus, produce, lambda e: e.kind in ZONE_EVENTS, "zones")


def status_events(request: Request, lms: LMSClient, zones: ZoneSettingsService, bus: EventBus, player_id: str) -> AsyncIterator[str]:
    """`status`: what one player plays now."""
    seeks = 0

    async def produce():
        status = await _status(lms, zones, player_id, False)
        # 'time' changes every second while playing; clients interpolate it, except after a jump.
        return status.model_dump(mode="json"), f"{seeks} {status.model_dump_json(exclude={'time'})}"

    def match(e: LMSEvent) -> bool:
        nonlocal seeks
        if e.kind in ("time", "phone") and e.player_id == player_id:
            seeks += 1
        return e.player_id in (player_id, None) or e.kind == "sync"

    return _follow(request, bus, produce, match, "status")


# The two streams one by one, for the Android app; the page has everything in one, see api/live.py.


@router.get("/events")
async def zone_event_stream(request: Request, lms: LMS, zones: Zones, bus: Bus) -> StreamingResponse:
    return StreamingResponse(zone_events(request, lms, zones, bus), media_type="text/event-stream", headers=SSE_HEADERS)


@router.get("/{player_id}/events")
async def status_event_stream(player_id: PlayerId, request: Request, lms: LMS, zones: Zones, bus: Bus) -> StreamingResponse:
    return StreamingResponse(status_events(request, lms, zones, bus, player_id),
                             media_type="text/event-stream", headers=SSE_HEADERS)
