"""Genres: the tags on artist pages (ListenBrainz / MusicBrainz) as a way to browse.

GET /api/genres?tag=indie folk   – artists with that tag (yours first), plus tags that often come with it
GET /api/genres/discover?tag=…   – artists of that genre you don't have yet (ListenBrainz tags)
GET /api/genres/search?q=folk    – tags whose name contains the text, most used first (for the search page)
"""

from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select

from app.db.models import Artist, ArtistBio, ArtistTag
from app.services.artist_groups import one_per_name

router = APIRouter(prefix="/api/genres", tags=["genres"])

MAX_ARTISTS = 300


@router.get("")
async def genre(request: Request, tag: str = Query(min_length=1, max_length=128)) -> dict:
    wanted = tag.strip().lower()
    async with request.app.state.db_sessionmaker() as session:
        rows = (await session.execute(
            select(Artist.id, Artist.name, Artist.in_library, func.max(ArtistTag.weight), Artist.mbid)
            .join(ArtistTag, ArtistTag.artist_id == Artist.id)
            .where(func.lower(ArtistTag.tag) == wanted)
            .group_by(Artist.id)
        )).all()
        ids = [r[0] for r in rows]
        with_image = set((await session.scalars(
            select(ArtistBio.artist_id).where(ArtistBio.artist_id.in_(ids), ArtistBio.image_url.is_not(None))
        )).all()) if ids else set()
        rows = one_per_name(sorted(rows, key=lambda r: (not r[2], r[0] not in with_image, r[4] is None)),
                            lambda r: r[1], lambda r: r[4])
        related: Counter[str] = Counter()
        if ids:
            for t in (await session.scalars(
                select(func.lower(ArtistTag.tag)).where(ArtistTag.artist_id.in_(ids))
            )).all():
                if t != wanted:
                    related[t] += 1
    artists = sorted(
        ({"id": i, "name": n, "in_library": bool(lib), "has_image": i in with_image, "weight": w or 0}
         for i, n, lib, w, _ in rows),
        key=lambda a: (not a["in_library"], not a["has_image"], -a["weight"], a["name"].lower()),
    )[:MAX_ARTISTS]
    return {
        "tag": wanted,
        "count": len(rows),
        "in_library": sum(1 for r in rows if r[2]),
        "artists": artists,
        "related": [t for t, n in related.most_common(16) if n > 1],
    }


@router.get("/discover")
async def discover(request: Request, tag: str = Query(min_length=1, max_length=128)) -> dict:
    """Artists of a genre that are not in the library. The first time this takes a while: `searching` says that
    more is on its way, and asking again gives what was found up to then."""
    return await request.app.state.genre_discovery.view(tag.strip().lower())


@router.get("/search")
async def search(request: Request, q: str = Query(min_length=2, max_length=64), limit: int = Query(12, ge=1, le=50)) -> dict:
    needle = f"%{q.strip().lower()}%"
    async with request.app.state.db_sessionmaker() as session:
        rows = (await session.execute(
            select(func.lower(ArtistTag.tag), func.count(func.distinct(ArtistTag.artist_id)).label("n"))
            .where(func.lower(ArtistTag.tag).like(needle))
            .group_by(func.lower(ArtistTag.tag))
            .order_by(func.count(func.distinct(ArtistTag.artist_id)).desc())
            .limit(limit)
        )).all()
    return {"genres": [{"tag": t, "artists": n} for t, n in rows]}
