"""Radio & podcasts: browse, search and play the LMS radio/podcast plugins (see app.lms.apps)."""

from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field

from app.deps import PlayerId
from app.lms.apps import AppSources, SourceError
from app.lms.client import LMSError
from app.lms.tidal import TidalUnavailable

router = APIRouter(tags=["radio"])

SOURCE = r"^[a-z][a-z0-9_]{0,31}$"
NODE_MAX = 440


def get_sources(request: Request) -> AppSources:
    return request.app.state.app_sources


Sources = Annotated[AppSources, Depends(get_sources)]


async def _player(request: Request, player_id: str | None) -> str:
    """Browsing needs a player context; the zone's own if given, else the TIDAL fallback."""
    try:
        return await request.app.state.tidal.pick_player(player_id)
    except TidalUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/api/radio/sources")
async def sources(src: Sources) -> list[dict]:
    return await src.sources()


@router.get("/api/radio/{source}/items")
async def items(
    request: Request,
    src: Sources,
    source: str = Path(pattern=SOURCE),
    node: str | None = Query(None, max_length=NODE_MAX),
    search: str | None = Query(None, min_length=1, max_length=200),
    start: int = Query(0, ge=0, le=10000),
    count: int = Query(100, ge=1, le=200),
    player_id: str | None = Query(None, pattern=r"^[0-9A-Za-z:._\-]{1,64}$"),
) -> dict:
    player = await _player(request, player_id)
    try:
        if node is None and search:
            found = await src.search(source, search, player)
        elif node is None:
            found = await src.root(source, player)
        else:
            found = await src.items(source, node, player, search=search, start=start, count=count)
    except SourceError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"items": [i.as_dict() for i in found], "start": start, "more": len(found) >= count}


SERVICE_SEARCH_TIMEOUT_S = 25


@router.get("/api/services")
async def music_services(
    request: Request, src: Sources,
    player_id: str | None = Query(None, pattern=r"^[0-9A-Za-z:._\-]{1,64}$"),
) -> list[dict]:
    """Streaming services besides TIDAL that are installed in Lyrion and logged in (none: nothing to show)."""
    try:
        player = await request.app.state.tidal.pick_player(player_id)
    except TidalUnavailable:
        return []
    return await src.music_services(player)


@router.get("/api/services/{source}/search")
async def service_search(
    request: Request,
    src: Sources,
    source: str = Path(pattern=SOURCE),
    q: str = Query(min_length=1, max_length=200),
    player_id: str | None = Query(None, pattern=r"^[0-9A-Za-z:._\-]{1,64}$"),
) -> dict:
    """Albums, artists, tracks and playlists of one service. Browse and play them with
    /api/radio/{source}/items and /api/players/{id}/radio, like any other Lyrion plugin."""
    player = await _player(request, player_id)
    try:
        found = await asyncio.wait_for(src.music_search(source, q, player), SERVICE_SEARCH_TIMEOUT_S)
    except SourceError as exc:
        return {"status": "error", "detail": str(exc)}
    except TimeoutError:
        return {"status": "timeout", "detail": "Der Dienst hat nicht rechtzeitig geantwortet"}
    except LMSError as exc:
        return {"status": "error", "detail": str(exc)}
    return {"status": "ok", **{kind: [i.as_dict() for i in items] for kind, items in found.items()}}


class RadioPlayBody(BaseModel):
    source: str = Field(pattern=SOURCE)
    node: str = Field(max_length=NODE_MAX)
    cmd: Literal["play", "add", "insert"] = "play"


@router.post("/api/players/{player_id}/radio")
async def play(player_id: PlayerId, body: RadioPlayBody, src: Sources) -> dict:
    try:
        await src.play(body.source, body.node, player_id, body.cmd)
    except SourceError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}
