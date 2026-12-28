from __future__ import annotations

import random
from collections import Counter

from app.api.mixes import draw_tracks, spread
from app.db.models import Artist, ArtistSimilar
from app.lms.client import LMSClient
from app.lms.models import Track
from tests.conftest import PLAYER
from tests.test_mixes import _db

BLUE = {"lms_album_id": 77}


def _rate(client, stars, **album):
    return client.put("/api/ratings", params=album or BLUE, json={"stars": stars})


def test_stars_are_kept_changed_and_taken_away(client):
    assert client.get("/api/ratings", params=BLUE).json() == {"stars": None}
    assert _rate(client, 4).json() == {"stars": 4}
    assert _rate(client, 5).json() == {"stars": 5}
    # the TIDAL page of the same album knows only names, spelled a little differently
    assert client.get("/api/ratings", params={"artist": "Miles Davis", "title": "Kind Of Blue"}).json() == {"stars": 5}
    assert _rate(client, None).json() == {"stars": None}
    assert client.get("/api/ratings", params=BLUE).json() == {"stars": None}


def test_only_one_to_five_stars_and_a_real_album(client):
    assert _rate(client, 0).status_code == 422
    assert _rate(client, 6).status_code == 422
    assert _rate(client, 3, artist="Low", title=" ").status_code == 422
    assert _rate(client, 3, lms_album_id=999).status_code == 404


def _list(client, sort, **params):
    return [(a["album"], a["stars"]) for a in client.get("/api/lms/albums", params={"sort": sort, **params}).json()]


def test_library_by_stars_and_without_stars(client):
    assert _list(client, "rated") == []
    assert len(_list(client, "unrated")) == 2
    _rate(client, 2)
    assert _list(client, "unrated") == [("In Rainbows", None)]
    _rate(client, 5, lms_album_id=78)
    assert _list(client, "rated") == [("In Rainbows", 5), ("Kind of Blue", 2)]
    assert _list(client, "rated", desc=True) == [("Kind of Blue", 2), ("In Rainbows", 5)]
    assert _list(client, "rated", start=1) == [("Kind of Blue", 2)]
    assert _list(client, "unrated") == []


class Library:
    """Two artists with three albums of 20 titles each: artist 1 has 11, 12, 13, artist 2 has 21, 22, 23."""

    async def artist_tracks(self, cid):
        return [Track(id=cid * 1000 + a * 100 + i, album_id=cid * 10 + a) for a in (1, 2, 3) for i in range(20)]


async def _draws(stars, n=40):
    members = [Artist(name=str(c), lms_contributor_id=c) for c in (1, 2)]
    out = Counter()
    for seed in range(n):
        tracks = await draw_tracks(Library(), members, random.Random(seed), stars=stars)
        assert len({t.id for t in tracks}) == len(tracks) == 50
        out.update(t.album_id for t in tracks)
    return out


def test_stars_decide_how_often_an_album_is_drawn(client):
    plain = client.portal.call(_draws, {})
    assert plain[11] + plain[12] + plain[13] == 1000  # without stars both artists get the same
    drawn = client.portal.call(_draws, {11: 5, 12: 2, 13: 1})
    assert drawn[13] == 0
    assert drawn[11] > 0.95 * 20 * 40 > 1.5 * drawn[12]  # nearly every title of the five-star album, each time
    liked = client.portal.call(_draws, {21: 4, 22: 4, 23: 4})
    assert liked[21] + liked[22] + liked[23] > 1200


def test_more_tracks_of_one_artist_are_spread_out():
    assert spread([[1, 2, 3], [10, 20, 30]]) == [1, 10, 2, 20, 3, 30]
    assert spread([["a"], [1, 2, 3, 4]]) == ["a", 1, 2, 3, 4]
    assert spread([[], [1]]) == [1]


def test_radio_from_the_collection(client, fake_lms, monkeypatch):
    async def fill(session):
        # the similar artists hang on one spelling, the music on the other
        clash, stored = Artist(name="Clash, The", in_library=True, lms_contributor_id=1), Artist(name="The Clash")
        jam = Artist(name="The Jam", in_library=True, lms_contributor_id=2)
        away = Artist(name="Wire", in_library=False)
        session.add_all([clash, stored, jam, away])
        await session.flush()
        session.add_all([ArtistSimilar(artist_id=stored.id, similar_name=a.name, similar_artist_id=a.id, match=0.9, source="lb")
                         for a in (jam, away)])
    _db(client, fill)

    async def tracks(self, contributor_id, limit=300):
        return await Library().artist_tracks(contributor_id)
    monkeypatch.setattr(LMSClient, "artist_tracks", tracks)
    res = client.post(f"/api/players/{PLAYER}/collection-radio", json={"name": "The Clash"})
    assert res.json() == {"ok": True, "tracks": 50}
    cmd = next(c for p, c in fake_lms.calls if p == PLAYER and c[0] == "playlistcontrol")
    ids = [int(i) // 1000 for i in cmd[2].removeprefix("track_id:").split(",")]
    assert cmd[1] == "cmd:load" and ids[0] == 1 and set(ids) == {1, 2}
    assert client.post(f"/api/players/{PLAYER}/collection-radio", json={"name": "Nobody"}).status_code == 404
