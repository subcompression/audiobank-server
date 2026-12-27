"""TIDAL collection ("In Bibliothek aufnehmen" on album pages) via the plugin's context menu."""

from __future__ import annotations

from app.lms.tidal import favorite_state


def _menu(action: str) -> dict:
    return {"item_loop": [
        {"text": "x", "type": "link",
         "actions": {"go": {"cmd": ["tidal_action", action], "params": {"type": "album", "id": "316238068"}}}},
        {"text": "Jahr: 2023", "type": "text", "actions": None},
    ]}


def test_favorite_state_from_context_menu():
    # shape seen live: "Zu TIDAL Favoriten hinzufügen" -> tidal_action add
    assert favorite_state(_menu("add")) is False
    assert favorite_state(_menu("remove")) is True
    assert favorite_state({"item_loop": [{"text": "Jahr: 2023", "type": "text"}]}) is None


def test_album_favorite_needs_album_url(client):
    assert client.get("/api/tidal/album-favorite", params={"url": "tidal://123.flc"}).status_code == 422
    assert client.post("/api/tidal/album-favorite", json={"url": "https://evil"}).status_code == 422


def test_album_favorite_add(client):
    calls = []

    class FakeTidal:
        async def set_album_favorite(self, album_id, on, player_id=None):
            calls.append((album_id, on))

    client.app.state.tidal = FakeTidal()
    resp = client.post("/api/tidal/album-favorite", json={"url": "tidal://album:316238068"})
    assert resp.status_code == 200 and resp.json()["favorite"] is True
    assert calls == [("316238068", True)]
