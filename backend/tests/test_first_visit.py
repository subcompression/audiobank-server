"""Pages opened for the first time: what makes them quick."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from app.db.models import Artist
from app.lms.tidal import TidalItem
from app.providers import warm
from app.providers.base import ProviderError
from app.providers.http import ProviderHttp
from app.services.enrichment import PRIO_BACKGROUND, PRIO_USER, EnrichmentService

MBID = "33333333-3333-3333-3333-333333333333"
PICTURE = "/imageproxy/http%3A%2F%2Fresources.tidal.com%2Fimages%2Fx%2F750x750.jpg/image.jpg"


def _send(method: str, errors: list) -> tuple[int, int]:
    asked = []

    def handler(req):
        asked.append(req)
        if errors:
            raise errors.pop(0)("lost", request=req)
        return httpx.Response(200)

    http = ProviderHttp("t", transport=httpx.MockTransport(handler))
    job = http.get("p", "https://x.test/") if method == "GET" else http.post("p", "https://x.test/", json={})
    return asyncio.run(job).status_code, len(asked)


def test_a_lost_connection_is_tried_once_more():
    assert _send("GET", [httpx.ConnectError]) == (200, 2)
    assert _send("GET", [httpx.RemoteProtocolError]) == (200, 2)
    assert _send("POST", [httpx.ConnectError]) == (200, 2)
    with pytest.raises(ProviderError):
        _send("GET", [httpx.ConnectError, httpx.ConnectError])
    with pytest.raises(ProviderError):  # it may have arrived: never sent twice
        _send("POST", [httpx.ReadError])


def test_opened_artists_do_not_wait_behind_albums():
    svc = EnrichmentService(None, None, None, None)
    svc.request("album", 1, PRIO_USER)
    svc.request("artist", 2, PRIO_BACKGROUND)
    svc.request("artist", 3, PRIO_USER)
    assert svc.opened.get_nowait()[2:] == ("artist", 3)
    assert svc.opened.empty() and svc.queue.qsize() == 2


@pytest.mark.parametrize("mbid", [MBID, None])
def test_top_of_the_artist_page_comes_first(client, mbid):
    order = []

    def source(name):
        async def ask(*_):
            order.append(name)
        return ask

    svc = client.app.state.enrichment
    svc.providers = SimpleNamespace(
        credits=SimpleNamespace(artist_appearances=source("appearances"), lookup_artist=source("info")),
        bio=SimpleNamespace(get_bio=source("bio")), context=SimpleNamespace(get_artist_context=source("context")),
        reviews=[])

    async def go():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            artist = Artist(name="Someone", mbid=mbid)
            s.add(artist)
            await s.flush()
            wanted = artist.id
        await svc.enrich_artist(wanted)

    client.portal.call(go)
    assert {"bio", "context"} <= set(order) and ("info" in order) is bool(mbid)
    assert order.index("appearances") == (len(order) - 1 if mbid else 0)


def test_biography_does_not_wait_for_musicbrainz_when_wikidata_knows_the_artist(client):
    asked = []

    async def go():
        stored = asyncio.Event()

        async def lookup_artist(mbid):
            await stored.wait()  # MusicBrainz answers last

        async def item_of(mbid):
            return "Q42"

        async def get_bio(query):
            asked.append(query.wikidata_id)
            stored.set()

        async def nothing(*_):
            return None

        svc = client.app.state.enrichment
        svc.providers = SimpleNamespace(
            credits=SimpleNamespace(lookup_artist=lookup_artist), context=SimpleNamespace(get_artist_context=nothing),
            bio=SimpleNamespace(item_of=item_of, get_bio=get_bio), reviews=[])
        async with client.app.state.db_sessionmaker() as s, s.begin():
            artist = Artist(name="Someone", mbid=MBID)
            s.add(artist)
            await s.flush()
            wanted = artist.id
        await asyncio.wait_for(svc.enrich_artist(wanted, appearances=False), 5)

    client.portal.call(go)
    assert asked == ["Q42"]


def test_connections_are_kept_warm_only_while_the_app_is_used(client, monkeypatch):
    monkeypatch.setattr(warm, "LOOK_S", 0.01)
    asked = []
    http = ProviderHttp("t", transport=httpx.MockTransport(
        lambda r: asked.append(r.url.host) or httpx.Response(404)))

    async def go():
        keep = client.app.state.keep_warm = warm.KeepWarm(http)
        task = asyncio.create_task(keep.run())
        await asyncio.sleep(0.05)
        assert not asked
        async with httpx.AsyncClient(transport=httpx.ASGITransport(client.app), base_url="http://nuc") as c:
            await c.get("/api/health/live")
            await asyncio.sleep(0.05)
            assert not asked
            await c.get("/api/genres", params={"tag": "folk"})
        await asyncio.sleep(0.1)
        task.cancel()

    client.portal.call(go)
    assert sorted(asked) == ["api.listenbrainz.org", "musicbrainz.org"]  # once: the connection is not quiet yet


def test_artist_tile_takes_the_tidal_photo_and_falls_back_to_the_album_cover(client, monkeypatch):
    state = client.app.state
    asked = []

    async def search(query, *, limit, kinds):
        asked.append(query)
        return {"artists": [TidalItem(item_id="1", title="Someone", image=PICTURE)]}

    async def get_path(path):
        assert path.endswith("/image_600x600_o.jpg")
        return httpx.Response(200, content=b"photo", headers={"content-type": "image/jpeg"})

    async def best_known_albums(mbid):
        return [MBID]

    monkeypatch.setattr(state.tidal, "search", search)
    monkeypatch.setattr(state.lms, "get_path", get_path)
    state.providers = SimpleNamespace(credits=SimpleNamespace(best_known_albums=best_known_albums))
    state.http = ProviderHttp("t", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, content=b"cover", headers={"content-type": "image/jpeg"})))
    other = MBID.replace("3", "4")
    for _ in range(2):
        assert client.get(f"/api/covers/artist/{MBID}", params={"name": "Someone"}).content == b"photo"
    assert asked == ["Someone"]  # kept
    assert client.get(f"/api/covers/artist/{other}", params={"name": "Somebody Else"}).content == b"cover"
    assert client.get(f"/api/covers/artist/{MBID}").content == b"cover"  # as before without a name
