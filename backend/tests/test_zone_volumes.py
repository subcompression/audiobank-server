"""Zone list with each connected player's volume (faders in the zone sheet)."""

from tests.conftest import KITCHEN, PLAYER


def test_overview_has_volumes_and_mute(client):
    overview = client.get("/api/players").json()
    assert overview["volumes"] == {PLAYER: 35, KITCHEN: 20}
    assert overview["muted"] == [KITCHEN]  # LMS reports a muted player with a negative volume

    client.post(f"/api/players/{PLAYER}/volume", json={"volume": 48})
    assert client.get("/api/players").json()["volumes"][PLAYER] == 48