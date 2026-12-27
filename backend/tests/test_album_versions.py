"""Files and the TIDAL copy of one album: one tile, versions on the album page."""

from __future__ import annotations

from app.lms.models import Album, Track
from app.services.album_versions import format_label, group_albums

FILES = {"id": 3237, "album": "OK Computer", "artist": "Radiohead", "artist_id": "6", "year": "1997",
         "artwork_track_id": "629e1f5b"}
TIDAL = {"id": 4360, "album": "OK Computer", "artist": "Radiohead", "artist_id": "6", "year": "1997",
         "artwork_track_id": "e62be248", "extid": "tidal:album:58990510"}
THIEF_TIDAL = {"id": 4440, "album": "Hail To the Thief", "artist": "Radiohead", "artist_id": "6", "year": "2003",
               "extid": "tidal:album:58990556"}
THIEF = {"id": 3232, "album": "Hail To The Thief", "artist": "Radiohead", "artist_id": "6", "year": "2003"}
OKNOTOK = {"id": 4520, "album": "OK Computer OKNOTOK 1997 2017", "artist": "Radiohead", "artist_id": "6",
           "year": "2017", "extid": "tidal:album:75144326"}


def test_group_prefers_files_and_keeps_order():
    albums = [Album.model_validate(a) for a in (TIDAL, FILES, THIEF_TIDAL, THIEF, OKNOTOK)]
    grouped = group_albums(albums)
    assert [g["album"] for g in grouped] == ["OK Computer", "Hail To The Thief", "OK Computer OKNOTOK 1997 2017"]
    ok = grouped[0]
    assert ok["id"] == 3237 and ok["source"] == "local"  # files first, even if LMS listed TIDAL first
    assert [(v["id"], v["source"]) for v in ok["versions"]] == [(3237, "local"), (4360, "tidal")]
    assert grouped[1]["id"] == 3232  # title case differs, still one album
    assert grouped[2]["source"] == "tidal" and len(grouped[2]["versions"]) == 1


def test_format_label():
    assert format_label(Track(type="flc", samplesize=24, samplerate=96000)) == "FLAC 24/96"
    assert format_label(Track(type="flc", samplesize=16, samplerate=44100)) == "FLAC 16/44.1"
    assert format_label(Track(type="mp3", bitrate="320kbps CBR")) == "MP3 320"
    assert format_label(Track(type="flc", bitrate="0")) == "FLAC"  # TIDAL stream
    assert format_label(None) is None


def test_albums_endpoint_groups_and_versions_endpoint(client, fake_lms):
    fake_lms.albums = [FILES, TIDAL, OKNOTOK]
    fake_lms.tracks = [
        {"id": 1, "title": "Airbag", "album_id": "3237", "type": "flc", "samplesize": 24, "samplerate": 96000},
        {"id": 2, "title": "Airbag", "album_id": "4360", "type": "flc", "samplesize": 16, "samplerate": 44100},
    ]
    listed = client.get("/api/lms/albums").json()
    assert [a["id"] for a in listed] == [3237, 4520]
    assert [v["source"] for v in listed[0]["versions"]] == ["local", "tidal"]
    assert len(client.get("/api/lms/albums", params={"group": False}).json()) == 3

    out = client.get("/api/lms/albums/4360/versions", params={"tidal": False}).json()
    assert [(v["id"], v["source"], v["format"]) for v in out["versions"]] == [
        (3237, "local", "FLAC 24/96"), (4360, "tidal", "FLAC 16/44.1")]
    assert out["tidal"] is None
    assert client.get("/api/lms/albums/999/versions").status_code == 404
