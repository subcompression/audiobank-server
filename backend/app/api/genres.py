"""Genres: the tags on artist pages (ListenBrainz / MusicBrainz) as a way to browse.

GET /api/genres?tag=indie folk   – artists with that tag (yours first), plus tags that often come with it
GET /api/genres/discover?tag=…   – artists of that genre you don't have yet (ListenBrainz tags)
GET /api/genres/search?q=folk    – tags whose name contains the text, most used first (for the search page)
"""

from __future__ import annotations

import logging
import math
import time
from collections import Counter

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, select

from app.api.home import name_key, popularity_weight
from app.db.models import Artist, ArtistBio, ArtistSimilar, ArtistTag
from app.providers.base import ProviderError
from app.services.artist_groups import one_per_name

router = APIRouter(prefix="/api/genres", tags=["genres"])
log = logging.getLogger(__name__)

MAX_ARTISTS = 300
DISCOVER_LIMIT = 60
DISCOVER_NEIGHBOURS = 120  # artists similar to yours in this genre whose tags are checked
DISCOVER_TTL_S = 7 * 24 * 3600
VARIOUS_ARTISTS = "89ad4ac3-39f7-470e-963a-56509c546377"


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
    """Artists of a genre that are not in the library. Two sources, both checked against the
    artists' own tags: neighbours of your artists in this genre, and a wider selection. Ranked by how
    strongly the genre applies, how many people listen to them and how close they are to your artists."""
    wanted = tag.strip().lower()
    state = request.app.state
    if not hasattr(state, "genre_discover"):
        state.genre_discover = {}
    cache: dict[str, tuple[float, list[dict]]] = state.genre_discover
    async with state.db_sessionmaker() as session:
        library = (await session.execute(select(Artist.name, Artist.mbid).where(Artist.in_library.is_(True)))).all()
        own_names, own_mbids = {name_key(n) for n, _ in library}, {m for _, m in library if m}

        def is_new(name: str, mbid: str | None) -> bool:
            return mbid != VARIOUS_ARTISTS and mbid not in own_mbids and name_key(name) not in own_names

        hit = cache.get(wanted)
        if hit and time.monotonic() - hit[0] < DISCOVER_TTL_S:
            return {"tag": wanted, "complete": True, "artists": [a for a in hit[1] if is_new(a["name"], a["mbid"])]}
        rows = (await session.execute(
            select(ArtistSimilar.similar_name, ArtistSimilar.similar_mbid, ArtistSimilar.match, Artist.name)
            .join(Artist, Artist.id == ArtistSimilar.artist_id)
            .where(Artist.in_library.is_(True), ArtistSimilar.similar_mbid.is_not(None), Artist.id.in_(
                select(ArtistTag.artist_id).where(func.lower(ArtistTag.tag) == wanted)))
        )).all()
    near: dict[str, dict] = {}
    for name, mbid, match, source in rows:
        if is_new(name, mbid):
            n = near.setdefault(mbid, {"name": name, "score": 0.0, "links": []})
            n["score"] += match or 0
            n["links"].append((match or 0, source))
    closest = sorted(near, key=lambda m: -near[m]["score"])[:DISCOVER_NEIGHBOURS]

    found: dict[str, dict] = {}
    listeners: dict = {}
    complete = True
    context = state.providers.context
    if not hasattr(context, "artists_with_tag"):
        return {"tag": wanted, "complete": False, "artists": []}
    try:  # what was found before a failure is still shown, but not remembered
        found |= {a["mbid"]: a for a in await context.artists_with_tag(wanted, closest)}
        wider = [m for m in await context.tag_radio_artists(wanted) if m not in near and m not in own_mbids]
        found |= {a["mbid"]: a for a in await context.artists_with_tag(wanted, wider)}
    except ProviderError as exc:
        log.info("genre search for %s failed: %r", wanted, exc)
        complete = False
    candidates = [a for a in found.values() if is_new(a["name"], a["mbid"])]
    try:
        listeners = await context.cached_popularity([a["mbid"] for a in candidates])
    except ProviderError as exc:
        log.info("popularity lookup failed: %r", exc)
        complete = False
    top_near = max((n["score"] for n in near.values()), default=0) or 1.0

    def rank(a: dict) -> float:
        users = (listeners.get(a["mbid"]) or (None, None))[0] or 0
        closeness = near[a["mbid"]]["score"] / top_near if a["mbid"] in near else 0.0
        return (0.3 + 0.7 * a["share"]) * math.log1p(users) * math.sqrt(popularity_weight(users)) * (1 + closeness)

    artists = []
    for a in sorted(candidates, key=lambda a: (-rank(a), a["name"].lower()))[:DISCOVER_LIMIT]:
        links = near[a["mbid"]]["links"] if a["mbid"] in near else []
        artists.append({"name": a["name"], "mbid": a["mbid"], "like": max(links)[1] if links else None})
    if complete:
        cache[wanted] = (time.monotonic(), artists)
    return {"tag": wanted, "complete": complete, "artists": artists}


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
