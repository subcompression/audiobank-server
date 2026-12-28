"""Albums for offline listening on the phone.

The app asks for an album's manifest, then fetches every track and keeps it on the device.
Two qualities:
  - original: the file as it is in the library (FLAC, MP3, …), relayed from LMS' /music/<id>/download
  - compact:  lossless files transcoded to Opus (~192 kbit/s, about a fifth of FLAC) with ffmpeg;
              lossy files (MP3, AAC, …) are sent as they are – transcoding them again only loses quality.
Only files from the local library: streamed (TIDAL) tracks cannot be kept offline.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import time
from pathlib import Path
from typing import Literal

import anyio
from fastapi import APIRouter, HTTPException, Query
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from app.config import Settings
from app.deps import LMS, SettingsDep
from app.lms.models import Track

router = APIRouter(prefix="/api/offline", tags=["offline"])
log = logging.getLogger(__name__)

LOSSLESS = {"flc", "flac", "alc", "alac", "wav", "aif", "aiff", "wvp", "ape"}
OPUS_BITRATE = "192k"
CACHE_MAX_AGE_S = 6 * 3600
_locks: dict[int, asyncio.Lock] = {}


class OfflineTrack(BaseModel):
    id: int
    title: str
    artist: str | None
    tracknum: int | None
    disc: int | None
    duration: float | None
    type: str | None
    lossless: bool


class OfflineAlbum(BaseModel):
    album_id: int
    title: str
    artist: str | None
    year: int | None
    coverid: str | None
    compact_available: bool
    tracks: list[OfflineTrack]


def ffmpeg_path(settings: Settings) -> str | None:
    return settings.ffmpeg_path or shutil.which("ffmpeg")


def _local(t: Track) -> bool:
    return not t.remote and (t.url or "").startswith("file:") and str(t.id or "").lstrip("-").isdigit()


def _is_lossless(t: Track) -> bool:
    return (t.type or "").lower() in LOSSLESS


@router.get("/albums/{album_id}")
async def album_manifest(album_id: int, lms: LMS, settings: SettingsDep) -> OfflineAlbum:
    tracks = [t for t in await lms.album_tracks(album_id) if _local(t)]
    if not tracks:
        raise HTTPException(404, "Dieses Album hat keine lokalen Dateien – Streams lassen sich nicht offline speichern")
    first = tracks[0]
    return OfflineAlbum(
        album_id=album_id,
        title=first.album or "",
        artist=first.albumartist or first.artist,
        year=first.year,
        coverid=first.coverid,
        compact_available=ffmpeg_path(settings) is not None,
        tracks=[
            OfflineTrack(
                id=int(t.id), title=t.title or "", artist=t.artist, tracknum=t.tracknum, disc=t.disc,
                duration=t.duration, type=t.type, lossless=_is_lossless(t),
            )
            for t in tracks  # type: ignore[arg-type]
        ],
    )


@router.get("/tracks/{track_id}")
async def track_file(
    lms: LMS,
    settings: SettingsDep,
    track_id: int = PathParam(ge=1),
    quality: Literal["compact", "original"] = Query("compact"),
):
    track = await lms.track(track_id)
    if track is None or not _local(track):
        raise HTTPException(404, "Kein lokaler Titel")
    ffmpeg = ffmpeg_path(settings)
    if quality == "compact" and _is_lossless(track) and ffmpeg:
        path = await _compact(lms, settings, ffmpeg, track_id)
        return FileResponse(path, media_type="audio/ogg", headers={"X-Crate-Quality": "compact"})
    return await _relay_original(lms, track_id)


async def _relay_original(lms: LMS, track_id: int) -> StreamingResponse:
    upstream = await lms.open_download(track_id)
    headers = {"X-Crate-Quality": "original"}
    if length := upstream.headers.get("content-length"):
        headers["Content-Length"] = length

    async def body():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(body(), media_type=upstream.headers.get("content-type", "application/octet-stream"),
                             headers=headers)


def cache_dir(settings: Settings) -> Path:
    d = Path(settings.data_dir) / "offline-cache"
    d.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for f in d.iterdir():  # transcodes are only needed while the phone downloads
        if f.is_file() and now - f.stat().st_mtime > CACHE_MAX_AGE_S:
            f.unlink(missing_ok=True)
    return d


async def _compact(lms: LMS, settings: Settings, ffmpeg: str, track_id: int) -> Path:
    lock = _locks.setdefault(track_id, asyncio.Lock())
    async with lock:
        cache = cache_dir(settings)
        out = cache / f"{track_id}.opus"
        if out.exists():
            return out
        src = cache / f"{track_id}.src"
        upstream = await lms.open_download(track_id)
        try:
            async with await anyio.open_file(src, "wb") as f:
                async for chunk in upstream.aiter_bytes():
                    await f.write(chunk)
        finally:
            await upstream.aclose()
        try:
            await anyio.to_thread.run_sync(transcode, ffmpeg, src, out)
        finally:
            src.unlink(missing_ok=True)
        return out


def transcode(ffmpeg: str, src: Path, out: Path) -> None:
    """Lossless file -> Opus in Ogg, tags and cover left out (the app has them from the manifest)."""
    tmp = out.with_suffix(".part")
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
           "-map", "0:a:0", "-map_metadata", "-1", "-c:a", "libopus", "-b:a", OPUS_BITRATE,
           "-vbr", "on", "-f", "ogg", str(tmp)]
    result = subprocess.run(cmd, capture_output=True, timeout=600, check=False)
    if result.returncode != 0:
        tmp.unlink(missing_ok=True)
        log.warning("ffmpeg failed for %s: %s", src.name, result.stderr.decode(errors="replace")[-500:])
        raise HTTPException(502, "Umwandeln fehlgeschlagen")
    tmp.replace(out)
