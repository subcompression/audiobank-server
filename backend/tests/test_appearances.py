"""MusicBrainz "appears on": provider parsing and the artist page section."""

from __future__ import annotations

import asyncio

import httpx
import pytest

import app.providers.musicbrainz as mb
from app.providers.http import ProviderHttp
from app.providers.musicbrainz import Appearance, AppearancesResult, MusicBrainzProvider
from tests.test_step2 import FakeCredits, _install_fakes

ARTIST = "mb-colin"


def _rg(rg_id, title, primary="Album", secondary=()):
    return {"id": rg_id, "title": title, "primary-type": primary, "secondary-types": list(secondary)}


def _release(rel_id, rg, date, status="Official", credit="Radiohead"):
    return {"id": rel_id, "status": status, "date": date, "release-group": rg,
            "artist-credit": [{"name": credit, "joinphrase": ""}]}


LOOKUP = {
    "id": ARTIST,
    "relations": [
        {"type": "instrument", "target-type": "recording", "attributes": ["bass guitar"],
         "recording": {"id": "rec-1", "title": "Airbag"}},
        {"type": "instrument", "target-type": "recording", "attributes": ["bass synthesizer"],
         "recording": {"id": "rec-2", "title": "Paranoid Android"}},
        {"type": "photography", "target-type": "release", "release": {"id": "rel-photo"}},  # not musical
        {"type": "producer", "target-type": "release", "release": {"id": "rel-9"}},
    ],
}
OKC = _rg("rg-okc", "OK Computer")
RECORDINGS = {
    "recordings": [
        {"id": "rec-1", "releases": [
            # the compilation must not win over the original album
            _release("r-best", _rg("rg-best", "The Best Of", secondary=["Compilation"]), "2008-06-02"),
            _release("r-okc", OKC, "1997-05-21"),
        ]},
        {"id": "rec-2", "releases": [_release("r-okc2", OKC, "1997-06-16")]},
        {"id": "rec-unknown", "releases": [_release("r-x", _rg("rg-x", "Other"), "2000")]},
    ]
}
RELEASES = {"releases": [_release("rel-9", _rg("rg-tamino", "Live at Ancienne Belgique", "EP", ["Live"]),
                                  "2019-03-01", credit="Tamino")]}


def _provider(handler, monkeypatch) -> MusicBrainzProvider:
    monkeypatch.setattr(mb, "MIN_INTERVAL_S", 0)

    async def no_sleep(_s):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    return MusicBrainzProvider(ProviderHttp("t", transport=httpx.MockTransport(handler)))


def test_appearances_parsing(monkeypatch):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path, q = request.url.path, request.url.params.get("query", "")
        seen.append(path)
        if path.endswith("/artist") and q:
            return httpx.Response(200, json={"artists": [
                {"id": ARTIST, "name": "Colin Greenwood", "score": 100},
                {"id": "mb-other", "name": "Colin Greenwood Trio", "score": 80},
            ]})
        if path.endswith(f"/artist/{ARTIST}"):
            return httpx.Response(200, json=LOOKUP)
        if path.endswith("/recording"):
            assert q.startswith("rid:(") and "rec-1 OR rec-2" in q
            return httpx.Response(200, json=RECORDINGS)
        if path.endswith("/release"):
            assert q == "reid:(rel-9)"  # photography credit left out
            return httpx.Response(200, json=RELEASES)
        return httpx.Response(404)

    provider = _provider(handler, monkeypatch)
    res = asyncio.run(provider.artist_appearances(None, "Colin Greenwood"))
    assert res is not None and res.artist_mbid == ARTIST and res.resolved_mbid and res.complete
    by_title = {a.title: a for a in res.appearances}
    assert set(by_title) == {"OK Computer", "Live at Ancienne Belgique"}
    okc = by_title["OK Computer"]
    assert okc.year == 1997 and okc.recordings == {"rec-1", "rec-2"}
    assert okc.roles == {"instrument": {"bass guitar", "bass synthesizer"}}
    tamino = by_title["Live at Ancienne Belgique"]
    assert tamino.artist_credit == "Tamino" and tamino.release_wide and tamino.secondary_types == ["Live"]
    assert tamino.roles == {"producer": set()}


def test_ambiguous_name_is_not_guessed(monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"artists": [
            {"id": "a", "name": "John Smith", "score": 100}, {"id": "b", "name": "John Smith", "score": 100},
        ]})

    assert asyncio.run(_provider(handler, monkeypatch).artist_appearances(None, "John Smith")) is None


def test_busy_server_keeps_partial_result(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith(f"/artist/{ARTIST}"):
            return httpx.Response(200, json=LOOKUP)
        if path.endswith("/release"):
            return httpx.Response(200, json=RELEASES)
        return httpx.Response(503, headers={"Retry-After": "1"}, json={"error": "busy"})

    res = asyncio.run(_provider(handler, monkeypatch).artist_appearances(ARTIST, "Colin Greenwood"))
    assert res is not None and res.complete is False
    assert [a.title for a in res.appearances] == ["Live at Ancienne Belgique"]


class AppearanceCredits(FakeCredits):
    def __init__(self):
        super().__init__()
        self.appearance_calls = 0

    async def artist_appearances(self, mbid, name):
        self.appearance_calls += 1
        okc = Appearance("rg-kob", "Kind of Blue", "Miles Davis", 1959, "Album", [])
        okc.add_role("instrument", "trumpet")
        okc.recordings = {"rec-1", "rec-2"}
        guest = Appearance("rg-guest", "Somethin' Else", "Cannonball Adderley", 1958, "Album", [])
        guest.add_role("instrument", "trumpet")
        guest.add_role("composer", None)
        return AppearancesResult(mbid or "mb-miles", mbid is None, [okc, guest])


@pytest.fixture
def appearance_client(client):
    _install_fakes(client)
    credits = AppearanceCredits()
    client.app.state.providers.credits = credits
    client.app.state.enrichment.providers.credits = credits
    return client, credits


def test_artist_page_lists_appearances(appearance_client):
    client, credits = appearance_client
    album = client.get("/api/albums/lms/77", params={"wait": True}).json()  # gives Kind of Blue its rg mbid
    miles = album["artists"][0]

    body = client.get(f"/api/artists/{miles['id']}", params={"wait": True}).json()
    assert body["sources"]["musicbrainz_appearances"]["status"] == "ok"
    apps = body["appearances"]
    assert [a["title"] for a in apps] == ["Somethin' Else", "Kind of Blue"]  # by year
    guest, kob = apps
    assert guest["album"] is None and guest["artist_credit"] == "Cannonball Adderley"
    assert guest["roles"] == [{"role": "composer", "details": []}, {"role": "instrument", "details": ["trumpet"]}]
    # known release group -> linked to the library album
    assert kob["album"]["id"] == album["id"] and kob["track_count"] == 2

    # cached for 30 days
    client.get(f"/api/artists/{miles['id']}", params={"wait": True})
    assert credits.appearance_calls == 1
