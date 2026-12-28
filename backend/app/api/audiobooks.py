"""Audiobooks: the list with progress, one book, playing it, and which albums count as one."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, Field

from app.api.offline import cache_dir, ffmpeg_path
from app.deps import PlayerId, SettingsDep
from app.services.audiobook_files import AudiobookFiles, can_keep, phone_id
from app.services.audiobooks import AudiobookService, Book

router = APIRouter(tags=["audiobooks"])


def get_audiobooks(request: Request) -> AudiobookService:
    return request.app.state.audiobooks


Audiobooks = Annotated[AudiobookService, Depends(get_audiobooks)]
BookId = Annotated[str, Path(pattern=r"^[0-9a-f]{16}$")]


async def _book(service: AudiobookService, book_id: str) -> Book:
    book = (await service.index()).books.get(book_id)
    if book is None:
        raise HTTPException(404, "Dieses Hörbuch gibt es nicht mehr")
    return book


@router.get("/api/audiobooks")
async def audiobooks(service: Audiobooks) -> list[dict]:
    """The ones begun first (last heard on top), then new ones by title, finished ones at the end."""
    places = await service.places()
    books = [service.summary(b, places.get(b.key)) for b in (await service.index()).books.values()]
    books.sort(key=lambda b: b["title"].casefold())
    books.sort(key=lambda b: b["listened_at"] or "", reverse=True)
    return sorted(books, key=lambda b: (b["finished"], b["listened_at"] is None))


@router.get("/api/audiobooks/album/{lms_album_id}")
async def book_of_album(lms_album_id: int, service: Audiobooks) -> dict:
    book = (await service.index()).by_album.get(lms_album_id)
    return {"id": book.id if book else None}


class MarkBody(BaseModel):
    audiobook: bool


@router.put("/api/audiobooks/album/{lms_album_id}")
async def mark_album(lms_album_id: int, body: MarkBody, service: Audiobooks) -> dict:
    """Treat an album (with all its CDs) as an audiobook, or as music. The files stay as they are."""
    try:
        book = await service.mark(lms_album_id, body.audiobook)
    except LookupError as exc:
        raise HTTPException(404, "Dieses Album gibt es nicht mehr") from exc
    return {"id": book.id if book else None}


@router.get("/api/audiobooks/{book_id}")
async def audiobook(book_id: BookId, service: Audiobooks) -> dict:
    book = await _book(service, book_id)
    return service.summary(book, (await service.places()).get(book.key)) | {
        "phone_id": phone_id(book) if can_keep(book) else None,
        "tracks": [
            {"id": t.id, "title": t.title, "disc": disc, "tracknum": t.tracknum, "duration": t.duration}
            for t, disc in zip(book.tracks, book.discs, strict=True)
        ],
    }


class StateBody(BaseModel):
    finished: bool


@router.post("/api/audiobooks/{book_id}/state")
async def set_state(book_id: BookId, body: StateBody, service: Audiobooks) -> dict:
    await service.set_finished(await _book(service, book_id), body.finished)
    return {"ok": True}


@router.post("/api/audiobooks/{book_id}/phone")
async def for_phone(request: Request, book_id: BookId, service: Audiobooks, settings: SettingsDep) -> dict:
    """Make the book's file for the Android app. Asked again and again until it is ready; then the
    answer says what the app has to know about the book."""
    book = await _book(service, book_id)
    if not can_keep(book):
        raise HTTPException(422, "Hörbücher aus dem Streaming lassen sich nicht aufs Handy laden")
    ffmpeg = ffmpeg_path(settings)
    if ffmpeg is None:
        raise HTTPException(503, "Dem Server fehlt ffmpeg, um das Hörbuch vorzubereiten")
    files: AudiobookFiles = request.app.state.audiobook_files
    job = files.prepare(book, cache_dir(settings), ffmpeg)
    if job is not None:
        if job.error:
            raise HTTPException(502, job.error)
        return {"ready": False, "done": job.done, "total": job.total}
    elapsed, finished = await service.sync_place(book, None)
    return {"ready": True, "episode": {
        "id": phone_id(book), "title": book.title, "feed": book.author or "", "duration": round(book.duration),
        "position": elapsed, "played": finished, "chapters": files.chapters(book, cache_dir(settings))}}


class PlayBody(BaseModel):
    id: str = Field(pattern=r"^[0-9a-f]{16}$")
    index: int | None = Field(None, ge=0, description="start at this track; without it the book goes on where it was left")


@router.post("/api/players/{player_id}/audiobook")
async def play_audiobook(player_id: PlayerId, body: PlayBody, service: Audiobooks) -> dict:
    book = await _book(service, body.id)
    if body.index is not None and body.index >= len(book.tracks):
        raise HTTPException(404, "Diesen Titel gibt es nicht")
    index, seconds = await service.play(player_id, book, body.index)
    return {"ok": True, "track_index": index, "position_s": seconds}
