from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

PLAYER = "aa:bb:cc:dd:ee:01"
KITCHEN = "aa:bb:cc:dd:ee:02"

SERVERSTATUS = {
    "version": "9.0.2",
    "lastscan": "1765900000",
    "player count": 2,
    "players_loop": [
        {"playerid": PLAYER, "name": "Wohnzimmer (Streamer)", "model": "upnp", "connected": 1, "power": 1,
         "isplaying": 1, "ip": "192.168.1.30:49152"},
        {"playerid": KITCHEN, "name": "Küche", "model": "squeezelite", "connected": 1, "power": 0,
         "isplaying": 0},
    ],
}

STATUS = {
    "player_name": "Wohnzimmer (Streamer)",
    "player_connected": 1,
    "power": 1,
    "mode": "play",
    "time": 61.3,
    "duration": 342.5,
    "mixer volume": 35,
    "playlist repeat": 0,
    "playlist shuffle": 0,
    "playlist_cur_index": "2",
    "playlist_tracks": 9,
    "playlist_loop": [
        {"playlist index": 2, "id": 1234, "title": "So What", "artist": "Miles Davis", "album": "Kind of Blue",
         "album_id": "77", "tracknum": "1", "year": "1959", "duration": "562.3", "type": "flc",
         "bitrate": "2304kbps", "samplerate": "96000", "samplesize": "24", "replay_gain": "-3.12",
         "coverid": "abcd1234", "url": "file:///music/Miles%20Davis/Kind%20of%20Blue/01.flac", "remote": 0}
    ],
}


STATUS_STATE: dict = {}  # mutable overrides of STATUS (e.g. volume after a mixer command)


class FakeLMS:
    """httpx transport that answers LMS JSON-RPC calls and records them."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []
        self.down = False
        self.lastscan = 1765900000
        self.albums = [
            {"id": 77, "album": "Kind of Blue", "artist": "Miles Davis", "artist_id": "5", "year": "1959"},
            {"id": 78, "album": "In Rainbows", "artist": "Radiohead", "artist_id": "6", "year": "2007"},
        ]
        self.tracks: list[dict] = []  # for `titles` (album artist votes)
        # all contributors incl. track artists / guests that are no album artist
        self.contributors = [
            {"id": 5, "artist": "Miles Davis"},
            {"id": 6, "artist": "Radiohead"},
            {"id": 9, "artist": "John Coltrane"},
        ]
        STATUS_STATE.clear()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path == "/stream.mp3":  # LMS HTTP player
            self.calls.append((request.url.params["player"], ["stream.mp3"]))
            return httpx.Response(200, content=b"\xff\xfb" + b"\x00" * 1000, headers={"content-type": "audio/mpeg"})
        if request.url.path.startswith("/music/") and request.url.path.endswith("/download"):
            track_id = request.url.path.split("/")[2]
            self.calls.append((None, ["download", track_id]))
            return httpx.Response(200, content=b"fLaC" + track_id.encode() * 100, headers={"content-type": "audio/x-flac"})
        body = json.loads(request.content)
        player, cmd = body["params"]
        self.calls.append((player, cmd))
        result: dict = {}
        match cmd[0]:
            case "syncgroups":
                result = {"syncgroups_loop": [{"sync_members": f"{PLAYER},{KITCHEN}",
                                               "sync_member_names": "Wohnzimmer,Küche"}]}
            case "serverstatus":
                result = SERVERSTATUS | {"lastscan": str(self.lastscan)}
            case "status":
                result = (STATUS | STATUS_STATE) if player == PLAYER else {}
            case "playerpref":
                result = {"_p2": "2"} if cmd[-1] == "?" else {}
            case "mixer":
                if cmd[1] == "volume" and cmd[2] == "?":
                    result = {"_volume": str((STATUS | STATUS_STATE)["mixer volume"] if player == PLAYER else -20)}
                elif cmd[1] == "volume" and player == PLAYER:
                    STATUS_STATE["mixer volume"] = int(cmd[2])
            case "albums":
                albums = self.albums
                if any(a.startswith("album_id:") for a in cmd):
                    wanted = next(int(a.split(":")[1]) for a in cmd if a.startswith("album_id:"))
                    albums = [a for a in albums if a["id"] == wanted]
                result = {"albums_loop": albums, "count": len(albums)}
            case "titles":
                tracks = self.tracks
                if any(a.startswith("track_id:") for a in cmd):
                    wanted = next(a.split(":")[1] for a in cmd if a.startswith("track_id:"))
                    tracks = [t for t in tracks if str(t["id"]) == wanted]
                if any(a.startswith("album_id:") for a in cmd):
                    wanted = next(a.split(":")[1] for a in cmd if a.startswith("album_id:"))
                    tracks = [t for t in tracks if t["album_id"] == wanted]
                start, count = int(cmd[1]), int(cmd[2])
                result = {"titles_loop": tracks[start:start + count], "count": len(tracks)}
            case "artists":
                found = self.contributors
                for arg in cmd:
                    if arg.startswith("artist_id:"):
                        found = [c for c in found if c["id"] == int(arg.split(":")[1])]
                    elif arg.startswith("search:"):
                        found = [c for c in found if arg[7:].lower() in c["artist"].lower()]
                result = {"artists_loop": found, "count": len(found)}
            case "search":
                result = {"contributors_loop": [{"contributor_id": 5, "contributor": "Miles Davis"}],
                          # real LMS 9.1: album hits carry no artist
                          "albums_loop": [{"album_id": 77, "album": "Kind of Blue", "artwork_track_id": "abcd1234"}],
                          "tracks_loop": []}
        return httpx.Response(200, json={"id": body["id"], "method": "slim.request", "result": result})


@pytest.fixture
def fake_lms() -> FakeLMS:
    return FakeLMS()


@pytest.fixture
def client(tmp_path, fake_lms):
    settings = Settings(
        _env_file=None,
        lms_url="http://lms.test:9000",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        data_dir=str(tmp_path),
        background_enabled=False,
        lms_events_enabled=False,
    )
    app = create_app(settings, lms_transport=httpx.MockTransport(fake_lms))
    with TestClient(app) as c:
        yield c
