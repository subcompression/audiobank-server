""""Später hören": albums put aside to listen to later, shown on the home page.

Artists can be remembered from their page as well (kind "artist"; they stay until removed).
Any album page can be added – owned, TIDAL or only known by name. The list lives as JSON in
app_state (key "listen_later"), newest first. An album drops off by itself once it has been played
(play history after it was added, same album title and artist), or when removed by hand.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.db.models import Album, AppState, Artist, ArtistBio, NewRelease, PlayHistory
from app.providers.matching import normalize, similarity

router = APIRouter(prefix="/api/later", tags=["later"])

KEY = "listen_later"
MAX_ITEMS = 200
HREF = re.compile(r"^#/[\x21-\x7e]{1,1500}$")
# covers the client may store: LMS artwork, LMS-proxied images (TIDAL, "/api/lms/image?path=…"),
# cached Cover Art Archive scans and artist photos
COVER = re.compile(
    r"^/api/((lms/artwork|covers)/[\x21-\x7e]{1,1500}|lms/image\?[\x21-\x7e]{1,1500}|artists/\d{1,12}/image)$"
)
LMS_IMAGE_PATH = re.compile(r"^/(imageproxy|music)/[\x21-\x7e]{1,1400}$")
COVERID = re.compile(r"^[0-9A-Za-z-]{1,64}$")
ALBUM_HREF = re.compile(r"^#/album/(lms/)?(\d{1,12})(?:\?|$)")
ARTIST_HREF = re.compile(r"^#/artist/(lms/)?(\d{1,12})(?:\?|$)")
COVER_SIZE = 300


def lms_image(path: str | None) -> str | None:
    """An LMS-relative image (TIDAL /imageproxy/…) as the URL the client loads it from."""
    if not path or not LMS_IMAGE_PATH.match(path):
        return None
    return f"/api/lms/image?{urlencode({'path': path, 'size': COVER_SIZE})}"


def lms_artwork(coverid: str | None) -> str | None:
    if not coverid or not COVERID.match(coverid):
        return None
    return f"/api/lms/artwork/{coverid}?size={COVER_SIZE}"


async def find_cover(session, item: dict) -> str | None:
    """A cover for an album saved without one (older entries; TIDAL covers used to be dropped):
    the TIDAL image named in its link, a play of it, or its MusicBrainz release group."""
    href = item.get("href") or ""
    query = parse_qs(urlsplit(href[1:]).query) if href.startswith("#") else {}
    if cover := lms_image((query.get("image") or [None])[0]):
        return cover

    title, artist = item.get("title") or "", item.get("artist") or ""
    if not title:
        return None

    def same_artist(name: str | None) -> bool:
        return not name or similarity(name, artist) >= 0.8 or normalize(artist) in normalize(name)

    plays = (await session.scalars(
        select(PlayHistory).where(func.lower(PlayHistory.album) == title.lower())
        .order_by(PlayHistory.played_at.desc()).limit(20)
    )).all()
    for p in plays:
        if same_artist(p.artist) and (cover := lms_image(p.artwork_url) or lms_artwork(p.coverid)):
            return cover

    album = None
    if m := ALBUM_HREF.match(href):
        column = Album.lms_album_id if m.group(1) else Album.id
        album = await session.scalar(select(Album).where(column == int(m.group(2))).limit(1))
    if album and album.mbid_release_group:
        return f"/api/covers/release-group/{album.mbid_release_group}"
    for row in (await session.scalars(
        select(Album).where(func.lower(Album.title) == title.lower(), Album.mbid_release_group.is_not(None)).limit(20)
    )).all():
        if same_artist(row.artist_credit):
            return f"/api/covers/release-group/{row.mbid_release_group}"
    for row in (await session.scalars(
        select(NewRelease).where(func.lower(NewRelease.title) == title.lower()).limit(20)
    )).all():
        if same_artist(row.artist_credit):
            return f"/api/covers/release-group/{row.release_group_mbid}"
    return None


async def find_photo(session, item: dict) -> str | None:
    """The photo of an artist remembered before there was one: of the artist the link names, else of
    an artist of this name. (TIDAL's picture for artists without a photo is looked up by the page.)"""
    href = item.get("href") or ""
    photos = select(Artist.id).join(ArtistBio, ArtistBio.artist_id == Artist.id).where(ArtistBio.image_url.is_not(None))
    found = None
    if m := ARTIST_HREF.match(href):
        column = Artist.lms_contributor_id if m.group(1) else Artist.id
        found = await session.scalar(photos.where(column == int(m.group(2))).limit(1))
    if found is None:
        same = photos.where(func.lower(Artist.name) == item["artist"].lower())
        if mbid := (parse_qs(urlsplit(href[1:]).query).get("mbid") or [None])[0]:  # not a namesake's
            same = same.where(or_(Artist.mbid == mbid, Artist.mbid.is_(None)))
        found = await session.scalar(same.order_by(Artist.in_library.desc(), Artist.id).limit(1))
    return f"/api/artists/{found}/image" if found is not None else None


async def find_picture(session, item: dict) -> str | None:
    return await (find_photo if item.get("kind") == "artist" else find_cover)(session, item)


class LaterItem(BaseModel):
    kind: Literal["album", "artist"] = "album"
    artist: str = Field(min_length=1, max_length=512)
    title: str = Field(default="", max_length=512)
    href: str = Field(max_length=1600)
    cover: str | None = Field(default=None, max_length=1600)
    year: str | None = Field(default=None, max_length=16)


def item_key(artist: str, title: str, kind: str = "album") -> str:
    """Albums: "artist|title". Artists (remembered from an artist page): "artist:name"."""
    if kind == "artist":
        return f"artist:{normalize(artist)}"
    return f"{normalize(artist)}|{normalize(title)}"


def _parse_time(value: str) -> datetime:
    t = datetime.fromisoformat(value)
    return t if t.tzinfo else t.replace(tzinfo=UTC)


async def _load(session) -> list[dict]:
    row = await session.get(AppState, KEY)
    try:
        return json.loads(row.value) if row else []
    except ValueError:
        return []


async def _store(session, items: list[dict]) -> None:
    row = await session.get(AppState, KEY)
    value = json.dumps(items[:MAX_ITEMS], ensure_ascii=False)
    if row:
        row.value = value
    else:
        session.add(AppState(key=KEY, value=value))
    await session.commit()


def played(item: dict, plays: list[PlayHistory]) -> bool:
    """A play of this album (same title, artist close enough) after it was put on the list.
    Remembered artists stay until removed by hand."""
    if item.get("kind") == "artist":
        return False
    added = _parse_time(item["added_at"])
    title = normalize(item["title"])
    for p in plays:
        played_at = p.played_at if p.played_at.tzinfo else p.played_at.replace(tzinfo=UTC)
        if played_at <= added or not p.album or normalize(p.album) != title:
            continue
        if not p.artist or similarity(p.artist, item["artist"]) >= 0.8 or normalize(item["artist"]) in normalize(p.artist):
            return True
    return False


@router.get("")
async def listen_later(request: Request) -> dict:
    async with request.app.state.db_sessionmaker() as session:
        items = await _load(session)
        if items:
            oldest = min(_parse_time(i["added_at"]) for i in items)
            plays = list((await session.scalars(
                select(PlayHistory).where(PlayHistory.played_at > oldest).order_by(PlayHistory.played_at.desc()).limit(2000)
            )).all())
            keep = [i for i in items if not played(i, plays)]
            changed = len(keep) != len(items)
            for i in keep:
                if not i.get("cover") and (cover := await find_picture(session, i)):
                    i["cover"] = cover  # remembered, so this lookup happens once
                    changed = True
            if changed:
                await _store(session, keep)
            items = keep
    return {"items": items}


Kind = Literal["album", "artist"]


@router.get("/status")
async def status(
    request: Request, artist: str = Query(max_length=512), title: str = Query("", max_length=512),
    kind: Kind = "album",
) -> dict:
    key = item_key(artist, title, kind)
    async with request.app.state.db_sessionmaker() as session:
        return {"saved": any(i["key"] == key for i in await _load(session))}


@router.post("")
async def add(request: Request, body: LaterItem) -> dict:
    if not HREF.match(body.href):
        raise HTTPException(422, "invalid href")
    if body.kind == "album" and not body.title.strip():
        raise HTTPException(422, "an album needs a title")
    if body.cover and not COVER.match(body.cover):
        body.cover = None
    key = item_key(body.artist, body.title, body.kind)
    async with request.app.state.db_sessionmaker() as session:
        items = [i for i in await _load(session) if i["key"] != key]
        entry = {**body.model_dump(), "key": key, "added_at": datetime.now(UTC).isoformat()}
        if not entry["cover"]:
            entry["cover"] = await find_picture(session, entry)
        items.insert(0, entry)
        await _store(session, items)
    return {"saved": True}


@router.delete("")
async def remove(
    request: Request, artist: str = Query(max_length=512), title: str = Query("", max_length=512),
    kind: Kind = "album",
) -> dict:
    key = item_key(artist, title, kind)
    async with request.app.state.db_sessionmaker() as session:
        items = await _load(session)
        await _store(session, [i for i in items if i["key"] != key])
    return {"saved": False}
