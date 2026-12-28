"""Stars for albums: albums of the library by their Lyrion id, others (TIDAL) by artist and title."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.deps import LMS
from app.lms.models import Album
from app.services.ratings import RatingService

router = APIRouter(prefix="/api/ratings", tags=["ratings"])


def get_ratings(request: Request) -> RatingService:
    return request.app.state.ratings


Ratings = Annotated[RatingService, Depends(get_ratings)]


async def rated_album(
    lms: LMS,
    lms_album_id: int | None = None,
    artist: str = Query("", max_length=1024),
    title: str = Query("", max_length=512),
) -> Album:
    if lms_album_id is not None:
        album = await lms.album(lms_album_id)
        if album is None:
            raise HTTPException(404, "Dieses Album gibt es nicht mehr")
        return album
    if not title.strip():
        raise HTTPException(422, "an album needs a title")
    return Album(id=0, album=title.strip(), artist=artist.strip())


RatedAlbum = Annotated[Album, Depends(rated_album)]


class StarsBody(BaseModel):
    stars: int | None = Field(ge=1, le=5, description="null takes the stars away")


@router.get("")
async def stars(album: RatedAlbum, ratings: Ratings) -> dict:
    return {"stars": await ratings.get(album)}


@router.put("")
async def set_stars(album: RatedAlbum, body: StarsBody, ratings: Ratings) -> dict:
    await ratings.set(album, body.stars)
    return {"stars": body.stars}
