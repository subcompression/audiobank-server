from __future__ import annotations

import asyncio

from app.lms.tidal import TidalItem
from app.lms.tidal_pages import TidalPages


def _f(item_id: str, title: str, **kw) -> TidalItem:
    return TidalItem(item_id=item_id, title=title, has_items=True, **kw)


MENU = {  # the plugin's menu as seen live (German), trimmed
    None: [_f("0", "Hauptmenü", type="link"), _f("1", "Featured", type="link"), _f("2", "Mein Mix", type="playlist"),
           _f("3", "Wiedergabelisten", type="link"), _f("4", "Alben", type="link"), _f("6", "Interpreten", type="link"),
           _f("8", "Stilrichtungen", type="link"), _f("9", "Stimmungen", type="link")],
    "0": [_f("0.1", "Individuelle Mixe", type="link"), _f("0.3", "Indie Americana & mehr", type="link"),
          _f("0.4", "Deine Lieblingskünstler", type="link")],
    "0.3": [_f("0.3.0", "Kevin Morby", type="outline", image="/imageproxy/a/image.png"),
            _f("0.3.1", "Colfax", subtitle="The Delines", type="playlist", url="tidal://album:28398171")],
    "0.4": [_f("0.4.0", "Unwound", type="outline", image="/imageproxy/b/image.png")],
    "1": [_f("1.0", "Neu", type="outline")],
    "1.0": [_f("1.0.0", "Wiedergabelisten", type="link"), _f("1.0.1", "Alben", type="link")],
    "1.0.0": [_f("1.0.0.0", "Christmas Classics", type="playlist", url="tidal://playlist:abc")],
    "1.0.1": [_f("1.0.1.0", "lost demos", subtitle="Phoebe Bridgers", type="playlist", url="tidal://album:1")],
    "3": [_f("3.0", "Record club", type="playlist", url="tidal://playlist:def")],
    "4": [_f("4.0", "1000 Hurts", subtitle="Shellac", type="playlist", url="tidal://album:61686503")],
    "6": [_f("6.0", "65daysofstatic", type="outline", image="/imageproxy/c/image.png")],
    "8": [_f("8.0", "Deutsch", type="outline"), _f("8.1", "Rock", type="outline")],
    "9": [_f("9.0", "Relax", type="link")],
}


class FakeTidal:
    async def pick_player(self, requested=None):
        return "p"

    async def items(self, player, item_id=None, *, count=50, **kw):
        return MENU.get(item_id, [])


def _page(tab):
    return asyncio.run(TidalPages(FakeTidal()).page(tab))  # type: ignore[arg-type]


def _kinds(section):
    return [(i["title"], i["kind"]) for i in section["items"]]


def test_news_is_the_home_feed_without_the_mixes():
    sections = _page("news")["sections"]
    assert [s["title"] for s in sections] == ["Indie Americana & mehr", "Deine Lieblingskünstler"]
    assert _kinds(sections[0]) == [("Kevin Morby", "artist"), ("Colfax", "album")]
    assert sections[1]["layout"] == "artists"


def test_discover_has_genres_moods_and_featured_albums():
    sections = _page("discover")["sections"]
    assert [s["title"] for s in sections] == ["Genres", "Stimmungen", "Neu: Alben"]
    assert sections[0]["layout"] == "tiles" and _kinds(sections[0])[0] == ("Deutsch", "folder")
    assert _kinds(sections[2]) == [("lost demos", "album")]


def test_playlists_and_collection():
    playlists = _page("playlists")["sections"]
    assert [s["title"] for s in playlists] == ["Meine Playlists", "Neu: Playlists"]
    assert _kinds(playlists[1]) == [("Christmas Classics", "playlist")]
    collection = _page("collection")["sections"]
    assert [s["title"] for s in collection] == ["Lieblingsinterpreten", "Lieblingsalben", "Meine Playlists"]
    assert collection[0]["layout"] == "artists" and _kinds(collection[0]) == [("65daysofstatic", "artist")]
