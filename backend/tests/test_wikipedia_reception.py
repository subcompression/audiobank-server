"""Wikipedia reception: article lookup via Wikidata/search, reception section, ratings box; Uncut 403 pause."""

import asyncio

import httpx
import pytest

from app.providers.base import AlbumQuery, RateLimitedError
from app.providers.http import ProviderHttp
from app.providers.uncut import UncutProvider
from app.providers.wikipedia_reception import (
    WikipediaReceptionProvider,
    excerpt,
    infobox_artist_matches,
    parse_ratings,
    reception_section,
)

WIKITEXT = """{{Infobox album
| name = Repetition
| type = studio
| artist = [[Unwound]]
| released = 1996
}}
'''''Repetition''''' is the sixth album by [[Unwound]].
== Critical reception ==
{{Music ratings
| rev1 = [[AllMusic]]
| rev1score = {{Rating|4.5|5}}<ref name="AllMusic review"/>
| rev2 = ''[[The Boston Phoenix]]''
| rev2score = {{Rating|3|4}}<ref>{{cite web|url=x|title=y}}</ref>
| rev3 = ''[[Pitchfork (website)|Pitchfork]]''
| rev3Score = 8.5/10
| rev4 = ''[[Robert Christgau]]''
| rev4score = {{Rating-Christgau|honorable}} A−
}}
"""

EXTRACT = """Repetition is the sixth album by Unwound.

== Recording and release ==
Recorded at Avast.

== Critical reception ==
Repetition was well received by critics. AllMusic praised its range.

=== Legacy ===
It is now considered a landmark of the genre.

== Track listing ==
1. Message Received
"""


def test_ratings_box():
    assert parse_ratings(WIKITEXT) == [
        {"source": "AllMusic", "score": 4.5, "max": 5.0},
        {"source": "The Boston Phoenix", "score": 3.0, "max": 4.0},
        {"source": "Pitchfork", "score": 8.5, "max": 10.0},
        {"source": "Robert Christgau", "text": "A−"},
    ]


def test_reception_section_with_subsections():
    heading, text = reception_section("en", EXTRACT)
    assert heading == "Critical reception"
    assert text == "Repetition was well received by critics. AllMusic praised its range.\n\n" \
                   "It is now considered a landmark of the genre."
    assert reception_section("de", "== Rezeption ==\nDas Album wurde gelobt.\n== Titelliste ==\n1. A") == \
        ("Rezeption", "Das Album wurde gelobt.")


def test_excerpt_keeps_whole_paragraphs_and_sentences():
    assert excerpt("A short one.\n\n" + "B" * 800) == "A short one."
    long = "First sentence here. " * 60
    cut = excerpt(long, 200)
    assert cut.endswith(".") and len(cut) <= 200


def test_infobox_artist():
    assert infobox_artist_matches(WIKITEXT, "Unwound")
    assert not infobox_artist_matches(WIKITEXT, "Radiohead")


def _wiki_transport(seen: list[str]):
    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.params
        seen.append(f"{request.url.host} {p.get('action')} {p.get('list') or p.get('prop') or ''}")
        if request.url.host == "www.wikidata.org" and p.get("list") == "search":
            return httpx.Response(200, json={"query": {"search": [{"title": "Q123"}]}})
        if request.url.host == "www.wikidata.org":
            return httpx.Response(200, json={"entities": {"Q123": {"sitelinks": {
                "enwiki": {"title": "Repetition (Unwound album)"}}}}})
        if p.get("list") == "search":
            return httpx.Response(200, json={"query": {"search": [{"title": "Repetition (Unwound album)"}]}})
        return httpx.Response(200, json={"query": {"pages": [{
            "title": "Repetition (Unwound album)", "extract": EXTRACT,
            "revisions": [{"slots": {"main": {"content": WIKITEXT}}}]}]}})
    return httpx.MockTransport(handler)


def test_found_via_wikidata():
    seen: list[str] = []
    provider = WikipediaReceptionProvider(ProviderHttp("test", transport=_wiki_transport(seen)), ["en", "de"])
    r = asyncio.run(provider.find_review(AlbumQuery("Unwound", "Repetition", 1996, "rg-mbid")))
    assert r is not None and r.source == "wikipedia"
    assert r.url == "https://en.wikipedia.org/wiki/Repetition_%28Unwound_album%29#Critical_reception"
    assert r.ratings[0] == {"source": "AllMusic", "score": 4.5, "max": 5.0}
    assert r.excerpt.startswith("Repetition was well received")
    assert not any("wikipedia.org query search" in s for s in seen)  # no guessing when Wikidata knows it


def test_found_via_search_without_mbid():
    provider = WikipediaReceptionProvider(ProviderHttp("test", transport=_wiki_transport([])), ["en"])
    r = asyncio.run(provider.find_review(AlbumQuery("Unwound", "Repetition")))
    assert r is not None and r.headline == "Repetition (Unwound album)"


def test_search_rejects_other_artists_album():
    provider = WikipediaReceptionProvider(ProviderHttp("test", transport=_wiki_transport([])), ["en"])
    assert asyncio.run(provider.find_review(AlbumQuery("Radiohead", "Repetition"))) is None


def test_uncut_403_pauses_host():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(403)

    http = ProviderHttp("test", transport=httpx.MockTransport(handler))
    uncut = UncutProvider(http, min_interval_s=0, forbidden_backoff_s=1800)
    with pytest.raises(RateLimitedError):
        asyncio.run(uncut.search_urls(AlbumQuery("Unwound", "Repetition")))
    n = len(calls)
    with pytest.raises(RateLimitedError):  # paused: fails fast without asking the site again
        asyncio.run(uncut.search_urls(AlbumQuery("Unwound", "Challenge for a Civilized Society")))
    assert len(calls) == n


def test_disabled_without_contact():
    from app.providers.base import ProviderDisabledError

    provider = WikipediaReceptionProvider(ProviderHttp("test", transport=_wiki_transport([])), ["en"], enabled=False)
    with pytest.raises(ProviderDisabledError):
        asyncio.run(provider.find_review(AlbumQuery("Unwound", "Repetition")))