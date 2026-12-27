from __future__ import annotations

from tests.conftest import PLAYER


def test_zone_config_reads_lyrion_prefs(client):
    r = client.get(f"/api/players/{PLAYER}/config")
    assert r.status_code == 200
    cfg = r.json()
    # the fake answers every playerpref with "2": crossfade on, 2 s; replay gain "album"
    assert cfg["crossfade_s"] == 2 and cfg["replay_gain"] == "album" and cfg["remote_gain_db"] == 2
    assert cfg["volume_mode"] == "variable" and cfg["icon"] is None


def test_zone_config_writes_only_what_is_sent(client, fake_lms):
    r = client.patch(f"/api/players/{PLAYER}/config",
                     json={"name": "Wohnzimmer", "crossfade_s": 0, "replay_gain": "smart", "icon": "speaker"})
    assert r.status_code == 200 and r.json()["icon"] == "speaker"
    writes = [c for p, c in fake_lms.calls if p == PLAYER and c[-1] != "?" and c[0] in {"name", "playerpref"}]
    assert ["name", "Wohnzimmer"] in writes
    assert ["playerpref", "transitionType", "0"] in writes  # the client sends every argument as text
    assert ["playerpref", "replayGainMode", "3"] in writes
    assert not any(c[1] in {"transitionDuration", "remoteReplayGain"} for c in writes if c[0] == "playerpref")
    # the symbol is the app's own and survives a volume change
    client.put(f"/api/players/{PLAYER}/settings", json={"volume_mode": "variable", "max_volume": 70})
    assert client.get(f"/api/players/{PLAYER}/settings").json()["icon"] == "speaker"


def test_zone_config_validates(client):
    assert client.patch(f"/api/players/{PLAYER}/config", json={"icon": "rocket"}).status_code == 422
    assert client.patch(f"/api/players/{PLAYER}/config", json={"remote_gain_db": 5}).status_code == 422
    assert client.patch(f"/api/players/{PLAYER}/config", json={"name": ""}).status_code == 422
