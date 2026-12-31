"""New on Bandcamp: only releases of followed artists and labels, addressed by their web address."""

import asyncio

import pytest

from app.lms.apps import AppSources, split_node
from app.services.bandcamp import BandcampNews, Followed, page_key

FEED = [  # title, artist, album, web address
    ("Day 7 (Intro)", "The Notwist", "Day 7", "https://thenotwist.bandcamp.com/album/day-7"),
    ("Station", "Russian Circles", "Station", "https://russiancircles.bandcamp.com/album/station"),  # a fan's purchase
    ("Day 7 (Outro)", "The Notwist", "Day 7", "https://thenotwist.bandcamp.com/album/day-7"),
    ("fine", "examplesolo", None, "https://examplesolo.bandcamp.com/track/fine"),
    ("Idiofone", "Josh Johnson", "Animative", "https://intlanthem.bandcamp.com/album/animative"),
]
BANDS = ["The Notwist", "examplesolo", "International Anthem"]


class FakeLMS:
    def __init__(self, *, feed=FEED, menu=True, moves=False):
        self.feed, self.menu, self.moves, self.feed_reads = feed, menu, moves, 0

    async def request(self, player, cmd, *, timeout=5):
        if cmd[0] == "apps":
            return {"appss_loop": [{"cmd": "bandcamp", "name": "Band's Campout"}]}
        if cmd[0] == "radios":
            return {"radioss_loop": []}
        item = next((a.removeprefix("item_id:") for a in map(str, cmd) if a.startswith("item_id:")), None)
        if item is None:
            return {"loop_loop": [
                {"id": "0", "name": "Mein Bandcamp", "type": "link", "hasitems": 1},
                {"id": "1", "name": "Bandcamp Daily", "type": "link", "hasitems": 1},
                {"id": "8", "name": "Suche", "type": "search", "hasitems": 1},
                {"id": "9", "name": "Bandcamp URL", "type": "search", "hasitems": 1}]}
        if item == "0":
            menu = [{"id": "0.0", "name": "Sammlung", "type": "link", "hasitems": 1}]
            if self.menu:
                menu += [{"id": "0.1", "name": "Musik Feed", "type": "playlist", "hasitems": 1},
                         {"id": "0.3", "name": "Bands", "type": "link", "hasitems": 1}]
            return {"loop_loop": menu}
        if item == "0.1":
            self.feed_reads += 1
            assert timeout > 20  # Lyrion fetches it from Bandcamp first
            if self.feed is None:
                return {"loop_loop": [{"id": "0.1.0", "name": "Bitte das Cookie prüfen", "type": "text"}]}
            loop = [{"id": f"0.1.{n}", "name": f[0], "isaudio": 1, "hasitems": 1,
                     "image": f"/imageproxy/{n}/image.jpg"} for n, f in enumerate(self.feed)]
            return {"loop_loop": loop[1:] if self.moves and self.feed_reads > 1 else loop}
        if item == "0.3":
            return {"loop_loop": [{"id": f"0.3.{n}", "name": b, "type": "link", "hasitems": 1}
                                  for n, b in enumerate(BANDS)]}
        _, artist, album, url = self.feed[int(item.rsplit(".", 1)[1])]
        rows = [{"id": f"{item}.0", "name": url, "type": "text"},
                {"id": f"{item}.1", "name": f"Interpret: {artist}", "type": "link", "hasitems": 1}]
        if album:
            rows.append({"id": f"{item}.2", "name": f"Album: {album}", "type": "link", "hasitems": 1})
        return {"loop_loop": [*rows, {"id": f"{item}.3", "name": "Dauer: 3:10", "type": "text"}]}


def news(lms, tmp_path):
    async def player():
        return "aa:bb"
    return BandcampNews(AppSources(lms), player, tmp_path)


def test_only_followed_one_tile_per_release(tmp_path):
    view = asyncio.run(news(FakeLMS(), tmp_path).view())
    assert view["status"] == "ok"
    assert [(i["title"], i["artist"]) for i in view["items"]] == [
        ("Day 7", "The Notwist"), ("fine", "examplesolo"), ("Animative", "Josh Johnson")]
    first = view["items"][0]
    assert first["image"] == "/imageproxy/0/image.jpg"
    assert first["node"] == "bandcamp:9_https%3A%2F%2Fthenotwist%2Ebandcamp%2Ecom%2Falbum%2Fday%2D7"
    assert split_node(first["node"])[0] == "bandcamp"


def test_no_account_no_row(tmp_path):
    assert asyncio.run(news(FakeLMS(menu=False), tmp_path).view()) == {"status": "off", "items": []}


def test_refused_cookie_keeps_the_list(tmp_path):
    asyncio.run(news(FakeLMS(), tmp_path).view())
    later = news(FakeLMS(feed=None), tmp_path)  # after a restart the stored list is there at once
    assert len(asyncio.run(later.view())["items"]) == 3
    asyncio.run(later.refresh())
    view = asyncio.run(later.view())
    assert view["status"] == "login" and len(view["items"]) == 3


def test_feed_that_moves_while_reading_is_not_used(tmp_path):
    with pytest.raises(RuntimeError):
        asyncio.run(news(FakeLMS(moves=True), tmp_path).view())


def test_followed_matching():
    f = Followed(["International Anthem", "Glitterhouse", "Duster", "Damien Jurado", "Low", "The Notwist"])
    assert f.match("Resavoir", "https://intlanthem.bandcamp.com/album/x")
    assert f.match("16 Horsepower", "https://glitterhouserecords.bandcamp.com/album/x")
    assert f.match("Damien Jurado and Lilly Miller", "https://elsewhere.bandcamp.com/album/x")
    assert not f.match("Low Roar", "https://lowroar.bandcamp.com/album/x")
    assert not f.match("Angine de Poitrine", "https://anginedepoitrine.bandcamp.com/album/x")
    assert page_key("https://music.sufjan.com/album/x") == "sufjan"
