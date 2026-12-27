"""TIDAL via the LMS plugin. The fake mirrors the plugin's menu structure as read from its source
(Search = 8th top item, search folders Everything/Playlists/Artists/Albums/Songs, artist folders
Top tracks/Albums/EPs & Singles/Compilations/Similar) with German folder names."""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

from app.db.models import Artist
from app.lms.tidal import parse_items
from tests.conftest import PLAYER, FakeLMS

SEARCH_SID = "e5f6a7b8"


class FakeTidalLMS(FakeLMS):
    def __init__(self) -> None:
        super().__init__()
        self.installed = True
        self.has_account = True
        self.menu_requests: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        player, cmd = body["params"]
        if cmd[0] == "can":
            return self._ok(body, {"_can": 1 if self.installed else 0})
        if cmd[0] == "tidal":
            self.calls.append((player, cmd))
            return self._ok(body, self._tidal(player, cmd))
        return super().__call__(request)

    @staticmethod
    def _ok(body, result):
        return httpx.Response(200, json={"id": body["id"], "result": result})

    def _tidal(self, player: str, cmd: list[str]) -> dict:
        assert player == PLAYER, "TIDAL CLI needs a player"
        params = dict(a.split(":", 1) for a in cmd if ":" in a and not a.startswith("tidal://"))
        item_id, search, menu = params.get("item_id"), params.get("search"), "menu" in params
        if cmd[1] == "playlist":
            return {}
        if item_id is None:  # top level (plain mode)
            if not self.has_account:
                return {"count": 1, "loop_loop": [{"id": "a1b2c3d4.0", "name": "Bitte TIDAL-Konto", "type": "textarea"}]}
            names = ["Start", "Features", "Mein Mix", "Playlists", "Alben", "Titel", "Interpreten", "Suchen",
                     "Genres", "Stimmungen"]
            loop = [{"id": f"a1b2c3d4.{i}", "name": n, "type": "search" if i == 7 else "link", "isaudio": 0,
                     "hasitems": 1} for i, n in enumerate(names)]
            return {"count": len(loop), "loop_loop": loop}
        if item_id == "a1b2c3d4.7" and search:
            base = f"{SEARCH_SID}.7_{search}"
            names = ["Alles", "Wiedergabelisten", "Interpreten", "Alben", "Titel"]
            return {"loop_loop": [{"id": f"{base}.{i}", "name": n, "type": "link", "hasitems": 1}
                                  for i, n in enumerate(names)]}
        if menu:
            self.menu_requests.append(item_id)
        suffix = item_id.split("_", 1)[1].split(".", 1)[1] if "_" in item_id else ""
        if suffix == "3" and menu:  # albums, menu mode
            return {"item_loop": [
                {"text": "In Rainbows\nRadiohead", "type": "playlist", "icon": "/imageproxy/ir/image.jpg",
                 "params": {"item_id": f"{item_id}.0"}, "presetParams": {"favorites_url": "tidal://album:1234"}},
                {"text": "OK Computer\nRadiohead", "type": "playlist",
                 "params": {"item_id": f"{item_id}.1"}, "presetParams": {"favorites_url": "tidal://album:5678"}},
                {"text": "Kid A [E]\nRadiohead", "type": "playlist",  # plugin marks explicit albums
                 "params": {"item_id": f"{item_id}.2"}, "presetParams": {"favorites_url": "tidal://album:999"}},
            ]}
        if suffix == "4":  # songs: menu mode without params (unverified shape) -> plain mode fallback
            if menu:
                return {"item_loop": [{"text": "15 Step\nRadiohead", "type": "audio"}]}
            return {"loop_loop": [{"id": f"{item_id}.0", "name": "15 Step", "type": "audio", "isaudio": 1,
                                   "url": "tidal://77.flc"}]}
        if suffix == "2" and menu:  # artists – real shape (LMS 9.1, live): item_id only in actions.go
            return {"item_loop": [
                {"text": name, "type": "outline", "addAction": "go",
                 "actions": {"go": {"cmd": ["tidal", "items"], "params": {"menu": "tidal", "item_id": f"{item_id}.{i}"}},
                             "more": {"cmd": ["tidal_info", "items"], "params": {"menu": 1, "id": tid, "type": "artist"}}}}
                for i, (name, tid) in enumerate([("Radiohead", 64518), ("Radiohead Tribute Band", 99)])
            ]}
        if suffix == "2.0":  # open artist (plain mode)
            names = ["Top-Titel", "Alben", "EPs & Singles", "Compilations", "Ähnliche Interpreten"]
            return {"loop_loop": [{"id": f"{item_id}.{i}", "name": n, "type": "link", "hasitems": 1}
                                  for i, n in enumerate(names)]}
        if suffix == "2.0.1" and menu:
            return {"item_loop": [
                {"text": "In Rainbows\nRadiohead", "type": "playlist", "params": {"item_id": f"{item_id}.0"},
                 "presetParams": {"favorites_url": "tidal://album:1234"}},
                {"text": "Kid A\nRadiohead", "type": "playlist", "params": {"item_id": f"{item_id}.1"},
                 "presetParams": {"favorites_url": "tidal://album:999"}},
            ]}
        return {"item_loop": []} if menu else {"loop_loop": []}


@pytest.fixture
def fake_lms() -> FakeTidalLMS:
    return FakeTidalLMS()


def test_parse_items_both_modes():
    menu = parse_items({"item_loop": [{"text": "Kid A\nRadiohead", "type": "playlist",
                                       "params": {"item_id": "x.1"},
                                       "presetParams": {"favorites_url": "tidal://album:42"}}]})
    assert (menu[0].title, menu[0].subtitle, menu[0].tidal_id, menu[0].url) == (
        "Kid A", "Radiohead", "42", "tidal://album:42")
    plain = parse_items({"loop_loop": [{"id": "x.2", "name": "Idioteque", "type": "audio", "isaudio": 1,
                                        "url": "tidal://555.flc"}]})
    assert plain[0].tidal_id == "555" and plain[0].playable


def test_unified_search_local_and_tidal(client, fake_lms):
    client.portal.call(client.app.state.library_sync.sync)  # "In Rainbows" is in the local library

    body = client.get("/api/search", params={"q": "radiohead"}).json()
    assert body["local"]["artists"][0]["name"] == "Miles Davis"  # from the fake local search
    assert body["local"]["albums"][0]["artist"] == "Miles Davis"  # filled from the synced library
    tidal = body["tidal"]
    assert tidal["status"] == "ok"
    albums = {a["title"]: a for a in tidal["albums"]}
    assert albums["In Rainbows"]["subtitle"] == "Radiohead"
    assert albums["In Rainbows"]["url"] == "tidal://album:1234"
    assert albums["In Rainbows"]["in_library"] is True
    assert albums["OK Computer"]["in_library"] is False
    assert albums["Kid A"]["explicit"] is True and albums["In Rainbows"]["explicit"] is False
    assert tidal["tracks"][0]["url"] == "tidal://77.flc"  # plain-mode fallback
    assert [(a["title"], a["tidal_id"]) for a in tidal["artists"]] == [
        ("Radiohead", "64518"), ("Radiohead Tribute Band", "99")]
    assert tidal["playlists"] == []
    # the search itself always runs on a player
    assert all(p == PLAYER for p, _ in fake_lms.calls if _[0] == "tidal")


def test_search_without_plugin_or_account(client, fake_lms):
    fake_lms.has_account = False
    assert client.get("/api/search", params={"q": "x"}).json()["tidal"]["status"] == "not_configured"
    fake_lms.installed = False
    client.app.state.tidal._installed = None
    client.app.state.tidal._search_cache = None
    body = client.get("/api/search", params={"q": "x"}).json()
    assert body["tidal"]["status"] == "not_installed"
    assert client.get("/api/tidal/browse").status_code == 409  # never sends `tidal items` (LMS would hang up)
    assert body["local"]["albums"]  # local search still works


def test_play_by_url_and_item_id(client, fake_lms):
    r = client.post(f"/api/players/{PLAYER}/tidal", json={"url": "tidal://album:1234"})
    assert r.status_code == 200
    assert fake_lms.calls[-1] == (PLAYER, ["playlist", "play", "tidal://album:1234"])
    client.post(f"/api/players/{PLAYER}/tidal", json={"cmd": "add", "item_id": f"{SEARCH_SID}.7_radiohead.1.0"})
    assert fake_lms.calls[-1] == (PLAYER, ["tidal", "playlist", "add", f"item_id:{SEARCH_SID}.7_radiohead.1.0"])
    bad = client.post(f"/api/players/{PLAYER}/tidal", json={"url": "http://evil.test/x.mp3"})
    assert bad.status_code == 422
    # live: search ids carry the raw query ("7_max richter.3.0")
    spaced = "7_max richter & the 'quartet'.3.0"
    assert client.post(f"/api/players/{PLAYER}/tidal", json={"item_id": spaced}).status_code == 200
    assert fake_lms.calls[-1] == (PLAYER, ["tidal", "playlist", "play", f"item_id:{spaced}"])
    nl = client.post(f"/api/players/{PLAYER}/tidal", json={"item_id": "7_x\nrescan"})
    assert nl.status_code == 422


def test_artist_tidal_discography(client):
    client.portal.call(client.app.state.library_sync.sync)
    async def radiohead_id():
        async with client.app.state.db_sessionmaker() as s:
            return await s.scalar(select(Artist.id).where(Artist.name == "Radiohead"))

    artist_id = client.portal.call(radiohead_id)
    body = client.get(f"/api/artists/{artist_id}/tidal").json()
    assert body["status"] == "ok" and body["artist"]["title"] == "Radiohead"
    owned = {a["title"]: a["in_library"] for a in body["albums"]}
    assert owned == {"In Rainbows": True, "Kid A": False}
    assert body["eps_singles"] == [] and body["compilations"] == []


def test_browse_debug_endpoint(client):
    body = client.get("/api/tidal/browse", params={"raw": True}).json()
    assert body["player"] == PLAYER
    assert body["items"][7]["type"] == "search" and "raw" in body["items"][7]
    assert client.get("/api/tidal/status").json()["search_node"] == "a1b2c3d4.7"


def test_tidal_uses_disconnected_player_if_none_connected(client, fake_lms, monkeypatch):
    # live: the WiiM showed connected=0 (other source/standby), browsing still worked through it
    import tests.conftest as c

    players = [p | {"connected": 0} for p in c.SERVERSTATUS["players_loop"]]
    monkeypatch.setitem(c.SERVERSTATUS, "players_loop", players)
    assert client.get("/api/tidal/status").json()["player"] == PLAYER


def test_image_proxy_requests_sized_variant(client, fake_lms):
    seen = []

    def handler(request):
        seen.append(request.url.raw_path.decode())
        return httpx.Response(200, content=b"jpg", headers={"content-type": "image/jpeg"})

    client.app.state.lms._http._transport = httpx.MockTransport(handler)
    path = "/imageproxy/http%3A%2F%2Fresources.tidal.com%2Fimages%2Fab%2F1280x1280.jpg/image.jpg"
    r = client.get("/api/lms/image", params={"path": path, "size": 300})
    assert r.status_code == 200
    assert seen == ["/imageproxy/http%3A%2F%2Fresources.tidal.com%2Fimages%2Fab%2F1280x1280.jpg/image_300x300_o.jpg"]


def test_image_proxy_rejects_other_paths(client):
    assert client.get("/api/lms/image", params={"path": "/settings/index.html"}).status_code == 422
    assert client.get("/api/lms/image", params={"path": "/music/../settings"}).status_code == 400
