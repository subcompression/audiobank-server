"""What LMS gets wrong, or does not say, about its HTTP player (a phone/browser as a zone).

* `PhoneClock`: LMS shows what it has *sent*, some 8 seconds more than what is heard, and after a seek
  it also counts everything played before once more. The device opens its stream anew on every
  deliberate change, so what is heard follows from the position jumped to and the time since.
  Going on after a pause starts exactly there, too, instead of behind the seconds already sent.
* `is_cut`: the music was changed on purpose (seek, skip, other album), from any app. The device
  still holds seconds of the old music and has to open its stream anew to hear the change at once.
* `Relays`: one stream per device. LMS deals its audio out to whoever reads, so a left-over
  connection (after a change of network) would swallow parts of the music.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx

from app.lms.client import LMSClient, LMSError
from app.lms.models import PlayerStatus
from app.services.events import EventBus, LMSEvent

log = logging.getLogger(__name__)

PHONE_PREFIX = "02:4c:4e:"  # ids made by the app, see frontend/src/phone.ts


def is_phone(player_id: str | None) -> bool:
    return bool(player_id) and player_id.startswith(PHONE_PREFIX)


def is_cut(event: LMSEvent) -> bool:
    """A track that simply ends only reports `playlist open` and `playlist newsong`."""
    cmd = event.command
    return event.kind == "time" and len(cmd) > 1 or event.kind == "playlist" and len(cmd) > 1 and cmd[1] in ("index", "jump")


def _seconds(value: str) -> float | None:
    """Absolute position of a `time` command; None for "+10"/"-10" (LMS starts from its wrong time)."""
    if value.startswith(("+", "-")):
        return None
    try:
        return float(value)
    except ValueError:
        return None


START_SEEK_S = 0.2  # measured: from LMS' answer until the device plays the new music
START_TRACK_S = 0.8
MAX_AHEAD_S = 15.0  # a following track is never heard later than this after LMS started sending it
OPENING_S = 10.0  # a stream that takes longer: show what LMS says
RECENT_CUT_S = 5.0
DEVICE_BUFFER_S = 3.0  # what the device still plays when nothing arrives any more


@dataclass(slots=True)
class _Heard:
    base: float  # position at `since`
    since: float
    cut_at: float
    opening: bool = True  # LMS has not started the new stream yet
    paused: bool = False
    duration: float | None = None

    def at(self, now: float) -> float:
        pos = self.base if self.opening or self.paused else self.base + max(0.0, now - self.since)
        return max(0.0, min(pos, self.duration) if self.duration else pos)


class PhoneClock:
    def __init__(self, lms: LMSClient, clock=time.monotonic) -> None:
        self.lms, self.clock = lms, clock
        self._heard: dict[str, _Heard] = {}

    def adjust(self, player_id: str, status: PlayerStatus) -> None:
        """Put the position right in a status just read from LMS (other players: untouched)."""
        h = self._heard.get(player_id)
        if h is None or status.time is None or status.mode == "stop":
            return
        now = self.clock()
        if not (h.opening and now - h.cut_at > OPENING_S):
            status.time = h.at(now)

    async def _status(self, player_id: str) -> PlayerStatus | None:
        try:
            return await self.lms.player_status(player_id)
        except LMSError as exc:
            log.debug("status of %s unknown: %s", player_id, exc)
            return None

    async def _go_on(self, player_id: str, h: _Heard, position: float) -> None:
        """Let LMS send again from `position`; its `time` event makes the device open a new stream."""
        if h.duration:  # a radio station has no position to go back to
            with contextlib.suppress(LMSError):
                await self.lms.seek(player_id, min(position, h.duration - 1))

    async def opened(self, player_id: str, last_sent: float | None) -> None:
        """The device opened a stream. Without a cut it had lost the old one (reload, change of
        network), and with it the seconds LMS had already sent: go on where it stopped."""
        h, now = self._heard.get(player_id), self.clock()
        if h is None or h.paused or h.opening or now - h.cut_at < RECENT_CUT_S:
            return
        status = await self._status(player_id)
        if status and status.mode == "play":
            h.cut_at = now
            await self._go_on(player_id, h, h.at(now if last_sent is None else min(now, last_sent + DEVICE_BUFFER_S)))

    async def handle_event(self, event: LMSEvent) -> None:
        player_id, cmd, now = event.player_id, event.command, self.clock()
        if not is_phone(player_id) or not cmd:
            return
        h = self._heard.get(player_id)
        if event.kind == "client" and "forget" in cmd:
            self._heard.pop(player_id, None)
        elif is_cut(event):
            target = _seconds(cmd[1]) if event.kind == "time" else 0.0
            if target is None:
                self._heard.pop(player_id, None)
            else:
                self._heard[player_id] = _Heard(target, now, now)
        elif event.kind == "playlist" and len(cmd) > 1 and cmd[1] == "newsong" and h:
            if h.opening:
                h.opening, h.since = False, now + (START_SEEK_S if h.base else START_TRACK_S)
            else:  # the track before ended by itself; its last seconds are still to be heard
                rest = h.duration - h.at(now) if h.duration else MAX_AHEAD_S / 2
                h.base, h.since = 0.0, now + min(max(rest, 0.0), MAX_AHEAD_S)
            if status := await self._status(player_id):
                h.duration = status.duration
        elif event.kind in ("pause", "play", "stop") and h and not h.opening:
            status = await self._status(player_id)
            if status and status.mode == "pause" and not h.paused:
                h.base, h.paused = h.at(now), True
            elif status and status.mode == "play" and h.paused:
                h.paused, h.since = False, now
                await self._go_on(player_id, h, h.base)

    async def run(self, bus: EventBus) -> None:
        queue = bus.subscribe()
        try:
            while True:
                await self.handle_event(await queue.get())
        finally:
            bus.unsubscribe(queue)


class Relay:
    """Passes LMS' stream on until it ends or another connection of the same device takes over."""

    def __init__(self, upstream: httpx.Response) -> None:
        self.upstream = upstream
        self._replaced = asyncio.Event()
        self._reading = False
        self.last_sent = time.monotonic()

    async def chunks(self) -> AsyncIterator[bytes]:
        source = self.upstream.aiter_bytes()  # LMS sends no content-encoding
        replaced = asyncio.ensure_future(self._replaced.wait())
        try:
            while not self._replaced.is_set():
                self._reading = True
                chunk = asyncio.ensure_future(anext(source, None))
                try:
                    await asyncio.wait({chunk, replaced}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    if not chunk.done():
                        chunk.cancel()
                        with contextlib.suppress(asyncio.CancelledError, httpx.HTTPError):
                            await chunk
                    self._reading = False
                if chunk.cancelled() or (data := chunk.result()) is None:
                    return
                yield data
                self.last_sent = time.monotonic()
        finally:
            replaced.cancel()
            await self.upstream.aclose()

    async def stop(self) -> None:
        self._replaced.set()
        if not self._reading:  # stuck handing data to a connection that is gone: nobody else closes it
            await self.upstream.aclose()


class Relays:
    def __init__(self) -> None:
        self._active: dict[str, Relay] = {}
        self._last: dict[str, Relay] = {}

    def last_sent(self, player_id: str) -> float | None:
        """When the device last took in music."""
        relay = self._last.get(player_id)
        return relay.last_sent if relay else None

    async def replace(self, player_id: str, upstream: httpx.Response) -> Relay:
        old, relay = self._active.get(player_id), Relay(upstream)
        self._active[player_id] = self._last[player_id] = relay
        if old:
            await old.stop()
        return relay

    def done(self, player_id: str, relay: Relay) -> None:
        if self._active.get(player_id) is relay:
            del self._active[player_id]
