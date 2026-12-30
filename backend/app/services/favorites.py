"""Hearts for albums and titles: the listener's favourites among music that is liked anyway.

They live in the app's own database, never in the music files. In mixes, the radio from the own
collection and voice wishes, music with a heart comes up more often; everything else plays as before.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Favorite
from app.lms.client import LMSClient, LMSError
from app.lms.models import Album, Track
from app.services.album_versions import version_key
from app.services.artist_groups import artist_key

TITLE_WEIGHT = 4.0  # how much more often a title with a heart is drawn than one without
ALBUM_WEIGHT = 3.0  # the same for the titles of an album with a heart
CHECK_SCAN_S = 60  # how often Lyrion is asked whether its library changed
PAGE = 500


def album_key(album: Album) -> str:
    return f"album:{version_key(album)}"


def title_key(artist: str | None, title: str | None) -> str:
    """The same for the file and the streamed copy; "Song (Live)" is not "Song"."""
    return f"title:{artist_key(artist or '')}|{artist_key(title or '')}"


@dataclass
class Hearts:
    albums: set[int] = field(default_factory=set)  # Lyrion ids
    titles: set[str] = field(default_factory=set)  # see title_key

    def weight(self, track: Track) -> float:
        if self.titles and title_key(track.artist, track.title) in self.titles:
            return TITLE_WEIGHT
        return ALBUM_WEIGHT if track.album_id in self.albums else 1.0


class FavoriteService:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], lms: LMSClient) -> None:
        self.sm = sessionmaker
        self.lms = lms
        self._albums: list[Album] | None = None  # the whole library, by artist
        self._lastscan: int | None = None
        self._checked = 0.0
        self._lock = asyncio.Lock()

    async def _library(self) -> list[Album]:
        """All albums, read anew when Lyrion's library changed."""
        async with self._lock:
            if self._albums is not None and time.monotonic() - self._checked < CHECK_SCAN_S:
                return self._albums
            try:
                lastscan = (await self.lms.server_status()).lastscan
                if self._albums is None or self._lastscan != lastscan:
                    self._albums, self._lastscan = await self._read(), lastscan
            except LMSError:
                if self._albums is None:
                    raise
            self._checked = time.monotonic()
            return self._albums

    async def _read(self) -> list[Album]:
        found: dict[int, Album] = {}
        start = 0
        while True:
            page = await self.lms.albums(start=start, limit=PAGE)
            found.update((a.id, a) for a in page)
            if len(page) < PAGE:
                return list(found.values())
            start += len(page)

    async def all(self, kind: str) -> list[Favorite]:
        """Newest first."""
        async with self.sm() as session:
            return list((await session.scalars(
                select(Favorite).where(Favorite.kind == kind).order_by(Favorite.added_at.desc(), Favorite.key))).all())

    async def library_albums(self, keys: Iterable[str]) -> dict[str, list[Album]]:
        """The library's albums (all versions) with these keys; empty while Lyrion does not answer."""
        wanted = set(keys)
        found: dict[str, list[Album]] = {}
        if wanted:
            try:
                for a in await self._library():
                    if (k := album_key(a)) in wanted:
                        found.setdefault(k, []).append(a)
            except LMSError:
                return {}
        return found

    async def hearts(self) -> Hearts:
        """What mixes prefer."""
        async with self.sm() as session:
            keys = (await session.scalars(select(Favorite.key))).all()
        albums = await self.library_albums(k for k in keys if k.startswith("album:"))
        return Hearts({a.id for versions in albums.values() for a in versions}, {k for k in keys if k.startswith("title:")})

    async def having(self, keys: list[str]) -> set[str]:
        """Those of the keys that have a heart."""
        async with self.sm() as session:
            return set((await session.scalars(select(Favorite.key).where(Favorite.key.in_(keys)))).all())

    async def add(self, favorite: Favorite) -> None:
        async with self.sm() as session, session.begin():
            if await session.get(Favorite, favorite.key) is None:
                session.add(favorite)

    async def remove(self, key: str) -> None:
        async with self.sm() as session, session.begin():
            if row := await session.get(Favorite, key):
                await session.delete(row)
