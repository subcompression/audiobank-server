"""Labels: list owned labels, and an owned label's albums as merged library tiles."""

from __future__ import annotations

import asyncio

from app.db.models import Album

MATADOR = [
    # files + TIDAL copy of one album -> one entry
    {"title": "Fear Fun", "artist_credit": "Father John Misty", "label": "Matador", "lms_album_id": 10},
    {"title": "Fear Fun", "artist_credit": "Father John Misty", "label": "Matador", "lms_album_id": 11},
    {"title": "Hot Thoughts", "artist_credit": "Spoon", "label": "Matador", "lms_album_id": 12},
]
OTHER = [
    {"title": "Kid A", "artist_credit": "Radiohead", "label": "Parlophone", "lms_album_id": 20},
    {"title": "Demo", "artist_credit": "Nobody", "label": "[no label]", "lms_album_id": 21},
    {"title": "Wishlist", "artist_credit": "Spoon", "label": "Matador", "lms_album_id": None},  # not owned
]


def _seed(client):
    async def seed():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            for row in MATADOR + OTHER:
                session.add(Album(**row, in_library=row["lms_album_id"] is not None))

    asyncio.run(seed())


def test_label_list_counts_albums_once(client):
    _seed(client)
    assert client.get("/api/labels").json()["labels"] == [
        {"name": "Matador", "albums": 2}, {"name": "Parlophone", "albums": 1}]


def test_label_albums_merges_versions(client, fake_lms):
    _seed(client)
    fake_lms.albums = [
        {"id": 10, "album": "Fear Fun", "artist": "Father John Misty", "artist_id": "1", "year": "2012"},
        {"id": 11, "album": "Fear Fun", "artist": "Father John Misty", "artist_id": "1", "year": "2012",
         "extid": "tidal:album:1"},
        {"id": 12, "album": "Hot Thoughts", "artist": "Spoon", "artist_id": "2", "year": "2017"},
        {"id": 20, "album": "Kid A", "artist": "Radiohead", "artist_id": "3", "year": "2000"},
    ]
    out = client.get("/api/labels/albums", params={"name": "Matador"}).json()
    assert [(a["id"], len(a["versions"])) for a in out] == [(12, 1), (10, 2)]  # newest first
    assert client.get("/api/labels/albums", params={"name": "Unknown"}).json() == []