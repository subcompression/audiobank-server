"""This device as a zone: the app's <audio> element plays LMS' HTTP player stream.

The phone opens /api/phone/{id}/stream; the backend relays LMS' /stream.mp3?player=<id>, which makes
LMS register a player with that id (model "http"). From then on it is a zone like any other:
queue, TIDAL, transport – only volume stays on the phone, and it cannot be synced with other zones.
Ids are locally administered MAC addresses (02:4c:4e:xx:xx:xx), generated once per device.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Callable

from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.responses import StreamingResponse

from app.deps import LMS, Bus
from app.lms.client import LMSClient, LMSError
from app.services.events import EventBus, LMSEvent
from app.services.phone_player import PhoneClock, Relays, is_phone
from app.services.stream_pacer import paced

router = APIRouter(tags=["phone"])
log = logging.getLogger(__name__)

PHONE_ID = r"^02:4c:4e(:[0-9a-f]{2}){3}$"
FORGET_WAIT_STEPS = 8  # × 0.5 s
POLL_S = 1.0  # without LMS' event line
KEEP_ALIVE_S = 15.0
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
MODE_EVENTS = {"play", "pause", "stop", "playlist", "time", "client", "power", "listener", "phone"}

__all__ = ["PHONE_ID", "is_phone", "router"]


@router.get("/api/phone/{player_id}/stream")
async def phone_stream(
    request: Request,
    lms: LMS,
    bus: Bus,
    player_id: str = Path(pattern=PHONE_ID),
    name: str = Query("Handy", min_length=1, max_length=40),
    t: int | None = Query(None, description="the device's time in ms; also the name of this stream"),
    after: int | None = Query(None, description="`t` of the stream it had before"),
    played: float | None = Query(None, ge=0, description="seconds heard of that one"),
) -> StreamingResponse:
    relays: Relays = request.app.state.phone_relays
    clock: PhoneClock = request.app.state.phone_clock
    if relays.outdated(player_id, t):
        raise HTTPException(409, "The device has asked for a newer stream")
    async with relays.turn[player_id]:
        if relays.outdated(player_id, t):
            raise HTTPException(409, "The device has asked for a newer stream")
        until, position = relays.music_until(player_id), clock.heard(player_id, after, played)
        if closing := relays.end(player_id):
            await closing
        await clock.opening(player_id, until, position)
        relay = relays.add(player_id, await lms.open_player_stream(player_id), t)
        clock.opened(player_id)
    bus.publish(LMSEvent(player_id, ("phone", "opened")))  # the position runs from now on

    async def rename() -> None:
        # LMS names HTTP players "<user agent> from <id>" – give it the name chosen in the app
        await asyncio.sleep(1.0)
        with contextlib.suppress(LMSError):
            await lms.request(player_id, ["name", name])

    rename_task = asyncio.create_task(rename())

    def done() -> None:
        rename_task.cancel()
        relays.done(player_id, relay)

    def passed_on(until: float, stalled: float) -> None:
        relay.until = until
        if stalled:
            clock.stalled(player_id, stalled)

    return _RelayResponse(
        # LMS would send minutes ahead and move on to the next track long before it is heard
        paced(relay.chunks(), lambda: clock.lead(player_id), passed_on=passed_on), done, media_type=relay.upstream.headers.get("content-type", "audio/mpeg"),
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


class _RelayResponse(StreamingResponse):
    """Calls `done` in any case, also when the device hung up before the first byte."""

    def __init__(self, content, done: Callable[[], None], **kwargs) -> None:
        super().__init__(content, **kwargs)
        self._done = done

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._done()


async def phone_events(request: Request, lms: LMSClient, bus: EventBus, player_id: str) -> AsyncIterator[str]:
    """For the device itself: `mode` when LMS plays/pauses/stops it, `cut` when the music was changed
    on purpose and the device should open its stream anew instead of playing out its buffer."""
    queue = bus.subscribe()
    last: str | None = None
    try:
        while not await request.is_disconnected():
            with contextlib.suppress(LMSError):
                mode = (await lms.player_status(player_id)).mode
                if mode != last:
                    yield f"event: mode\ndata: {json.dumps({'mode': mode})}\n\n"
                    last = mode
            try:
                async with asyncio.timeout(KEEP_ALIVE_S if bus.connected else POLL_S):
                    while True:
                        event = await queue.get()
                        if event.player_id in (player_id, None) and event.kind in MODE_EVENTS:
                            break
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if event.player_id == player_id and event.command == ("phone", "cut"):
                yield "event: cut\ndata: {}\n\n"
    finally:
        bus.unsubscribe(queue)


@router.get("/api/phone/{player_id}/events")
async def phone_event_stream(request: Request, lms: LMS, bus: Bus, player_id: str = Path(pattern=PHONE_ID)) -> StreamingResponse:
    """Used by the Android app; the page has everything in one stream, see api/live.py."""
    return StreamingResponse(phone_events(request, lms, bus, player_id), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/api/phone/{player_id}/forget")
async def phone_forget(lms: LMS, player_id: str = Path(pattern=PHONE_ID)) -> dict:
    """Switched off in the app: stop and remove the zone from LMS.
    LMS ignores `forget` while the stream is still open, so wait (briefly) until it noticed the disconnect."""
    with contextlib.suppress(LMSError):
        await lms.request(player_id, ["stop"])
        for _ in range(FORGET_WAIT_STEPS):
            res = await lms.request(player_id, ["connected", "?"])
            if str(res.get("_connected", "0")) == "0":
                break
            await asyncio.sleep(0.5)
        await lms.request(player_id, ["client", "forget"])
    return {"ok": True}
