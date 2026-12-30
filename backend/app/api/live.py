"""Everything a page follows, in one event stream.

One, because Chrome holds back requests of low priority while several others are open and the connection
seems slow to it, as with Tailscale or a dozing phone: every open event stream counts three times towards a
limit of eight. With the three streams a page used to have, the sound for "this device" (an <audio> element,
low priority) was asked for only after 15 seconds, and covers waited just the same.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.api.phone import PHONE_ID, phone_events
from app.api.players import SSE_HEADERS, status_events, zone_events
from app.deps import LMS, Bus, Zones

router = APIRouter(tags=["live"])
log = logging.getLogger(__name__)


async def merged(sources: list[AsyncIterator[str]]) -> AsyncIterator[str]:
    """What the sources yield, as it comes; ends with the first that ends."""
    out: asyncio.Queue[str | None] = asyncio.Queue(maxsize=20)

    async def pump(source: AsyncIterator[str]) -> None:
        try:
            async for text in source:
                await out.put(text)
        except Exception:
            log.exception("live stream")
        await out.put(None)

    tasks = [asyncio.create_task(pump(s)) for s in sources]
    try:
        while (text := await out.get()) is not None:
            yield text
    finally:
        for task in tasks:
            task.cancel()


@router.get("/api/live")
async def live(
    request: Request, lms: LMS, zones: Zones, bus: Bus,
    all_zones: bool = Query(False, alias="zones", description="`zones`: the zone overview"),
    zone: str | None = Query(None, pattern=r"^[0-9A-Za-z:._\-]{1,64}$", description="`status` of this player"),
    phone: str | None = Query(None, pattern=PHONE_ID, description="`mode` and `cut` for this very device"),
) -> StreamingResponse:
    sources: list[AsyncIterator[str]] = []
    if phone:
        sources.append(phone_events(request, lms, bus, phone))
    if all_zones:
        sources.append(zone_events(request, lms, zones, bus))
    if zone:
        sources.append(status_events(request, lms, zones, bus, zone))
    if not sources:
        raise HTTPException(422, "one of zones, zone, phone is required")
    return StreamingResponse(merged(sources), media_type="text/event-stream", headers=SSE_HEADERS)
