from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import PlayHistory
from app.main import create_app
from app.services import audiobook_files, audiobooks
from app.services.audiobooks import GENRE, bare_title, is_named, split_disc
from app.services.user_stats import UserStatsService
from tests.conftest import PLAYER, FakeLMS

KITCHEN = "aa:bb:cc:dd:ee:02"


class Lyrion(FakeLMS):
    """A Lyrion with real queues: one audiobook on three CDs (three albums of
    one name, two genres), a sampler with one reading on it, and music."""

    def __init__(self) -> None:
        super().__init__()
        self.albums = [
            {"id": 50, "album": "Mr. Nice", "artist": "Alan Bangs", "artist_id": 200, "artwork_track_id": "c1"},
            {"id": 51, "album": "Mr. Nice", "artist": "Alan Bangs", "artist_id": 200, "artwork_track_id": "c2"},
            {"id": 52, "album": "Mr. Nice", "artist": "Alan Bangs", "artist_id": 200, "artwork_track_id": "c3"},
            {"id": 60, "album": "New Noises", "artist": "Various", "artist_id": 201},
            {"id": 70, "album": "Der Prozess, CD 1", "artist": "Franz Kafka", "artist_id": 202, "extid": "tidal:album:1"},
            {"id": 71, "album": "Der Prozess, CD 2", "artist": "Franz Kafka", "artist_id": 202, "extid": "tidal:album:2"},
            {"id": 72, "album": "Amerika", "artist": "Franz Kafka", "artist_id": 202, "extid": "tidal:album:3"},
        ]
        self.genre_of = {50: "Lesung", 51: "Hörbuch", 52: "Lesung"}
        for album in self.albums:
            for n in range(1, 4):
                i = album["id"] * 10 + n
                self.tracks.append({
                    "id": i, "title": album["album"], "artist": album["artist"], "album": album["album"],
                    "album_id": str(album["id"]), "tracknum": str(n), "duration": 600, "url": f"file:///music/{i}.flac"})
        self.players = {p: {"queue": [], "index": 0, "time": 0.0, "mode": "stop", "shuffle": 0} for p in (PLAYER, KITCHEN)}

    def genre(self, t: dict) -> str:
        return "Lesung" if t["id"] == 601 else self.genre_of.get(int(t["album_id"]), "Rock")

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        player, cmd = body["params"]
        p = self.players.get(player)

        def answer(result: dict) -> httpx.Response:
            self.calls.append((player, cmd))
            return httpx.Response(200, json={"id": 1, "result": result})

        args = dict(a.split(":", 1) for a in cmd if isinstance(a, str) and ":" in a)
        if cmd[0] == "genres":
            return answer({"genres_loop": [{"id": g, "genre": g} for g in ("Rock", "Hörbuch", "Lesung")]})
        if cmd[0] == "titles" and "genre_id" in args:
            return answer({"titles_loop": [t for t in self.tracks if self.genre(t) == args["genre_id"]]})
        if cmd[0] == "albums" and ("search" in args or "artist_id" in args):
            return answer({"albums_loop": [
                a for a in self.albums if args.get("search", "").lower() in a["album"].lower()
                and str(a["artist_id"]) == args.get("artist_id", str(a["artist_id"]))]})
        if p is None:
            return super().__call__(request)
        match cmd[0]:
            case "status":
                now = p["queue"][p["index"]] if p["queue"] else None
                return answer({
                    "mode": p["mode"], "time": p["time"], "playlist shuffle": p["shuffle"],
                    "playlist_cur_index": p["index"], "playlist_tracks": len(p["queue"]),
                    "playlist_loop": [now | {"playlist index": p["index"]}] if now else []})
            case "playlistcontrol":
                ids = args["track_id"].split(",") if "track_id" in args else [
                    str(t["id"]) for t in self.tracks if t["album_id"] == args["album_id"]]
                new = [next(t for t in self.tracks if str(t["id"]) == i) for i in ids]
                if args["cmd"] == "load":
                    p.update(queue=new, index=0, time=0.4, mode="play")
                else:
                    p["queue"] += new
                return answer({})
            case "playlist" if cmd[1] == "index":
                p.update(index=int(cmd[2]), time=0.4)
                return answer({})
            case "playlist" if cmd[1] == "shuffle":
                p["shuffle"] = int(cmd[2])
                return answer({})
            case "time":
                p["time"] = float(cmd[1])
                return answer({})
            case "pause":
                p["mode"] = "pause" if int(cmd[1]) else "play"
                return answer({})
        return super().__call__(request)


@pytest.fixture
def lyrion() -> Lyrion:
    return Lyrion()


@pytest.fixture
def app_client(tmp_path, lyrion, monkeypatch):
    monkeypatch.setattr(audiobooks, "START_WAIT_S", 0.01)
    settings = Settings(_env_file=None, lms_url="http://lms.test:9000", data_dir=str(tmp_path),
                        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
                        background_enabled=False, lms_events_enabled=False)
    with TestClient(create_app(settings, lms_transport=httpx.MockTransport(lyrion))) as c:
        yield c


def _check(c, player=PLAYER):
    c.portal.call(c.app.state.audiobooks.check, player)


def _started(c, player=PLAYER):
    service = c.app.state.audiobooks
    for _ in range(300):
        if player not in service._starts:
            return
        time.sleep(0.01)
    raise AssertionError("never started")


def _nice(c) -> dict:
    return next(b for b in c.get("/api/audiobooks").json() if b["title"] == "Mr. Nice")


def test_disc_names():
    assert split_disc("Mr. Nice, Disc 2") == ("Mr. Nice", 2)
    assert split_disc("Der Prozess (CD 2/5)") == ("Der Prozess", 2)
    assert split_disc("Momo [CD3]") == ("Momo", 3)
    assert split_disc("Folge 7") == ("Folge 7", None)
    assert split_disc("Disc 1") == ("Disc 1", None)
    assert all(GENRE.search(g) for g in ("Hörbuch", "Hoerbuch", "Hörspiele", "Audiobooks", "Audio Book", "Lesung"))
    assert not GENRE.search("Blues") and not GENRE.search("Auflesung")


def test_books_are_found_by_genre_and_their_cds_joined(app_client):
    books = app_client.get("/api/audiobooks").json()
    assert [(b["title"], b["author"], b["album_ids"], b["duration_s"]) for b in books] == [
        ("Mr. Nice", "Alan Bangs", [50, 51, 52], 5400)]  # not the sampler with a single reading
    page = app_client.get(f"/api/audiobooks/{books[0]['id']}").json()
    assert [t["disc"] for t in page["tracks"]] == [1, 1, 1, 2, 2, 2, 3, 3, 3]
    assert app_client.get("/api/audiobooks/album/51").json()["id"] == books[0]["id"]
    assert app_client.get("/api/audiobooks/album/60").json()["id"] is None


def test_goes_on_where_it_was_left_in_another_room_after_music(app_client, lyrion):
    book = _nice(app_client)["id"]
    room, kitchen = lyrion.players[PLAYER], lyrion.players[KITCHEN]
    room["shuffle"] = 1
    assert app_client.post(f"/api/players/{PLAYER}/audiobook", json={"id": book}).json()["track_index"] == 0
    _started(app_client)
    assert len(room["queue"]) == 9 and room["shuffle"] == 0
    room.update(index=4, time=123.7)
    _check(app_client)
    # music in between
    app_client.post(f"/api/players/{PLAYER}/queue", json={"album_id": 60})
    room["time"] = 50.0
    _check(app_client)
    b = _nice(app_client)
    assert (b["track_index"], b["position_s"], b["elapsed_s"]) == (4, 123, 4 * 600 + 123)
    res = app_client.post(f"/api/players/{KITCHEN}/audiobook", json={"id": book}).json()
    assert (res["track_index"], res["position_s"]) == (4, 123)
    _started(app_client, KITCHEN)
    assert (kitchen["index"], kitchen["time"]) == (4, 123.0)


def test_place_survives_a_rescan_with_new_ids(app_client, lyrion):
    room = lyrion.players[PLAYER]
    app_client.post(f"/api/players/{PLAYER}/audiobook", json={"id": _nice(app_client)["id"], "index": 3})
    _started(app_client)
    room["time"] = 77.0
    _check(app_client)
    for a in lyrion.albums:
        a["id"] += 1000
    for t in lyrion.tracks:
        t.update(id=t["id"] + 10000, album_id=str(int(t["album_id"]) + 1000))
    lyrion.genre_of = {k + 1000: v for k, v in lyrion.genre_of.items()}
    lyrion.lastscan += 1
    app_client.app.state.audiobooks._checked = -1e9
    b = _nice(app_client)
    assert b["album_ids"] == [1050, 1051, 1052] and (b["track_index"], b["position_s"]) == (3, 77)


def test_start_from_the_front_elsewhere_does_not_lose_the_place(app_client, lyrion):
    room = lyrion.players[PLAYER]
    app_client.post(f"/api/players/{PLAYER}/audiobook", json={"id": _nice(app_client)["id"], "index": 5})
    _started(app_client)
    room["time"] = 200.0
    _check(app_client)
    kitchen = lyrion.players[KITCHEN]  # another app starts CD 1
    kitchen.update(queue=lyrion.tracks[:3], index=0, time=5.0, mode="play")
    _check(app_client, KITCHEN)
    assert _nice(app_client)["track_index"] == 5
    app_client.app.state.audiobooks.active[KITCHEN].since -= 1000  # …and stays on it
    kitchen["time"] = 400.0
    _check(app_client, KITCHEN)
    assert (_nice(app_client)["track_index"], _nice(app_client)["position_s"]) == (0, 400)


def test_playing_the_album_plays_the_book(app_client, lyrion):
    app_client.post(f"/api/players/{PLAYER}/queue", json={"album_id": 51})
    _started(app_client)
    assert len(lyrion.players[PLAYER]["queue"]) == 9
    app_client.post(f"/api/players/{KITCHEN}/queue", json={"album_id": 60})
    assert len(lyrion.players[KITCHEN]["queue"]) == 3
    app_client.post(f"/api/players/{KITCHEN}/queue", json={"album_id": 50, "cmd": "add"})
    assert len(lyrion.players[KITCHEN]["queue"]) == 12


def test_finished_and_from_the_beginning(app_client, lyrion):
    book = _nice(app_client)["id"]
    app_client.post(f"/api/players/{PLAYER}/audiobook", json={"id": book, "index": 8})
    _started(app_client)
    lyrion.players[PLAYER]["time"] = 560.0
    _check(app_client)
    b = _nice(app_client)
    assert b["finished"] and b["elapsed_s"] == b["duration_s"] and b["track_index"] == 0
    app_client.post(f"/api/audiobooks/{book}/state", json={"finished": False})
    assert _nice(app_client)["listened_at"] is None
    app_client.post(f"/api/audiobooks/{book}/state", json={"finished": True})
    assert _nice(app_client)["finished"]
    assert app_client.post(f"/api/players/{PLAYER}/audiobook", json={"id": book, "index": 9}).status_code == 404


def test_marking_by_hand_takes_all_cds_and_can_be_undone(app_client):
    marked = app_client.put("/api/audiobooks/album/71", json={"audiobook": True}).json()["id"]
    book = app_client.get(f"/api/audiobooks/{marked}").json()
    assert book["title"] == "Der Prozess" and book["album_ids"] == [70, 71] and book["source"] == "tidal"
    assert app_client.get("/api/audiobooks/album/72").json()["id"] is None
    app_client.put("/api/audiobooks/album/70", json={"audiobook": False})
    # a genre can be wrong, too
    assert app_client.put("/api/audiobooks/album/50", json={"audiobook": False}).json()["id"] is None
    assert app_client.get("/api/audiobooks").json() == []
    assert app_client.put("/api/audiobooks/album/999", json={"audiobook": True}).status_code == 404


def test_books_stay_out_of_statistics_and_random_albums(app_client):
    async def fill():
        async with app_client.app.state.db_sessionmaker() as session, session.begin():
            now = datetime.now(UTC)
            session.add_all([
                PlayHistory(played_at=now, player_id="p", title="Mr. Nice", artist="Alan Bangs", album="Mr. Nice", lms_album_id=51),
                PlayHistory(played_at=now, player_id="p", title="Song", artist="Various", album="New Noises", lms_album_id=60),
                PlayHistory(played_at=now, player_id="p", title="Stream", artist="Low", album="Hey What"),
            ])
    app_client.portal.call(fill)
    stats = app_client.get("/api/me/stats?range=all_time").json()
    assert {a["name"] for a in stats["artists"]} == {"Various", "Low"}
    assert [a["id"] for a in app_client.get("/api/lms/albums/played").json()] == [60]
    ids = {a["id"] for a in app_client.get("/api/lms/albums?sort=random&group=false").json()}
    assert ids == {60, 70, 71, 72}
    assert {50, 51, 52} <= {a["id"] for a in app_client.get("/api/lms/albums?group=false").json()}


def test_events_at_the_same_moment_note_the_first_place_once(app_client, lyrion, monkeypatch):
    get = AsyncSession.get

    async def slow_get(*args, **kwargs):  # long enough for all of them to find no place yet
        found = await get(*args, **kwargs)
        await asyncio.sleep(0.05)
        return found
    monkeypatch.setattr(AsyncSession, "get", slow_get)
    lyrion.players[PLAYER].update(queue=lyrion.tracks[:9], index=1, time=30.0, mode="play")
    service = app_client.app.state.audiobooks

    async def burst():
        await asyncio.gather(*(service.check(PLAYER) for _ in range(8)))
    app_client.portal.call(burst)
    assert (_nice(app_client)["track_index"], _nice(app_client)["position_s"]) == (1, 30)


def test_books_are_recognised_in_listenbrainz_lists():
    names = [("alan bangs", bare_title("(Rs)Mr. Nice"))]
    assert is_named(names, "Howard Marks gelesen von Alan Bangs", "Mr. Nice")
    assert is_named(names, "Alan Bangs", "(Rs)Mr. Nice, Disc 2")
    assert not is_named(names, "Alan Bangs", "Nightflight")
    assert not is_named(names, "Mr. Nice Guys", "Mr. Nice")
    assert not is_named(names, None, "Mr. Nice")


def test_listenbrainz_statistics_leave_books_out(app_client, monkeypatch):
    """Reported by another app through Last.fm: out of the lists, the artists, the totals and the days."""
    now = datetime.now(UTC)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    credit = "Howard Marks gelesen von Alan Bangs"

    def listen(at, artist, album, artists):
        return {"listened_at": int(at.timestamp()), "track_metadata": {
            "artist_name": artist, "release_name": album,
            "mbid_mapping": {"artists": [{"artist_mbid": m, "artist_credit_name": n} for m, n in artists]}}}
    reader = [("hm", "Howard Marks"), ("ab", "Alan Bangs")]
    listens = [
        listen(now + timedelta(hours=1), credit, "Mr. Nice", reader),  # not in the numbers yet
        listen(midnight, credit, "Mr. Nice", reader), listen(midnight, credit, "Mr. Nice", reader),
        listen(midnight, "Alan Bangs", "Nightflight", [("ab", "Alan Bangs")]),
        listen(midnight, "Low", "Hey What", [("low", "Low")]),
        listen(midnight - timedelta(days=800), "Low", "Hey What", [("low", "Low")]),
    ]

    async def get(self, path, **params):
        if path.endswith("/listens"):
            return {"listens": [] if "max_ts" in params else listens}
        if path.endswith("/listen-count"):
            return {"count": 5}
        if path.endswith("/listening-activity"):
            return {"listening_activity": [{"from_ts": int(midnight.timestamp()), "listen_count": 4}],
                    "last_updated": int(now.timestamp())}
        if path.endswith("/artists"):
            return {"total_artist_count": 3, "artists": [
                {"artist_name": "Alan Bangs", "artist_mbid": "ab", "listen_count": 3},
                {"artist_name": "Howard Marks", "artist_mbid": "hm", "listen_count": 2},
                {"artist_name": "Low", "artist_mbid": "low", "listen_count": 1}]}
        albums = [("Mr. Nice", credit), ("Hey What", "Low")]
        if path.endswith("/release-groups"):
            return {"release_groups": [{"release_group_name": t, "artist_name": a, "listen_count": 1} for t, a in albums]}
        return {"recordings": [{"track_name": "x", "artist_name": a, "release_name": t, "listen_count": 1} for t, a in albums]}
    monkeypatch.setattr(UserStatsService, "_get", get)
    monkeypatch.setattr(app_client.app.state.user_stats, "user", "someone")
    data = app_client.get("/api/me/stats?range=this_month").json()
    assert data["source"] == "listenbrainz"
    assert [a["title"] for a in data["albums"]] == ["Hey What"] and [t["album"] for t in data["tracks"]] == ["Hey What"]
    assert [(a["name"], a["listen_count"]) for a in data["artists"]] == [("Alan Bangs", 1), ("Low", 1)]
    assert data["total_artists"] == 2 and data["activity"]["total"] == 2

    # a new week has begun, but ListenBrainz has only the lists of the last one
    async def old(self, path, **params):
        return await get(self, path, **params) | {"to_ts": int((midnight - timedelta(days=8)).timestamp())}
    monkeypatch.setattr(UserStatsService, "_get", old)
    data = app_client.get("/api/me/stats?range=this_week").json()
    assert data["artists"] == data["albums"] == data["tracks"] == [] and data["total_artists"] is None


def test_audiobooks_of_other_apps_are_recognised_by_their_reader():
    assert is_named([], "Marc-Uwe Kling, gelesen von Marc-Uwe Kling", "Die Känguru-Chroniken")
    assert is_named([], "Stephen King", "Es (Ungekürztes Hörbuch)")
    assert not is_named([], "Bread", "Baby I'm-a Want You") and not is_named([], "Low", "Hey What")


# ------------------------------------------------------------------ on the phone

FFMPEG = shutil.which("ffmpeg")


def _on_phone(c, book_id: str) -> dict:
    for _ in range(1000):
        r = c.post(f"/api/audiobooks/{book_id}/phone")
        if r.status_code != 200 or r.json()["ready"]:
            return r.json() | {"status": r.status_code}
        time.sleep(0.02)
    raise AssertionError("never ready")


@pytest.mark.skipif(FFMPEG is None, reason="needs ffmpeg")
def test_a_book_becomes_one_file_with_chapters(app_client, lyrion, monkeypatch, tmp_path):
    """Nine tracks of 2 s in two formats; one is a little shorter than Lyrion says."""
    for t in lyrion.tracks:
        t["duration"] = 2
    sounds = {}
    for name, args in {"mp3": ["-t", "2"], "flac": ["-t", "1.6", "-ar", "48000", "-ac", "1"]}.items():
        f = tmp_path / f"tone.{name}"
        subprocess.run([FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", "sine=440", *args, str(f)], check=True)
        sounds[name] = f.read_bytes()

    async def download(track_id: int) -> httpx.Response:
        return httpx.Response(200, content=sounds["flac" if track_id == 502 else "mp3"])
    monkeypatch.setattr(app_client.app.state.lms, "open_download", download)

    book = _nice(app_client)
    phone_id = app_client.get(f"/api/audiobooks/{book['id']}").json()["phone_id"]
    ep = _on_phone(app_client, book["id"])["episode"]
    assert ep["id"] == phone_id >= 10**12 and ep["title"] == "Mr. Nice" and ep["feed"] == "Alan Bangs"
    assert [c["start"] for c in ep["chapters"]] == list(range(0, 18, 2))
    assert ep["chapters"][3]["title"] == "CD 2 · Titel 1"

    url = f"/api/podcasts/episodes/{phone_id}/audio.mp3?relay=true"  # what app 1.1 asks for
    r = app_client.get(url)
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mp4"
    assert app_client.get(url, headers={"Range": "bytes=100-199"}).content == r.content[100:200]
    whole = tmp_path / "whole.m4a"
    whole.write_bytes(r.content)
    pcm = subprocess.run([FFMPEG, "-loglevel", "error", "-i", str(whole), "-f", "s16le", "-ar", "44100", "-ac", "2", "-"],
                         check=True, capture_output=True).stdout
    assert len(pcm) / 44100 / 4 == pytest.approx(18, abs=0.3)
    assert sorted(f.suffix for f in (tmp_path / "offline-cache").iterdir()) == [".json", ".m4a"]


@pytest.mark.skipif(FFMPEG is None, reason="needs ffmpeg")
def test_a_book_in_one_aac_file_is_repacked_with_its_chapters(app_client, lyrion, monkeypatch, tmp_path):
    lyrion.tracks = [t | {"duration": 4} for t in lyrion.tracks if t["id"] == 501]
    meta = tmp_path / "meta.txt"
    meta.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=2500\ntitle=Vorwort\n"
                    "[CHAPTER]\nTIMEBASE=1/1000\nSTART=2500\nEND=4000\ntitle=Eins\n")
    src = tmp_path / "book.m4b"
    subprocess.run([FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", "sine=440:duration=4", "-i", str(meta),
                    "-map_metadata", "1", "-c:a", "aac", "-f", "mp4", str(src)], check=True)

    async def download(track_id: int) -> httpx.Response:
        return httpx.Response(200, content=src.read_bytes())
    monkeypatch.setattr(app_client.app.state.lms, "open_download", download)
    monkeypatch.setattr(audiobook_files, "_start_encoder", None)  # not needed
    ep = _on_phone(app_client, _nice(app_client)["id"])["episode"]
    assert ep["chapters"] == [{"start": 0, "title": "Vorwort"}, {"start": 2, "title": "Eins"}]
    r = app_client.get(f"/api/podcasts/episodes/{ep['id']}/audio.mp3?relay=true")
    assert r.status_code == 200 and b"ftyp" in r.content[:16]


def test_the_place_does_not_creep_when_it_goes_back_and_forth(app_client, lyrion):
    for t in lyrion.tracks:
        t["duration"] = 597.63
    book = _nice(app_client)
    phone_id = app_client.get(f"/api/audiobooks/{book['id']}").json()["phone_id"]
    at = 5000
    for _ in range(5):
        r = app_client.post("/api/podcasts/positions", json=[{"id": phone_id, "title": "Mr. Nice", "position_s": at}])
        at = r.json()["episodes"][0]["position_s"]
    assert at == 5000


@pytest.mark.skipif(FFMPEG is None, reason="needs ffmpeg")
def test_a_broken_track_is_told_and_leaves_nothing_behind(app_client, monkeypatch, tmp_path):
    async def download(track_id: int) -> httpx.Response:
        return httpx.Response(200, content=b"no sound")
    monkeypatch.setattr(app_client.app.state.lms, "open_download", download)
    assert _on_phone(app_client, _nice(app_client)["id"])["status"] == 502
    assert list((tmp_path / "offline-cache").iterdir()) == []


def test_streamed_books_cannot_be_kept(app_client, lyrion):
    lyrion.tracks = [t | {"url": f"tidal://{t['id']}.flc", "remote": 1} if t["album_id"] in ("50", "51", "52") else t
                     for t in lyrion.tracks]
    book = _nice(app_client)
    assert app_client.get(f"/api/audiobooks/{book['id']}").json()["phone_id"] is None
    assert app_client.post(f"/api/audiobooks/{book['id']}/phone").status_code == 422


def test_the_place_goes_from_the_phone_to_a_room_and_back(app_client, lyrion):
    book = _nice(app_client)
    phone_id = app_client.get(f"/api/audiobooks/{book['id']}").json()["phone_id"]

    def sync(**heard) -> dict:
        r = app_client.post("/api/podcasts/positions", json=[{"id": phone_id, "title": "Mr. Nice", **heard}])
        return r.json()["episodes"][0]

    assert sync() == {"id": phone_id, "position_s": 0, "played": False}
    # heard without a connection up to 1:05:30 (5:30 into the seventh track), an hour ago
    assert sync(position_s=3930, age_s=3600)["position_s"] == 3930
    r = app_client.post(f"/api/players/{PLAYER}/audiobook", json={"id": book["id"]}).json()
    assert (r["track_index"], r["position_s"]) == (6, 330)
    _started(app_client)
    lyrion.players[PLAYER]["time"] = 400.0
    _check(app_client)
    # the room was later: the phone learns its place, and older news from the phone change nothing
    assert sync()["position_s"] == 4000
    assert sync(position_s=100, age_s=1800)["position_s"] == 4000
    # to the end on the phone
    assert sync(position_s=0, played=True) == {"id": phone_id, "position_s": 0, "played": True}
    assert _nice(app_client)["finished"]
