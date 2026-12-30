"""What LMS gets wrong, or does not say, about its HTTP player (a phone/browser as a zone).

* `PhoneClock`: LMS shows what it has *sent*, some 8 seconds more than what is heard, and after a seek
  it also counts everything played before once more. The device opens its stream anew on every
  deliberate change, so what is heard follows from the position jumped to and the time since.
  Going on after a pause starts exactly there, too, instead of behind the seconds already sent.
* `is_cut`: the music was changed on purpose (seek, skip, other album), from any app. The device
  still holds seconds of the old music and has to open its stream anew to hear the change at once.
* `Relays`: one stream per device. LMS deals its audio out to whoever reads, so a left-over
  connection (after a change of network) would swallow parts of the music. For the same reason the old
  stream ends with the cut: the new music waits in LMS until the device has its new stream, however long
  that takes on a slow network.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx

from app.lms.client import LMSClient, LMSError
from app.lms.models import PlayerStatus
from app.services.events import EventBus, LMSEvent
from app.services.stream_pacer import LEAD_S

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
OPENING_S = 10.0  # LMS takes longer to start: show what it says
OWN_SEEK_S = 5.0  # until LMS has reported a seek made here
AHEAD_AT_END_S = 45.0  # with more than this left of a track, it has not ended by itself
ON_THE_WAY_S = 1.5  # passed on, but still in the socket when a connection dies
LONG_LEAD_S = 25.0  # music the device holds against a gap in the mobile network; the app has room for 28 s
TRACK_END_S = 12.0  # LMS itself is 4 (320 kbit/s) to 9 seconds (150) ahead of what it sends
LEAD_SHRINKS = 0.4  # share of the rest of the track: the music never stops flowing, or the device would think it lost
GONE_S = 120.0  # a tunnel is shorter; after that it is paused instead of starting by itself hours later
GONE_CHECK_S = 15.0
CLOCK_SET_MS = 600_000  # an older name than that: the device's clock was put back
PAUSE_TRIES, PAUSE_WAIT_S = 12, 0.2
GRACE_S = 2.0  # the clock may run on so much longer than the device has music


@dataclass(slots=True)
class _Heard:
    base: float  # position at `since`
    since: float
    cut_at: float
    opened: bool = False  # the device has opened a stream since; until then LMS cannot send anything
    opening: bool = True  # LMS has not started the new music yet
    paused: bool = False
    duration: float | None = None
    index: str | None = None  # of the track in the queue

    def at(self, now: float) -> float:
        pos = self.base if self.opening or self.paused or not self.opened else self.base + max(0.0, now - self.since)
        return max(0.0, min(pos, self.duration) if self.duration else pos)


class PhoneClock:
    def __init__(self, lms: LMSClient, relays: Relays | None = None, clock=time.monotonic) -> None:
        self.lms, self.clock = lms, clock
        self.relays = relays or Relays()
        self._heard: dict[str, _Heard] = {}
        self._bus: EventBus | None = None
        self._waiting: dict[str, float] = {}  # since when nobody has taken the music of a playing device
        self._own: dict[str, tuple[float, float]] = {}  # position and time of the last seek made in `opening`

    def _is_own(self, event: LMSEvent) -> bool:
        """A seek made because the device is opening its stream right now. Telling it to do so again would
        send it round in circles."""
        position, at = self._own.get(event.player_id or "", (None, 0.0))
        return (event.kind == "time" and position is not None and self.clock() - at < OWN_SEEK_S
                and _seconds(event.command[1]) == position)

    def adjust(self, player_id: str, status: PlayerStatus) -> None:
        """Put the position right in a status just read from LMS (other players: untouched)."""
        h = self._heard.get(player_id)
        if h is None or status.time is None or status.mode == "stop":
            return
        now = self.clock()
        if not (h.opened and h.opening and now - h.cut_at > OPENING_S):
            status.time = self._position(player_id, h, now)

    def _position(self, player_id: str, h: _Heard, now: float) -> float:
        """A device that is gone hears nothing more: the place in an audiobook must not run on without it."""
        until = self.relays.music_until(player_id)
        return h.at(now if until is None else min(now, until + GRACE_S))

    def lead(self, player_id: str) -> float:
        """How many seconds of music the device may hold. Towards the end of a track only a few: LMS moves on
        to the next one as soon as it has sent the last, and everybody would see (and an audiobook would
        remember) a title that is not heard yet."""
        h = self._heard.get(player_id)
        if h is None or not h.opened or h.opening or h.paused or not h.duration:
            return LEAD_S
        rest = h.since + h.duration - h.base - self.clock()
        return min(LONG_LEAD_S, max(LEAD_S, LEAD_SHRINKS * (rest - TRACK_END_S)))

    def stalled(self, player_id: str, seconds: float) -> None:
        """The device was without music for so long: it hears everything later by that."""
        h, now = self._heard.get(player_id), self.clock()
        if h is None or not h.opened or h.opening or h.paused:
            return
        late = min(seconds, max(0.0, now - h.since))
        h.since += late
        if late > 1 and self._bus:
            self._bus.publish(LMSEvent(player_id, ("phone", "stalled")))  # the position shown has to be read again

    async def insist_on_pause(self, player_id: str) -> None:
        """Called after every pause. Once a track has followed another by itself, LMS takes no pause from its HTTP player any more: it
        waits for word that the new track has begun, which only a real player sends. After a seek it does."""
        if not is_phone(player_id):
            return
        status = await self._status(player_id)
        if status is None or status.mode != "play":
            return
        now, position = self.clock(), round(status.time or 0.0, 2)
        # the device keeps its stream: going on after the pause makes it open a new one anyway
        self._own[player_id] = (position, now)
        h = self._heard[player_id] = _Heard(position, now, now, opened=True, paused=True, duration=status.duration)
        await self.lms.seek(player_id, position)
        taking = asyncio.create_task(self._take(player_id))  # LMS begins only when somebody listens
        try:
            for _ in range(PAUSE_TRIES):
                await asyncio.sleep(PAUSE_WAIT_S)
                await self.lms.request(player_id, ["pause", 1])
                status = await self._status(player_id)
                if status and status.mode != "play":
                    return
            h.paused = False
            log.warning("LMS does not pause %s", player_id)
        finally:
            taking.cancel()

    async def _take(self, player_id: str) -> None:
        with contextlib.suppress(httpx.HTTPError, LMSError):
            upstream = await self.lms.open_player_stream(player_id)
            try:
                async for _ in upstream.aiter_bytes():
                    pass
            finally:
                await upstream.aclose()

    async def pause_gone(self) -> None:
        """LMS goes on "playing" for a device that has left (app closed, no network). Pause it after a
        while, or the music would start by itself whenever the device comes back."""
        now = self.clock()
        playing = {p.playerid for p in (await self.lms.server_status()).players if is_phone(p.playerid) and p.isplaying}
        self._waiting = {p: since for p, since in self._waiting.items() if p in playing}
        for player_id in playing:
            since = self._waiting.setdefault(player_id, now)
            h = self._heard.get(player_id)
            since = max(since, self.relays.last_sent(player_id) or 0.0, h.cut_at if h else 0.0)
            self._waiting[player_id] = since
            if now - since >= GONE_S:
                log.info("%s has not taken any music for %.0f s: paused", player_id, now - since)
                self.relays.end(player_id)
                await self.lms.pause(player_id, True)

    async def watch(self) -> None:
        while True:
            await asyncio.sleep(GONE_CHECK_S)
            try:
                await self.pause_gone()
            except LMSError as exc:
                log.debug("players unknown: %s", exc)

    async def _status(self, player_id: str) -> PlayerStatus | None:
        try:
            return await self.lms.player_status(player_id)
        except LMSError as exc:
            log.debug("status of %s unknown: %s", player_id, exc)
            return None

    def heard(self, player_id: str, stream: int | None, played: float | None) -> float | None:
        """Position from what the device itself says: so many seconds played of the stream it opened as
        `stream`. Nobody else knows what got stuck on the way."""
        if stream is None or played is None:
            return None
        relay = next((r for r in self.relays.recent[player_id] if r.name == stream), None)
        return None if relay is None or relay.began is None else max(0.0, relay.began + played)

    def heard_until(self, player_id: str, stream: int | None, played: float | None) -> None:
        """The device has gone silent there."""
        h, position = self._heard.get(player_id), self.heard(player_id, stream, played)
        if h and position is not None and h.opened and not h.opening and not h.paused:
            h.base = min(position, h.duration) if h.duration else position
            h.since = self.clock()

    async def opening(self, player_id: str, until: float | None, position: float | None = None) -> None:
        """The device is about to get a new stream; the old one has ended. If nobody asked for that it had
        lost the old one (reload, change of network), and with it the seconds LMS had already sent: LMS
        goes on where the device stopped (`position`, if it said so), before it has anyone to send to."""
        h, now = self._heard.get(player_id), self.clock()
        if h is None:
            return
        if h.opened and not h.paused and not h.opening:
            status = await self._status(player_id)
            if status and status.mode == "play" and h.duration:
                heard = position
                if heard is None:
                    heard = h.base if until is None else h.at(min(now, until - ON_THE_WAY_S))
                position = round(min(heard, max(0.0, h.duration - 1)), 2)
                h.base, h.cut_at, h.opening, h.opened = position, now, True, False
                self._own[player_id] = (position, now)
                with contextlib.suppress(LMSError):
                    await self.lms.seek(player_id, position)

    def opened(self, player_id: str) -> None:
        """The device has its new stream: from now on it hears something."""
        if h := self._heard.get(player_id):
            h.since = max(h.since, self.clock() + START_SEEK_S) if not h.opened else h.since
            h.opened = True
            if relay := self.relays.latest(player_id):
                relay.began = h.base

    async def handle_event(self, event: LMSEvent) -> None:
        player_id, cmd, now = event.player_id, event.command, self.clock()
        if not is_phone(player_id) or not cmd:
            return
        h = self._heard.get(player_id)
        if event.kind == "client" and "forget" in cmd:
            self._heard.pop(player_id, None)
        elif is_cut(event):
            if self._is_own(event):
                return
            await self.relays.cut(player_id, event.at)
            for relay in self.relays.recent[player_id]:
                relay.began = None
            target = _seconds(cmd[1]) if event.kind == "time" else 0.0
            if target is None:
                self._heard.pop(player_id, None)
            else:
                self._heard[player_id] = _Heard(target, now, now, opened=self.relays.opened_since(player_id, event.at))
                if self._heard[player_id].opened:
                    self.relays.latest(player_id).began = target
            if self._bus:  # only now: the device answers at once, and `opening` has to know why
                self._bus.publish(LMSEvent(player_id, ("phone", "cut")))
        elif event.kind == "playlist" and len(cmd) > 1 and cmd[1] == "newsong" and h:
            index = cmd[3] if len(cmd) > 3 else None
            if (not h.opening and h.duration and index is not None and index == h.index
                    and h.duration - h.at(now) > AHEAD_AT_END_S):
                return  # LMS says it once more when the device comes back
            h.index = index
            if h.opening:
                h.opening, h.since = False, now + (START_SEEK_S if h.base else START_TRACK_S)
            else:  # the track before ended by itself; its last seconds are still to be heard
                rest = h.duration - h.at(now) if h.duration else MAX_AHEAD_S / 2
                for relay in self.relays.recent[player_id]:
                    relay.began = relay.began - h.duration if relay.began is not None and h.duration else None
                h.base, h.since = 0.0, now + min(max(rest, 0.0), MAX_AHEAD_S)
            if status := await self._status(player_id):
                h.duration = status.duration
        elif event.kind in ("pause", "play", "stop") and h and not h.opening:
            status = await self._status(player_id)
            if status and status.mode == "pause" and not h.paused:
                h.base, h.paused = self._position(player_id, h, now), True
            elif status and status.mode == "play" and h.paused:
                h.paused, h.since = False, now
                if h.duration:  # a radio station has no position to go back to
                    # LMS sends again from there; its `time` event makes the device open a new stream
                    self._own.pop(player_id, None)
                    h.opened, h.opening, h.cut_at = False, True, now
                    with contextlib.suppress(LMSError):
                        await self.lms.seek(player_id, min(h.base, h.duration - 1))

    async def run(self, bus: EventBus) -> None:
        self._bus, queue = bus, bus.subscribe()
        try:
            while True:
                await self.handle_event(await queue.get())
        finally:
            bus.unsubscribe(queue)


class Relay:
    """Passes LMS' stream on until it ends or another connection of the same device takes over."""

    def __init__(self, upstream: httpx.Response, name: int | None = None) -> None:
        self.upstream, self.name = upstream, name  # as the device calls this stream
        self.began: float | None = None  # position in the present track at which it began
        self._ended = asyncio.Event()
        self._closing: asyncio.Task | None = None
        self.opened_at = time.monotonic()
        self.last_sent: float | None = None
        self.until: float | None = None  # the device has music until then

    async def chunks(self) -> AsyncIterator[bytes]:
        source = self.upstream.aiter_bytes()  # LMS sends no content-encoding
        ended = asyncio.ensure_future(self._ended.wait())
        chunk: asyncio.Future | None = None
        try:
            while not self._ended.is_set():
                chunk = asyncio.ensure_future(anext(source, None))
                await asyncio.wait({chunk, ended}, return_when=asyncio.FIRST_COMPLETED)
                if not chunk.done() or (data := chunk.result()) is None:
                    return
                yield data
                self.last_sent = time.monotonic()
        except httpx.HTTPError as exc:
            log.debug("stream from LMS broke off: %r", exc)
        finally:
            ended.cancel()
            if chunk and not chunk.done():
                chunk.cancel()
            self.close()

    def close(self) -> asyncio.Task:
        """End it and let go of LMS. A task of its own: a request that is being cancelled (the device hung
        up) could not wait for that, and LMS would go on holding a connection nobody reads."""
        self._ended.set()
        if self._closing is None:
            self._closing = asyncio.create_task(self._close())
        return self._closing

    async def _close(self) -> None:
        await asyncio.sleep(0)  # a read under way is cancelled first
        with contextlib.suppress(httpx.HTTPError, RuntimeError):
            await self.upstream.aclose()


class Relays:
    def __init__(self) -> None:
        self._active: dict[str, Relay] = {}
        self._last: dict[str, Relay] = {}
        self.turn: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)  # one stream is opened at a time
        self._newest: dict[str, int] = {}
        # the device names the last one it heard something of; those after it may have come to nothing
        self.recent: defaultdict[str, deque[Relay]] = defaultdict(lambda: deque(maxlen=8))

    def outdated(self, player_id: str, name: int | None) -> bool:
        """After a gap in the network, requests arrive that the device has long given up. Names are its time in ms."""
        if name is None:
            return False
        newest = self._newest.get(player_id, 0)
        if 0 < newest - name < CLOCK_SET_MS:
            return True
        self._newest[player_id] = name
        return False

    def latest(self, player_id: str) -> Relay | None:
        return self._last.get(player_id)

    def last_sent(self, player_id: str) -> float | None:
        """When the device last took in music."""
        relay = self._last.get(player_id)
        return relay.last_sent if relay else None

    def music_until(self, player_id: str) -> float | None:
        relay = self._last.get(player_id)
        return relay.until if relay else None

    def opened_since(self, player_id: str, moment: float) -> bool:
        relay = self._active.get(player_id)
        return relay is not None and relay.opened_at > moment

    def add(self, player_id: str, upstream: httpx.Response, name: int | None = None) -> Relay:
        self.end(player_id)  # two requests at the same time: the later one counts
        self._active[player_id] = self._last[player_id] = relay = Relay(upstream, name)
        self.recent[player_id].append(relay)
        return relay

    def end(self, player_id: str) -> asyncio.Task | None:
        relay = self._active.pop(player_id, None)
        return relay.close() if relay else None

    async def cut(self, player_id: str, moment: float) -> None:
        """Other music since `moment`: a stream opened before must not swallow its beginning."""
        if not self.opened_since(player_id, moment) and (closing := self.end(player_id)):
            await closing

    def done(self, player_id: str, relay: Relay) -> None:
        relay.close()
        if self._active.get(player_id) is relay:
            del self._active[player_id]
