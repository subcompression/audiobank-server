"""Artist photos: Wikidata's image as fallback, Lyrion's "Band, The", name linking, the one-off backfill."""

from __future__ import annotations

import asyncio
import hashlib

import httpx

import app.providers.wikipedia as wp
from app.providers.base import ArtistQuery, BioResult
from app.providers.http import ProviderHttp
from app.providers.wikipedia import WikipediaProvider, display_name, is_combined_name, wikidata_image


def test_sort_form_is_one_band():
    assert display_name("Allman Brothers Band, The") == "The Allman Brothers Band"
    assert display_name("Ärzte, Die") == "Die Ärzte"
    assert display_name("Radiohead") == "Radiohead"
    assert not is_combined_name("Allman Brothers Band, The")
    assert is_combined_name("44th Move, Alfa Mist, Richard Spaven")


def test_wikidata_image_builds_commons_thumbnail():
    entity = {"claims": {"P18": [{"mainsnak": {"datavalue": {"value": "Arcade Fire live 2017.jpg"}}}]}}
    url, page = wikidata_image(entity)
    h = hashlib.md5(b"Arcade_Fire_live_2017.jpg").hexdigest()
    assert url == (f"https://upload.wikimedia.org/wikipedia/commons/thumb/{h[0]}/{h[:2]}/"
                   f"Arcade_Fire_live_2017.jpg/500px-Arcade_Fire_live_2017.jpg")
    assert page == "https://commons.wikimedia.org/wiki/File:Arcade_Fire_live_2017.jpg"
    assert wikidata_image({"claims": {"P18": [{"mainsnak": {"datavalue": {"value": "Map.tif"}}}]}}) == (None, None)
    assert wikidata_image({}) == (None, None)


def test_bio_without_free_picture_takes_wikidata_image(monkeypatch):
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        asked.append(url)
        if "/page/summary/The_Allman_Brothers_Band" in url:
            return httpx.Response(200, json={
                "title": "The Allman Brothers Band", "extract": "An American rock band.", "description": "American rock band",
                "wikibase_item": "Q507327",
                # a non-free local file: skipped
                "originalimage": {"source": "https://upload.wikimedia.org/wikipedia/en/1/1a/Logo.png"},
            })
        if "Special:EntityData/Q507327.json" in url:
            return httpx.Response(200, json={"entities": {"Q507327": {
                "claims": {"P18": [{"mainsnak": {"datavalue": {"value": "Allman Brothers 1970.jpg"}}}]}}}})
        if "/page/summary/" in url:
            return httpx.Response(404)
        return httpx.Response(200, json={})  # lead section: none

    monkeypatch.setattr(wp, "WIKI_INTERVAL_S", 0)
    provider = WikipediaProvider(ProviderHttp("t", transport=httpx.MockTransport(handler)), ["en"])
    bio = asyncio.run(provider.get_bio(ArtistQuery("Allman Brothers Band, The")))
    assert bio is not None and bio.title == "The Allman Brothers Band"
    assert bio.image_url.endswith("/500px-Allman_Brothers_1970.jpg")
    assert any("Q507327" in u for u in asked)


def test_backfill_looks_up_photo_less_album_artists_once(client):
    from sqlalchemy import select

    from app.db.models import Album, AlbumArtist, AppState, Artist, ArtistBio

    app = client.app
    sm = app.state.db_sessionmaker
    enrichment = app.state.enrichment
    seen: list[str] = []

    class Bio:
        async def get_bio(self, q):
            seen.append(q.name)
            return BioResult(source="wikipedia", lang="en", title=q.name, summary="x",
                             source_url="https://en.wikipedia.org/wiki/X", license="CC BY-SA 4.0",
                             image_url="https://upload.wikimedia.org/wikipedia/commons/a/ab/P.jpg")

    async def seed():
        async with sm() as s, s.begin():
            with_photo, without, not_in_library = Artist(name="Has Photo"), Artist(name="No Photo"), Artist(name="Elsewhere")
            album = Album(title="A", artist_credit="Has Photo & No Photo")
            s.add_all([with_photo, without, not_in_library, album])
            await s.flush()
            s.add_all([AlbumArtist(album_id=album.id, artist_id=with_photo.id),
                       AlbumArtist(album_id=album.id, artist_id=without.id),
                       ArtistBio(artist_id=with_photo.id, source="wikipedia", lang="en", summary="x", title="Has Photo",
                                 source_url="https://en.wikipedia.org/wiki/X", license="CC BY-SA 4.0",
                                 image_url="https://upload.wikimedia.org/wikipedia/commons/x.jpg")])

    async def check():
        async with sm() as s:
            state = await s.get(AppState, "artist_photos_v2")
            photo = await s.scalar(select(ArtistBio.image_url).join(Artist).where(Artist.name == "No Photo"))
            return state.value, photo

    client.portal.call(seed)
    enrichment.providers.bio = Bio()
    assert client.portal.call(enrichment.backfill_artist_photos) == 1
    assert seen == ["No Photo"]
    assert client.portal.call(check) == ("done", "https://upload.wikimedia.org/wikipedia/commons/a/ab/P.jpg")
    assert client.portal.call(enrichment.backfill_artist_photos) == 0  # only once
