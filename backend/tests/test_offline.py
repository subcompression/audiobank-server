"""Offline albums: manifest of local tracks, original relay, compact (Opus) transcode."""

from pathlib import Path

import pytest

from app.api import offline


def _track(tid, n, type_="flc", remote=0, url=None):
    return {"id": tid, "title": f"Song {n}", "artist": "Radiohead", "albumartist": "Radiohead", "album": "OK Computer",
            "album_id": "78", "tracknum": str(n), "year": "1997", "duration": "240.5", "type": type_,
            "coverid": "c0ffee", "remote": remote, "url": url or f"file:///music/OKC/{n:02}.flac"}


@pytest.fixture
def album(fake_lms):
    fake_lms.tracks = [
        _track(501, 1), _track(502, 2, type_="mp3"),
        _track(-9, 3, remote=1, url="tidal://12345.flc"),  # streamed: never offline
    ]
    return fake_lms


def test_manifest_lists_local_tracks_only(client, album):
    m = client.get("/api/offline/albums/78").json()
    assert (m["title"], m["artist"], m["year"], m["coverid"]) == ("OK Computer", "Radiohead", 1997, "c0ffee")
    assert [(t["id"], t["lossless"]) for t in m["tracks"]] == [(501, True), (502, False)]


def test_manifest_of_streamed_album_is_404(client, fake_lms):
    fake_lms.tracks = [_track(-9, 1, remote=1, url="tidal://1.flc")]
    assert client.get("/api/offline/albums/78").status_code == 404


def test_original_is_relayed_from_lms(client, album):
    r = client.get("/api/offline/tracks/501?quality=original")
    assert r.status_code == 200 and r.headers["x-crate-quality"] == "original"
    assert r.content == b"fLaC" + b"501" * 100


def test_compact_without_ffmpeg_falls_back_to_original(client, album, monkeypatch):
    monkeypatch.setattr(offline, "ffmpeg_path", lambda _s: None)
    r = client.get("/api/offline/tracks/501")
    assert r.headers["x-crate-quality"] == "original"
    assert client.get("/api/offline/albums/78").json()["compact_available"] is False


def test_compact_transcodes_lossless_once(client, album, monkeypatch):
    calls = []

    def fake_transcode(ffmpeg: str, src: Path, out: Path) -> None:
        calls.append(src.read_bytes()[:4])
        out.write_bytes(b"OggS-opus")

    monkeypatch.setattr(offline, "ffmpeg_path", lambda _s: "ffmpeg")
    monkeypatch.setattr(offline, "transcode", fake_transcode)
    for _ in range(2):
        r = client.get("/api/offline/tracks/501?quality=compact")
        assert r.content == b"OggS-opus" and r.headers["content-type"] == "audio/ogg"
    assert calls == [b"fLaC"]  # second request served from the cache


def test_compact_keeps_lossy_files(client, album, monkeypatch):
    monkeypatch.setattr(offline, "ffmpeg_path", lambda _s: "ffmpeg")
    monkeypatch.setattr(offline, "transcode", lambda *_: pytest.fail("mp3 must not be transcoded"))
    assert client.get("/api/offline/tracks/502").headers["x-crate-quality"] == "original"


def test_unknown_or_streamed_track_is_404(client, album):
    assert client.get("/api/offline/tracks/999").status_code == 404
