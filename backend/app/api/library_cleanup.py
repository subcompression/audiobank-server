"""Settings > Bibliothek > Aufräumen: artists that are no longer in the library, and problems in the music
folder. The music files are never changed."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.db.models import Album, AlbumArtist, Artist
from app.deps import LMS, Groups, LibrarySyncDep, SettingsDep
from app.services.artist_groups import artist_key
from app.services.library_problems import scan_files, similar_names

router = APIRouter(prefix="/api/settings", tags=["settings"])

SUSPICIOUS_SHARE = 0.1  # of the owned artists
SUSPICIOUS_MIN = 20


class CleanupBody(BaseModel):
    artist_ids: list[int] = Field(max_length=5000)


@router.post("/cleanup/check")
async def cleanup_check(request: Request, lms: LMS, sync: LibrarySyncDep) -> dict:
    """What a cleanup would remove. Reads Lyrion's current library first (POST: that updates the database)."""
    if (await lms.server_status()).rescan:
        raise HTTPException(409, "Die Bibliothek wird gerade eingelesen. Bitte danach noch einmal prüfen.")
    if (await sync.sync()).get("reason") == "library empty":
        raise HTTPException(409, "Lyrion zeigt gerade keine Musik. Bitte prüfe, ob die Musikplatte angeschlossen ist.")
    stale = await sync.stale_artists()
    async with request.app.state.db_sessionmaker() as session:
        owned = await session.scalar(select(func.count(Artist.id)).where(Artist.in_library.is_(True))) or 0
    return {
        "stale": [{"id": a.id, "name": a.name, "albums": a.albums} for a in stale],
        "suspicious": len(stale) >= SUSPICIOUS_MIN and len(stale) > owned * SUSPICIOUS_SHARE,
    }


@router.post("/cleanup")
async def cleanup(body: CleanupBody, lms: LMS, sync: LibrarySyncDep) -> dict:
    """Removes the artists the listener was shown, except those that are back by now."""
    if (await lms.server_status()).rescan:
        raise HTTPException(409, "Die Bibliothek wird gerade eingelesen. Bitte danach noch einmal prüfen.")
    return {"removed": await sync.forget_artists(set(body.artist_ids))}


@router.get("/problems")
async def problems(request: Request, settings: SettingsDep, artist_groups: Groups) -> dict:
    root = Path(settings.music_path) if settings.music_path else None
    files = await asyncio.to_thread(scan_files, root) if root else None
    groups = await artist_groups.all(fresh=True)
    async with request.app.state.db_sessionmaker() as session:
        mbids = dict((await session.execute(select(Artist.id, Artist.mbid).where(Artist.mbid.is_not(None)))).all())
        titles: dict[int, list[str]] = {}  # per artist row
        for artist_id, title in (await session.execute(
            select(AlbumArtist.artist_id, Album.title).join(Album, Album.id == AlbumArtist.album_id)
            .where(Album.in_library.is_(True)).order_by(Album.title)
        )).all():
            titles.setdefault(artist_id, []).append(title)
    similar = similar_names(groups, {g.main.id: artist_key(g.main.artist) for g in groups}, mbids)

    def folders(found: dict[str, list[str]]) -> list[dict]:
        return [{"folder": f, "files": names} for f, names in sorted(found.items(), key=lambda i: i[0].casefold())]

    def albums(rows: list[int]) -> list[str]:
        return list(dict.fromkeys(t for r in rows for t in titles.get(r, [])))  # files and TIDAL: named once

    return {
        "files_checked": files is not None,
        "unfinished": folders(files.unfinished) if files else [],
        "empty_files": folders(files.empty_files) if files else [],
        "empty_folders": files.empty_folders if files else [],
        "unreadable": files.unreadable if files else [],
        "similar_artists": [[{"id": g.artist_id, "lms_id": g.main.id, "name": g.main.artist,
                              "albums": albums(g.row_ids)} for g in pair] for pair in similar],
    }
