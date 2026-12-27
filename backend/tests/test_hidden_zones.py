"""Hiding zones from the zone list (stored by the app, LMS untouched)."""

from __future__ import annotations

from tests.conftest import KITCHEN, PLAYER


def _settings(client, player):
    return client.get(f"/api/players/{player}/settings").json()


def test_hide_and_show_zone(client, fake_lms):
    fake_lms.calls.clear()
    r = client.put(f"/api/players/{KITCHEN}/hidden", json={"hidden": True})
    assert r.status_code == 200 and r.json()["hidden"] is True
    assert _settings(client, KITCHEN)["hidden"] is True
    assert _settings(client, PLAYER)["hidden"] is False
    assert not [c for c in fake_lms.calls if c[0] == KITCHEN]  # nothing sent to LMS

    client.put(f"/api/players/{KITCHEN}/hidden", json={"hidden": False})
    assert _settings(client, KITCHEN)["hidden"] is False


def test_volume_settings_keep_hidden_and_hidden_survives_restart(client):
    client.put(f"/api/players/{PLAYER}/hidden", json={"hidden": True})
    client.put(f"/api/players/{PLAYER}/settings", json={"volume_mode": "variable", "max_volume": 60})
    s = _settings(client, PLAYER)
    assert s["hidden"] is True and s["max_volume"] == 60

    # reloaded from the database (as after a restart)
    client.portal.call(client.app.state.zones.load)
    assert _settings(client, PLAYER)["hidden"] is True
