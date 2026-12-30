"""Artist pictures from TIDAL for library artists without a free photo on Wikipedia or Wikidata.

Kept as an ArtistBio row of source "tidal" that carries only the picture (an LMS image path), so every
page that asks "is there a photo?" finds it. A Wikimedia photo always wins when both exist.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta

from sqlalchemy import select

from app.db.models import AppState, ArtistBio
from app.lms.client import LMSError
from app.lms.tidal import TidalClient, TidalUnavailable
from app.providers.wikipedia import display_name
from app.services.artist_groups import ArtistGroups, artist_key, credit_parts
from app.services.enrichment import now_utc
from app.services.library_sync import LibrarySync

log = logging.getLogger(__name__)

SOURCE = "tidal"
MISSES_KEY = "tidal_photo_misses"  # JSON: artist id -> when TIDAL last had no picture
RETRY_AFTER = timedelta(days=30)
START_DELAY_S = 30.0
PAUSE_S = 0.5  # Lyrion answers one request at a time: leave it room for playback and pages
ROUND_S = 6 * 3600.0
# real pictures come through LMS' image proxy; without one the plugin shows its own logo
PICTURE = re.compile(r"^/imageproxy/https?%3A%2F%2Fresources\.tidal\.com%2F[^\s/]+/image\.\w+$")
NOT_ARTISTS = {"various artists", "various", "unknown artist", "verschiedene interpreten", "diverse", "va"}


async def picture_of(tidal: TidalClient, name: str) -> str | None:
    """The picture of the TIDAL artist of exactly this name (spelling aside). A joint credit
    ("Ella Fitzgerald, Joe Pass") gets the picture of the first artist named."""
    for wanted in (display_name(name), *credit_parts(name)[:1]):
        found = await tidal.search(wanted, limit=10, kinds=("artists",))
        for a in found["artists"]:
            if artist_key(a.title) == artist_key(wanted) and PICTURE.match(a.image or ""):
                return a.image
    return None


def larger(picture: str) -> str:
    """The same picture in the size for artist tiles."""
    return re.sub(r"/image\.\w+$", "/image_600x600_o.jpg", picture)


class TidalPhotos:
    def __init__(self, sessionmaker, tidal: TidalClient, groups: ArtistGroups, sync: LibrarySync) -> None:
        self.sm = sessionmaker
        self.tidal = tidal
        self.groups = groups
        self.sync = sync

    async def picture(self, name: str) -> str | None:
        return await picture_of(self.tidal, name)

    async def run(self) -> int:
        """Look up every library artist without a photo once; returns how many were found."""
        groups = await self.groups.all(fresh=True)
        async with self.sm() as session:
            state = await session.get(AppState, MISSES_KEY)
            misses: dict[str, str] = json.loads(state.value) if state else {}
        since = now_utc() - RETRY_AFTER
        todo = [
            g for g in groups
            if g.image_id is None and artist_key(g.main.artist) not in NOT_ARTISTS
            and not ((at := misses.get(str(g.artist_id))) and datetime.fromisoformat(at) > since)
        ]
        found = 0
        for g in todo:
            if g.artist_id is None:  # an album artist of single tracks only: no page opened yet, so no row
                row = await self.sync.ensure_artist_by_lms(g.main.id)
                if row is None:
                    continue
                g.artist_id = row.id
            image = await self.picture(g.main.artist)
            async with self.sm() as session, session.begin():
                if image:
                    found += 1
                    misses.pop(str(g.artist_id), None)
                    row = await session.scalar(select(ArtistBio).where(
                        ArtistBio.artist_id == g.artist_id, ArtistBio.source == SOURCE))
                    if row is None:
                        session.add(ArtistBio(artist_id=g.artist_id, source=SOURCE, lang="", title=g.main.artist,
                                              summary="", source_url="", image_url=image))
                    else:
                        row.image_url = image
                else:
                    misses[str(g.artist_id)] = now_utc().isoformat()
                    await session.merge(AppState(key=MISSES_KEY, value=json.dumps(misses)))
            await asyncio.sleep(PAUSE_S)
        if todo:
            log.info("artist pictures from TIDAL: %d of %d found", found, len(todo))
        return found

    async def run_loop(self) -> None:
        await asyncio.sleep(START_DELAY_S)
        while True:
            try:
                await self.run()
            except (TidalUnavailable, LMSError) as exc:
                log.info("artist pictures from TIDAL postponed: %s", exc)
            except Exception:
                log.exception("artist pictures from TIDAL failed")
            await asyncio.sleep(ROUND_S)
