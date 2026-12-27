"""Suggestions while typing in the search field: artists and albums from our own database only,
so they come back in a few milliseconds (the full search also asks LMS and TIDAL).

GET /api/suggest?q=sop  – artists (yours first, names starting with the text first) and library albums
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select

from app.db.models import Album, Artist, ArtistBio
from app.services.artist_groups import one_per_name

router = APIRouter(tags=["search & tidal"])

CANDIDATES = 200


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _rank(name: str, q: str) -> int:
    """0: name starts with the text, 1: a word in it does, 2: somewhere inside."""
    n = name.lower()
    if n.startswith(q) or n.removeprefix("the ").startswith(q):
        return 0
    return 1 if f" {q}" in n else 2


@router.get("/api/suggest")
async def suggest(
    request: Request,
    q: str = Query(min_length=1, max_length=64),
    artists: int = Query(8, ge=0, le=20),
    albums: int = Query(4, ge=0, le=20),
) -> dict:
    text = q.strip().lower()
    if not text:
        return {"artists": [], "albums": []}
    needle = _like(text)
    async with request.app.state.db_sessionmaker() as session:
        rows = (await session.execute(
            select(Artist.id, Artist.name, Artist.in_library, Artist.mbid)
            .where(func.lower(Artist.name).like(needle, escape="\\"))
            .order_by(Artist.in_library.desc(), func.length(Artist.name))
            .limit(CANDIDATES)
        )).all()
        ids = [r[0] for r in rows]
        with_image = set((await session.scalars(
            select(ArtistBio.artist_id).where(ArtistBio.artist_id.in_(ids), ArtistBio.image_url.is_not(None))
        )).all()) if ids else set()
        # several spellings of a name: the one in the library, with a photo
        rows = one_per_name(sorted(rows, key=lambda r: (not r[2], r[0] not in with_image, r[3] is None)),
                            lambda r: r[1], lambda r: r[3])
        ranked = sorted(rows, key=lambda r: (_rank(r[1], text), not r[2], len(r[1]), r[1].lower()))[:artists]
        album_rows = (await session.execute(
            select(Album.id, Album.title, Album.artist_credit, Album.first_release_year, Album.lms_album_id, Album.mbid_release_group)
            .where(Album.in_library.is_(True), func.lower(Album.title).like(needle, escape="\\"))
            .limit(CANDIDATES)
        )).all() if albums else []
    seen: set[str] = set()
    out_albums = []
    for a in sorted(album_rows, key=lambda r: (_rank(r[1], text), len(r[1]))):
        key = f"{a[1].lower()}|{(a[2] or '').lower()}"
        if key in seen:
            continue  # two versions of one album: one suggestion
        seen.add(key)
        out_albums.append({"id": a[0], "title": a[1], "artist_credit": a[2], "year": a[3],
                           "lms_album_id": a[4], "mbid_release_group": a[5]})
        if len(out_albums) >= albums:
            break
    return {
        "artists": [{"id": i, "name": n, "in_library": bool(lib), "has_image": i in with_image} for i, n, lib, _ in ranked],
        "albums": out_albums,
    }
