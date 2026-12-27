"""General settings page: what Lyrion is and has, a few of its library prefs, and a rescan.

Only the prefs listed in LIBRARY_PREFS can be written – all on/off switches of how Lyrion
builds its library. Changes to them take effect after the next rescan."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.config import APP_VERSION, LICENSE, Settings
from app.deps import LMS, SettingsDep
from app.lms.client import LMSClient, LMSError

router = APIRouter(prefix="/api/settings", tags=["settings"])

SERVER = ""  # a request to the server itself, not to a player
LIBRARY_PREFS = (
    "groupdiscs",  # multi-disc albums as one album
    "variousArtistAutoIdentification",  # recognise compilations
    "composerInArtists",
    "conductorInArtists",
    "bandInArtists",
    "searchSubString",  # find words inside words
)
TOTALS = ("albums", "artists", "songs", "genres")


class LyrionInfo(BaseModel):
    app_version: str
    license: str = LICENSE
    source_url: str
    version: str | None = None
    connected: bool = True
    albums: int | None = None
    artists: int | None = None
    songs: int | None = None
    genres: int | None = None
    hours: int | None = None
    lastscan: int | None = None
    rescan_running: bool = False
    media_dirs: list[str] = []
    prefs: dict[str, bool] = {}


class PrefsBody(BaseModel):
    prefs: dict[str, bool]


async def _pref(lms: LMSClient, name: str):
    return (await lms.request(SERVER, ["pref", name, "?"])).get("_p2")


async def _total(lms: LMSClient, what: str) -> int | None:
    try:
        return int((await lms.request(SERVER, ["info", "total", what, "?"])).get(f"_{what}"))
    except (LMSError, TypeError, ValueError):
        return None


async def _info(lms: LMSClient, settings: Settings) -> LyrionInfo:
    try:
        status = await lms.server_status()
    except LMSError:
        return LyrionInfo(app_version=APP_VERSION, source_url=settings.source_url, connected=False)
    totals, prefs, dirs, raw = await asyncio.gather(
        asyncio.gather(*(_total(lms, t) for t in TOTALS)),
        asyncio.gather(*(_pref(lms, p) for p in LIBRARY_PREFS)),
        _pref(lms, "mediadirs"),
        lms.request(SERVER, ["serverstatus", 0, 0]),
    )
    duration = str(raw.get("info total duration") or "0").replace(",", ".")
    try:
        hours = round(float(duration) / 3600)
    except ValueError:
        hours = None
    return LyrionInfo(
        app_version=APP_VERSION, source_url=settings.source_url, version=status.version,
        **dict(zip(TOTALS, totals, strict=True)), hours=hours,
        lastscan=status.lastscan, rescan_running=status.rescan,
        media_dirs=[d for d in (dirs if isinstance(dirs, list) else [dirs]) if d],
        prefs={name: str(value) == "1" for name, value in zip(LIBRARY_PREFS, prefs, strict=True)},
    )


@router.get("/lyrion", response_model=LyrionInfo)
async def lyrion_info(lms: LMS, settings: SettingsDep) -> LyrionInfo:
    return await _info(lms, settings)


@router.patch("/lyrion", response_model=LyrionInfo)
async def lyrion_prefs(body: PrefsBody, lms: LMS, settings: SettingsDep) -> LyrionInfo:
    unknown = set(body.prefs) - set(LIBRARY_PREFS)
    if unknown:
        raise HTTPException(422, f"Nicht änderbar: {', '.join(sorted(unknown))}")
    for name, on in body.prefs.items():
        await lms.request(SERVER, ["pref", name, 1 if on else 0])
    return await _info(lms, settings)


@router.post("/lyrion/rescan")
async def lyrion_rescan(lms: LMS) -> dict:
    """Read new and changed files (not a full rebuild). Nothing happens while a scan runs."""
    if (await lms.server_status()).rescan:
        return {"ok": True, "started": False}
    await lms.request(SERVER, ["rescan"])
    return {"ok": True, "started": True}
