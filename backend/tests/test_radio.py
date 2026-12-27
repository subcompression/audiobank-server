"""Radio & podcasts: LMS plugin menus (ARD Audiothek, TuneIn, KEXP, Bandcamp) – parsing and commands."""

import asyncio

import pytest

from app.lms.apps import AppSources, SourceError, lms_image, parse_loop, split_node

PLAYER = "aa:bb:cc:dd:ee:ff"


class FakeLMS:
    def __init__(self):
        self.calls: list[tuple] = []

    async def request(self, player, cmd):
        self.calls.append((player, list(cmd)))
        if cmd[0] == "apps":
            return {"appss_loop": [{"cmd": "ardaudiothek", "name": "ARD Audiothek"},
                                   {"cmd": "bandcamp", "name": "Band's Campout"}, {"cmd": "tidal", "name": "TIDAL"}]}
        if cmd[0] == "radios":
            return {"radioss_loop": [{"cmd": "local", "name": "Lokales Radio"}, {"cmd": "presets", "name": "Eigene"},
                                     {"cmd": "kexp", "name": "KEXP"}, {"cmd": "search", "name": "TuneIn durchsuchen"},
                                     {"cmd": "radionowplaying", "name": "Radio Now Playing"}]}
        if cmd[:2] == ["ardaudiothek", "items"]:
            if any(str(a).startswith("search:") for a in cmd):
                return {"loop_loop": [{"id": "0_Krimi & Co.0", "name": "Podcasts", "type": "link", "hasitems": 1}]}
            if "item_id:3.6.0" in cmd:
                return {"loop_loop": [{"id": "3.6.0.0", "name": "WDR Zeitzeichen", "type": "playlist", "isaudio": 1,
                                       "hasitems": 1, "image": "/imageproxy/https%3A%2F%2Fx/image.png"}]}
            return {"loop_loop": [{"id": "0", "name": "Suche", "type": "search", "hasitems": 1},
                                  {"id": "2", "name": "Radio", "type": "link", "hasitems": 1}]}
        if cmd[:2] == ["search", "items"]:
            return {"loop_loop": [{"id": "abc_radioeins.0", "name": "radioeins", "type": "audio", "isaudio": 1,
                                   "image": "http://cdn-profiles.tunein.com/s1/logoq.png"}]}
        return {}


def test_parse_loop_and_images():
    items = parse_loop("kexp", {"loop_loop": [
        {"id": "2", "name": "Live on KEXP", "type": "link", "hasitems": 1, "image": "plugins/KEXP/logo.png"},
        {"id": "6", "name": "Donate", "type": "text"},
        {"name": "no id"},
    ]})
    assert [(i.node, i.has_items, i.playable, i.image) for i in items] == [
        ("kexp:2", True, False, "/plugins/KEXP/logo.png"), ("kexp:6", False, False, None)]
    assert lms_image("https://a.b/c.png") == "/imageproxy/https%3A%2F%2Fa.b%2Fc.png/image.png"
    assert lms_image("file:///etc/passwd") is None


def test_split_node():
    assert split_node("ardaudiothek:0_Krimi & Co.0") == ("ardaudiothek", "0_Krimi & Co.0")
    assert split_node("presets") == ("presets", None)
    for bad in ("../x", "Ard:1", "ardaudiothek:a\nb"):
        with pytest.raises(SourceError):
            split_node(bad)


def test_sources_and_tunein_root():
    src = AppSources(FakeLMS())
    sources = asyncio.run(src.sources())
    assert [s["id"] for s in sources] == ["ardaudiothek", "radio", "kexp", "bandcamp"]  # KEXP lives under radios
    root = asyncio.run(src.root("radio", PLAYER))
    assert [i.node for i in root] == ["presets", "local"]  # search & now-playing & KEXP left out, presets first


def test_browse_search_and_play_commands():
    lms = FakeLMS()
    src = AppSources(lms)
    shows = asyncio.run(src.items("ardaudiothek", "ardaudiothek:3.6.0", PLAYER))
    assert shows[0].playable and shows[0].node == "ardaudiothek:3.6.0.0"
    found = asyncio.run(src.search("ardaudiothek", "Krimi & Co", PLAYER))
    assert found[0].node == "ardaudiothek:0_Krimi & Co.0"
    assert lms.calls[-1] == (PLAYER, ["ardaudiothek", "items", 0, 100, "item_id:0", "search:Krimi & Co"])
    tunein = asyncio.run(src.search("radio", "radioeins", PLAYER))
    assert tunein[0].image.startswith("/imageproxy/http%3A%2F%2Fcdn-profiles")
    asyncio.run(src.play("ardaudiothek", "ardaudiothek:3.6.0.0", PLAYER, "add"))
    assert lms.calls[-1] == (PLAYER, ["ardaudiothek", "playlist", "add", "item_id:3.6.0.0"])


def test_nodes_cannot_cross_sources():
    src = AppSources(FakeLMS())
    with pytest.raises(SourceError):
        asyncio.run(src.items("ardaudiothek", "tidal:1", PLAYER))
    with pytest.raises(SourceError):
        asyncio.run(src.play("radio", "kexp:2", PLAYER, "play"))
    with pytest.raises(SourceError):
        asyncio.run(src.play("ardaudiothek", "ardaudiothek", PLAYER, "play"))  # top level is not playable


class ServiceLMS(FakeLMS):
    """Spotify answers a search with the hits directly, Qobuz with folders; Deezer is installed
    but not logged in (no search in its menu), Bandcamp is no music service here."""

    async def request(self, player, cmd):
        if cmd[0] == "apps":
            return {"appss_loop": [{"cmd": "bandcamp", "name": "Band's Campout"}, {"cmd": "qobuz", "name": "Qobuz"},
                                   {"cmd": "spotty", "name": "Spotty"}, {"cmd": "deezer", "name": "Deezer"},
                                   {"cmd": "tidal", "name": "TIDAL"}]}
        if cmd[0] == "radios":
            return {"radioss_loop": []}
        self.calls.append((player, list(cmd)))
        search = any(str(a).startswith("search:") for a in cmd)
        if cmd[:2] == ["deezer", "items"]:
            return {"loop_loop": [{"id": "0", "name": "Bitte in den Einstellungen anmelden", "type": "text"}]}
        if cmd[:2] == ["spotty", "items"]:
            if search:
                return {"loop_loop": [
                    {"id": "9.0", "name": "Harlem River", "type": "playlist", "hasitems": 1},
                    {"id": "9.1", "name": "Some Song", "type": "audio", "isaudio": 1},
                ]}
            return {"loop_loop": [{"id": "9", "name": "Suchen", "type": "search", "hasitems": 1}]}
        if cmd[:2] == ["qobuz", "items"]:
            if search:
                return {"loop_loop": [{"id": "s_x.0", "name": "Alben", "type": "link", "hasitems": 1},
                                      {"id": "s_x.1", "name": "Interpreten", "type": "link", "hasitems": 1}]}
            if "item_id:s_x.0" in cmd:
                return {"loop_loop": [{"id": "s_x.0.0", "name": "City Music", "type": "playlist", "hasitems": 1}]}
            if "item_id:s_x.1" in cmd:
                return {"loop_loop": [{"id": "s_x.1.0", "name": "Kevin Morby", "type": "link", "hasitems": 1}]}
            return {"loop_loop": [{"id": "s", "name": "Suche", "type": "search", "hasitems": 1}]}
        return {}


def test_music_services_only_installed_and_logged_in():
    src = AppSources(ServiceLMS())
    assert asyncio.run(src.music_services(PLAYER)) == [{"id": "qobuz", "name": "Qobuz"}, {"id": "spotty", "name": "Spotify"}]


def test_music_search_sorts_direct_hits():
    found = asyncio.run(AppSources(ServiceLMS()).music_search("spotty", "kevin morby", PLAYER))
    assert [i.title for i in found["albums"]] == ["Harlem River"]
    assert [i.title for i in found["tracks"]] == ["Some Song"]
    assert found["albums"][0].node == "spotty:9.0"


def test_music_search_opens_folders():
    found = asyncio.run(AppSources(ServiceLMS()).music_search("qobuz", "kevin morby", PLAYER))
    assert [i.title for i in found["albums"]] == ["City Music"]
    assert [i.title for i in found["artists"]] == ["Kevin Morby"]
    assert found["tracks"] == []


def test_music_search_refuses_other_sources():
    for source in ("ardaudiothek", "bandcamp"):
        with pytest.raises(SourceError):
            asyncio.run(AppSources(ServiceLMS()).music_search(source, "x", PLAYER))