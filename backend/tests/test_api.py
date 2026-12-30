from __future__ import annotations

from tests.conftest import KITCHEN, PLAYER


def test_live(client):
    assert client.get("/api/health/live").json() == {"status": "ok"}


def test_ready_ok(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["checks"]["database"]["ok"] is True
    assert body["checks"]["lms"]["version"] == "9.0.2"
    assert body["checks"]["lms"]["players"] == 2


def test_ready_degraded_when_lms_down(client, fake_lms):
    fake_lms.down = True
    body = client.get("/api/health").json()
    assert body["status"] == "degraded"
    assert body["checks"]["lms"]["ok"] is False


def test_players_overview(client):
    body = client.get("/api/players").json()
    assert [p["name"] for p in body["players"]] == ["Wohnzimmer (Streamer)", "Küche"]
    assert body["players"][0]["isplaying"] is True
    assert body["sync_groups"][0]["member_ids"] == [PLAYER, KITCHEN]


def test_player_status_signal_path(client):
    body = client.get(f"/api/players/{PLAYER}/status").json()
    assert body["mode"] == "play"
    assert body["volume"] == 35
    assert body["replay_gain_mode"] == 2
    cur = body["current"]
    assert cur["title"] == "So What"
    assert cur["source"] == "local"
    assert cur["signal"] == {
        "codec": "flc", "sample_rate": 96000, "bit_depth": 24, "bitrate": "2304kbps",
        "lossless": True, "hires": True,
    }


def test_unknown_player_is_502(client):
    assert client.get("/api/players/ff:ff:ff:ff:ff:ff/status").status_code == 502


def test_lms_down_is_503(client, fake_lms):
    fake_lms.down = True
    assert client.get("/api/players").status_code == 503


def test_transport_commands(client, fake_lms):
    for action, expected in [
        ("pause", ["pause", "1"]),
        ("resume", ["pause", "0"]),
        ("toggle", ["pause"]),
        ("next", ["playlist", "index", "+1"]),
    ]:
        assert client.post(f"/api/players/{PLAYER}/transport", json={"action": action}).status_code == 200
        assert fake_lms.calls[-1] == (PLAYER, expected)


def test_volume(client, fake_lms):
    client.post(f"/api/players/{PLAYER}/volume", json={"volume": 40})
    assert fake_lms.calls[-1] == (PLAYER, ["mixer", "volume", "40"])
    # deltas are resolved to an absolute value (so max-volume limits can be applied)
    client.post(f"/api/players/{PLAYER}/volume", json={"delta": -5})
    assert fake_lms.calls[-1] == (PLAYER, ["mixer", "volume", "35"])
    assert client.post(f"/api/players/{PLAYER}/volume", json={"volume": 101}).status_code == 422
    assert client.post(f"/api/players/{PLAYER}/volume", json={}).status_code == 422


def test_sync_and_queue(client, fake_lms):
    client.post(f"/api/players/{PLAYER}/sync", json={"player_id": KITCHEN})
    assert fake_lms.calls[-1] == (PLAYER, ["sync", KITCHEN])
    client.delete(f"/api/players/{KITCHEN}/sync")
    assert fake_lms.calls[-1] == (KITCHEN, ["sync", "-"])
    client.post(f"/api/players/{PLAYER}/queue", json={"cmd": "add", "album_id": 77})
    assert fake_lms.calls[-1] == (PLAYER, ["playlistcontrol", "cmd:add", "album_id:77"])
    assert client.post(f"/api/players/{PLAYER}/queue", json={"cmd": "load"}).status_code == 422
    # a title tapped in an album: Lyrion begins right there instead of starting the first one before
    client.post(f"/api/players/{PLAYER}/queue", json={"album_id": 77, "start": 9})
    assert fake_lms.calls[-1] == (PLAYER, ["playlistcontrol", "cmd:load", "album_id:77", "play_index:9"])


def test_search(client):
    body = client.get("/api/lms/search", params={"q": "miles"}).json()
    assert body["artists"][0]["name"] == "Miles Davis"
    assert body["albums"][0]["id"] == 77


def test_query_proxy_allowlist(client, fake_lms):
    ok = client.post("/api/lms/query", json={"command": ["serverstatus", 0, 10]})
    assert ok.status_code == 200 and ok.json()["version"] == "9.0.2"
    denied = client.post("/api/lms/query", json={"command": ["wipecache"]})
    assert denied.status_code == 403
    assert all(cmd[0] != "wipecache" for _, cmd in fake_lms.calls)


def test_invalid_player_id_rejected(client):
    assert client.get("/api/players/bad id;rm/status").status_code in (404, 422)
