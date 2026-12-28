"""Audiobooks for the phone: a whole book as one file.

The Android app (since 1.1) keeps podcast episodes, plays them without a server and tells later where
it stopped. A book is handed to it as such an episode: one file with a chapter per track, under a
number beyond all real episodes (`phone_id`). Its place is counted in seconds from the book's start.

The tracks are decoded one after the other into a single AAC encoder, whatever format they have; an
.m4a file has an exact seek table, unlike long MP3s. Lyrion's track lengths say where a chapter starts,
so tracks that decode a little shorter are filled up with silence instead of shifting the rest.

A book that is one AAC file already (Audible and the like) is only repacked. Chapters inside the files
are noted next to the result (.json).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import anyio

from app.lms.client import LMSClient, LMSError
from app.services.audiobooks import Book, bare_title

log = logging.getLogger(__name__)

FIRST_PHONE_ID = 10**12  # exact in JavaScript, far above the ids of podcast episodes
RATE = 44100
FRAME = 4  # bytes: 16 bit, stereo
BITRATE = "128k"
MAX_FILL_S = 1  # more than this is a wrong length in Lyrion, not a rounding difference
CHUNK = 1 << 16


def phone_id(book: Book) -> int:
    return FIRST_PHONE_ID + int(book.id[:9], 16)


def can_keep(book: Book) -> bool:
    """Files only: streams cannot be kept."""
    return all(not t.remote and (t.url or "").startswith("file:") for t in book.tracks)


def chapters(book: Book, inside: dict[int, list[dict]] | None = None) -> list[dict]:
    """One per track, or those `inside` a track (by its index)."""
    several = len(set(book.discs)) > 1
    out = []
    for i, (t, disc) in enumerate(zip(book.tracks, book.discs, strict=True)):
        start = book.before(i)
        if own := (inside or {}).get(i):
            out += [{"start": int(start + c["start"]), "title": c["title"]} for c in own]
            continue
        # files that all carry the book's name say nothing
        named = t.title and bare_title(t.title) != bare_title(book.title)
        out.append({"start": int(start), "title": (f"CD {disc} · " if several else "")
                    + (t.title if named else f"Titel {t.tracknum or i + 1}")})
    return out if len(out) > 1 else []


def _probe(ffmpeg: str, src: Path) -> tuple[str, list[dict]]:
    """Codec and chapters of a file; nothing if ffprobe is missing or does not understand it."""
    try:
        found = json.loads(subprocess.run(
            [str(Path(ffmpeg).with_name("ffprobe")), "-v", "error", "-select_streams", "a:0", "-show_entries",
             "stream=codec_name:chapter=start_time:chapter_tags=title", "-of", "json", str(src)],
            capture_output=True, timeout=60, check=True).stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return "", []
    inside = [{"start": max(0.0, float(c["start_time"])), "title": (c.get("tags") or {}).get("title") or f"Kapitel {n}"}
              for n, c in enumerate(found.get("chapters") or [], start=1)]
    return next((s.get("codec_name") or "" for s in found.get("streams") or []), ""), inside if len(inside) > 1 else []


def _repack(ffmpeg: str, src: Path, out: Path) -> None:
    subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-map", "0:a:0",
                    "-map_metadata", "-1", "-map_chapters", "-1", "-c:a", "copy", "-movflags", "+faststart",
                    "-f", "mp4", str(out)], check=True, capture_output=True, timeout=1800)


def _start_encoder(ffmpeg: str, out: Path) -> subprocess.Popen:
    return subprocess.Popen(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "s16le", "-ar", str(RATE), "-ac", "2", "-i", "-",
         "-c:a", "aac", "-aac_coder", "fast", "-b:a", BITRATE, "-movflags", "+faststart", "-f", "mp4", str(out)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _add_track(ffmpeg: str, src: Path, encoder: subprocess.Popen, written: int, until_s: float,
               heard: Callable[[int], None]) -> int:
    """Decode one track into the encoder; returns the bytes written so far, filled up to `until_s`."""
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(src), "-map", "0:a:0",
           "-f", "s16le", "-ar", str(RATE), "-ac", "2", "-"]
    before = written
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as decoder:
        try:
            while data := decoder.stdout.read(CHUNK):
                encoder.stdin.write(data)
                written += len(data)
                heard(written // FRAME // RATE)
        except BaseException:
            decoder.kill()
            raise
    if decoder.returncode or written == before:
        raise OSError(f"{src.name} cannot be decoded")
    missing = int(until_s * RATE) * FRAME - written
    if 0 < missing <= MAX_FILL_S * RATE * FRAME:
        encoder.stdin.write(bytes(missing))
        written += missing
    return written


def _finish(encoder: subprocess.Popen) -> None:
    encoder.stdin.close()
    if encoder.wait(timeout=600):
        raise OSError("the encoder failed")


@dataclass
class Job:
    task: asyncio.Task
    total: int  # seconds
    done: int = 0
    error: str | None = None


class AudiobookFiles:
    """Makes the files, one book at a time, and keeps them in `folder` until its owner clears it."""

    def __init__(self, lms: LMSClient) -> None:
        self.lms = lms
        self.jobs: dict[str, Job] = {}  # by book id
        self._one = asyncio.Lock()

    async def aclose(self) -> None:
        tasks = [j.task for j in self.jobs.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    @staticmethod
    def path(book: Book, folder: Path) -> Path:
        """Another name when the book's tracks changed."""
        tracks = "\n".join(f"{t.url} {t.duration}" for t in book.tracks)
        return folder / f"book-{book.id}-{hashlib.sha1(tracks.encode()).hexdigest()[:8]}.m4a"

    @classmethod
    def chapters(cls, book: Book, folder: Path) -> list[dict]:
        try:
            return json.loads(cls.path(book, folder).with_suffix(".json").read_text())
        except (OSError, ValueError):
            return chapters(book)

    def prepare(self, book: Book, folder: Path, ffmpeg: str) -> Job | None:
        """Start making the file, or say how far it is; None once it is there. An error is told once."""
        job = self.jobs.get(book.id)
        if job is not None and not job.task.done():
            return job
        self.jobs.pop(book.id, None)
        if all(self.path(book, folder).with_suffix(s).exists() for s in (".m4a", ".json")):
            return None
        if job is None or job.error is None:
            job = Job(None, round(book.duration))  # type: ignore[arg-type]
            job.task = asyncio.create_task(self._run(job, book, self.path(book, folder), ffmpeg))
            self.jobs[book.id] = job
        return job

    async def _run(self, job: Job, book: Book, out: Path, ffmpeg: str) -> None:
        try:
            async with self._one:
                await self._make(job, book, out, ffmpeg)
        except (LMSError, OSError, subprocess.SubprocessError) as exc:
            log.warning("audiobook %s for the phone failed after %d s: %s", book.title, job.done, exc)
            job.error = "Das Hörbuch ließ sich nicht vorbereiten."

    async def _make(self, job: Job, book: Book, out: Path, ffmpeg: str) -> None:
        part, src = out.with_suffix(".part"), out.with_suffix(".src")
        encoder: subprocess.Popen | None = None
        inside: dict[int, list[dict]] = {}

        def heard(seconds: int) -> None:
            job.done = min(seconds, job.total)

        try:
            written = 0
            for i, track in enumerate(book.tracks):
                await self._fetch(int(track.id), src)  # type: ignore[arg-type]
                codec, inside[i] = await anyio.to_thread.run_sync(_probe, ffmpeg, src)
                if codec == "aac" and len(book.tracks) == 1:
                    await anyio.to_thread.run_sync(_repack, ffmpeg, src, part, abandon_on_cancel=True)
                    break
                encoder = encoder or await anyio.to_thread.run_sync(_start_encoder, ffmpeg, part)
                written = await anyio.to_thread.run_sync(
                    _add_track, ffmpeg, src, encoder, written, book.before(i + 1), heard, abandon_on_cancel=True)
            if encoder:
                await anyio.to_thread.run_sync(_finish, encoder, abandon_on_cancel=True)
            out.with_suffix(".json").write_text(json.dumps(chapters(book, inside)))
            part.replace(out)
        finally:
            if encoder and encoder.poll() is None:
                encoder.kill()
                encoder.wait()
            src.unlink(missing_ok=True)
            part.unlink(missing_ok=True)

    async def _fetch(self, track_id: int, to: Path) -> None:
        upstream = await self.lms.open_download(track_id)
        try:
            async with await anyio.open_file(to, "wb") as f:
                async for chunk in upstream.aiter_bytes():
                    await f.write(chunk)
        except Exception as exc:  # the connection broke halfway
            raise LMSError(str(exc)) from exc
        finally:
            await upstream.aclose()
