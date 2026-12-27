from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.providers.base import AlbumQuery, ArtistQuery, ProviderDisabledError
from app.providers.http import ProviderHttp
from app.providers.jsonld import extract_article
from app.providers.listenbrainz import ListenBrainzProvider
from app.providers.matching import album_match_confidence, normalize, slugify, truncate
from app.providers.musicbrainz import parse_release_credits
from app.providers.pitchfork import PitchforkProvider


def run(coro):
    return asyncio.run(coro)


REVIEW_HTML = """
<html><head><title>x</title>
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"Review",
 "headline":"Radiohead: In Rainbows Album Review",
 "description":"A record of startling intimacy and warmth.",
 "datePublished":"2007-10-15T00:00:00.000Z",
 "author":[{"@type":"Person","name":"Mark Pytlik"}],
 "itemReviewed":{"@type":"MusicAlbum","name":"In Rainbows"},
 "reviewRating":{"@type":"Rating","ratingValue":"9.3","bestRating":"10"}}
</script></head><body></body></html>
"""

SOFT_404_HTML = "<html><head><meta property='og:title' content='Page not found'></head></html>"


# ----------------------------------------------------------------- matching


def test_normalize_and_slug():
    assert normalize("The Köln Concert (Deluxe Edition)") == "koln concert"
    assert normalize("Kind of Blue - 2009 Remaster") == "kind of blue"
    assert slugify("Sigur Rós") == "sigur-ros"
    assert slugify("Don't Stop") == "dont-stop"


def test_album_match_confidence():
    assert album_match_confidence("Radiohead", "In Rainbows", "Radiohead: In Rainbows") >= 0.9
    assert album_match_confidence("Radiohead", "In Rainbows", "Björk: Homogenic") < 0.6


def test_truncate():
    assert truncate("a " * 400, 20).endswith("…")
    assert truncate(None) is None


# ------------------------------------------------------------------ jsonld


def test_extract_article_jsonld():
    art = extract_article(REVIEW_HTML)
    assert art.rating == 9.3 and art.best_rating == 10
    assert art.author == "Mark Pytlik"
    assert art.item_name == "In Rainbows"
    assert art.published_at.year == 2007


# --------------------------------------------------------------- pitchfork


def _pitchfork(routes: dict[str, tuple[int, str]]) -> tuple[PitchforkProvider, list[str]]:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        seen.append(url)
        if url.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nDisallow: /search/\n")
        if "feed" in url:
            return httpx.Response(200, text="<rss><channel></channel></rss>")
        status, body = routes.get(url, (404, ""))
        return httpx.Response(status, text=body)

    http = ProviderHttp("test-agent", transport=httpx.MockTransport(handler))
    return PitchforkProvider(http, min_interval_s=0), seen


def test_pitchfork_finds_review_by_slug():
    provider, _ = _pitchfork(
        {"https://pitchfork.com/reviews/albums/radiohead-in-rainbows/": (200, REVIEW_HTML)}
    )
    review = run(provider.find_review(AlbumQuery("Radiohead", "In Rainbows (Deluxe Edition)")))
    assert review is not None
    assert review.score == 9.3 and review.score_normalized == 93
    assert review.excerpt.startswith("A record")
    assert review.match_confidence >= 0.8


def test_pitchfork_rejects_soft_404():
    provider, _ = _pitchfork(
        {"https://pitchfork.com/reviews/albums/radiohead-in-rainbows/": (200, SOFT_404_HTML)}
    )
    assert run(provider.find_review(AlbumQuery("Radiohead", "In Rainbows"))) is None


def test_scrapers_can_be_disabled():
    provider, seen = _pitchfork({})
    provider.enabled = False
    with pytest.raises(ProviderDisabledError):
        run(provider.find_review(AlbumQuery("a", "b")))
    assert seen == []


PF_STATE_HTML = """
<html><head><script type="application/ld+json">
{"@type":"Review","headline":"In Rainbows","author":[{"name":"Mark Pytlik"}],
 "datePublished":"2007-10-15T02:00:01.000-04:00",
 "itemReviewed":{"@type":"MusicRecording","name":"Radiohead: In Rainbows"}}
</script></head><body><script>window.__PRELOADED_STATE__ = {"x":{"musicRating":{"isBestNewMusic":true,
"isBestNewReissue":false,"score":9.3}},"recircs":[{"musicRating":{"isBestNewMusic":false,
"isBestNewReissue":false,"score":5.1}}]};</script></body></html>
"""

UNCUT_2008_HTML = """
<html><head><meta property="og:title" content="Radiohead - In Rainbows - UNCUT">
<meta property="article:published_time" content="2008-01-04T17:30:25+00:00"></head><body>
<span itemprop="review" itemscope><span itemprop="author" itemscope><meta itemprop="name" content="Uncut"></span>
<span itemprop="reviewRating" itemscope><meta itemprop="ratingValue" content="4">
<meta itemprop="bestRating" content="10"></span></span></body></html>
"""


def test_pitchfork_score_from_preloaded_state():
    provider, _ = _pitchfork({"https://pitchfork.com/reviews/albums/10785-in-rainbows/": (200, PF_STATE_HTML)})
    review = run(provider.fetch_review(
        "https://pitchfork.com/reviews/albums/10785-in-rainbows/", AlbumQuery("Radiohead", "In Rainbows")
    ))
    assert review.score == 9.3 and review.accolade == "Best New Music" and review.author == "Mark Pytlik"


def test_pitchfork_sitemap_index_finds_old_review(tmp_path):
    sitemap = """<urlset><url><loc>https://pitchfork.com/reviews/albums/10785-in-rainbows/</loc></url>
    <url><loc>https://pitchfork.com/reviews/albums/10988-in-rainbows-cd-2/</loc></url>
    <url><loc>https://pitchfork.com/features/lists/foo/</loc></url></urlset>"""
    routes = {f"https://pitchfork.com/sitemap-2007-{m:02d}.xml": (200, sitemap if m == 10 else "<urlset/>")
              for m in range(1, 13)}
    routes |= {f"https://pitchfork.com/sitemap-2008-{m:02d}.xml": (200, "<urlset/>") for m in range(1, 13)}
    routes["https://pitchfork.com/reviews/albums/10785-in-rainbows/"] = (200, PF_STATE_HTML)
    provider, seen = _pitchfork(routes)
    provider.index.cache_file = tmp_path / "pf.json"

    review = run(provider.find_review(AlbumQuery("Radiohead", "In Rainbows", year=2007)))
    assert review.url.endswith("10785-in-rainbows/") and review.score == 9.3
    assert "foo" not in str(provider.index.months)
    assert (tmp_path / "pf.json").exists()  # past months are persisted
    # /search is never used (disallowed by robots.txt)
    assert not any("/search" in u for u in seen)


def test_uncut_microdata_and_old_star_scale():
    from app.providers.uncut import UncutProvider

    def handler(req):
        url = str(req.url)
        if url.endswith("robots.txt"):
            return httpx.Response(200, text="User-agent: *\nDisallow:\n")
        return httpx.Response(200, text=UNCUT_2008_HTML)

    provider = UncutProvider(ProviderHttp("t", transport=httpx.MockTransport(handler)), min_interval_s=0)
    review = run(provider.fetch_review("https://www.uncut.co.uk/reviews/radiohead-in-rainbows-8892/",
                                       AlbumQuery("Radiohead", "In Rainbows")))
    assert review.score == 4 and review.score_max == 5 and review.score_normalized == 80


def test_variant_penalty_prefers_original_album():
    original = album_match_confidence("Radiohead", "In Rainbows", "Radiohead - In Rainbows - UNCUT")
    boxset = album_match_confidence("Radiohead", "In Rainbows", "Radiohead - In Rainbows Discbox/CD Box Set/USB")
    assert original >= 0.9 and boxset < 0.8
    # ...but not when the variant word is part of the album title itself
    assert album_match_confidence("Neil Young", "Live Rust", "Neil Young: Live Rust") >= 0.9


def test_http_retries_short_503():
    attempts = []

    def handler(req):
        attempts.append(1)
        if len(attempts) == 1:
            return httpx.Response(503, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"ok": True})

    http = ProviderHttp("t", transport=httpx.MockTransport(handler))
    resp = run(http.get("musicbrainz", "https://mb.test/x"))
    assert resp.status_code == 200 and len(attempts) == 2


# ------------------------------------------------------------- listenbrainz

CAN = "f7a85b2e-6d4f-4a05-bf06-b0d1b1d8b1a1"


def test_listenbrainz_context():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.host))
        if req.url.host == "labs.api.listenbrainz.org":
            assert req.url.params["artist_mbids"] == CAN
            return httpx.Response(200, json=[
                {"artist_mbid": "neu", "name": "Neu!", "score": 800},
                {"artist_mbid": "faust", "name": "Faust", "score": 400},
                {"artist_mbid": CAN, "name": "Can", "score": 1000},  # itself: dropped
            ])
        if req.url.host == "api.listenbrainz.org":
            assert json.loads(req.content) == {"artist_mbids": [CAN]}
            return httpx.Response(200, json=[{"artist_mbid": CAN, "total_user_count": 900, "total_listen_count": 5}])
        return httpx.Response(200, json={"genres": [{"name": "Krautrock", "count": 7}, {"name": "rock", "count": 0}],
                                         "tags": [{"name": "german", "count": 9}]})

    provider = ListenBrainzProvider(ProviderHttp("t", transport=httpx.MockTransport(handler)))
    ctx = run(provider.get_artist_context(ArtistQuery("Can", mbid=CAN)))
    assert ctx.source == "listenbrainz"
    assert (ctx.listeners, ctx.playcount) == (900, 5)
    assert [(t.name, t.weight) for t in ctx.tags] == [("krautrock", 7)]  # genres win over free tags
    assert [(s.name, s.mbid, s.match) for s in ctx.similar] == [("Neu!", "neu", 1.0), ("Faust", "faust", 0.5)]
    assert ("POST", "api.listenbrainz.org") in seen


def test_listenbrainz_tags_filled_up_from_wikidata():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "musicbrainz.org":
            return httpx.Response(200, json={
                "genres": [{"name": "pop", "count": 2}],
                "relations": [{"type": "wikidata", "url": {"resource": "https://www.wikidata.org/wiki/Q260336"}}],
            })
        assert req.url.host == "www.wikidata.org"
        if req.url.params["props"] == "claims":
            return httpx.Response(200, json={"entities": {"Q260336": {"claims": {"P136": [
                {"mainsnak": {"datavalue": {"value": {"id": "Q43343"}}}},
                {"mainsnak": {"datavalue": {"value": {"id": "Q8341"}}}},
                {"mainsnak": {"datavalue": {"value": {"id": "Q37073"}}}},
            ]}}}})
        return httpx.Response(200, json={"entities": {
            "Q43343": {"labels": {"en": {"value": "folk music"}}},
            "Q8341": {"labels": {"en": {"value": "jazz"}}},
            "Q37073": {"labels": {"en": {"value": "pop music"}}},  # already there as "pop"
        }})

    provider = ListenBrainzProvider(ProviderHttp("t", transport=httpx.MockTransport(handler)))
    tags = run(provider._tags("mb-sophie"))
    assert [(t.name, t.weight) for t in tags] == [("pop", 2), ("folk", 1), ("jazz", 1)]


def test_listenbrainz_needs_mbid():
    def handler(req: httpx.Request) -> httpx.Response:  # pragma: no cover - must not be called
        raise AssertionError(req.url)

    provider = ListenBrainzProvider(ProviderHttp("t", transport=httpx.MockTransport(handler)))
    assert run(provider.get_artist_context(ArtistQuery("nobody"))) is None


# ------------------------------------------------------------- musicbrainz

MB_RELEASE = json.loads(
    """
{"id":"rel-1",
 "label-info":[{"catalog-number":"CL 1355","label":{"name":"Columbia"}}],
 "relations":[
   {"target-type":"artist","type":"producer","attributes":[],"artist":{"id":"a-macero","name":"Teo Macero"}},
   {"target-type":"place","type":"recorded at","begin":"1959-03-02","end":"1959-04-22",
    "place":{"id":"p-1","name":"Columbia 30th Street Studio"}}
 ],
 "media":[{"position":1,"tracks":[{"position":1,"title":"So What","recording":{
   "id":"rec-1","title":"So What","relations":[
     {"target-type":"artist","type":"instrument","attributes":["tenor saxophone"],
      "artist":{"id":"a-coltrane","name":"John Coltrane"}},
     {"target-type":"artist","type":"recording","attributes":[],"artist":{"id":"a-fred","name":"Fred Plaut"}},
     {"target-type":"place","type":"recorded at","place":{"id":"p-1","name":"Columbia 30th Street Studio"}},
     {"target-type":"work","type":"performance","work":{"relations":[
        {"target-type":"artist","type":"composer","artist":{"id":"a-miles","name":"Miles Davis"}}]}}
   ]}}]}]}
"""
)


def test_parse_release_credits():
    credits = parse_release_credits("rg-1", MB_RELEASE)
    assert credits.label == "Columbia" and credits.catalog_number == "CL 1355"
    by_name = {c.artist_name: c for c in credits.credits}
    assert by_name["Teo Macero"].role == "producer" and by_name["Teo Macero"].scope == "release"
    assert by_name["John Coltrane"].role == "instrument"
    assert by_name["John Coltrane"].role_detail == "tenor saxophone"
    assert by_name["John Coltrane"].track_number == 1
    assert by_name["Fred Plaut"].role == "engineer" and by_name["Fred Plaut"].role_detail == "recording"
    assert by_name["Miles Davis"].role == "composer"
    assert len(credits.places) == 1  # deduplicated
    assert credits.places[0].begin_date == "1959-03-02"


def test_popular_albums_leaves_out_live_and_compilations_in_the_query():
    import asyncio

    from app.providers.musicbrainz import MusicBrainzProvider

    seen = {}

    async def fake(self, path, **params):
        seen.update(params)
        return {"release-groups": [
            {"id": "a", "title": "Californication", "count": 39, "first-release-date": "1999",
             "artist-credit": [{"name": "RHCP", "artist": {"id": "x", "name": "RHCP"}}]},
            {"id": "b", "title": "Live Bootleg", "count": 50, "secondary-types": ["Live"],
             "artist-credit": [{"name": "RHCP", "artist": {"id": "x", "name": "RHCP"}}]},
        ]}

    mb = MusicBrainzProvider.__new__(MusicBrainzProvider)
    mb._get_patiently = fake.__get__(mb)
    albums = asyncio.run(mb.popular_albums("x"))
    assert [a["title"] for a in albums] == ["Californication"]
    assert 'NOT secondarytype:"live"' in seen["query"] and 'NOT secondarytype:"compilation"' in seen["query"]

def test_press_sites_are_read_only_when_switched_on(tmp_path):
    from app.config import Settings
    from app.providers import build_providers

    def on(**kw):
        settings = Settings(_env_file=None, data_dir=str(tmp_path), contact="contact@me.example", **kw)
        return {p.name for p in build_providers(settings, None).reviews if p.enabled}

    assert on() == {"wikipedia_album"}
    assert on(press_reviews_enabled=True) == {"wikipedia_album", "pitchfork", "uncut"}
    assert on(press_reviews_enabled=True, scrapers_enabled=False) == {"wikipedia_album"}


def test_empty_service_addresses_mean_the_defaults():
    from app.config import Settings

    settings = Settings(_env_file=None, nominatim_url="", overpass_url="https://osm.example/api", source_url="")
    assert "nominatim.openstreetmap.org" in settings.nominatim_url and settings.source_url.startswith("https://")
    assert settings.overpass_url == "https://osm.example/api"
