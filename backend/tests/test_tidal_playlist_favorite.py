from __future__ import annotations

from app.lms.tidal import favorite_state


def test_favorite_state_per_kind():
    menu = {"item_loop": [{"actions": {"go": {"cmd": ["tidal_action", "remove"],
                                               "params": {"id": "f539", "type": "playlist"}}}}]}
    assert favorite_state(menu, "playlist") is True
    assert favorite_state(menu, "album") is None


def test_playlist_favorite_rejects_other_urls(client):
    assert client.get("/api/tidal/playlist-favorite?url=tidal://album:123").status_code == 422
    assert client.post("/api/tidal/playlist-favorite", json={"url": "https://tidal.com/x", "on": True}).status_code == 422
