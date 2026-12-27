from __future__ import annotations


def test_create_add_move_remove_and_play(client, fake_lms):
    tidal = {"url": "tidal://12345.flc", "title": "Corpse Pose", "artist": "Unwound",
             "image": "/imageproxy/https%3A%2F%2Fresources.tidal.com%2Fx.jpg/image.jpg"}
    r = client.post("/api/playlists", json={"name": "Abends", "items": [tidal]})
    assert r.status_code == 201
    pid = r.json()["id"]

    # a whole library album and a third-party picture, which is dropped
    assert client.post(f"/api/playlists/{pid}/items", json={"items": [
        {"lms_album_id": 77},
        {"url": "tidal://999.flc", "title": "X", "image": "https://evil.example/x.jpg"},
    ]}).status_code == 200
    p = client.get(f"/api/playlists/{pid}").json()
    titles = [i["title"] for i in p["items"]]
    assert titles[0] == "Corpse Pose" and titles[-1] == "X" and p["count"] == len(titles)
    assert p["items"][-1]["image"] is None and p["items"][0]["streamed"]

    last = p["items"][-1]["id"]
    client.post(f"/api/playlists/{pid}/items/move", json={"item_id": last, "to": 0})
    client.delete(f"/api/playlists/{pid}/items/{p['items'][0]['id']}")
    p = client.get(f"/api/playlists/{pid}").json()
    assert p["items"][0]["title"] == "X" and "Corpse Pose" not in [i["title"] for i in p["items"]]
    assert [i["position"] for i in p["items"]] == list(range(len(p["items"])))

    client.patch(f"/api/playlists/{pid}", json={"name": "Spät"})
    assert client.get("/api/playlists").json()[0]["name"] == "Spät"

    fake_lms.calls.clear()
    assert client.post(f"/api/playlists/{pid}/play", json={"player_id": "aa:bb", "cmd": "load"}).status_code == 200
    sent = [c for _, c in fake_lms.calls]
    assert sent[0] == ["playlist", "clear"] and ["playlist", "add", "tidal://999.flc"] in sent

    assert client.delete(f"/api/playlists/{pid}").status_code == 200
    assert client.get(f"/api/playlists/{pid}").status_code == 404


def test_rejects_bad_items(client):
    assert client.post("/api/playlists", json={"name": "x", "items": [{}]}).status_code == 422
    assert client.post("/api/playlists", json={"name": "x", "items": [{"url": "http://x/y.mp3", "title": "a"}]}).status_code == 422
    assert client.post("/api/playlists", json={"name": "", "items": []}).status_code == 422
