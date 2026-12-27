"""Background reviews: albums MusicBrainz already identified are queued again for their reviews."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from app.db.models import Album, FetchState


def _seed(client) -> int:
    async def seed():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            album = Album(title="The Greatest", artist_credit="Cat Power", lms_album_id=2320, in_library=True)
            session.add(album)
            await session.flush()
            later = datetime.now(UTC) + timedelta(days=100)
            for provider in ("musicbrainz", "musicbrainz_credits"):
                session.add(FetchState(provider=provider, entity_type="album", entity_id=album.id, status="ok",
                                       expires_at=later))
            return album.id

    return asyncio.run(seed())


def _queued_albums(client, background_reviews: bool) -> set[int]:
    sync, enrichment = client.app.state.library_sync, client.app.state.enrichment
    sync.settings.background_reviews = background_reviews
    enrichment._pending.clear()
    client.portal.call(sync.enqueue_stale)
    return {eid for kind, eid in enrichment._pending if kind == "album"}


def test_identified_album_is_queued_for_reviews_only_when_enabled(client):
    client.app.state.providers.reviews[0].enabled = True  # Pitchfork is off unless switched on
    album_id = _seed(client)
    assert album_id not in _queued_albums(client, background_reviews=False)
    assert album_id in _queued_albums(client, background_reviews=True)
