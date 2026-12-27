import asyncio

import httpx

from app.providers.http import ProviderHttp
from app.services.label_catalog import LabelCatalog, group_releases

LABEL = "11111111-1111-1111-1111-111111111111"


def _rel(rg_id, title, artist, date, primary="Album", secondary=None):
    return {
        "id": f"rel-{rg_id}-{date}", "title": title, "date": date,
        "release-group": {
            "id": rg_id, "title": title, "primary-type": primary, "secondary-types": secondary or [],
            "first-release-date": date,
            "artist-credit": [{"name": artist, "joinphrase": "", "artist": {"id": f"a-{artist}", "name": artist}}],
        },
    }


def test_group_releases_merges_editions_and_skips_singles():
    out = group_releases([
        _rel("rg1", "Lifted", "Bright Eyes", "2002-08-13"),
        _rel("rg1", "Lifted", "Bright Eyes", "2016-05-01"),  # reissue: same release group
        _rel("rg2", "Capacity", "Big Thief", "2017-06-09"),
        _rel("rg3", "A Single", "Big Thief", "2017-01-01", primary="Single"),
        _rel("rg4", "Live", "Cursive", "2005", secondary=["Live"]),
    ])
    assert [(e["release_group_mbid"], e["date"]) for e in out] == [
        ("rg2", "2017-06-09"), ("rg4", "2005"), ("rg1", "2002-08-13")]
    assert out[2]["artist_credit"] == "Bright Eyes" and out[1]["secondary_types"] == ["Live"]


def test_catalog_finds_label_via_owned_release_and_caches(tmp_path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/release/owned-rel"):
            return httpx.Response(200, json={"label-info": [{"label": {"id": LABEL, "name": "Saddle Creek"}}]})
        if request.url.path.endswith("/release"):
            assert request.url.params["label"] == LABEL
            offset = int(request.url.params["offset"])
            rels = [_rel("rg1", "Lifted", "Bright Eyes", "2002")] if offset == 0 else [_rel("rg2", "Capacity", "Big Thief", "2017")]
            return httpx.Response(200, json={"release-count": 2, "releases": rels})
        return httpx.Response(404)

    http = ProviderHttp("test", transport=httpx.MockTransport(handler))
    catalog = LabelCatalog(http, str(tmp_path))
    entry = asyncio.run(catalog.catalog("Saddle Creek", ["owned-rel"]))
    assert entry["mbid"] == LABEL and [i["title"] for i in entry["items"]] == ["Capacity", "Lifted"]
    n = len(calls)
    again = asyncio.run(LabelCatalog(http, str(tmp_path)).catalog("Saddle Creek", ["owned-rel"]))  # from the file
    assert again["items"] == entry["items"] and len(calls) == n


def test_unknown_label_is_none(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/label"):
            return httpx.Response(200, json={"labels": [{"id": LABEL, "name": "Saddle Creek Records Japan"}]})
        return httpx.Response(404)

    http = ProviderHttp("test", transport=httpx.MockTransport(handler))
    assert asyncio.run(LabelCatalog(http, str(tmp_path)).catalog("Saddle Creek", [])) is None
