"""Reporting what was heard to ListenBrainz."""

from __future__ import annotations

import asyncio
import json
import stat
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.lms.client import LMSError
from app.lms.models import PlayerStatus
from app.main import create_app
from app.providers.base import ProviderError
from app.providers.http import ProviderHttp
from app.services.events import LMSEvent
from app.services.scrobbler import FILE_NAME, Scrobbler, service_of
from tests.conftest import KITCHEN, PLAYER, FakeLMS

TOKEN = "secret-token-1"
SONG = {"title": "So What", "artist": "Miles Davis", "album": "Kind of Blue", "url": "file:///music/1.flac", "duration": 560}
OTHER = {"title": "Airbag", "artist": "Radiohead", "album": "OK Computer", "url": "tidal://55.flc", "duration": 280}


class Lyrion:
    def __init__(self):
        self.state = {}

    def set(self, player, track=None, *, at=0, mode="play", index=0, master=None):
        loop = [{"playlist index": index, **track}] if track else []
        self.state[player] = PlayerStatus.model_validate({
            "mode": mode, "time": at, "duration": track and track.get("duration"), "playlist_loop": loop,
            "playlist_cur_index": index, "sync_master": master})

    async def player_status(self, player):
        if player not in self.state:
            raise LMSError("gone")
        return self.state[player]


class Books:
    def __init__(self, urls=()):
        self.urls = urls

    async def index(self):
        return SimpleNamespace(by_url=dict.fromkeys(self.urls))


class Site:
    """ListenBrainz."""

    def __init__(self):
        self.listens, self.requests, self.status, self.bad, self.page = [], [], 200, None, False

    def __call__(self, req: httpx.Request) -> httpx.Response:
        valid = req.headers["authorization"] == f"Token {TOKEN}"
        if req.url.path.endswith("/validate-token"):
            return httpx.Response(200, json={"code": 200, "valid": valid, **({"user_name": "hörer"} if valid else {})})
        body = json.loads(req.content)
        self.requests.append(body)
        if self.page:
            return httpx.Response(200, html="<title>Verifying your browser</title>")
        if self.status != 200:
            return httpx.Response(self.status, json={})
        if any(x["track_metadata"]["track_name"] == self.bad for x in body["payload"]):
            return httpx.Response(400, json={})
        self.listens += body["payload"]
        return httpx.Response(200, json={"status": "ok"})


class Room:
    def __init__(self, tmp_path, books=()):
        self.now, self.lms, self.site = 1000.0, Lyrion(), Site()
        self.s = Scrobbler(ProviderHttp("t", transport=httpx.MockTransport(self.site)), self.lms, Books(books),
                           str(tmp_path), clock=lambda: self.now)
        asyncio.run(self.s.connect(TOKEN))

    def look(self, player=PLAYER, after=0.0, **state):
        self.now += after
        if state:
            self.lms.set(player, **state)
        asyncio.run(self.s.check(player))

    def listen(self, track, seconds, player=PLAYER, **state):
        for at in range(0, seconds + 1, 15):
            self.look(player, after=15 if at else 0, track=track, at=at, **state)

    @property
    def titles(self):
        return [x["track_metadata"]["track_name"] for x in self.s.pending]


@pytest.fixture
def room(tmp_path):
    return Room(tmp_path)


def test_a_track_counts_after_half_or_four_minutes_and_once(room):
    room.listen(SONG, 225)
    assert room.titles == []
    room.look(after=15, track=SONG, at=240)
    assert room.titles == ["So What"]
    room.listen(SONG, 150)
    assert room.titles == ["So What"]
    room.listen(OTHER, 150)
    assert room.titles == ["So What", "Airbag"]
    asyncio.run(room.s.send())
    first, second = room.site.listens
    assert first["track_metadata"]["release_name"] == "Kind of Blue"
    assert first["track_metadata"]["additional_info"]["submission_client"] == "audiobank"
    assert "music_service" not in first["track_metadata"]["additional_info"]
    assert second["track_metadata"]["additional_info"]["music_service"] == "tidal.com"
    assert "file:" not in json.dumps(room.site.listens)
    assert room.s.pending == [] and room.s.sent == 2 and room.s.last["title"] == "Airbag"


def test_the_last_seconds_count_when_the_next_track_starts(room):
    short = {**SONG, "duration": 40}
    room.look(track=short, at=0)
    room.look(after=21, track=OTHER, at=0, index=1)
    assert room.titles == ["So What"]


def test_skipping_pausing_and_absence_do_not_count(room):
    room.look(track=OTHER, at=0)
    room.look(after=10, track=OTHER, at=10, mode="pause")
    room.look(after=5000, track=OTHER, at=10, mode="pause")
    assert room.titles == []
    room.look(track=OTHER, at=10)
    room.look(after=5000, track=OTHER, at=200)  # nobody looked for more than an hour
    assert room.titles == []


def test_the_same_track_again_is_a_second_listen(room):
    room.listen({**SONG, "duration": 60}, 60)
    room.listen({**SONG, "duration": 60}, 60)
    assert room.titles == ["So What", "So What"]


def test_changing_the_queue_does_not_count_twice(room):
    room.listen(OTHER, 150, index=5)
    room.listen(OTHER, 150, index=2)
    assert room.titles == ["Airbag"]


def test_only_music(tmp_path):
    room = Room(tmp_path, books=["file:///music/book.flac"])
    for track in ({"url": "https://radio.example/stream"}, {"url": "file:///music/book.flac"}, {"url": "tidal://9.flc", "album": "Amerika (Hörbuch)"},
                  {"artist": "Howard Marks gelesen von Alan Bangs"}, {"duration": 20}, {"artist": None}):
        room.listen({**SONG, **track}, 300)
        room.look(track=None)
    assert room.titles == []
    assert service_of("tidal://1.flc") == "tidal" and service_of("http://x") is None and service_of(None) is None


def test_a_group_is_one_listener_also_when_it_forms_midway(room):
    room.listen(OTHER, 75, player=KITCHEN)
    for at in range(75, 200, 15):
        room.look(KITCHEN, after=15, track=OTHER, at=at, master=PLAYER)
        room.look(PLAYER, track=OTHER, at=at, master=PLAYER)
    assert room.titles == ["Airbag"]


def test_players_and_everything_can_be_switched_off(room):
    room.s.set_player(PLAYER, False)
    room.listen(OTHER, 150)
    assert room.titles == []
    room.s.set_enabled(False)
    asyncio.run(room.s.handle_event(LMSEvent(KITCHEN, ("playlist", "newsong"))))
    assert not room.s._active


def test_failures_keep_what_waits(room, tmp_path, monkeypatch):
    async def at_once(_):
        pass

    monkeypatch.setattr("app.providers.http.asyncio.sleep", at_once)
    room.listen(OTHER, 150)
    for status in (500, 503):
        room.site.status = status
        with pytest.raises(ProviderError):
            asyncio.run(room.s.send())
    room.site.status, room.site.page = 200, True  # "Verifying your browser", with status 200
    with pytest.raises(ProviderError):
        asyncio.run(room.s.send())
    room.site.status, room.site.page = 401, False
    asyncio.run(room.s.send())
    assert room.s.problem == "token" and room.titles == ["Airbag"]
    again = Scrobbler(room.s.http, room.lms, Books(), str(tmp_path))  # after a restart
    assert len(again.pending) == 1 and again.token == TOKEN and again.user == "hörer"


def test_the_send_loop_waits_between_failures(room, monkeypatch):
    room.listen(OTHER, 150)
    room.site.status = 500
    pauses = []

    async def pause(seconds):
        pauses.append(seconds)
        if len(pauses) == 8:
            raise asyncio.CancelledError

    async def run():
        monkeypatch.setattr("app.services.scrobbler.asyncio.sleep", pause)
        with pytest.raises(asyncio.CancelledError):
            await room.s.send_loop()

    room.s.http.limiter.wait = lambda *_: _nothing()
    asyncio.run(run())
    assert pauses[:3] == [60, 120, 240] and pauses[-1] == 3600 and len(room.site.requests) == 8


async def _nothing():
    pass


def test_one_refused_listen_does_not_hold_up_the_others(room, monkeypatch):
    room.s.http.limiter.wait = lambda *_: _nothing()
    room.listen(OTHER, 150)
    room.listen(SONG, 300, index=1)
    room.site.bad = "Airbag"
    asyncio.run(room.s.send())
    asyncio.run(room.s.send())
    assert [x["track_metadata"]["track_name"] for x in room.site.listens] == ["So What"]
    assert room.s.pending == []


def test_settings_never_give_the_token_away(tmp_path):
    settings = Settings(_env_file=None, lms_url="http://lms.test:9000", data_dir=str(tmp_path),
                        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
                        background_enabled=False, lms_events_enabled=False)
    app = create_app(settings, lms_transport=httpx.MockTransport(FakeLMS()), provider_transport=httpx.MockTransport(Site()))
    with TestClient(app) as c:
        assert c.get("/api/listenbrainz").json()["connected"] is False
        assert c.put("/api/listenbrainz", json={"enabled": True}).status_code == 409
        wrong = c.put("/api/listenbrainz/token", json={"token": "wrong-token"})
        assert wrong.status_code == 400 and "wrong-token" not in wrong.text
        view = c.put("/api/listenbrainz/token", json={"token": f" {TOKEN} "})
        assert view.status_code == 200 and TOKEN not in view.text
        assert view.json()["user"] == "hörer" and len(view.json()["players"]) == 2
        assert app.state.providers.context.token == TOKEN
        assert stat.S_IMODE((tmp_path / FILE_NAME).stat().st_mode) == 0o600
        off = c.put("/api/listenbrainz/players", json={"id": KITCHEN, "enabled": False}).json()
        assert [p["enabled"] for p in off["players"]] == [True, False]
        assert c.delete("/api/listenbrainz/token").json()["connected"] is False
        assert not (tmp_path / FILE_NAME).exists() and app.state.providers.context.token is None
