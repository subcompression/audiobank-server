"""Your listening statistics – ListenBrainz if LISTENBRAINZ_USER is set, else Crate's own play
history – linked to the library where possible. One response shape for both (see services/listening.py)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.db.models import Album, Artist
from app.providers.base import ProviderError, RateLimitedError
from app.providers.matching import normalize
from app.services import listening
from app.services.audiobooks import is_named
from app.services.user_stats import (
    GENRE_ARTISTS,
    RANGES,
    TOP_N,
    TOP_TRACKS,
    UserNotFoundError,
    current,
    without,
)

router = APIRouter(tags=["me"])
log = logging.getLogger(__name__)


@router.get("/api/me/stats")
async def my_stats(request: Request, range: str = Query("this_month", pattern="^(" + "|".join(RANGES) + ")$")) -> dict:
    stats = request.app.state.user_stats
    sm = request.app.state.db_sessionmaker
    if stats.configured:
        try:
            data = await stats.overview(range)
        except UserNotFoundError as exc:
            raise HTTPException(404, f"ListenBrainz-Benutzer „{stats.user}“ gibt es nicht") from exc
        except RateLimitedError as exc:
            raise HTTPException(503, "ListenBrainz bremst gerade – gleich nochmal") from exc
        except ProviderError as exc:
            raise HTTPException(502, "ListenBrainz nicht erreichbar") from exc
        now = datetime.now(UTC)  # ListenBrainz buckets are UTC days
        unit = listening.UNITS[range]
        counts = listening.listenbrainz_counts(data["activity"], unit)
        period = listening.period(range, now, first_year=listening.first_year(counts))
        data = current(data, period.start)
        books = await request.app.state.audiobooks.names()
        try:
            # nothing to correct while ListenBrainz has no statistics for the range
            listens = await stats.listens(period.previous_start) if data["activity"] or data["artists"] else []
        except ProviderError as exc:  # then only the lists are without audiobooks
            log.info("listens for the audiobook filter: %r", exc)
            listens = []
        data, heard = without(
            data, listens, lambda artist, album: is_named(books, artist, album), start=period.start,
            bucket=lambda at: listening.bucket_key(datetime.fromtimestamp(at, UTC), unit))
        counts = {k: max(0, n - heard[k]) for k, n in counts.items()}
        result = {
            "configured": True, "source": "listenbrainz", "user": stats.user, "profile_url": stats.profile_url,
            "listen_count_all": data["listen_count"], "last_updated": data["last_updated"],
            "total_artists": data["total_artists"],
            "activity": listening.activity(period, counts, now) if data["activity"] else None,
            "artists": [{**a, "cover": listening.caa_cover("artist", a["mbid"])} for a in data["artists"][:GENRE_ARTISTS]],
            "albums": [{**r, "cover": listening.caa_cover("release-group", r["release_group_mbid"])}
                       for r in data["albums"][:TOP_N]],
            "tracks": [{**t, "cover": listening.caa_cover("release", t["release_mbid"])}
                       for t in data["tracks"][:TOP_TRACKS]],
        }
    else:
        async with sm() as session:
            local = await listening.local_overview(session, range, datetime.now().astimezone(),
                                                   await request.app.state.audiobooks.album_ids())
        if local.get("empty"):
            return {"configured": False, "source": "local", "range": range, "empty": True}
        result = {"configured": False, "source": "local", **local}

    result["range"] = range
    return await _link(sm, result)


async def _link(sm, result: dict) -> dict:
    """Library links (artist page, own album) and genre shares from the artists' tags."""
    artists_in = result["artists"]
    mbids = {a["mbid"] for a in artists_in if a.get("mbid")}
    album_ids = {r["album_id"] for r in result["albums"] if r.get("album_id")}
    rg_mbids = {r["release_group_mbid"] for r in result["albums"] if r.get("release_group_mbid")}
    async with sm() as session:
        artists = (await session.scalars(
            select(Artist).options(selectinload(Artist.tags))
            .where(or_(Artist.mbid.in_(mbids), Artist.in_library.is_(True)))
        )).all()
        albums = (await session.scalars(
            select(Album).where(or_(Album.id.in_(album_ids),
                                    Album.mbid_release_group.in_(rg_mbids) & Album.in_library.is_(True)))
        )).all() if (album_ids or rg_mbids) else []
    by_mbid = {a.mbid: a for a in artists if a.mbid}
    by_name = {normalize(a.name): a for a in artists}
    album_by_id = {a.id: a for a in albums}
    album_by_rg = {a.mbid_release_group: a for a in albums if a.in_library and a.mbid_release_group}

    def find_artist(mbid: str | None, name: str | None) -> Artist | None:
        return (by_mbid.get(mbid) if mbid else None) or by_name.get(normalize(name or ""))

    def ref(a: Artist | None) -> dict | None:
        return {"id": a.id, "in_library": a.in_library} if a else None

    weighted = []
    for a in artists_in:
        found = find_artist(a.get("mbid"), a["name"])
        if found:
            weighted.append((int(a.get("listen_count") or 0), [(t.tag, t.weight) for t in found.tags]))
    result["genres"] = listening.genres(weighted)

    result["artists"] = [{**a, "artist": ref(find_artist(a.get("mbid"), a["name"]))} for a in artists_in[:TOP_N]]
    linked_albums = []
    for r in result["albums"]:
        al = album_by_id.get(r.get("album_id")) or album_by_rg.get(r.get("release_group_mbid"))
        lms_id = (al.lms_album_id if al else None) or r.get("lms_album_id")
        linked_albums.append({**r, "album": {"id": al.id if al else None, "lms_album_id": lms_id}
                              if (al or lms_id) else None})
    result["albums"] = linked_albums
    result["tracks"] = [
        {**t, "artist_ref": ref(find_artist((t.get("artist_mbids") or [None])[0], t["artist"]))}
        for t in result["tracks"]
    ]
    return result
