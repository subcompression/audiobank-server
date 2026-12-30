"""/api/genres/discover: artists of a genre that are not in the library."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import httpx
import pytest

from app.db.models import Artist, ArtistSimilar, ArtistTag
from app.providers.base import ProviderError
from app.providers.http import ProviderHttp
from app.providers.listenbrainz import METADATA_BATCH, ListenBrainzProvider
from app.services.genre_discovery import GenreDiscovery
from tests.test_genres import _seed


class Source:
    """ListenBrainz, answering only once `gate` is open."""

    def __init__(self):
        self.calls, self.gate, self.radio_down = [], asyncio.Event(), False
        self.gate.set()

    async def artists_with_tag(self, tag, mbids):
        self.calls.append(mbids)
        await self.gate.wait()
        names = {"m-Near": "Near", "m-Big": "Big", "m-Small": "Small", "m-JB": "Julien Baker"}
        return [{"mbid": m, "name": names[m], "share": 1.0} for m in mbids if m in names]

    async def tag_radio_artists(self, tag):
        if self.radio_down:
            raise ProviderError("listenbrainz", "busy")
        return ["m-Big", "m-Small", "m-JB", "m-Near"]

    async def cached_popularity(self, mbids):
        return {"m-Near": (500, 1), "m-Big": (900, 1), "m-Small": (3, 1)}


@pytest.fixture
def source(client):
    _seed(client)

    async def similar():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            for name, match in (("Near", 1.0), ("Untagged", 0.9), ("Lucy Dacus", 0.8)):
                s.add(ArtistSimilar(
                    artist_id=1, similar_name=name, similar_mbid=f"m-{name}", match=match, source="listenbrainz"))

    client.portal.call(similar)
    found = Source()
    client.app.state.providers = SimpleNamespace(context=found)
    return found


def ask(client, tag):
    return client.get("/api/genres/discover", params={"tag": tag}).json()


def wait_for(client, tag):
    for _ in range(100):
        body = ask(client, tag)
        if not body["searching"]:
            return body
        time.sleep(0.01)
    raise AssertionError("still searching")


def names(body):
    return [(a["name"], a["like"]) for a in body["artists"]]


def test_lists_only_artists_you_do_not_have(client, source):
    body = wait_for(client, "Indie Folk")
    assert body["complete"] and names(body) == [("Near", "Julien Baker"), ("Big", None), ("Small", None)]
    assert ["m-Near", "m-Untagged"] in source.calls  # your own Lucy Dacus is not even asked about
    asked = len(source.calls)
    ask(client, "indie folk")
    assert len(source.calls) == asked  # remembered

    source.radio_down = True  # the first half still counts, but is not remembered
    body = wait_for(client, "emo")
    assert body["complete"] is False and [a["name"] for a in body["artists"]] == ["Near"]
    assert "emo" not in client.app.state.genre_discovery.kept


def test_shows_what_the_database_knows_while_searching(client, source):
    async def known():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            stranger = Artist(name="Known Stranger", mbid="m-Known", in_library=False)
            s.add(stranger)
            await s.flush()
            s.add(ArtistTag(artist_id=stranger.id, tag="Indie Folk", weight=3, source="listenbrainz"))

    client.portal.call(known)
    source.gate.clear()
    body = ask(client, "indie folk")
    assert body["searching"] and not body["complete"] and names(body) == [("Known Stranger", None)]

    async def open_gate():
        source.gate.set()

    client.portal.call(open_gate)
    assert {n for n, _ in names(wait_for(client, "indie folk"))} == {"Near", "Big", "Small", "Known Stranger"}


def test_survives_a_restart_and_is_renewed_behind_the_scenes(client, source, tmp_path):
    first = wait_for(client, "indie folk")
    again = GenreDiscovery(client.app.state.db_sessionmaker, lambda: client.app.state.providers, str(tmp_path))
    client.app.state.genre_discovery = again
    source.calls.clear()
    assert ask(client, "indie folk") == first and not source.calls

    again.kept["indie folk"]["fetched"] = 0  # long ago: still answered at once
    source.gate.clear()
    assert ask(client, "indie folk") == first
    assert "indie folk" in again.running
    client.portal.call(again.aclose)
    assert again.kept["indie folk"]["fetched"] == 0  # a search cut short is not taken for a result


def test_likely_genres_are_looked_up_ahead(client, source):
    service = client.app.state.genre_discovery
    assert client.portal.call(service.look_ahead, 0) > 0
    assert "indie folk" in service.kept
    assert client.portal.call(service.look_ahead, 0) == 0


def test_artists_with_tag_checks_in_batches_and_needs_the_exact_tag():
    sizes = []

    def handler(request):
        ids = request.url.params["artist_mbids"].split(",")
        sizes.append(len(ids))
        tags = {"0": [("indie folk", 2), ("rock", 4)], "1": [("indie folk rock", 1)]}
        return httpx.Response(200, json=[
            {"artist_mbid": i, "name": f"N{i}",
             "tag": {"artist": [{"tag": t, "count": n} for t, n in tags.get(i, [])]}} for i in ids])

    provider = ListenBrainzProvider(ProviderHttp("t", transport=httpx.MockTransport(handler)))
    found = asyncio.run(provider.artists_with_tag("indie folk", [str(i) for i in range(METADATA_BATCH + 1)]))
    assert found == [{"mbid": "0", "name": "N0", "share": 0.5}]
    assert sizes == [METADATA_BATCH, 1]


def test_an_unreadable_answer_is_asked_for_once_more():
    answers = [httpx.Response(200, text="<html>"), httpx.Response(200, json=[])]
    provider = ListenBrainzProvider(ProviderHttp("t", transport=httpx.MockTransport(lambda r: answers.pop(0))))
    assert asyncio.run(provider.tag_radio_artists("modal jazz")) == []
    assert not answers
    answers += [httpx.Response(200, text="<html>")] * 2
    with pytest.raises(ProviderError):
        asyncio.run(provider.tag_radio_artists("modal jazz"))
