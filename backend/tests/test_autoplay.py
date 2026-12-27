"""Autoplay (Don't Stop The Music with TIDAL), artist radio and playing an album by name."""

from __future__ import annotations

import pytest

from app.api.autoplay import best_local
from tests.conftest import KITCHEN, PLAYER
from tests.test_tidal import FakeTidalLMS


class RadioLMS(FakeTidalLMS):
    def _tidal(self, player, cmd):
        params = dict(a.split(":", 1) for a in cmd if ":" in a and not a.startswith("tidal://"))
        item_id = params.get("item_id") or ""
        if "menu" in params and item_id.endswith(".2.0"):  # open artist, menu mode (seen live)
            names = [("Top-Titel", None), ("Alben", None), ("Singles & EPs", None), ("Kompilationen", None),
                     ("Interpretenmix", "tidal://mix:000abc"), ("Ähnliche Künstler", None)]
            return {"item_loop": [
                {"text": n, "type": "playlist" if url else "link", "params": {"item_id": f"{item_id}.{i}"},
                 **({"presetParams": {"favorites_url": url}} if url else {})}
                for i, (n, url) in enumerate(names)
            ]}
        return super()._tidal(player, cmd)


@pytest.fixture
def fake_lms() -> RadioLMS:
    return RadioLMS()


def test_autoplay_switches_the_whole_group(client, fake_lms):
    res = client.put(f"/api/players/{PLAYER}/autoplay", json={"enabled": True})
    assert res.status_code == 200
    sets = [(p, c) for p, c in fake_lms.calls if c[:2] == ["playerpref", "plugin.dontstopthemusic:provider"] and c[2] != "?"]
    assert sorted(p for p, _ in sets) == sorted([PLAYER, KITCHEN])
    assert {c[2] for _, c in sets} == {"PLUGIN_TIDAL_DSTM"}

    fake_lms.calls.clear()
    client.put(f"/api/players/{PLAYER}/autoplay", json={"enabled": False})
    assert {c[2] for p, c in fake_lms.calls if c[:1] == ["playerpref"] and c[2] != "?"} == {"0"}


def test_artist_radio_plays_the_artist_mix(client, fake_lms):
    res = client.post(f"/api/players/{PLAYER}/artist-radio", json={"name": "Radiohead"})
    assert res.status_code == 200, res.text
    assert res.json()["url"] == "tidal://mix:000abc"
    assert (PLAYER, ["playlist", "play", "tidal://mix:000abc"]) in fake_lms.calls


def test_artist_radio_unknown_artist(client):
    res = client.post(f"/api/players/{PLAYER}/artist-radio", json={"name": "Völlig Unbekannt"})
    assert res.status_code == 404


def test_album_by_name_prefers_own_copy_then_tidal(client, fake_lms):
    client.portal.call(client.app.state.library_sync.sync)  # In Rainbows (LMS 78) is owned

    res = client.post(f"/api/players/{PLAYER}/album", json={"artist": "Radiohead", "title": "In Rainbows", "cmd": "add"})
    assert res.json()["source"] == "library"
    assert (PLAYER, ["playlistcontrol", "cmd:add", "album_id:78"]) in fake_lms.calls

    res = client.post(f"/api/players/{PLAYER}/album", json={"artist": "Radiohead", "title": "OK Computer"})
    assert res.json() == {"ok": True, "source": "tidal", "url": "tidal://album:5678"}
    assert (PLAYER, ["playlist", "play", "tidal://album:5678"]) in fake_lms.calls

    res = client.post(f"/api/players/{PLAYER}/album", json={"artist": "Radiohead", "title": "Gibt es nicht"})
    assert res.status_code == 404


def test_best_local_needs_matching_artist():
    rows = [(1, "Greatest Hits", "Queen"), (2, "Greatest Hits", "Sophie Hunger")]
    assert best_local(rows, "Sophie Hunger", "Greatest Hits") == 2
    assert best_local(rows, "Nobody", "Greatest Hits") is None
