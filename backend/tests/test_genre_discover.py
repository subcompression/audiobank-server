"""/api/genres/discover: artists of a genre that are not in the library."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx

from app.db.models import ArtistSimilar
from app.providers.base import ProviderError
from app.providers.http import ProviderHttp
from app.providers.listenbrainz import METADATA_BATCH, ListenBrainzProvider
from tests.test_genres import _seed


def test_lists_only_artists_you_do_not_have(client):
    _seed(client)

    async def similar():
        async with client.app.state.db_sessionmaker() as s, s.begin():
            for name, match in (("Near", 1.0), ("Untagged", 0.9), ("Lucy Dacus", 0.8)):
                s.add(ArtistSimilar(
                    artist_id=1, similar_name=name, similar_mbid=f"m-{name}", match=match, source="listenbrainz"))

    client.portal.call(similar)
    calls = []

    async def with_tag(tag, mbids):
        calls.append(mbids)
        names = {"m-Near": "Near", "m-Big": "Big", "m-Small": "Small", "m-JB": "Julien Baker"}
        return [{"mbid": m, "name": names[m], "share": 1.0} for m in mbids if m in names]

    async def radio(tag):
        return ["m-Big", "m-Small", "m-JB", "m-Near"]
    async def down(*args, **kwargs):
        raise ProviderError("listenbrainz", "busy")

    async def popularity(mbids):
        return {"m-Near": (500, 1), "m-Big": (900, 1), "m-Small": (3, 1)}

    def get(tag):
        return client.get("/api/genres/discover", params={"tag": tag}).json()

    context = SimpleNamespace(artists_with_tag=with_tag, tag_radio_artists=radio, cached_popularity=popularity)
    client.app.state.providers = SimpleNamespace(context=context)
    body = get("Indie Folk")
    assert [(a["name"], a["like"]) for a in body["artists"]] == [
        ("Near", "Julien Baker"), ("Big", None), ("Small", None)]
    assert calls[0] == ["m-Near", "m-Untagged"]  # your own Lucy Dacus is not even asked about
    get("indie folk")
    assert len(calls) == 2  # remembered

    context.tag_radio_artists = down  # the first half still counts, but is not remembered
    body = get("emo")
    assert body["complete"] is False and [a["name"] for a in body["artists"]] == ["Near"]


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
