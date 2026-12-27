from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.models import PlayHistory


def test_albums_backwards(client):
    forward = [a["id"] for a in client.get("/api/lms/albums?sort=artistalbum").json()]
    backward = [a["id"] for a in client.get("/api/lms/albums?sort=artistalbum&desc=true").json()]
    assert forward == [77, 78] and backward == [78, 77]
    # past the end: nothing
    assert client.get("/api/lms/albums?sort=artistalbum&desc=true&start=5").json() == []


def test_most_played_albums(client):
    now = datetime.now(UTC)

    async def seed():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            for i in range(3):
                session.add(PlayHistory(played_at=now - timedelta(minutes=i), player_id="p", album="In Rainbows",
                                        lms_album_id=78))
            session.add(PlayHistory(played_at=now, player_id="p", album="Kind of Blue", lms_album_id=77))
            session.add(PlayHistory(played_at=now, player_id="p", album="Gone", lms_album_id=999))  # not in LMS
            session.add(PlayHistory(played_at=now, player_id="p", title="a radio stream"))  # no album

    client.portal.call(seed)
    most = client.get("/api/lms/albums/played").json()
    assert [(a["id"], a["plays"]) for a in most] == [(78, 3), (77, 1)]
    least = client.get("/api/lms/albums/played?desc=false").json()
    assert [a["id"] for a in least] == [77, 78]
