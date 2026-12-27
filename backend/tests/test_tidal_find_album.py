"""GET /api/tidal/find-album: the TIDAL album for an album page without own files."""

from __future__ import annotations

from app.lms.tidal import TidalItem


class _FakeTidal:
    def __init__(self, result: TidalItem | None, installed: bool = True):
        self.result, self._installed, self.calls = result, installed, []

    async def installed(self) -> bool:
        return self._installed

    async def find_album(self, artist, title, *, player_id=None):
        self.calls.append((artist, title))
        return self.result


def _use(client, fake):
    client.app.state.tidal = fake
    return client


def test_found(client):
    item = TidalItem(item_id="7_x.1", title="Laura Itandehui", subtitle="Laura Itandehui",
                     type="album", url="tidal://album:123", image="https://img/1.jpg")
    fake = _FakeTidal(item)
    r = _use(client, fake).get("/api/tidal/find-album", params={"artist": "Laura Itandehui", "title": "Laura Itandehui"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["album"]["url"] == "tidal://album:123"
    assert "raw" not in body["album"]
    assert fake.calls == [("Laura Itandehui", "Laura Itandehui")]


def test_not_found(client):
    r = _use(client, _FakeTidal(None)).get("/api/tidal/find-album", params={"artist": "A", "title": "B"})
    assert r.json() == {"status": "ok", "album": None}


def test_plugin_missing(client):
    fake = _FakeTidal(None, installed=False)
    r = _use(client, fake).get("/api/tidal/find-album", params={"artist": "A", "title": "B"})
    assert r.json()["status"] == "not_installed"
    assert fake.calls == []
