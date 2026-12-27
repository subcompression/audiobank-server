"""Groups are controlled as one: relative group volume (fixed members untouched) and group power."""

from tests.conftest import KITCHEN, PLAYER, STATUS_STATE


def test_group_volume_moves_adjustable_members_only(client, fake_lms):
    # Wohnzimmer (PLAYER) is fixed, Küche follows the group fader
    client.put(f"/api/players/{PLAYER}/settings", json={"volume_mode": "fixed", "fixed_volume": 100})
    fake_lms.calls.clear()
    r = client.post(f"/api/players/{KITCHEN}/group/volume", json={"delta": 5})
    assert r.status_code == 200 and r.json()["members"] == {KITCHEN: 25}  # fake Küche is at 20
    assert (KITCHEN, ["mixer", "volume", "25"]) in fake_lms.calls
    assert not any(p == PLAYER and cmd[:2] == ["mixer", "volume"] and cmd[2] != "?" for p, cmd in fake_lms.calls)


def test_group_volume_keeps_balance_and_max(client, fake_lms):
    STATUS_STATE["mixer volume"] = 40  # Wohnzimmer 40, Küche 20 -> level 30
    client.put(f"/api/players/{KITCHEN}/settings", json={"volume_mode": "variable", "max_volume": 30})
    out = client.post(f"/api/players/{PLAYER}/group/volume", json={"volume": 40}).json()
    assert out["members"] == {PLAYER: 50, KITCHEN: 30}  # +10 each, Küche capped at its max


def test_group_volume_all_fixed_is_refused(client):
    for pid in (PLAYER, KITCHEN):
        client.put(f"/api/players/{pid}/settings", json={"volume_mode": "fixed", "fixed_volume": 100})
    assert client.post(f"/api/players/{PLAYER}/group/volume", json={"delta": 5}).status_code == 409


def test_group_power(client, fake_lms):
    assert client.post(f"/api/players/{PLAYER}/group/power", json={"on": False}).json()["members"] == [PLAYER, KITCHEN]
    assert {(p, tuple(c)) for p, c in fake_lms.calls if c[0] == "power"} == {(PLAYER, ("power", "0")), (KITCHEN, ("power", "0"))}