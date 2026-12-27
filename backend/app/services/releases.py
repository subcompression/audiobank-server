"""New releases by the artists in the library (MusicBrainz), refreshed once a day.

Only artists whose MusicBrainz id is known take part – ids arrive as the background
enrichment identifies the library albums, so the list grows over the first days.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Artist, NewRelease
from app.providers import Providers
from app.providers.base import ProviderError
from app.services.enrichment import now_utc

log = logging.getLogger(__name__)

WINDOW_DAYS = 365
REFRESH_INTERVAL_S = 24 * 3600
RETRY_S = 1800
START_DELAY_S = 300  # after startup the library sync and now-playing come first


class NewReleaseService:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], providers: Providers) -> None:
        self.sm = sessionmaker
        self.providers = providers
        self.last_run = None
        self.last_result: dict | None = None

    async def refresh(self) -> dict:
        finder = getattr(self.providers.credits, "recent_release_groups", None)
        if finder is None:
            return {"skipped": True}
        since = (now_utc() - timedelta(days=WINDOW_DAYS)).date().isoformat()
        async with self.sm() as session:
            rows = (
                await session.execute(
                    select(Artist.id, Artist.mbid).where(Artist.in_library.is_(True), Artist.mbid.is_not(None))
                )
            ).all()
        by_mbid = {mbid: artist_id for artist_id, mbid in rows}
        try:
            releases = await finder(list(by_mbid), since) if by_mbid else []
        except ProviderError as exc:
            log.warning("new releases: %s", exc)
            return {"error": str(exc)}

        async with self.sm() as session, session.begin():
            known = {
                r.release_group_mbid: r
                for r in (await session.scalars(select(NewRelease))).all()
            }
            for rel in releases:
                row = known.get(rel.release_group_mbid)
                if row is None:
                    row = NewRelease(release_group_mbid=rel.release_group_mbid, found_at=now_utc())
                    session.add(row)
                row.artist_id = by_mbid[rel.artist_mbid]
                row.title = rel.title[:512]
                row.artist_credit = rel.artist_credit[:1024]
                row.release_date = rel.date[:10]
                row.primary_type = rel.primary_type
                row.secondary_types = ",".join(rel.secondary_types)[:256]
            # a complete answer replaces the list: drop what MusicBrainz no longer lists (or we now filter)
            current = [r.release_group_mbid for r in releases]
            await session.execute(delete(NewRelease).where(NewRelease.release_group_mbid.not_in(current)))
        result = {"artists": len(by_mbid), "releases": len(releases)}
        self.last_run, self.last_result = now_utc(), result
        log.info("new releases: %s", result)
        return result

    async def run_loop(self) -> None:
        await asyncio.sleep(START_DELAY_S)
        while True:
            result: dict = {"error": "failed"}
            try:
                result = await self.refresh()
            except Exception:
                log.exception("new releases refresh failed")
            # MusicBrainz busy: try again in half an hour instead of tomorrow
            await asyncio.sleep(RETRY_S if "error" in result else REFRESH_INTERVAL_S)
