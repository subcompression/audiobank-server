from __future__ import annotations

import asyncio
import random
from collections import Counter

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.mixes import draw_tracks, spread
from app.db.migrate import upgrade
from app.db.models import Artist, ArtistSimilar
from app.lms.client import LMSClient
from app.lms.models import Track
from app.services.favorites import Hearts, title_key
from tests.conftest import PLAYER
from tests.test_mixes import _db

BLUE = {"lms_album_id": 77}
SO_WHAT = {"artist": "Miles Davis", "title": "So What"}


def _tracks(fake_lms):
    fake_lms.tracks = [
        {"id": 770 + n, "title": t, "artist": "Miles Davis", "album": "Kind of Blue", "album_id": "77", "tracknum": str(n),
         "duration": 200, "coverid": "abc", "url": f"file:///music/blue/{n}.flac"} for n, t in enumerate(["So What", "Blue in Green"], 1)]


def test_a_heart_for_an_album(client):
    check = lambda **k: client.post("/api/favorites/album/check", json=k or BLUE).json()["on"]
    assert not check()
    assert client.put("/api/favorites/album", json={**BLUE, "on": True}).json() == {"on": True}
    assert client.put("/api/favorites/album", json={**BLUE, "on": True}).json() == {"on": True}  # twice does no harm
    # the TIDAL page of the same album knows only names, spelled a little differently
    assert check(artist="Miles Davis", title="Kind Of Blue")
    albums = client.get("/api/favorites").json()["albums"]
    assert [(a["title"], a["library"]["id"]) for a in albums] == [("Kind of Blue", 77)]
    client.put("/api/favorites/album", json={**BLUE, "on": False})
    assert not check() and client.get("/api/favorites").json() == {"albums": [], "titles": []}
    assert client.put("/api/favorites/album", json={"lms_album_id": 999, "on": True}).status_code == 404
    assert client.put("/api/favorites/album", json={"title": " ", "on": True}).status_code == 422


def test_a_heart_for_titles(client, fake_lms):
    _tracks(fake_lms)
    client.put("/api/favorites/title", json={**SO_WHAT, "lms_track_id": 771, "on": True})
    client.put("/api/favorites/title", json={"artist": "Unwound", "title": "Corpse Pose", "url": "tidal://123.flc",
                                             "image": "https://evil.example/x.jpg", "on": True})
    asked = [{"artist": "Unwound", "title": "corpse pose"}, {"artist": "Miles Davis", "title": "Blue in Green"},
             SO_WHAT, {"artist": "Miles Davis", "title": "So What (Live)"}]
    assert client.post("/api/favorites/titles/check", json={"titles": asked}).json() == {"on": [True, False, True, False]}
    titles = client.get("/api/favorites").json()["titles"]
    assert [(t["title"], t["streamed"], t["image"]) for t in titles] == [
        ("Corpse Pose", True, None), ("So What", False, "cover:abc")]
    assert client.put("/api/favorites/title", json={"title": "x", "url": "https://evil.example/x.mp3", "on": True}).status_code == 422
    client.put("/api/favorites/title", json={**SO_WHAT, "on": False})
    assert len(client.get("/api/favorites").json()["titles"]) == 1


def test_the_running_title_shares_its_heart_with_the_album_page(client, fake_lms):
    _tracks(fake_lms)
    # the player names another of the people involved than the library does
    running = {"artist": "Bill Evans", "title": "So What", "lms_track_id": 771, "lms_album_id": 77}
    check = lambda t: client.post("/api/favorites/titles/check", json={"titles": [t]}).json()["on"]
    client.put("/api/favorites/title", json={**SO_WHAT, "lms_track_id": 771, "on": True})
    assert check(running) == [True]
    client.put("/api/favorites/title", json={**running, "on": False})
    assert check(SO_WHAT) == [False]
    client.put("/api/favorites/title", json={**running, "on": True})
    assert check(SO_WHAT) == [True]
    assert client.get("/api/favorites").json()["titles"][0]["artist"] == "Miles Davis"
    # a streamed title is found by its address
    fake_lms.tracks[1]["url"] = "tidal://5.flc"
    streamed = {"artist": "Bill Evans", "title": "Blue in Green", "url": "tidal://5.flc", "lms_album_id": 77}
    client.put("/api/favorites/title", json={**streamed, "on": True})
    assert check({"artist": "Miles Davis", "title": "Blue in Green"}) == [True]


def test_playing_the_favourites(client, fake_lms):
    _tracks(fake_lms)
    assert client.post(f"/api/players/{PLAYER}/favorites", json={}).status_code == 409
    client.put("/api/favorites/title", json={**SO_WHAT, "lms_track_id": 771, "on": True})
    client.put("/api/favorites/title", json={"artist": "Unwound", "title": "Corpse Pose", "url": "tidal://123.flc", "on": True})
    client.put("/api/favorites/album", json={**BLUE, "on": True})
    fake_lms.calls.clear()
    assert client.post(f"/api/players/{PLAYER}/favorites", json={}).json() == {"ok": True, "tracks": 3}
    sent = [c for p, c in fake_lms.calls if p == PLAYER]
    assert sent[0] == ["playlist", "clear"] and sent[-1] == ["play"]
    # So What once, although its album has a heart too
    assert sorted(c[-1] for c in sent[1:-2]) == ["file:///music/blue/1.flac", "tidal://123.flc", "track_id:772"]
    fake_lms.calls.clear()
    client.post(f"/api/players/{PLAYER}/favorites", json={"start": 1})
    sent = [c for p, c in fake_lms.calls if p == PLAYER]
    assert [c[-1] for c in sent[1:-2]] == ["tidal://123.flc", "file:///music/blue/1.flac"] and sent[-2] == ["playlist", "index", "1"]


class Library:
    """Two artists with three albums of 20 titles each: artist 1 has 11, 12, 13, artist 2 has 21, 22, 23."""

    async def artist_tracks(self, cid):
        return [Track(id=cid * 1000 + a * 100 + i, album_id=cid * 10 + a, artist=str(cid), title=f"{a} {i}")
                for a in (1, 2, 3) for i in range(20)]


async def _draws(hearts, n=40):
    members = [Artist(name=str(c), lms_contributor_id=c) for c in (1, 2)]
    out = Counter()
    for seed in range(n):
        tracks = await draw_tracks(Library(), members, random.Random(seed), hearts=hearts)
        assert len({t.id for t in tracks}) == len(tracks) == 50
        out.update(t.album_id for t in tracks)
        out.update(t.title for t in tracks if t.artist == "1")
    return out


def test_hearts_come_up_more_often(client):
    plain = client.portal.call(_draws, None)
    assert plain[11] + plain[12] + plain[13] == 1000  # without hearts both artists get the same
    album = client.portal.call(_draws, Hearts(albums={11}))
    assert album[11] > 1.3 * plain[11] and album[12] and album[13]  # the rest still plays
    title = client.portal.call(_draws, Hearts(titles={title_key("1", "2 5")}))
    assert title["2 5"] > 1.4 * plain["2 5"]


def test_a_heart_does_not_reshuffle_the_mix_of_the_day(client, fake_lms, monkeypatch):
    async def fill(session):
        seed, *others = [Artist(name=n, in_library=True, lms_contributor_id=i) for i, n in enumerate(["1", "2", "3"], 1)]
        session.add_all([seed, *others])
        await session.flush()
        session.add_all([ArtistSimilar(artist_id=seed.id, similar_name=a.name, similar_artist_id=a.id, match=0.9, source="lb")
                         for a in others])
        return seed.id
    seed_id = _db(client, fill)

    async def tracks(self, contributor_id, limit=300):
        return await Library().artist_tracks(contributor_id)
    monkeypatch.setattr(LMSClient, "artist_tracks", tracks)
    before = client.get(f"/api/mixes/{seed_id}").json()["tracks"]
    client.put("/api/favorites/title", json={"artist": "1", "title": "1 1", "url": "tidal://1.flc", "on": True})
    assert client.get(f"/api/mixes/{seed_id}").json()["tracks"] == before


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


def test_four_and_five_stars_become_hearts(tmp_path):
    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'old.db'}")
        await upgrade(engine, "0013")
        async with engine.begin() as conn:
            for n in range(1, 6):
                await conn.execute(text("INSERT INTO album_ratings VALUES (:k, 'Low', :t, :n, '2026-12-28 12:00:00')"),
                                   {"k": f"low|album {n}", "t": f"Album {n}", "n": n})
        await upgrade(engine)
        async with engine.begin() as conn:
            rows = (await conn.execute(text("SELECT key, kind, artist, title FROM favorites ORDER BY key"))).all()
        await engine.dispose()
        return [tuple(r) for r in rows]
    assert asyncio.run(run()) == [("album:low|album 4", "album", "Low", "Album 4"), ("album:low|album 5", "album", "Low", "Album 5")]
