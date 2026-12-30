"""Linked bios, artist image, play history, new releases and the home endpoint."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import httpx

import app.providers.musicbrainz as mb
from app.db.models import Artist, NewRelease
from app.providers.http import ProviderHttp
from app.providers.musicbrainz import MusicBrainzProvider, RecentRelease
from app.providers.wikipedia import WikipediaProvider, commons_image, parse_lead
from app.services.enrichment import now_utc
from app.services.events import LMSEvent
from tests.conftest import KITCHEN, PLAYER
from tests.test_step2 import FakeCredits, _install_fakes

LEAD = """<div class="mw-parser-output">
<table class="infobox"><tr><td><a href="/wiki/Oxford">Oxford</a></td></tr></table>
<p class="mw-empty-elt"></p>
<p><b>Radiohead</b> are an English rock band formed in <a href="/wiki/Abingdon-on-Thames">Abingdon</a>
in 1985. The band consists of <a href="/wiki/Thom_Yorke" title="Thom Yorke">Thom Yorke</a>,
<a href="/wiki/Jonny_Greenwood">Jonny Greenwood</a><sup class="reference"><a href="#cite-1">[1]</a></sup>
and <a href="/wiki/File:x.jpg">a file</a>.</p>
<p>They side-projected as <a href="/wiki/The_Smile_(band)">the Smile</a>.</p>
</div>"""


def test_parse_lead_keeps_article_links_only():
    paragraphs = parse_lead(LEAD)
    assert len(paragraphs) == 2  # infobox and empty paragraphs are skipped
    first = paragraphs[0]
    text = "".join(s["t"] for s in first)
    assert text.startswith("Radiohead are an English rock band") and "[1]" not in text and "  " not in text
    assert [(s["t"], s["w"]) for s in first if "w" in s] == [
        ("Abingdon", "Abingdon-on-Thames"), ("Thom Yorke", "Thom Yorke"), ("Jonny Greenwood", "Jonny Greenwood"),
    ]
    assert paragraphs[1][1] == {"t": "the Smile", "w": "The Smile (band)"}


def test_commons_image_only_free_files():
    free = {
        "originalimage": {"source": "https://upload.wikimedia.org/wikipedia/commons/d/d6/Max.jpg?utm=1", "width": 3000},
        "thumbnail": {"source": "https://upload.wikimedia.org/wikipedia/commons/thumb/d/d6/Max.jpg/320px-Max.jpg?u=2"},
    }
    url, page = commons_image(free)
    assert url == "https://upload.wikimedia.org/wikipedia/commons/thumb/d/d6/Max.jpg/960px-Max.jpg"
    assert page == "https://commons.wikimedia.org/wiki/File:Max.jpg"
    non_free = {"originalimage": {"source": "https://upload.wikimedia.org/wikipedia/en/1/1a/Logo.png"}}
    assert commons_image(non_free) == (None, None)


def test_allowed_thumb_moves_stored_800px_urls():
    """Wikimedia refuses widths outside its thumbnail steps; URLs stored with 800px are moved up."""
    from app.providers.wikipedia import allowed_thumb
    base = "https://upload.wikimedia.org/wikipedia/commons/thumb/1/12/R.jpg/{}px-R.jpg"
    assert allowed_thumb(base.format(800)) == base.format(960)
    assert allowed_thumb(base.format(960)) == base.format(960)
    assert allowed_thumb(base.format(400)) == base.format(500)
    original = "https://upload.wikimedia.org/wikipedia/commons/1/12/R.jpg"
    assert allowed_thumb(original) == original


def test_wikipedia_links_people_and_bands(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        params = request.url.params
        if "/page/summary/" in url:
            return httpx.Response(200, json={
                "title": "Radiohead", "extract": "Radiohead are an English rock band.", "description": "English rock band",
                "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Radiohead"}},
            })
        if params.get("action") == "parse":
            return httpx.Response(200, json={"parse": {"text": LEAD}})
        if params.get("action") == "query":
            assert set(params["titles"].split("|")) == {
                "Abingdon-on-Thames", "Thom Yorke", "Jonny Greenwood", "The Smile (band)"}
            return httpx.Response(200, json={"query": {
                "redirects": [{"from": "Jonny Greenwood", "to": "Jonny Greenwood (musician)"}],
                "pages": [
                    {"title": "Abingdon-on-Thames", "pageprops": {"wikibase_item": "Q1"}},
                    {"title": "Thom Yorke", "pageprops": {"wikibase_item": "Q2"}},
                    {"title": "Jonny Greenwood (musician)", "pageprops": {"wikibase_item": "Q3"}},
                    {"title": "The Smile (band)", "pageprops": {"wikibase_item": "Q4"}},
                ]}})
        if "query.wikidata.org" in url:
            assert "wd:Q1" in params["query"]
            return httpx.Response(200, json={"results": {"bindings": [
                {"item": {"value": "http://www.wikidata.org/entity/Q2"}, "mbid": {"value": "mb-thom"}},
                {"item": {"value": "http://www.wikidata.org/entity/Q3"}},
                {"item": {"value": "http://www.wikidata.org/entity/Q4"}, "mbid": {"value": "mb-smile"}},
            ]}})
        return httpx.Response(404)

    import app.providers.wikipedia as wp

    monkeypatch.setattr(wp, "WIKI_INTERVAL_S", 0)
    provider = WikipediaProvider(ProviderHttp("t", transport=httpx.MockTransport(handler)), ["en"])
    from app.providers.base import ArtistQuery

    bio = asyncio.run(provider.get_bio(ArtistQuery("Radiohead")))
    links = [(s["t"], s.get("a"), s.get("mbid")) for p in bio.paragraphs for s in p if s["t"] != " "]
    assert ("Abingdon", None, None) in links  # a place: plain text
    assert ("Thom Yorke", "Thom Yorke", "mb-thom") in links
    assert ("Jonny Greenwood", "Jonny Greenwood", None) in links  # "(musician)" stripped
    assert ("the Smile", "The Smile", "mb-smile") in links
    assert all("w" not in s for p in bio.paragraphs for s in p)


def test_combined_names():
    from app.providers.wikipedia import is_combined_name

    assert is_combined_name("Bill Evans, Jim Hall")
    assert is_combined_name("Massive Attack feat. Horace Andy")
    assert not is_combined_name("Earth, Wind & Fire")
    assert not is_combined_name("Crosby, Stills, Nash & Young")
    assert not is_combined_name("Radiohead")


def test_host_back_off_sends_nothing_until_retry_after():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(429, headers={"Retry-After": "60"})

    http = ProviderHttp("t", transport=httpx.MockTransport(handler))
    from app.providers.base import RateLimitedError

    for _ in range(3):
        try:
            asyncio.run(http.get("wikipedia", "https://en.wikipedia.org/a"))
        except RateLimitedError:
            pass
    assert len(calls) == 1  # the 2nd and 3rd request never left the house
    # other hosts are not affected
    assert http.limiter.blocked_for("musicbrainz.org") == 0


def test_recent_release_groups_filters(monkeypatch):
    monkeypatch.setattr(mb, "MIN_INTERVAL_S", 0)

    def rg(rid, title, date, artist, primary="Album", secondary=()):
        return {"id": rid, "title": title, "first-release-date": date, "primary-type": primary,
                "secondary-types": list(secondary),
                "artist-credit": [{"name": artist, "joinphrase": "", "artist": {"id": f"mb-{artist}"}}]}

    def handler(request):
        q = request.url.params["query"]
        assert q.startswith("arid:(mb-a OR mb-b) AND firstreleasedate:[2025-12-17 TO ")
        return httpx.Response(200, json={"release-groups": [
            rg("1", "New Album", "2026-05-01", "a"),
            rg("2", "Upcoming EP", "2027-02-01", "b", "EP"),
            rg("3", "Best Of", "2026-01-01", "a", secondary=["Compilation"]),
            rg("4", "Radio Session", "2026-01-01", "a", "Broadcast"),
            rg("5", "Guest spot", "2026-01-01", "someone else"),
        ]})

    provider = MusicBrainzProvider(ProviderHttp("t", transport=httpx.MockTransport(handler)))
    found = asyncio.run(provider.recent_release_groups(["mb-a", "mb-b"], "2025-12-17"))
    assert sorted(r.title for r in found) == ["New Album", "Upcoming EP"]


class ReleaseCredits(FakeCredits):
    async def recent_release_groups(self, mbids, since):
        assert "mb-miles" in mbids
        day = lambda n: (now_utc() + timedelta(days=n)).date().isoformat()
        return [
            RecentRelease("rg-new", "Lost Sessions", "Miles Davis", "mb-miles", day(-20), "Album", []),
            RecentRelease("rg-kob", "Kind of Blue", "Miles Davis", "mb-miles", day(-30), "Album", []),
            RecentRelease("rg-old", "Older Sessions", "Miles Davis", "mb-miles", day(-90), "Album", []),
            RecentRelease("rg-later", "Later Sessions", "Miles Davis", "mb-miles", day(60), "Album", []),
            RecentRelease("rg-soon", "Soon Sessions", "Miles Davis", "mb-miles", day(5), "EP", []),
        ]


def test_home_recent_and_releases(client, fake_lms):
    import tests.conftest as c

    _install_fakes(client)
    credits = ReleaseCredits()
    client.app.state.providers.credits = credits
    client.app.state.enrichment.providers.credits = credits
    client.app.state.releases.providers = client.app.state.providers
    # identify Kind of Blue (gives Miles Davis his mbid and the album its release group)
    client.get("/api/albums/lms/77", params={"wait": True})

    # two synced players report the same song -> one history entry
    c.STATUS_STATE["playlist_loop"] = [{"playlist index": 0, "id": 1, "title": "So What", "artist": "Miles Davis",
                                       "album": "Kind of Blue", "album_id": 77, "coverid": "abc123"}]
    enrichment = client.app.state.enrichment
    client.portal.call(enrichment.handle_event, LMSEvent(PLAYER, ("playlist", "newsong", "So What", "0")))
    c.STATUS_STATE["sync_master"] = PLAYER
    c.STATUS_STATE["sync_slaves"] = KITCHEN
    client.portal.call(enrichment.handle_event, LMSEvent(KITCHEN, ("playlist", "newsong", "So What", "0")))

    assert client.portal.call(client.app.state.releases.refresh)["releases"] == 5
    body = client.get("/api/home").json()
    assert len(body["recent"]) == 1
    recent = body["recent"][0]
    assert recent["album"] == "Kind of Blue" and recent["lms_album_id"] == 77 and recent["coverid"] == "abc123"
    # announced first (soonest first), then the last two months; owned and older ones are left out
    assert [r["title"] for r in body["releases"]] == ["Soon Sessions", "Later Sessions", "Lost Sessions"]
    assert [r["upcoming"] for r in body["releases"]] == [True, True, False]
    assert body["releases"][0]["artist"]["name"] == "Miles Davis"
    assert body["releases_info"]["artists_tracked"] >= 1


def test_old_releases_are_hidden(client):
    async def seed():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            artist = Artist(name="Old Timer", in_library=True)
            session.add(artist)
            await session.flush()
            old = (now_utc() - timedelta(days=500)).date().isoformat()
            session.add(NewRelease(release_group_mbid="rg-old", artist_id=artist.id, title="Old", artist_credit="x",
                                   release_date=old, secondary_types=""))

    client.portal.call(seed)
    assert client.get("/api/home").json()["releases"] == []


def test_discover_ranks_shared_neighbours_and_skips_owned(client):
    from app.db.models import ArtistSimilar

    async def seed():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            can = Artist(name="Can", in_library=True, mbid="mb-can")
            faust = Artist(name="Faust", in_library=True, mbid="mb-faust")
            harmonia = Artist(name="Harmonia", in_library=True)  # owned, known by name only
            stranger = Artist(name="Not Mine", in_library=False)
            session.add_all([can, faust, harmonia, stranger])
            await session.flush()

            def sim(src, name, mbid, match, source="listenbrainz"):
                session.add(ArtistSimilar(artist_id=src.id, similar_name=name, similar_mbid=mbid,
                                          match=match, source=source))

            sim(can, "Neu!", "mb-neu", 0.6)
            sim(faust, "Neu!", "mb-neu", 0.7)          # shared by two of mine -> recommended
            sim(can, "Cluster", "mb-cluster", 0.5)
            sim(faust, "Cluster", "mb-cluster", 0.4)
            sim(can, "Famous Band", "mb-famous", 1.0)  # one link only -> not enough
            sim(can, "Faust", "mb-faust", 0.9)         # already mine (mbid)
            sim(faust, "Harmonia", None, 0.9)
            sim(can, "Harmonia", "mb-harmonia", 0.9)   # already mine (name)
            sim(stranger, "Neu!", "mb-neu", 1.0)       # not a library artist: ignored
            sim(stranger, "Cluster", "mb-cluster", 1.0)
            return can.id, faust.id

    can_id, faust_id = client.portal.call(seed)
    client.app.state.providers.context = SimpleNamespace(cached_popularity=None)  # no network
    body = client.get("/api/home").json()
    assert [d["name"] for d in body["discover"]] == ["Neu!", "Cluster"]
    neu = body["discover"][0]
    assert neu["mbid"] == "mb-neu" and neu["links"] == 2 and neu["score"] == 1.3
    assert [b["id"] for b in neu["because"]] == [faust_id, can_id]  # strongest link first
    assert body["discover_info"]["artists_analysed"] == 2

    # a household name is damped below a lesser-known shared neighbour
    async def popularity(mbids):
        return {"mb-neu": (500_000, 1), "mb-cluster": (1_000, 1)}

    client.app.state.providers.context = SimpleNamespace(cached_popularity=popularity)
    body = client.get("/api/home").json()
    assert [d["name"] for d in body["discover"]] == ["Cluster", "Neu!"]
    assert body["discover"][1]["listeners"] == 500_000


RG = "11111111-1111-1111-1111-111111111111"
RG2 = "22222222-2222-2222-2222-222222222222"
ARTIST = "33333333-3333-3333-3333-333333333333"


def _cover_http(client, covers: dict[str, bytes]):
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        rg = req.url.path.split("/")[2]
        if rg in covers:
            return httpx.Response(200, content=covers[rg], headers={"content-type": "image/jpeg"})
        return httpx.Response(404)

    client.app.state.http = ProviderHttp("t", transport=httpx.MockTransport(handler))
    return calls


def test_release_group_cover_is_cached_and_misses_remembered(client):
    calls = _cover_http(client, {RG: b"jpeg-bytes"})
    for _ in range(2):
        resp = client.get(f"/api/covers/release-group/{RG}")
        assert resp.status_code == 200 and resp.content == b"jpeg-bytes"
    for _ in range(2):
        assert client.get(f"/api/covers/release-group/{RG2}").status_code == 404
    assert calls == [f"/release-group/{RG}/front-250", f"/release-group/{RG2}/front-250"]  # one request each
    assert client.get("/api/covers/release-group/not-an-mbid").status_code == 422


def test_artist_cover_uses_best_known_album_with_a_scan(client):
    _cover_http(client, {RG2: b"second-album"})

    class Credits:
        async def best_known_albums(self, mbid):
            assert mbid == ARTIST
            return [RG, RG2]  # the best-known one has no scan yet

    client.app.state.providers.credits = Credits()
    resp = client.get(f"/api/covers/artist/{ARTIST}")
    assert resp.status_code == 200 and resp.content == b"second-album"


def test_best_known_albums_prefers_most_released_own_studio_album():
    def handler(req):
        return httpx.Response(200, json={"release-groups": [
            {"id": "rg-debut", "count": 3, "artist-credit": [{"artist": {"id": "mb-a"}}]},
            {"id": "rg-classic", "count": 19, "artist-credit": [{"artist": {"id": "mb-a"}}]},
            {"id": "rg-live", "count": 40, "secondary-types": ["Live"], "artist-credit": [{"artist": {"id": "mb-a"}}]},
            {"id": "rg-guest", "count": 50, "artist-credit": [{"artist": {"id": "mb-other"}}]},
        ]})

    provider = MusicBrainzProvider(ProviderHttp("t", transport=httpx.MockTransport(handler)))
    assert asyncio.run(provider.best_known_albums("mb-a")) == ["rg-classic", "rg-debut"]


def test_name_key_matches_sort_style_names():
    from app.api.home import name_key

    assert name_key("Rolling Stones, The") == name_key("The Rolling Stones") == "rolling stones"
    assert name_key("Ärzte, Die") == name_key("Die Ärzte")
    assert name_key("Theo Parrish") != name_key("Parrish")


def test_bio_links_and_image_in_artist_view(client):
    async def seed():
        from app.db.models import ArtistBio

        async with client.app.state.db_sessionmaker() as session, session.begin():
            artist = Artist(name="Max Richter")
            session.add(artist)
            await session.flush()
            session.add(ArtistBio(
                artist_id=artist.id, source="wikipedia", lang="en", title="Max Richter", summary="s",
                source_url="https://en.wikipedia.org/wiki/Max_Richter",
                paragraphs='[[{"t": "Studied with "}, {"t": "Berio", "a": "Luciano Berio", "mbid": "mb-berio"}]]',
                image_url="https://evil.example/x.jpg", image_page="https://commons.wikimedia.org/wiki/File:x.jpg",
            ))
            return artist.id

    artist_id = client.portal.call(seed)
    body = client.get(f"/api/artists/{artist_id}").json()
    assert body["bio"]["paragraphs"][0][1] == {"t": "Berio", "a": "Luciano Berio", "mbid": "mb-berio"}
    assert body["image"]["url"] == f"/api/artists/{artist_id}/image"
    # the proxy only fetches from Wikimedia hosts
    assert client.get(f"/api/artists/{artist_id}/image").status_code == 404


def test_by_name_with_mbid_keeps_namesakes_apart(client):
    a = client.get("/api/artists/by-name", params={"name": "John Smith"}).json()
    b = client.get("/api/artists/by-name", params={
        "name": "John Smith", "mbid": "11111111-2222-3333-4444-555555555555"}).json()
    assert a["id"] == b["id"] and b["mbid"] == "11111111-2222-3333-4444-555555555555"  # row adopted the id
    c = client.get("/api/artists/by-name", params={
        "name": "John Smith", "mbid": "99999999-2222-3333-4444-555555555555"}).json()
    assert c["id"] != a["id"]  # a different person of the same name


def test_parse_lead_drops_mediawiki_error_notices():
    from app.providers.wikipedia import parse_lead

    html = (
        '<div class="mw-parser-output"><p>Julien Baker is a musician.</p>'
        '<p><span class="error mw-ext-cite-error">Cite error: There are &lt;ref group=lower-alpha&gt; tags</span></p>'
        "<p>Cite error: no reflist template.</p></div>"
    )
    assert [[s["t"] for s in p] for p in parse_lead(html)] == [["Julien Baker is a musician."]]

def test_recent_plays_in_full(client):
    """One entry per album, newest first, also when the albums are far back in the history."""
    from datetime import timedelta

    from app.db.models import PlayHistory
    from app.services.enrichment import now_utc

    async def seed():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            start = now_utc()
            for i in range(900):  # 90 albums with ten titles each
                session.add(PlayHistory(player_id="p", title=f"T{i}", artist="A", album=f"Album {i // 10}",
                                        played_at=start - timedelta(minutes=i)))

    client.portal.call(seed)
    items = client.get("/api/home/recent").json()
    assert [i["album"] for i in items] == [f"Album {n}" for n in range(80)]
    assert "_url" not in items[0]
    assert len(client.get("/api/home/recent", params={"limit": 200}).json()) == 90
    assert len(client.get("/api/home").json()["recent"]) == 16
