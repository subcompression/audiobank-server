from __future__ import annotations

import pytest

from app.lms.models import Artist as LMSArtist
from app.services.artist_groups import artist_key, build_groups
from app.services.library_problems import scan_files, similar_names


def _owned(client) -> set[str]:
    from sqlalchemy import select

    from app.db.models import Artist

    async def names():
        async with client.app.state.db_sessionmaker() as s:
            return set((await s.scalars(select(Artist.name).where(Artist.in_library.is_(True)))).all())

    return client.portal.call(names)


@pytest.fixture
def renamed(client, fake_lms):
    """An album's artist was corrected in the files after audiobank knew the wrong name."""
    fake_lms.albums.append({"id": 79, "album": "Offramp Rodeo", "artist": "Desato Caucus", "artist_id": "7"})
    fake_lms.contributors.append({"id": 7, "artist": "Desato Caucus"})
    assert client.post("/api/settings/cleanup/check").json()["stale"] == []
    fake_lms.albums[-1] = {"id": 80, "album": "Offramp Rodeo", "artist": "The Desoto Caucus", "artist_id": "8"}
    fake_lms.contributors[-1] = {"id": 8, "artist": "The Desoto Caucus"}
    fake_lms.lastscan += 100


def test_shows_first_and_removes_only_after_confirmation(client, renamed):
    found = client.post("/api/settings/cleanup/check").json()
    assert [(a["name"], a["albums"]) for a in found["stale"]] == [("Desato Caucus", ["Offramp Rodeo"])]
    assert not found["suspicious"]
    assert "Desato Caucus" in _owned(client)  # only shown so far

    assert client.post("/api/settings/cleanup", json={"artist_ids": [found["stale"][0]["id"]]}).json() == {"removed": 1}
    assert _owned(client) >= {"Miles Davis", "Radiohead", "The Desoto Caucus"}
    assert "Desato Caucus" not in _owned(client)
    assert client.post("/api/settings/cleanup/check").json()["stale"] == []


def test_owned_artists_cannot_be_removed(client, fake_lms, renamed):
    stale = client.post("/api/settings/cleanup/check").json()["stale"][0]["id"]
    before = _owned(client)
    assert client.post("/api/settings/cleanup", json={"artist_ids": [i for i in range(1, 50) if i != stale]}).json() == {
        "removed": 0}
    fake_lms.contributors.append({"id": 9000, "artist": "Desato Caucus"})  # back in the meantime
    assert client.post("/api/settings/cleanup", json={"artist_ids": [stale]}).json() == {"removed": 0}
    assert _owned(client) == before


def test_missing_music_is_no_cleanup(client, fake_lms):
    client.post("/api/settings/cleanup/check")
    fake_lms.albums, fake_lms.contributors = [], []
    fake_lms.lastscan += 100
    r = client.post("/api/settings/cleanup/check")
    assert r.status_code == 409 and "Musikplatte" in r.json()["detail"]
    assert client.post("/api/settings/cleanup", json={"artist_ids": [1, 2]}).json() == {"removed": 0}


def test_scan_files(tmp_path):
    def put(path: str, data: bytes = b"x"):
        f = tmp_path / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)

    put("Gelb/Hisser/01.flac.TMP")
    put("Holland/Escondida/01.flac", b"")
    put("Holland/Escondida/02.mp3", b"")
    put("Holland/Escondida/notes.txt", b"")
    put("Good/Album/01.flac")
    put("Good/.hidden/x.tmp")
    put("Krug/Tatort/Thumbs.db")
    put("Backup/Roon/info.db")
    (tmp_path / "Backup/Roon/00").mkdir()
    (tmp_path / "Krug/CD2").mkdir()
    (tmp_path / "Good/Leer").mkdir()
    before = sorted(tmp_path.rglob("*"))
    found = scan_files(tmp_path)
    assert found.unfinished == {"Gelb/Hisser": ["01.flac.TMP"]}
    assert found.empty_files == {"Holland/Escondida": ["01.flac", "02.mp3"]}
    assert found.empty_folders == ["Good/Leer", "Krug"]  # Krug once, not each folder in it
    assert found.unreadable == []
    assert sorted(tmp_path.rglob("*")) == before


def test_scan_without_disk(tmp_path):
    assert scan_files(tmp_path / "missing") is None
    assert scan_files(tmp_path) is None


def test_similar_names():
    names = ["Desato Caucus, The", "The Desoto Caucus", "Radiohead", "Radoihead", "Blink 182", "Blink 183",
             "Cam", "Can", "Calexico", "Calexicos", "Sean Hayes", "Shawn Hayes", "Miles Davis",
             "Davis, Miles"]
    groups = build_groups([LMSArtist(id=i, artist=n) for i, n in enumerate(names, 1)], [])
    keys = {g.main.id: artist_key(g.main.artist) for g in groups}
    pairs = {frozenset(g.main.artist for g in p) for p in similar_names(groups, keys, {})}
    assert pairs == {frozenset(p) for p in [
        ("Desato Caucus, The", "The Desoto Caucus"), ("Radiohead", "Radoihead"), ("Calexico", "Calexicos"),
        ("Miles Davis", "Davis, Miles")]}


def test_problems_without_music_folder(client):
    r = client.get("/api/settings/problems").json()
    assert r["files_checked"] is False and r["similar_artists"] == []


def test_misspelled_artist_is_shown_with_the_albums(client, fake_lms):
    fake_lms.albums.append({"id": 79, "album": "Kid A", "artist": "Radiohaed", "artist_id": "7", "year": "2000"})
    fake_lms.contributors.append({"id": 7, "artist": "Radiohaed"})
    client.post("/api/settings/cleanup/check")
    [pair] = client.get("/api/settings/problems").json()["similar_artists"]
    assert {a["name"]: a["albums"] for a in pair} == {"Radiohead": ["In Rainbows"], "Radiohaed": ["Kid A"]}
