from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from itertools import pairwise

from app.api import mixes
from app.api.library import name_variants
from app.api.mixes import _daily_pick, _seed_pool, interleave
from app.db.models import Artist, ArtistSimilar, PlayHistory
from app.lms.client import LMSClient
from app.lms.models import Track
from tests.conftest import PLAYER


def _db(c, fn):
    async def run():
        async with c.app.state.db_sessionmaker() as session, session.begin():
            return await fn(session)
    return c.portal.call(run)


def _library(c):
    """Slint is played a lot; Shellac and Unwound are similar and in the library, Papa M is not."""
    async def fill(session):
        slint = Artist(name="Slint", mbid="00000000-0000-0000-0000-000000000001", in_library=True, lms_contributor_id=1)
        shellac = Artist(name="Shellac", mbid="00000000-0000-0000-0000-000000000002", in_library=True, lms_contributor_id=2)
        unwound = Artist(name="Unwound", in_library=True, lms_contributor_id=3)
        papa = Artist(name="Papa M", mbid="00000000-0000-0000-0000-000000000004", in_library=False)
        session.add_all([slint, shellac, unwound, papa])
        await session.flush()
        session.add_all([
            ArtistSimilar(artist_id=slint.id, similar_name="Shellac", similar_artist_id=shellac.id, match=0.9, source="lb"),
            ArtistSimilar(artist_id=slint.id, similar_name="Papa M", similar_artist_id=papa.id, match=0.8, source="lb"),
            ArtistSimilar(artist_id=unwound.id, similar_name="Slint", similar_artist_id=slint.id, match=0.7, source="lb"),
        ])
        now = datetime.now(UTC)
        session.add_all([PlayHistory(played_at=now - timedelta(hours=i), player_id="p", artist="Slint", title=f"t{i}")
                         for i in range(5)])
        return slint.id
    return _db(c, fill)


def test_daily_mix_is_built_from_similar_artists_in_the_library(client):
    slint_id = _library(client)
    data = client.get("/api/mixes").json()
    assert len(data["mixes"]) == 1
    mix = data["mixes"][0]
    assert mix["seed"]["name"] == "Slint" and mix["number"] == 1
    assert [a["name"] for a in mix["artists"]] == ["Slint", "Shellac", "Unwound"]  # not Papa M: not in the library
    pick = data["daily"]
    assert pick is None or pick["artist"]["id"] == slint_id


def test_playing_a_mix_queues_tracks_of_all_its_artists(client, fake_lms, monkeypatch):
    slint_id = _library(client)

    async def tracks(self, contributor_id, limit=300):
        return [Track(id=contributor_id * 100 + i, title=f"Song {i}", duration=200) for i in range(30)]
    monkeypatch.setattr(LMSClient, "artist_tracks", tracks)
    page = client.get(f"/api/mixes/{slint_id}").json()
    assert page["number"] == 1 and page["seed"]["name"] == "Slint"
    assert len(page["tracks"]) == 50 and page["duration"] == 50 * 200
    res = client.post(f"/api/players/{PLAYER}/mix", json={"seed_id": slint_id})
    assert res.status_code == 200 and res.json()["tracks"] == 50
    cmd = next(c for p, c in fake_lms.calls if p == PLAYER and c[0] == "playlistcontrol")
    assert cmd[1] == "cmd:load"
    ids = [int(i) for i in cmd[2].removeprefix("track_id:").split(",")]
    assert {i // 100 for i in ids} == {1, 2, 3}
    assert ids[0] // 100 != ids[1] // 100  # interleaved
    assert ids == [t["id"] for t in page["tracks"]]  # the page shows what plays
    # the same day gives the same mix; a track on the page starts the mix there
    client.post(f"/api/players/{PLAYER}/mix", json={"seed_id": slint_id, "index": 7})
    calls = [c for p, c in fake_lms.calls if p == PLAYER]
    assert calls[-1] == [*cmd, "play_index:7"]


def test_daily_pick_works_without_own_files(client):
    """Someone who only streams (Spotify, Qobuz …): no mixes, but the daily pick still comes."""
    async def fill(session):
        stream = Artist(name="Beach House", mbid="00000000-0000-0000-0000-000000000010", in_library=False)
        session.add(stream)
        await session.flush()
        session.add_all([ArtistSimilar(artist_id=stream.id, similar_name=f"Band {i}", match=1 - i / 10, source="lb")
                         for i in range(5)])
        session.add_all([PlayHistory(played_at=datetime.now(UTC), player_id="p", artist="Beach House", title="Space Song",
                                     remote=True, url="spotify:track:1")])
    _db(client, fill)
    data = client.get("/api/mixes").json()
    assert data["mixes"] == []
    assert data["daily"]["artist"]["name"] == "Beach House"
    assert [i["name"] for i in data["daily"]["items"]][:2] == ["Band 0", "Band 1"]


def test_daily_pick_skips_chart_names(client):
    """An artist whose similar list is all chart names is passed over; big names sink below small ones."""
    async def fill(session):
        pop = Artist(name="Pop Star", mbid="00000000-0000-0000-0000-000000000020")
        indie = Artist(name="Indie Band", mbid="00000000-0000-0000-0000-000000000021")
        session.add_all([pop, indie])
        await session.flush()
        session.add_all([ArtistSimilar(artist_id=pop.id, similar_name=f"Star {i}", similar_mbid=f"star-{i}", match=0.9,
                                       source="lb") for i in range(6)])
        session.add_all([ArtistSimilar(artist_id=indie.id, similar_name=n, similar_mbid=m, match=x, source="lb")
                         for n, m, x in [("Huge", "huge", 0.95), ("Tiny 1", "t1", 0.6), ("Tiny 2", "t2", 0.5),
                                         ("Tiny 3", "t3", 0.4), ("Tiny 4", "t4", 0.3)]])
        now = datetime.now(UTC)
        session.add_all([PlayHistory(played_at=now, player_id="p", artist=a, title="x") for a in ["Pop Star", "Indie Band"]])

    _db(client, fill)

    async def popularity(mbids):
        return {m: ((2_000_000, None) if m.startswith("star") or m == "huge" else (800, None)) for m in mbids}

    async def run(session):
        pool = await _seed_pool(session, library_only=False)
        pick, complete = await _daily_pick(session, pool, "2026-12-21", popularity)
        assert complete
        return pick

    pick = _db(client, run)
    assert pick["artist"]["name"] == "Indie Band"
    assert [i["name"] for i in pick["items"]][-1] == "Huge"


def _streamed(c, count):
    """`count` artists heard, each with small similar artists; "Artist 0" has by far the smallest ones."""
    async def fill(session):
        for n in range(count):
            a = Artist(name=f"Artist {n}", mbid=f"00000000-0000-0000-0000-0000000001{n:02d}")
            session.add(a)
            await session.flush()
            session.add_all([ArtistSimilar(artist_id=a.id, similar_name=f"Band {n}-{i}", similar_mbid=f"{n}-{i}",
                                           match=0.9, source="lb") for i in range(6)])
            session.add(PlayHistory(played_at=datetime.now(UTC), player_id="p", artist=a.name, title="x"))
    _db(c, fill)

    async def popularity(mbids):
        return {m: (10 if m.startswith("0-") else 9_000, None) for m in mbids}
    return popularity


def _days(c, monkeypatch, popularity, count):
    """The artist of each day, as the home page gets it; the server restarts every night."""
    monkeypatch.setattr(c.app.state.providers.context, "cached_popularity", popularity, raising=False)
    out = []
    for n in range(count):
        monkeypatch.setattr(mixes, "_today", lambda n=n: (date(2026, 12, 21) + timedelta(days=n)).isoformat())
        c.app.state.daily_pick = {}
        out.append(c.get("/api/mixes").json()["daily"]["artist"]["name"])
        c.app.state.daily_pick = {}
        assert c.get("/api/mixes").json()["daily"]["artist"]["name"] == out[-1]  # stays for the day
    return out


def test_daily_pick_changes_every_day(client, monkeypatch):
    """The artist whose suggestions are furthest from the charts used to win every single day."""
    days = _days(client, monkeypatch, _streamed(client, 12), 24)
    assert days[0] == "Artist 0"
    assert all(len(set(days[i:i + 11])) == 11 for i in range(14))  # ten days of rest
    assert len(set(days)) == 12


def test_daily_pick_alternates_with_few_artists(client, monkeypatch):
    days = _days(client, monkeypatch, _streamed(client, 2), 6)
    assert all(a != b for a, b in pairwise(days))


def test_daily_pick_stays_with_a_single_artist(client, monkeypatch):
    assert _days(client, monkeypatch, _streamed(client, 1), 3) == ["Artist 0"] * 3


def test_interleave_and_name_variants():
    assert interleave([[1, 2, 3], [10], [20, 21]]) == [1, 10, 20, 2, 21, 3]
    assert name_variants("Black Keys, The") == ["Black Keys, The", "The Black Keys"]
    assert name_variants("Adele") == ["Adele"]
