from __future__ import annotations

import pytest

from app.lms.client import LMSClient
from app.lms.models import Player
from app.services import controls, voice
from tests.conftest import KITCHEN, PLAYER

ROOMS = {"küche", "wohnzimmer", "bad", "badezimmer", "büro"}


def _read(text):
    return controls.read(text, lambda room: room.lower() in ROOMS)


@pytest.mark.parametrize("action, sentences", [
    ("pause", ["Mach die Musik aus.",  # said to a real assistant on 2026-12-28
               "Stopp", "Stop", "Stopp.", "Musik aus", "Mach Musik aus", "Mach bitte mal die Musik aus", "Schalte die Musik aus",
               "Schalt die Musik ab", "Halt die Musik an", "Halte an", "Pause", "Pause.", "Pause bitte", "Mach mal Pause", "Hör auf",
               "Hör auf zu spielen", "Höre bitte auf", "Ruhe", "Ruhe!", "Sei still", "Sei bitte leise", "Musik stoppen", "Stop die Musik",
               "Stoppe die Musik", "Musikstoppen.", "Musikaus", "Stopp, bitte.", "MUSIK STOPP", "Pausiere die Musik", "Beende die Musik",
               "Spiel nicht weiter", "Keine Musik mehr", "Ich möchte nichts mehr hören", "Wiedergabe stoppen", "Mach das Radio aus",
               "Mach alles aus", "Stopp überall",
               "Macht die Musik aus.",  # heard on 2026-12-28 instead of "Mach"
               "Machst die Musik aus", "Machen die Musik aus", "Stellt die Musik ab", "Schaltet die Musik aus", "Hält die Musik an",
               "Haltet die Musik an", "Stoppt die Musik", "Stoppen", "Hört auf", "Pausiert die Musik", "Beendet die Musik",
               "Kannst du bitte die Musik ausmachen", "Mach endlich die blöde Musik aus"]),
    ("resume", ["Weiter", "Weiter.", "Spiel weiter", "Spiel bitte weiter", "Mach weiter", "Musik wieder an", "Mach die Musik wieder an",
                "Mach Musik an", "Weiterspielen", "Spiel die Musik weiter", "Setz die Musik fort", "Fortsetzen", "Spielt weiter",
                "Spiel ab", "Spiel das ab, was da läuft", "Spiel das, was gerade lief", "Spiel ab, was an war", "Mach da weiter",
                "Mach da weiter, wo du aufgehört hast", "Macht die Musik wieder an"]),
    ("next", ["Nächstes Lied", "Nächster Titel", "Spiel das nächste Lied", "Überspringen", "Überspring das Lied", "Lied überspringen",
              "Ein Lied weiter", "nächsteslied"]),
    ("previous", ["Vorheriges Lied", "Letztes Lied", "Spiel das vorherige Lied", "Ein Lied zurück", "Zurück"]),
])
def test_commands(action, sentences):
    for text in sentences:
        found = _read(text)
        assert found and (found.action, found.room) == (action, ""), text


@pytest.mark.parametrize("text, change", [
    ("Leiser", -10), ("Mach die Musik leiser", -10), ("Etwas leiser bitte", -5), ("Mach es ein bisschen leiser", -5), ("Viel leiser", -20),
    ("Mach Musik leiser", -10), ("Zu laut", -10), ("Die Musik ist zu laut", -10), ("Nicht so laut", -10), ("Um 7 Prozent leiser", -7),
    ("Lauter", 5), ("Etwas lauter", 2), ("Mach viel lauter", 10), ("Lauter um 50 Prozent", 10), ("Zu leise", 5),
])
def test_louder_only_in_small_steps(text, change):
    assert (_read(text).action, _read(text).change) == ("change", change)


@pytest.mark.parametrize("text, volume", [
    ("Auf 20 Prozent", 20), ("Lautstärke 20", 20), ("Mach die Musik auf zwanzig Prozent", 20), ("Stell die Lautstärke auf 15", 15),
    ("Musik auf 25 %", 25), ("Mach die Musik leiser auf 10 Prozent", 10),
])
def test_a_level(text, volume):
    assert (_read(text).action, _read(text).volume) == ("volume", volume)


@pytest.mark.parametrize("text, action, room", [
    ("Mach die Musik in der Küche aus", "pause", "Küche"), ("Mach im Bad die Musik aus", "pause", "Bad"), ("Stopp im Wohnzimmer.", "pause", "Wohnzimmer"),
    ("Mach die Musik aus in der Küche", "pause", "Küche"), ("Küche leiser", "change", "Küche"), ("Mach die Küche leiser", "change", "Küche"),
    ("Musik aus, Küche", "pause", "Küche"), ("Weiter in der Küche", "resume", "Küche"), ("In der Küche auf 20 Prozent", "volume", "Küche"),
    ("Mach es im Büro etwas lauter", "change", "Büro"), ("Macht die Musik in der Küche aus.", "pause", "Küche"),
    ("Spiel das, was in der Küche läuft ab.", "resume", "Küche"), ("Spiel das ab, was in der Küche lief", "resume", "Küche"),
    ("Spiel in der Küche weiter.", "resume", "Küche"), ("Macht die Küche leiser", "change", "Küche"),
])
def test_with_a_room(text, action, room):
    found = _read(text)
    assert (found.action, found.room) == (action, room)


@pytest.mark.parametrize("text", [
    "Spiel was wie Pause", "Spiel Stop Making Sense", "Spiel Stopp", "Spiel Weiter von Slint", "Spiel Musik aus Island",
    "Mach Musik aus den 80ern an", "Spiel was Ruhiges", "Spiel Ruhe vor dem Sturm", "Spiel Don't Stop von Fleetwood Mac", "Spiel Lauter Leben",
    "Spiel das letzte Album von Low", "Spiel The Next Day", "Musik aus den Sechzigern", "Spiel was wie Nick Drake in der Küche auf 20 Prozent",
    "Mach was Ruhiges an", "Leg Musik auf", "Schalte das Licht aus", "Mach das Licht leiser an", "Küche", "Spiel Nichts von mir",
    "Spielt was wie Slint", "Macht was Ruhiges an", "Mach klassische Musik an", "Spiel was Neues ab", "Spiel The Halt", "Machine Head", "Das war besser.",
    "Spiel mir das Lied vom Tod", "Ich möchte Zurück hören", "Spiel das Album Pause",
])
def test_wishes_and_other_things_are_no_commands(text):
    assert _read(text) is None and not controls.nearly(text) or "Licht" in text and _read(text) is None


def test_half_understood_commands_never_start_music():
    for text in ("Mach den komischen Kram leiser", "Stopp den Kram da drüben", "Hör auf mit dem Zeug da"):
        assert _read(text) is None and controls.nearly(text), text


# ---------------------------------------------------------------- the endpoint

BATH = "aa:bb:cc:dd:ee:03"
PHONE = "02:aa:bb:cc:dd:ee"


class House:
    """Four players with a state of their own; pause and skip count for the whole group, as in Lyrion."""

    def __init__(self):
        self.names = {PLAYER: "Wohnzimmer (Streamer)", KITCHEN: "Küche", BATH: "Badezimmer", PHONE: "Handy"}
        self.mode = dict.fromkeys(self.names, "stop")
        self.volume = {PLAYER: 40, KITCHEN: 24, BATH: 15, PHONE: 50}
        self.groups: list[list[str]] = []
        self.done: list[tuple] = []

    async def request(self, lms, player, cmd):
        group = next((g for g in self.groups if player in g), [player])
        match [str(c) for c in cmd]:
            case ["serverstatus", *_]:
                return {"version": "9", "players_loop": [
                    {"playerid": i, "name": n, "connected": 1, "power": 1, "isplaying": int(self.mode[i] == "play")}
                    for i, n in self.names.items()]}
            case ["syncgroups", "?"]:
                return {"syncgroups_loop": [{"sync_members": ",".join(g), "sync_member_names": ",".join(self.names[i] for i in g)}
                                            for g in self.groups]}
            case ["status", *_]:
                return {"mode": self.mode[player], "mixer volume": self.volume[player]}
            case ["mixer", "volume", "?"]:
                return {"_volume": self.volume[player]}
            case ["mixer", "volume", level]:
                self.volume[player] = int(level)
                self.done.append(("volume", player, int(level)))
            case ["pause", on]:
                for i in group:
                    self.mode[i] = "pause" if on == "1" else "play"
                self.done.append(("pause" if on == "1" else "resume", player))
            case other:
                self.done.append((*other, player))
        return {}


@pytest.fixture
def house(client, monkeypatch):
    house = House()

    async def request(self, player, cmd):
        return await house.request(self, player, cmd)
    monkeypatch.setattr(LMSClient, "request", request)
    monkeypatch.setattr("app.api.voice.is_phone", lambda i: i == PHONE)
    return house


@pytest.fixture
def tell(client):
    def post(text, path="control", **more):
        field = {"control": "command", "wish": "wish", "room": "room"}[path]
        res = client.post(f"/api/voice/{path}", json={field: text, **more},
                          headers={"Authorization": f"Bearer {client.app.state.voice_key}"})
        assert res.status_code == 200, res.text
        return res.json()
    return post


def test_stop_stops_everything_and_weiter_goes_on_there(house, tell):
    house.groups = [[KITCHEN, BATH]]
    house.mode.update({PLAYER: "play", KITCHEN: "play", BATH: "play"})
    out = tell("Mach die Musik aus.")
    assert out["ok"] and out["say"] == "Pause in der Küche, im Badezimmer und im Wohnzimmer."
    assert set(house.mode.values()) == {"pause", "stop"} and [d[0] for d in house.done] == ["pause", "pause"]
    assert tell("Stopp")["reason"] == "nothing_plays"
    assert tell("Weiter")["ok"] and [house.mode[i] for i in (PLAYER, KITCHEN, BATH, PHONE)] == ["play"] * 3 + ["stop"]
    assert tell("Weiter")["say"] == "Die Musik läuft schon."


def test_stop_in_one_room_leaves_the_others(house, tell):
    house.mode.update({PLAYER: "play", KITCHEN: "play"})
    assert tell("Musik in der Küche aus")["say"] == "Pause in der Küche."
    assert house.mode[PLAYER] == "play" and house.mode[KITCHEN] == "pause"
    assert tell("Musik im Bad aus")["say"] == "Im Badezimmer läuft gerade nichts."


def test_the_phone_only_when_no_room_plays(house, tell):
    house.mode.update({PHONE: "play", KITCHEN: "play"})
    tell("Stopp")
    assert house.mode[PHONE] == "play" and house.mode[KITCHEN] == "pause"
    tell("Stopp")
    assert house.mode[PHONE] == "pause"


def test_weiter_after_a_pause_in_the_app(house, tell):
    assert tell("Weiter")["reason"] == "nothing_paused"
    house.mode[KITCHEN] = house.mode[PHONE] = "pause"
    assert tell("Weiter")["say"] == "Es geht weiter in der Küche." and house.mode[PHONE] == "pause"
    assert tell("Weiter")["say"] == "Die Musik läuft schon."
    house.mode.update({PLAYER: "pause", KITCHEN: "play"})
    assert tell("Weiter")["say"] == "Die Musik läuft schon." and house.mode[PLAYER] == "pause"
    house.mode.update({PLAYER: "pause", KITCHEN: "pause"})
    assert tell("Weiter")["reason"] == "room_missing"
    assert tell("im Wohnzimmer", "room")["ok"] and house.mode[PLAYER] == "play" and house.mode[KITCHEN] == "pause"


def test_skipping(house, tell):
    assert tell("Nächstes Lied")["say"] == "Gerade läuft nichts."
    house.mode[KITCHEN] = "play"
    tell("Nächstes Lied")
    tell("Vorheriges Lied")
    assert house.done == [("playlist", "index", "+1", KITCHEN), ("playlist", "index", "-1", KITCHEN)]


def test_two_rooms_ask_which_one(house, tell):
    house.mode.update({PLAYER: "play", KITCHEN: "play"})
    assert tell("Leiser")["reason"] == "room_missing" and house.done == []
    assert tell("Küche", "room")["say"] == "Küche 16 Prozent."
    assert house.done == [("volume", KITCHEN, 16)]
    assert tell("Küche", "room")["reason"] == "nothing_open"


def test_a_group_changes_from_where_each_room_is(house, tell, client):
    house.groups = [[KITCHEN, BATH, PLAYER]]
    house.mode.update({PLAYER: "play", KITCHEN: "play", BATH: "play"})
    client.app.state.zones._cache.clear()
    client.put(f"/api/players/{PLAYER}/settings", json={"volume_mode": "fixed", "fixed_volume": 40})
    client.put(f"/api/players/{KITCHEN}/settings", json={"volume_mode": "variable", "max_volume": 26})
    house.done.clear()
    assert tell("Lauter")["say"] == "Küche 26 Prozent, Badezimmer 17 Prozent. Wohnzimmer bleibt fest auf 40 Prozent."
    assert house.volume == {PLAYER: 40, KITCHEN: 26, BATH: 17, PHONE: 50}
    tell("Viel leiser")
    assert (house.volume[KITCHEN], house.volume[BATH]) == (9, 6)
    for _ in range(5):
        tell("Leiser")
    assert (house.volume[KITCHEN], house.volume[BATH]) == (3, 3)  # never silent
    assert tell("Küche auf 20 Prozent")["ok"] and (house.volume[KITCHEN], house.volume[BATH]) == (20, 3)  # the named room alone
    assert tell("im Wohnzimmer leiser")["reason"] == "volume_fixed"
    assert all(d[0] == "volume" and d[1] != PLAYER for d in house.done)


def test_a_level_as_an_answer_without_a_question(house, tell):
    assert tell("in der Küche auf 20 Prozent", "room")["say"] == "Küche 20 Prozent."


def test_commands_work_as_wishes_too_and_control_never_plays(house, tell):
    house.mode[KITCHEN] = "play"
    assert tell("Spiel weiter", "wish")["say"] == "Die Musik läuft schon."
    assert tell("Mach Musik leiser", "wish")["volume"] == 16
    assert tell("Mach den Kram da leiser", "wish")["reason"] == "not_understood"
    house.done.clear()
    assert tell("Spiel Slint in der Küche")["reason"] == "not_understood"
    assert tell("Stopp", play=False)["ok"] and house.done == [] and house.mode[KITCHEN] == "play"


def test_needs_the_key_and_says_when_lyrion_is_silent(client, fake_lms, tell):
    assert client.post("/api/voice/control", json={"command": "Stopp"}).status_code == 401
    fake_lms.down = True
    assert tell("Stopp")["reason"] == "lyrion"


def test_goes_on_in_a_named_room(house, tell):
    house.mode.update({KITCHEN: "play"})
    assert tell("Spiel das, was in der Küche läuft ab.", "wish")["say"] == "In der Küche läuft die Musik schon."
    house.mode.update({KITCHEN: "pause"})
    assert tell("Spiel das, was in der Küche läuft ab.", "wish")["say"] == "Es geht weiter in der Küche."


def test_device_names_are_not_spoken(house, tell):
    house.names.update({KITCHEN: "Küche AB12", BATH: "Badezimmer AB12"})
    house.groups = [[KITCHEN, BATH, PLAYER]]
    house.mode.update({PLAYER: "play", KITCHEN: "play", BATH: "play"})
    assert tell("Macht die Musik aus.")["say"] == "Pause in der Küche, im Badezimmer und im Wohnzimmer."
    house.names[BATH] = "Küche CD34"  # two in one room: now it matters which
    assert tell("Weiter")["say"] == "Es geht weiter in der Küche AB12, in der Küche CD34 und im Wohnzimmer."


@pytest.mark.parametrize("names, spoken", [
    (["Küche AB12", "Bad"], ["Küche", "Bad"]), (["Küche AB12", "Küche"], ["Küche AB12", "Küche"]), (["Zimmer 2"], ["Zimmer 2"]),
    (["Wohnzimmer (Streamer)"], ["Wohnzimmer"]), (["AB12"], ["AB12"]), (["Büro SqueezeLite"], ["Büro"]),
])
def test_spoken_names(names, spoken):
    players = [Player(playerid=n, name=n, modelname="SqueezeLite") for n in names]
    assert list(voice.spoken_names(players).values()) == spoken


def test_a_list_has_one_und():
    assert voice.listed(["a"]) == "a" and voice.listed(["a", "b", "b"]) == "a und b" and voice.listed(["a", "b", "c"]) == "a, b und c"
