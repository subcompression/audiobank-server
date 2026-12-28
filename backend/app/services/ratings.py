"""Stars for albums (1 to 5). They live in the app's own database, never in the music files.

An album without stars counts like one with three. In mixes four and five stars come up more often,
two rarely, one not at all.
"""

from __future__ import annotations

import asyncio
import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import AlbumRating
from app.lms.client import LMSClient, LMSError
from app.lms.models import Album
from app.services.album_versions import version_key
from app.services.enrichment import now_utc

WEIGHT = {1: 0.0, 2: 0.3, 3: 1.0, 4: 2.0, 5: 3.0}  # how often a title of such an album is drawn
CHECK_SCAN_S = 60  # how often Lyrion is asked whether its library changed
PAGE = 500


class RatingService:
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

    async def _stars(self) -> dict[str, int]:
        async with self.sm() as session:
            return {k: n for k, n in (await session.execute(select(AlbumRating.album_key, AlbumRating.stars))).all()}

    async def by_album(self) -> dict[int, int]:
        """Lyrion album id -> stars, rated albums only; empty while Lyrion does not answer."""
        stars = await self._stars()
        if not stars:
            return {}
        try:
            return {a.id: stars[k] for a in await self._library() if (k := version_key(a)) in stars}
        except LMSError:
            return {}

    async def rated(self) -> list[tuple[Album, int]]:
        """The library's rated albums, most stars first, by artist within the same stars."""
        stars = await self._stars()
        found = [(a, stars[k]) for a in await self._library() if (k := version_key(a)) in stars]
        return sorted(found, key=lambda x: -x[1])

    async def unrated(self) -> list[Album]:
        stars = await self._stars()
        return [a for a in await self._library() if version_key(a) not in stars]

    async def get(self, album: Album) -> int | None:
        async with self.sm() as session:
            row = await session.get(AlbumRating, version_key(album))
            return row.stars if row else None

    async def set(self, album: Album, stars: int | None) -> None:
        """Stars for the album; None takes them away."""
        key = version_key(album)
        async with self.sm() as session, session.begin():
            row = await session.get(AlbumRating, key)
            if stars is None:
                if row:
                    await session.delete(row)
            elif row:
                row.stars, row.rated_at = stars, now_utc()
            else:
                session.add(AlbumRating(album_key=key, artist=album.artist or "", title=album.album, stars=stars))
