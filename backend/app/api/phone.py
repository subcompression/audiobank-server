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

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import StreamingResponse

from app.deps import LMS, Bus
from app.lms.client import LMSError
from app.services.phone_player import Relays, is_cut, is_phone
from app.services.stream_pacer import paced

router = APIRouter(tags=["phone"])
log = logging.getLogger(__name__)

PHONE_ID = r"^02:4c:4e(:[0-9a-f]{2}){3}$"
FORGET_WAIT_STEPS = 8  # × 0.5 s
POLL_S = 1.0  # without LMS' event line
KEEP_ALIVE_S = 15.0
MODE_EVENTS = {"play", "pause", "stop", "playlist", "time", "client", "power", "listener"}

__all__ = ["PHONE_ID", "is_phone", "router"]


@router.get("/api/phone/{player_id}/stream")
async def phone_stream(
    request: Request,
    lms: LMS,
    player_id: str = Path(pattern=PHONE_ID),
    name: str = Query("Handy", min_length=1, max_length=40),
) -> StreamingResponse:
    relays: Relays = request.app.state.phone_relays
    upstream = await lms.open_player_stream(player_id)
    last_sent = relays.last_sent(player_id)
    relay = await relays.replace(player_id, upstream)

    async def rename() -> None:
        # LMS names HTTP players "<user agent> from <id>" – give it the name chosen in the app
        await asyncio.sleep(1.0)
        with contextlib.suppress(LMSError):
            await lms.request(player_id, ["name", name])

    rename_task = asyncio.create_task(rename())
    clock_task = asyncio.create_task(request.app.state.phone_clock.opened(player_id, last_sent))

    async def body():
        try:
            # LMS would send minutes ahead; real time + a few seconds keeps pause/skip immediate
            async for chunk in paced(relay.chunks()):
                yield chunk
        finally:
            rename_task.cancel()
            clock_task.cancel()
            relays.done(player_id, relay)
            await upstream.aclose()

    return StreamingResponse(
        body(), media_type=upstream.headers.get("content-type", "audio/mpeg"),
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/api/phone/{player_id}/events")
async def phone_events(request: Request, lms: LMS, bus: Bus, player_id: str = Path(pattern=PHONE_ID)) -> StreamingResponse:
    """For the device itself: `mode` when LMS plays/pauses/stops it, `cut` when the music was changed
    on purpose and the device should open its stream anew instead of playing out its buffer."""

    async def gen():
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
                if event.player_id == player_id and is_cut(event):
                    yield "event: cut\ndata: {}\n\n"
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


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
