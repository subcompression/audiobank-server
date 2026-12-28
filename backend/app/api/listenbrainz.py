"""Settings › ListenBrainz: the account that what is heard is reported to. The token only goes in, never out."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr

from app.deps import LMS
from app.lms.client import LMSClient, LMSError
from app.providers.base import ProviderError
from app.services.scrobbler import InvalidTokenError

router = APIRouter(prefix="/api/listenbrainz", tags=["listenbrainz"])


class Token(BaseModel):
    token: SecretStr = Field(min_length=8, max_length=200)


class Switch(BaseModel):
    enabled: bool


class PlayerSwitch(Switch):
    id: str = Field(min_length=1, max_length=64)


async def _view(request: Request, lms: LMSClient) -> dict:
    try:
        players = (await lms.server_status()).players
    except LMSError:
        players = []
    return request.app.state.scrobbler.view(players)


def _connected(request: Request):
    scrobbler = request.app.state.scrobbler
    if scrobbler.token is None:
        raise HTTPException(409, "Es ist kein ListenBrainz-Konto verbunden.")
    return scrobbler


@router.get("")
async def settings(request: Request, lms: LMS) -> dict:
    return await _view(request, lms)


@router.put("/token")
async def connect(body: Token, request: Request, lms: LMS) -> dict:
    token = body.token.get_secret_value().strip()
    if not token.isascii() or not token.isprintable():
        raise HTTPException(400, "Diesen Token kennt ListenBrainz nicht.")
    try:
        await request.app.state.scrobbler.connect(token)
    except InvalidTokenError as exc:
        raise HTTPException(400, "Diesen Token kennt ListenBrainz nicht.") from exc
    except ProviderError as exc:
        raise HTTPException(502, "ListenBrainz ist gerade nicht erreichbar.") from exc
    return await _view(request, lms)


@router.delete("/token")
async def disconnect(request: Request, lms: LMS) -> dict:
    request.app.state.scrobbler.disconnect()
    return await _view(request, lms)


@router.put("")
async def switch(body: Switch, request: Request, lms: LMS) -> dict:
    _connected(request).set_enabled(body.enabled)
    return await _view(request, lms)


@router.put("/players")
async def switch_player(body: PlayerSwitch, request: Request, lms: LMS) -> dict:
    _connected(request).set_player(body.id, body.enabled)
    return await _view(request, lms)
