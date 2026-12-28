from __future__ import annotations

import stat

import pytest

from app.api.voice import TidalUnavailable
from app.db.models import Artist, ArtistSimilar
from app.lms.client import LMSClient
from app.lms.models import Player, Track
from app.lms.tidal import TidalClient, TidalItem
from app.services import access_key
from app.services.voice import Known, clean_wish, in_room, match_artist, match_rooms, split_room, split_volume
from tests.conftest import KITCHEN, PLAYER


def _known(*names: str, own: bool = True) -> list[Known]:
    return [Known(i, n, own) for i, n in enumerate(names)]


LIBRARY = _known("Slint", "Spain", "Nick Drake", "Nick Cave", "Portishead", "Tom Waits", "Tom Petty", "Jeff Buckley",
                 "Jeff Beck", "Bonnie “Prince” Billy", "Godspeed You! Black Emperor", "Ken", "Elliott Smith")


@pytest.mark.parametrize("heard, meant", [
    ("Slint", "Slint"), ("Splint", "Slint"), ("Nik Dreik", "Nick Drake"), ("Nick Dräk", "Nick Drake"),
    ("Port is Head", "Portishead"), ("Tom Weits", "Tom Waits"), ("Jeff Backley", "Jeff Buckley"),
    ("Bonnie Prinz Billi", "Bonnie “Prince” Billy"), ("Godspeed", "Godspeed You! Black Emperor"),
    ("Eliot Smith", "Elliott Smith"), ("Kann", None), ("Helene Fischer", None),
])
def test_misheard_artist_names(heard, meant):
    match = match_artist(heard, LIBRARY)
    assert (match.sure.name if match.sure else None) == meant


def test_close_call_asks_instead_of_guessing():
    assert [a.name for a in match_artist("Kann", LIBRARY).maybe] == ["Ken"]
    match = match_artist("John Smith", _known("Jon Smith", "John Smyth"))
    assert match.sure is None and len(match.maybe) == 2


def test_spelling_with_music_wins_and_an_exact_foreign_name_beats_a_similar_own_one():
    rows = [Known(1, "Bjork", True), Known(2, "Björk", True, links=9), Known(3, "Björk", False, links=20)]
    assert match_artist("Björk", rows).sure.id == 2
    rows = [Known(1, "Jon Hopkin", True), Known(2, "John Hopkins", False)]
    assert match_artist("John Hopkins", rows).sure.id == 2


def test_name_with_the_article_last():
    [clash] = _known("Clash, The")
    assert match_artist("The Clash", [clash]).sure.spoken == "The Clash"
    both = [Known(1, "Clash, The", True), Known(2, "The Clash", False, links=9)]
    assert match_artist("The Clash", both).sure.spellings == [1, 2]


def test_wish_and_room_are_taken_apart():
    for wish in ("was wie Nick Drake", "ähnlich wie Nick Drake", "Spiel mir bitte etwas ähnliches wie Nick Drake",
                 "Musik wie Nick Drake.", "so was wie Nick Drake", "Nick Drake"):
        assert clean_wish(wish) == "Nick Drake"
    assert split_room("Nick Drake in der Küche") == ("Nick Drake", "Küche")
    assert split_room("Explosions in the Sky im Bad") == ("Explosions in the Sky", "Bad")


@pytest.mark.parametrize("text, rest, volume", [
    ("Nick drake in der Küche auf 20% Lautstärke", "Nick drake in der Küche", 20),
    ("Nick Drake auf 20 Prozent in der Küche", "Nick Drake in der Küche", 20),
    ("Low im Bad bei zwanzig Prozent.", "Low im Bad", 20),
    ("Low im Bad mit einer Lautstärke von fünfundzwanzig", "Low im Bad", 25),
    ("Low im Bad, Lautstärke 30", "Low im Bad", 30),
    ("Low im Bad auf 15", "Low im Bad", 15),
    ("Küche auf Lautstärke 200", "Küche", 100),
    ("Küche mit 10 Lautstärke", "Küche", 10),
    ("Level 42 in der Küche auf 20 %", "Level 42 in der Küche", 20),
    ("Level 42", "Level 42", None), ("Haircut 100 im Bad", "Haircut 100 im Bad", None),
    ("Die Fantastischen Vier", "Die Fantastischen Vier", None), ("Blink 182 im Bad", "Blink 182 im Bad", None),
])
def test_volume_in_the_wish(text, rest, volume):
    assert split_volume(text) == (rest, volume)


def test_rooms():
    def p(name, connected=True):
        return Player(playerid=name, name=name, connected=connected)
    rooms = [p("Wohnzimmer (Streamer)"), p("Küche"), p("Badezimmer Radio")]
    for want, name in (("Wohnzimmer", "Wohnzimmer (Streamer)"), ("in der Küche", "Küche"), ("Bad", "Badezimmer Radio"),
                       ("Badezimmer", "Badezimmer Radio")):
        assert [r.name for r in match_rooms(want, rooms)] == [name]
    assert match_rooms("Keller", rooms) == []
    twice = [p("Büro (alt)", connected=False), p("Büro")]
    assert [r.name for r in match_rooms("Büro", twice)] == ["Büro"]
    assert [in_room(r.name) for r in rooms] == ["im Wohnzimmer", "in der Küche", "im Badezimmer Radio"]


def test_key_file_is_made_once_and_private(tmp_path):
    key = access_key.load_or_create(str(tmp_path))
    assert len(key) >= 40 and access_key.load_or_create(str(tmp_path)) == key
    assert stat.S_IMODE((tmp_path / access_key.FILE_NAME).stat().st_mode) == 0o600
    assert access_key.matches(key, key) and not access_key.matches(key, "falsch") and not access_key.matches(None, "")


# ---------------------------------------------------------------- the endpoint


grouped: dict = {}  # the real sync_groups; `say` starts with rooms that play alone


@pytest.fixture
def say(client, monkeypatch):
    """Slint with two similar artists in the library; Low without any."""
    async def fill():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            slint, shellac, unwound, low = (Artist(name=n, in_library=True, lms_contributor_id=i)
                                            for i, n in enumerate(("Slint", "Shellac", "Unwound", "Low"), 1))
            session.add_all([slint, shellac, unwound, low])
            await session.flush()
            session.add_all([ArtistSimilar(artist_id=slint.id, similar_name=a.name, similar_artist_id=a.id, match=0.9,
                                           source="lb") for a in (shellac, unwound)])
    client.portal.call(fill)

    async def tracks(self, contributor_id, limit=300):
        return [Track(id=contributor_id * 100 + i, title=f"Song {i}", duration=200) for i in range(30)]
    monkeypatch.setattr(LMSClient, "artist_tracks", tracks)

    async def no_tidal(self, *a, **kw):
        raise TidalUnavailable("not_installed", "kein TIDAL")
    monkeypatch.setattr(TidalClient, "best_artist", no_tidal)

    async def alone(self):
        return []
    grouped["sync_groups"] = LMSClient.sync_groups
    monkeypatch.setattr(LMSClient, "sync_groups", alone)

    def post(artist, room="Wohnzimmer", **more):
        res = client.post("/api/voice/play", json={"artist": artist, "room": room, **more},
                          headers={"Authorization": f"Bearer {client.app.state.voice_key}"})
        assert res.status_code == 200, res.text
        return res.json()
    return post


def _loads(fake_lms):
    return [(p, c) for p, c in fake_lms.calls if c[0] in ("playlistcontrol", "playlist")]


def test_needs_the_key(client, fake_lms):
    body = {"artist": "Slint", "room": "Wohnzimmer"}
    for headers in ({}, {"Authorization": "Bearer falsch"}, {"Authorization": f"Basic {client.app.state.voice_key}"},
                    {"Authorization": "Bearer "}):
        assert client.post("/api/voice/play", json=body, headers=headers).status_code == 401
    client.app.state.voice_key = None
    assert client.post("/api/voice/play", json=body, headers={"Authorization": "Bearer None"}).status_code == 401
    assert fake_lms.calls == []


def test_plays_a_mix_of_similar_artists_and_leaves_the_volume_alone(say, fake_lms):
    out = say("was wie Splint")
    assert out["ok"] and out["say"] == "Ich spiele Musik wie Slint im Wohnzimmer."
    assert out["artists"] == ["Slint", "Shellac", "Unwound"] and out["tracks"] == 50 and out["player_id"] == PLAYER
    [(player, cmd)] = _loads(fake_lms)
    assert player == PLAYER and cmd[1] == "cmd:load"
    assert cmd[2].startswith("track_id:1")  # Slint first
    assert not any(c[0] == "mixer" for _, c in fake_lms.calls)


def test_room_at_the_end_of_the_wish_and_trying_without_playing(say, fake_lms):
    out = say("was wie Slint in der Küche", room=None, play=False)
    assert out["ok"] and out["player_id"] == KITCHEN and out["say"].endswith("in der Küche.")
    assert _loads(fake_lms) == []


def test_without_similar_artists_tidal_radio_else_the_artists_own_tracks(say, fake_lms, monkeypatch):
    out = say("Low")
    assert out["source"] == "library" and out["artists"] == ["Low"] and "Titel von Low" in out["say"]
    fake_lms.calls.clear()

    async def found(self, player, name):
        return TidalItem(item_id="1", title=name)

    async def mix(self, name, **kw):
        return "tidal://mix:abc"
    monkeypatch.setattr(TidalClient, "best_artist", found)
    monkeypatch.setattr(TidalClient, "artist_mix", mix)
    out = say("Low")
    assert out["source"] == "tidal" and "TIDAL-Radio zu Low" in out["say"]
    assert _loads(fake_lms) == [(PLAYER, ["playlist", "play", "tidal://mix:abc"])]
    assert say("Helene Fischer")["source"] == "tidal"  # not in the library at all


def test_similar_artists_stored_with_another_spelling(say, client):
    async def fill():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            own, other = Artist(name="Clash, The", in_library=True, lms_contributor_id=9), Artist(name="The Clash")
            session.add_all([own, other])
            await session.flush()
            session.add_all([ArtistSimilar(artist_id=other.id, similar_name=n, similar_artist_id=i, match=0.9, source="lb")
                             for i, n in enumerate(("Slint", "Shellac"), 1)])
    client.portal.call(fill)
    out = say("The Clash")
    assert out["artists"][0] == "Clash, The" and set(out["artists"][1:]) == {"Slint", "Shellac"}
    assert out["say"] == "Ich spiele Musik wie The Clash im Wohnzimmer."


def test_answers_when_nothing_fits(say, fake_lms, client):
    out = say("Helene Fischer")
    assert not out["ok"] and out["reason"] == "artist_unknown" and "Helene Fischer" in out["say"]
    assert say("Slint", room="Keller")["reason"] == "room_unknown"
    assert say("Slint", room=None)["reason"] == "room_missing"
    client.put(f"/api/players/{KITCHEN}/hidden", json={"hidden": True})
    assert say("Slint", room="Küche")["reason"] == "room_unknown"
    assert _loads(fake_lms) == []
    fake_lms.down = True
    assert say("Slint")["reason"] == "lyrion"


def _changes(fake_lms):
    return [(p, c[:3]) for p, c in fake_lms.calls
            if c[0] in ("playlistcontrol", "playlist") or (c[0] == "mixer" and c[-1] != "?")]


@pytest.fixture
def room(client):
    def post(text):
        res = client.post("/api/voice/room", json={"room": text},
                          headers={"Authorization": f"Bearer {client.app.state.voice_key}"})
        assert res.status_code == 200, res.text
        return res.json()
    return post


def test_volume_is_set_before_the_music(say, fake_lms):
    out = say("was wie Slint in der Küche auf 20% Lautstärke", room=None)
    assert out["ok"] and out["volume"] == 20 and out["say"] == "Ich spiele Musik wie Slint in der Küche. Lautstärke 20 Prozent."
    changes = _changes(fake_lms)
    assert changes[0] == (KITCHEN, ["mixer", "volume", "20"]) and changes[1][1][:2] == ["playlistcontrol", "cmd:load"]
    assert len(changes) == 2


def test_volume_is_for_all_grouped_rooms(say, fake_lms, client, monkeypatch):
    monkeypatch.setattr(LMSClient, "sync_groups", grouped["sync_groups"])
    out = say("Slint in der Küche auf 20 %", room=None)
    assert out["say"] == "Ich spiele Musik wie Slint in der Küche und im Wohnzimmer. Lautstärke 20 Prozent."
    *volumes, (player, cmd) = _changes(fake_lms)
    assert sorted(volumes) == [(PLAYER, ["mixer", "volume", "20"]), (KITCHEN, ["mixer", "volume", "20"])]
    assert player == KITCHEN and cmd[0] == "playlistcontrol"

    client.put(f"/api/players/{PLAYER}/settings", json={"volume_mode": "variable", "max_volume": 10})
    fake_lms.calls.clear()
    say("Slint in der Küche auf 20 %", room=None)
    assert _changes(fake_lms)[:2] == [(KITCHEN, ["mixer", "volume", "20"]), (PLAYER, ["mixer", "volume", "10"])]

    client.put(f"/api/players/{PLAYER}/settings", json={"volume_mode": "fixed", "fixed_volume": 100})
    fake_lms.calls.clear()
    out = say("Slint in der Küche auf 20 %", room=None)
    assert out["ok"] and out["say"].endswith("Lautstärke 20 Prozent. Wohnzimmer bleibt fest auf 100 Prozent.")
    assert _changes(fake_lms)[0] == (KITCHEN, ["mixer", "volume", "20"]) and len(_changes(fake_lms)) == 2


def test_volume_only_when_something_plays(say, fake_lms):
    say("Slint in der Küche auf 20 %", room=None, play=False)
    say("Kann in der Küche auf 20 %", room=None)
    assert _changes(fake_lms) == []


def test_volume_respects_the_zone(say, fake_lms, client):
    client.put(f"/api/players/{KITCHEN}/settings", json={"volume_mode": "variable", "max_volume": 40})
    assert say("Slint in der Küche auf 90 %", room=None)["volume"] == 40
    client.put(f"/api/players/{PLAYER}/settings", json={"volume_mode": "fixed", "fixed_volume": 100})
    fake_lms.calls.clear()
    out = say("Slint im Wohnzimmer auf 20 %", room=None)
    assert out["reason"] == "volume_fixed" and "fest auf 100" in out["say"] and _changes(fake_lms) == []


def test_the_question_for_the_room_can_be_answered(say, room, fake_lms):
    assert room("Küche")["reason"] == "nothing_open"
    assert say("was wie Slint auf 20 %", room=None)["reason"] == "room_missing"
    assert room("Keller")["reason"] == "room_unknown"  # still open
    out = room("in der küche")
    assert out["ok"] and out["player_id"] == KITCHEN and out["volume"] == 20
    assert _changes(fake_lms)[0] == (KITCHEN, ["mixer", "volume", "20"])
    assert room("Küche")["reason"] == "nothing_open"  # answered once


def test_answer_with_a_volume_after_a_room_that_is_not_there(say, room):
    assert say("Slint im Keller", room=None)["reason"] == "room_missing"
    out = room("Küche auf 15 Prozent")
    assert out["ok"] and out["artist"] == "Slint" and out["volume"] == 15


def test_an_old_question_is_forgotten(say, room, client):
    say("Slint", room=None)
    client.app.state.voice_open.asked_at -= 121
    assert room("Küche")["reason"] == "nothing_open"
    say("Slint", room=None)
    say("Slint")  # another wish in between
    assert room("Küche")["reason"] == "nothing_open"


def test_answering_needs_the_key(client):
    assert client.post("/api/voice/room", json={"room": "Küche"}).status_code == 401


def test_device_that_is_off(say, fake_lms, monkeypatch):
    from tests import conftest
    players = [dict(p, connected=0) for p in conftest.SERVERSTATUS["players_loop"]]
    monkeypatch.setitem(conftest.SERVERSTATUS, "players_loop", players)
    out = say("Slint")
    assert out["reason"] == "room_offline" and "Wohnzimmer" in out["say"] and _loads(fake_lms) == []
