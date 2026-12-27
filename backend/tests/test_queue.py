import asyncio

from app.services.enrichment import PRIO_BACKGROUND, PRIO_USER, EnrichmentService


def _service() -> EnrichmentService:
    return EnrichmentService(None, None, None, None)  # queue logic needs none of them


def test_user_request_jumps_ahead_of_background_entry():
    svc = _service()
    for album_id in range(1, 6):
        assert svc.request("album", album_id, PRIO_BACKGROUND)
    # album 5 is opened in the app while still queued from the library sync
    assert svc.request("album", 5, PRIO_USER)
    assert not svc.request("album", 5, PRIO_USER)  # no duplicates at the same priority
    assert not svc.request("album", 5, PRIO_BACKGROUND)

    prio, _, kind, entity_id = svc.queue.get_nowait()
    assert (prio, kind, entity_id) == (PRIO_USER, "album", 5)


def test_stale_entry_is_skipped_by_worker():
    svc = _service()
    done: list[tuple[int, int]] = []

    async def enrich_album(entity_id, reviews):
        done.append((entity_id, reviews))
        if len(done) == 2:
            raise SystemExit  # stop the endless worker loop

    async def no_background():
        return False

    svc.enrich_album = enrich_album
    svc._background_step = no_background
    svc.settings = type("S", (), {"background_reviews": False})()

    svc.request("album", 7, PRIO_BACKGROUND)
    svc.request("album", 8, PRIO_BACKGROUND)
    svc.request("album", 7, PRIO_USER)
    try:
        asyncio.run(svc.run_worker())
    except SystemExit:
        pass
    # 7 once (with reviews, user priority), then 8 - the stale background copy of 7 is skipped
    assert done == [(7, True), (8, False)]
