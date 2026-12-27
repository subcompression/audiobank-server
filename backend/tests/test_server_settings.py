from __future__ import annotations


def test_lyrion_info(client):
    r = client.get("/api/settings/lyrion")
    assert r.json()["license"] == "AGPL-3.0-or-later" and r.json()["source_url"].startswith("https://")
    assert r.status_code == 200
    info = r.json()
    assert info["connected"] and info["version"] == "9.0.2"
    assert set(info["prefs"]) >= {"groupdiscs", "searchSubString"}


def test_only_listed_prefs_can_be_written(client, fake_lms):
    assert client.patch("/api/settings/lyrion", json={"prefs": {"mediadirs": True}}).status_code == 422
    assert client.patch("/api/settings/lyrion", json={"prefs": {"groupdiscs": False}}).status_code == 200
    assert ["pref", "groupdiscs", "0"] in [c for _, c in fake_lms.calls]


def test_rescan(client, fake_lms):
    r = client.post("/api/settings/lyrion/rescan")
    assert r.json() == {"ok": True, "started": True}
    assert ["rescan"] in [c for _, c in fake_lms.calls]
