from __future__ import annotations

import json
import random

import httpx
import pytest

from app.db.models import Album, AlbumArtist, Artist, ArtistSimilar, ArtistTag
from app.lms.client import LMSClient
from app.lms.models import Album as LMSAlbum
from app.lms.models import Track
from app.lms.tidal import TidalClient, TidalUnavailable
from app.services import wishes
from app.services.wishes import (
    Candidate,
    Wish,
    WishReader,
    bare_wish,
    checked,
    choose,
    genre_tags,
    places,
    spoken_decade,
    spoken_mood,
)
from tests.conftest import KITCHEN, PLAYER

TAGS = ["jazz", "cool jazz", "jazz fusion", "hip hop", "electronic", "folk", "indie rock", "rock", "classical", "soul"]


@pytest.mark.parametrize("sentence, bare", [
    ("Spiel mal bitte Nick Drake", "Nick Drake"), ("Leg Kind of Blue auf", "Kind of Blue"), ("Mach was Ruhiges an.", "was Ruhiges"),
    ("Ich möchte Pink Floyd hören", "Pink Floyd"), ("Kannst du mir bitte etwas Soul auflegen", "etwas Soul"),
    ("bitte Björk", "Björk"), ("Wie wäre es mit Folk?", "Folk"), ("Radiohead, bitte", "Radiohead"), ("Anna Calvi", "Anna Calvi"),
])
def test_the_frame_of_the_sentence_goes(sentence, bare):
    assert bare_wish(sentence) == bare


@pytest.mark.parametrize("text, decade", [
    ("Jazz aus den Sechzigern", 1960), ("80er Pop", 1980), ("aus den 2010ern", 2010), ("neunziger Hip-Hop", 1990),
    ("aus den Zweitausendern", 2000), ("auf zwanzig Prozent", None), ("Level 42", None), ("Haircut 100", None),
])
def test_decades(text, decade):
    assert spoken_decade(text) == decade


@pytest.mark.parametrize("text, mood", [
    ("entspannte Musik zum Kochen", "entspannt"), ("was Ruhiges", "ruhig"), ("Musik zum Kochen", "entspannt"),
    ("Aphex Twin, aber nicht so ruhig", None), ("Musik für die Party", "tanzbar"), ("verregneter Sonntag", "melancholisch"), ("Radiohead", None),
])
def test_moods_named_in_the_sentence(text, mood):
    assert spoken_mood(text) == mood


@pytest.mark.parametrize("text, name", [
    ("So was in Richtung Portishead und bitte", "Portishead"), ("Künstler, die nach Nick Drake klingen", "Nick Drake"),
    ("etwas in der Art von Slint, nur ruhiger", "Slint"), ("Hast du was wie Massive Attack", "Massive Attack"),
    ("Wie wird das Wetter", None), ("was Ruhiges", None),
])
def test_like_whom(text, name):
    assert wishes.like_whom(text) == name


def test_genres_are_tags_of_the_library():
    assert genre_tags("Jazz", TAGS) == {"jazz", "cool jazz", "jazz fusion"}
    assert genre_tags("Jazziges", TAGS) == {"jazz", "cool jazz", "jazz fusion"}
    assert genre_tags("deutscher Hip-Hop", TAGS) == {"hip hop"}
    assert genre_tags("Klassische Musik", TAGS) == {"classical"}
    assert genre_tags("Elektronisches", TAGS) == {"electronic"}
    assert genre_tags("Schlager", TAGS) == set()


def test_what_the_model_makes_up_is_dropped():
    wish = checked({"album": "OK Computer", "kuenstler": "Radiohead", "genres": ["Indie Rock"], "art": "album",
                    "raum": "Küche", "lautstaerke": 100}, "OK Computer", TAGS)
    assert wish == Wish(album="OK Computer")
    assert checked({"kuenstler": "John Coltrane", "genres": ["Jazz"], "art": "kuenstler"}, "was Jazziges", TAGS).artist is None
    assert checked({"stimmung": "wunderbar", "art": "stimmung"}, "irgendwas", TAGS).empty
    assert checked({"genres": "Jazz", "kuenstler": 3, "album": None, "art": "genre"}, "Jazz", TAGS).empty
    wish = checked({"genres": ["Schlager"], "art": "genre"}, "einen Schlager", TAGS)
    assert wish.unknown_genres == ["Schlager"] and not wish.genres
    wish = checked({"genres": ["Klaviermusik"], "art": "genre"}, "klassische Klaviermusik", TAGS)
    assert wish.genres == {"Klassik": {"classical"}}
    # what the model overlooks is read from the sentence
    wish = checked({"genres": ["Jazz"], "art": "genre"}, "ruhigen Jazz aus den Sechzigern", TAGS)
    assert wish.mood == "ruhig" and wish.decade == 1960
    wish = checked({"kuenstler": "Radiohead", "art": "album"}, "gibt es was Neues von Radiohead", TAGS)
    assert wish.album == wishes.NEWEST


def _c(i, tags, albums=None):
    return Candidate(i, f"K{i}", tags, albums or {i * 10: 1965})


def test_choice_by_genre_mood_and_decade():
    jazz = Wish(genres={"Jazz": {"jazz", "cool jazz"}})
    people = [_c(1, {"jazz": 9, "cool jazz": 9}), _c(2, {"rock": 20, "jazz": 1}), _c(3, {}), _c(4, {"jazz": 5}, {40: 1999, 41: None})]
    picked, only = choose(people, jazz, {}, random.Random(1))
    assert {c.id for c in picked} == {1, 4} and only is None
    picked, only = choose(people, jazz, {3: {30}}, random.Random(1))  # no tags, but the files say jazz
    assert {c.id for c in picked} == {1, 3, 4} and only == {10, 30, 40, 41}
    jazz.decade = 1960
    picked, only = choose(people, jazz, {}, random.Random(1))
    assert [c.id for c in picked] == [1] and only == {10}
    quiet = [_c(1, {"ambient": 5, "slowcore": 5}), _c(2, {"metal": 9, "ambient": 2}), _c(3, {})]
    assert [c.id for c in choose(quiet, Wish(mood="ruhig"), {}, random.Random(1))[0]] == [1]


def test_rooms_anywhere_in_the_sentence():
    assert next(iter(places("Musik zum Essen, Küche bitte"))) == ("Küche", "Musik zum Essen")
    assert ("Bad", "bitte Björk") in list(places("im Bad bitte Björk"))
    assert ("Küche", "Mach etwas Elektronisches an") in list(places("Mach in der Küche etwas Elektronisches an"))


# ---------------------------------------------------------------- the model


def _reader(handler, timeout=5.0):
    return WishReader("http://ollama.test", "m", timeout, transport=httpx.MockTransport(handler))


def test_the_instructions_are_read_once_ahead(client):
    calls = []

    def ollama(request):
        body = json.loads(request.content)
        calls.append((request.url.path, body))
        if body.get("_debug_render_only"):
            return httpx.Response(200, json={"_debug_info": {"rendered_template": "ANWEISUNG<user>@@wunsch@@<ende>"}})
        return httpx.Response(200, json={"message": {"content": '{"art": "genre", "genres": ["Jazz"]}'}, "load_duration": 5})
    reader = _reader(ollama)
    client.portal.call(reader.warm)
    path, body = calls[-1]
    assert path == "/api/generate" and body["raw"] and body["prompt"].startswith("ANWEISUNG<user>") and "<ende>" not in body["prompt"]
    assert client.portal.call(reader.read, "Jazz")["genres"] == ["Jazz"]
    path, body = calls[-1]
    assert path == "/api/chat" and body["messages"][-1]["content"] == "Jazz" and body["think"] is False
    assert not {"raum", "lautstaerke"} & set(body["format"]["properties"])


@pytest.mark.parametrize("answer", [
    httpx.Response(500), httpx.Response(200, text="?"), httpx.Response(200, json={"message": {"content": "kein JSON"}}),
    httpx.Response(200, json={"message": {"content": "[1]"}}), httpx.Response(200, json={}),
])
def test_an_unusable_answer_is_an_error(client, answer):
    with pytest.raises(wishes.WishReaderError):
        client.portal.call(_reader(lambda request: answer).read, "Jazz")


# ---------------------------------------------------------------- the endpoint


class FakeReader:
    def __init__(self):
        self.answer: dict | Exception = {}
        self.asked: list[str] = []

    async def read(self, text):
        self.asked.append(text)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    async def aclose(self):
        pass


@pytest.fixture
def reader(client, monkeypatch):
    async def fill():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            people = {n: Artist(name=n, in_library=True, lms_contributor_id=i) for i, n in enumerate(
                ("Slint", "Low", "Shellac", "Miles Davis", "Bill Evans", "Clash, The"), 1)}
            session.add_all(people.values())
            await session.flush()
            for name, tags in {"Slint": {"post-rock": 5}, "Low": {"slowcore": 9}, "Shellac": {"noise rock": 9},
                               "Miles Davis": {"jazz": 9, "cool jazz": 5}, "Bill Evans": {"cool jazz": 9}}.items():
                session.add_all([ArtistTag(artist_id=people[name].id, tag=t, weight=w, source="lb") for t, w in tags.items()])
            session.add_all([ArtistSimilar(artist_id=people["Slint"].id, similar_name=n, similar_artist_id=people[n].id,
                                           match=0.9, source="lb") for n in ("Low", "Shellac")])
            for i, (name, title, year, kind) in enumerate((
                    ("Slint", "Spiderland", 1991, "Album"), ("Low", "Hey What", 2021, "Album"), ("Low", "Single", 2022, "Single"),
                    ("Miles Davis", "Kind of Blue", 1959, "Album"), ("Miles Davis", "Nefertiti", 1968, "Album"),
                    ("Bill Evans", "Waltz for Debby", 1962, "Album"), ("Shellac", "Terraform", 1998, "Album")), 100):
                album = Album(title=title, artist_credit=name, first_release_year=year, primary_type=kind, lms_album_id=i, in_library=True)
                session.add(album)
                await session.flush()
                session.add(AlbumArtist(album_id=album.id, artist_id=people[name].id))
    client.portal.call(fill)
    album_of = {1: [100], 2: [101, 102], 3: [106], 4: [103, 104], 5: [105]}

    async def artist_tracks(self, contributor_id, limit=300):
        return [Track(id=a * 100 + i, title="x", album_id=a) for a in album_of.get(contributor_id, []) for i in range(10)]

    async def album(self, album_id):
        return LMSAlbum(id=album_id, album={103: "Kind of Blue", 101: "Hey What"}.get(album_id, "?"))

    async def album_tracks(self, album_id, *, discs=False):
        return [Track(id=1, title="x", album_id=album_id)]

    async def alone(self):
        return []

    async def genres(self):
        return {}

    async def books(self=None):
        return set()

    async def no_tidal(self, *a, **kw):
        raise TidalUnavailable("not_installed", "kein TIDAL")
    for name, fake in (("artist_tracks", artist_tracks), ("album", album), ("album_tracks", album_tracks), ("sync_groups", alone),
                       ("genres", genres)):
        monkeypatch.setattr(LMSClient, name, fake)
    monkeypatch.setattr(TidalClient, "best_artist", no_tidal)
    monkeypatch.setattr(client.app.state.audiobooks, "album_ids", books)
    client.app.state.wish_reader = FakeReader()
    return client.app.state.wish_reader


@pytest.fixture
def post(client):
    def send(path, **body):
        res = client.post(f"/api/voice/{path}", json=body, headers={"Authorization": f"Bearer {client.app.state.voice_key}"})
        assert res.status_code == 200, res.text
        return res.json()
    return send


def _loads(fake_lms):
    return [(p, c) for p, c in fake_lms.calls if c[0] == "playlistcontrol"]


def test_off_unless_set_up(client, post, fake_lms):
    out = post("wish", wish="Leg mal was Jazziges auf")
    assert out["reason"] == "wishes_off" and {c[0] for _, c in fake_lms.calls} == {"serverstatus"}
    assert client.post("/api/voice/wish", json={"wish": "Jazz"}).status_code == 401


def test_genre_and_decade_with_room_and_volume_from_plain_code(reader, post, fake_lms):
    reader.answer = {"art": "genre", "genres": ["Jazz"], "raum": "Wohnzimmer", "lautstaerke": 90}
    out = post("wish", wish="Leg in der Küche mal was Jazziges aus den Sechzigern auf, 20 Prozent")
    assert out["ok"] and out["say"] == "Ich spiele Jazz aus den Sechzigern in der Küche. Lautstärke 20 Prozent."
    assert reader.asked == ["was Jazziges aus den Sechzigern"]
    assert set(out["artists"]) == {"Miles Davis", "Bill Evans"} and out["player_id"] == KITCHEN
    [(player, cmd)] = _loads(fake_lms)
    ids = {int(i) // 100 for i in cmd[2].removeprefix("track_id:").split(",")}
    assert player == KITCHEN and ids == {104, 105}  # Nefertiti and Waltz for Debby, not Kind of Blue


def test_plain_wishes_need_no_model(reader, post, fake_lms):
    out = post("wish", wish="Spiel Miles Davis im Wohnzimmer")
    assert out["say"] == "Ich spiele Musik von Miles Davis im Wohnzimmer." and out["artists"] == ["Miles Davis"]
    out = post("wish", wish="Ich möchte Kind of Blue von Miles Davis hören", room="Wohnzimmer")
    assert out["album"] == "Kind of Blue" and _loads(fake_lms)[-1] == (PLAYER, ["playlistcontrol", "cmd:load", "album_id:103"])
    assert post("wish", wish="Leg im Wohnzimmer Kind of Blue auf")["say"] == "Ich spiele Kind of Blue von Miles Davis im Wohnzimmer."
    assert post("wish", wish="Spiel das neue Album von Low im Wohnzimmer")["album"] == "Hey What"  # not the later single
    assert post("wish", wish="Spiel was wie Slint im Wohnzimmer")["say"] == "Ich spiele Musik wie Slint im Wohnzimmer."
    assert post("wish", wish="So was in Richtung Slint", room="Wohnzimmer")["say"] == "Ich spiele Musik wie Slint im Wohnzimmer."
    assert reader.asked == []


def test_like_an_artist_but_quieter(reader, post):
    out = post("wish", wish="Etwas wie Slint, aber ruhiger", room="Wohnzimmer")
    assert reader.asked == []
    reader.answer = {"art": "aehnlich", "stimmung": "ruhig"}  # the model lost the name: not just any quiet music
    assert post("wish", wish="Künstler ungefähr so ähnlich Slint", room="Wohnzimmer")["reason"] == "not_understood"
    assert out["artists"] == ["Low"] and out["say"] == "Ich spiele ruhige Musik in der Art von Slint im Wohnzimmer."


def test_an_artist_in_a_mood(reader, post):
    reader.answer = {"art": "kuenstler", "kuenstler": "Miles Davis", "stimmung": "ruhig"}
    out = post("wish", wish="eine ruhige Platte mit Miles Davis", room="Wohnzimmer")
    assert out["artists"] == ["Miles Davis"] and out["say"].endswith("Einzelne ruhige Titel kann ich noch nicht heraussuchen.")


def test_honest_when_nothing_fits(reader, post, fake_lms):
    for sentence, answer, reason in (
        ("Mach Schlager an", {"art": "genre", "genres": ["Schlager"]}, "genre_unknown"),
        ("Jazz aus den Achtzigern", {"art": "genre", "genres": ["Jazz"]}, "nothing_fits"),
        ("Spiel Helene Fischer", {"art": "kuenstler", "kuenstler": "Helene Fischer"}, "artist_unknown"),
        ("Leg Thriller von Slint auf", {"art": "album", "kuenstler": "Slint", "album": "Thriller"}, "album_unknown"),
        ("Wie wird das Wetter", {"art": "stimmung"}, "not_understood"),
        ("was Ruhiges", wishes.WishReaderError("weg"), "model_silent"),
    ):
        reader.answer = answer
        out = post("wish", wish=sentence, room="Wohnzimmer")
        assert not out["ok"] and out["reason"] == reason, (sentence, out)
        assert out["say"]
    assert _loads(fake_lms) == []


def test_the_question_for_the_room_works_for_free_wishes(reader, post, fake_lms):
    reader.answer = {"art": "stimmung", "stimmung": "ruhig"}
    out = post("wish", wish="Mach was Ruhiges an, 15 Prozent")
    assert out["reason"] == "room_missing" and reader.asked == []
    out = post("room", room="Küche")
    assert out["say"] == "Ich spiele ruhige Musik in der Küche. Lautstärke 15 Prozent." and out["player_id"] == KITCHEN
    assert "Shellac" not in out["artists"]


def test_the_answer_reads_well():
    jazz = Wish(genres={"Jazz": {"jazz"}}, mood="ruhig", decade=1960)
    assert wishes.described(jazz) == "Jazz aus den Sechzigern, eher ruhig,"
    assert wishes.described(Wish(mood="ruhig", decade=2010)) == "ruhige Musik aus den 2010ern"


def test_only_trying_changes_nothing(reader, post, fake_lms):
    reader.answer = {"art": "genre", "genres": ["Jazz"]}
    out = post("wish", wish="Jazz in der Küche auf 20 Prozent", play=False)
    assert out["ok"] and out["tracks"] and not _loads(fake_lms)
    assert not [c for _, c in fake_lms.calls if c[0] == "mixer" and c[-1] != "?"]
