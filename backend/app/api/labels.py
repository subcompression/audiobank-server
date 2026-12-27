"""Record labels: which labels the library holds, and everything owned from one label.

The label is the one MusicBrainz names for the identified release (stored on `Album.label`
during enrichment), so albums not yet identified have none and are left out.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import select

from app.api.lms import GroupedAlbum
from app.db.models import Album, Artist
from app.deps import LMS
from app.lms.client import LMSError
from app.providers.base import ProviderError
from app.providers.matching import normalize
from app.services.album_versions import group_albums

router = APIRouter(prefix="/api/labels", tags=["labels"])

NO_LABEL = {"[no label]", "[none]", "no label", "self-released", "[self-released]"}
LMS_PARALLEL = 8


def _usable(label: str | None) -> bool:
    return bool(label) and label.strip().lower() not in NO_LABEL


async def _owned(request: Request, label: str | None = None) -> list[Album]:
    async with request.app.state.db_sessionmaker() as session:
        query = select(Album).where(Album.in_library.is_(True), Album.lms_album_id.is_not(None),
                                    Album.label.is_not(None))
        if label is not None:
            query = query.where(Album.label == label)
        return list((await session.scalars(query)).all())


@router.get("")
async def labels(request: Request) -> dict:
    """Labels with the number of albums owned from each (files and streamed copies count once)."""
    albums: dict[str, set[str]] = defaultdict(set)
    for a in await _owned(request):
        if _usable(a.label):
            albums[a.label].add(f"{normalize(a.artist_credit or '')}|{normalize(a.title)}")
    out = [{"name": name, "albums": len(keys)} for name, keys in albums.items()]
    out.sort(key=lambda x: (-x["albums"], x["name"].lower()))
    return {"labels": out}


@router.get("/albums", response_model=list[GroupedAlbum], response_model_by_alias=False)
async def label_albums(request: Request, lms: LMS, name: str = Query(min_length=1, max_length=256)):
    """Owned albums on one label, newest first, as library tiles (versions merged)."""
    ids = sorted({a.lms_album_id for a in await _owned(request, name)})
    gate = asyncio.Semaphore(LMS_PARALLEL)

    async def fetch(album_id: int):
        async with gate:
            try:
                return await lms.album(album_id)
            except LMSError:
                return None

    found = [a for a in await asyncio.gather(*(fetch(i) for i in ids)) if a is not None]
    found.sort(key=lambda a: (-(int(a.year) if str(a.year or "").isdigit() else 0), (a.artist or "").lower()))
    return group_albums(found)


def _key(artist: str | None, title: str | None) -> str:
    return f"{normalize(artist or '')}|{normalize(title or '')}"


@router.get("/catalog")
async def label_catalog(request: Request, name: str = Query(min_length=1, max_length=256)) -> dict:
    """The label's whole catalogue at MusicBrainz (official albums and EPs), each marked whether
    it is in the library. The first call per label browses MusicBrainz (a few seconds), then cached."""
    catalog = request.app.state.label_catalog
    owned_label = await _owned(request, name)
    async with request.app.state.db_sessionmaker() as session:
        lib = (await session.execute(select(Album.mbid_release_group, Album.artist_credit, Album.title, Album.lms_album_id)
                                     .where(Album.in_library.is_(True)))).all()
        artists = dict((await session.execute(select(Artist.mbid, Artist.id).where(Artist.mbid.is_not(None)))).all())
    by_rg: dict[str, int | None] = {}
    by_key: dict[str, int | None] = {}
    for rg, artist, title, lms_id in lib:  # files first: an LMS album id beats a TIDAL-only row
        if rg and by_rg.get(rg) is None:
            by_rg[rg] = lms_id
        if by_key.get(_key(artist, title)) is None:
            by_key[_key(artist, title)] = lms_id
    try:
        entry = await catalog.catalog(name, [a.mbid_release for a in owned_label if a.mbid_release])
    except ProviderError as exc:
        raise HTTPException(503, f"MusicBrainz ist gerade nicht erreichbar ({exc})") from exc
    if entry is None:
        return {"mbid": None, "items": []}
    items = []
    for item in entry["items"]:
        rg, key = item["release_group_mbid"], _key(item["artist_credit"], item["title"])
        owned = rg in by_rg or key in by_key
        lms_id = by_rg.get(rg) or by_key.get(key)
        items.append({**item, "owned": owned, "lms_album_id": lms_id, "artist_id": artists.get(item.get("artist_mbid"))})
    return {"mbid": entry["mbid"], "items": items}
