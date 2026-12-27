"""Editorial endpoints.

Step 1 only offers *preview* endpoints that call the providers live (no DB,
no caching) so each provider can be checked against the real sites/APIs.
Step 2 replaces these with cached /api/albums/{id}/editorial etc.
"""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

from fastapi import APIRouter, Query

from app.deps import ProvidersDep
from app.providers.base import AlbumQuery, ArtistQuery, ProviderDisabledError, ProviderError

router = APIRouter(prefix="/api/editorial/preview", tags=["editorial (preview)"])


def _wrap(result: Any) -> dict:
    if isinstance(result, ProviderDisabledError):
        return {"status": "disabled", "detail": str(result)}
    if isinstance(result, ProviderError):
        return {"status": "error", "detail": str(result)}
    if isinstance(result, BaseException):
        return {"status": "error", "detail": repr(result)}
    if result is None or result == []:
        return {"status": "not_found"}
    if isinstance(result, list):
        return {"status": "ok", "data": [dataclasses.asdict(r) for r in result]}
    return {"status": "ok", "data": dataclasses.asdict(result)}


@router.get("/artist")
async def preview_artist(
    providers: ProvidersDep,
    name: str = Query(min_length=1, max_length=200),
    mbid: str | None = Query(None, pattern=r"^[0-9a-f\-]{36}$"),
) -> dict:
    wikidata_id = None
    mb_result: Any = None
    if mbid:
        try:
            mb_result = await providers.credits.lookup_artist(mbid)
            wikidata_id = mb_result.wikidata_id if mb_result else None
        except Exception as exc:  # noqa: BLE001 - preview reports every failure per provider
            mb_result = exc
    query = ArtistQuery(name=name, mbid=mbid, wikidata_id=wikidata_id)
    bio, context = await asyncio.gather(
        providers.bio.get_bio(query), providers.context.get_artist_context(query), return_exceptions=True
    )
    out = {"wikipedia": _wrap(bio), "listenbrainz": _wrap(context)}
    if mbid:
        out["musicbrainz"] = _wrap(mb_result)
    return out


@router.get("/album")
async def preview_album(
    providers: ProvidersDep,
    artist: str = Query(min_length=1, max_length=200),
    title: str = Query(min_length=1, max_length=300),
    credits: bool = Query(False, description="also fetch full credits of the best MusicBrainz match"),
) -> dict:
    query = AlbumQuery(artist=artist, title=title)
    reviews_task = asyncio.gather(*(p.find_review(query) for p in providers.reviews), return_exceptions=True)
    mb_task = asyncio.gather(providers.credits.search_release_groups(query), return_exceptions=True)
    reviews, (matches,) = await asyncio.gather(reviews_task, mb_task)

    out: dict[str, Any] = {p.name: _wrap(r) for p, r in zip(providers.reviews, reviews, strict=True)}
    out["musicbrainz_matches"] = _wrap(matches)
    if credits and isinstance(matches, list) and matches:
        try:
            out["musicbrainz_credits"] = _wrap(await providers.credits.get_album_credits(matches[0].mbid))
        except Exception as exc:  # noqa: BLE001
            out["musicbrainz_credits"] = _wrap(exc)
    return out
