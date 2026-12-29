"""Own listening statistics from ListenBrainz."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.db.models import Album, Artist
from app.providers.base import ProviderError, RateLimitedError
from app.providers.http import ProviderHttp
from app.services import user_stats
from app.services.user_stats import Listen, UserStatsService, count_up, merge_same

RH = "a74b1b7f-71a5-4011-9441-d0b5e4122711"
OKC = "b1392450-e666-3926-a536-22c65f834433"
REL = "0b6b4ba0-d36f-47bd-b4ea-6a5b91842d29"


def _fake_listenbrainz(user="hörer x", artists_total=2, rgs_total=2):
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((req.url.path, dict(req.url.params)))
        path = req.url.path
        if f"/{user}/" not in path:
            return httpx.Response(404, json={"error": "no such user"})
        if path.endswith("/listen-count"):
            return httpx.Response(200, json={"payload": {"count": 4321}})
        if path.endswith("/artists"):
            if req.url.params["range"] == "this_week":
                return httpx.Response(204)
            rows = [{"artist_mbid": RH, "artist_name": "Radiohead", "listen_count": 300},
                    {"artist_mbid": None, "artist_name": "Can", "listen_count": 12}]
            return httpx.Response(200, json={"payload": {"artists": rows, "total_artist_count": artists_total,
                                                         "last_updated": 1}})
        if path.endswith("/release-groups"):
            rows = [{"release_group_mbid": OKC, "release_group_name": "OK Computer", "artist_name": "Radiohead",
                     "artist_mbids": [RH], "listen_count": 120}]
            return httpx.Response(200, json={"payload": {"release_groups": rows, "total_release_group_count": rgs_total}})
        if path.endswith("/recordings"):
            rows = [{"track_name": "Airbag", "artist_name": "Radiohead", "artist_mbids": [RH], "listen_count": 30,
                     "release_name": "OK Computer", "caa_release_mbid": REL, "release_mbid": REL}]
            return httpx.Response(200, json={"payload": {"recordings": rows}})
        if path.endswith("/listening-activity"):
            if req.url.params["range"] == "this_week":
                return httpx.Response(204)
            now = datetime.now(UTC)
            first = datetime(now.year, now.month, 1, tzinfo=UTC)
            prev = (first - timedelta(days=1)).replace(day=1)
            rows = [{"from_ts": int(first.timestamp()), "listen_count": 40},  # 1st of this month
                    {"from_ts": int(prev.timestamp()), "listen_count": 25}]  # 1st of last month
            return httpx.Response(200, json={"payload": {"listening_activity": rows, "last_updated": 2}})
        return httpx.Response(404)

    return ProviderHttp("t", transport=httpx.MockTransport(handler)), calls


def test_play_index_lookups():
    http, calls = _fake_listenbrainz()
    svc = UserStatsService(http, "hörer x")
    asyncio.run(svc.build_index())
    assert svc.artist_listens(RH, "whatever") == {"count": 300, "rank": 1, "of": 2}
    assert svc.artist_listens(None, "CAN") == {"count": 12, "rank": 2, "of": 2}  # by name
    assert svc.artist_listens("other", "Never Played") == {"count": 0, "rank": None, "of": 2}
    assert svc.album_listens(None, "OK Computer", "Radiohead") == {"count": 120, "rank": 1}
    # all-time, paged; the user name (with umlaut and space) is part of the path
    assert {(p, q["range"]) for p, q in calls if not p.endswith("/listens")} == {
        ("/1/stats/user/hörer x/artists", "all_time"), ("/1/stats/user/hörer x/release-groups", "all_time")}


def test_unknown_artist_is_not_zero_when_index_is_truncated():
    http, _ = _fake_listenbrainz(artists_total=5000, rgs_total=5000)
    svc = UserStatsService(http, "hörer x")
    asyncio.run(svc.build_index())
    assert svc.artist_listens(None, "Rare Band") is None  # somewhere beyond the top 1000
    assert svc.album_listens(None, "Rare Album", "Rare Band") is None


def test_not_configured_answers_without_requests(client):
    # no ListenBrainz user and no plays yet: an empty answer from the own history, no outside requests
    assert client.get("/api/me/stats").json() == {"configured": False, "source": "local", "range": "this_month",
                                                  "empty": True}


def test_me_stats_links_library_and_artist_page_counts(client):
    http, _ = _fake_listenbrainz()
    svc = UserStatsService(http, "hörer x")
    client.app.state.user_stats = svc

    async def seed():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            rh = Artist(name="Radiohead", mbid=RH, in_library=True)
            session.add(rh)
            session.add(Album(title="OK Computer", artist_credit="Radiohead", mbid_release_group=OKC,
                              lms_album_id=42, in_library=True))
            await session.flush()
            return rh.id

    rh_id = client.portal.call(seed)
    body = client.get("/api/me/stats", params={"range": "this_month"}).json()
    assert body["listen_count_all"] == 4321 and body["user"] == "hörer x" and body["source"] == "listenbrainz"
    act = body["activity"]
    assert act["unit"] == "day" and act["buckets"][0]["count"] == 40 and act["total"] == 40
    assert act["previous"] == 25  # the same days of last month
    assert body["tracks"][0]["cover"] == f"/api/covers/release/{REL}"
    assert body["tracks"][0]["artist_ref"] == {"id": rh_id, "in_library": True}
    assert body["artists"][0]["cover"] == f"/api/covers/artist/{RH}"
    assert body["artists"][0]["artist"] == {"id": rh_id, "in_library": True}
    assert body["artists"][1]["artist"] is None
    assert body["albums"][0]["album"]["lms_album_id"] == 42

    # a range without statistics yet (204) is empty, not an error
    week = client.get("/api/me/stats", params={"range": "this_week"}).json()
    assert week["artists"] == [] and week["activity"] is None
    assert client.get("/api/me/stats", params={"range": "forever"}).status_code == 422

    # artist page: the index is built in the background, the page never waits for it
    client.portal.call(svc.build_index)
    assert client.get(f"/api/artists/{rh_id}").json()["my_listens"] == {"count": 300, "rank": 1, "of": 2}


def test_unknown_user_is_reported(client):
    http, _ = _fake_listenbrainz(user="someone else")
    client.app.state.user_stats = UserStatsService(http, "nobody")
    resp = client.get("/api/me/stats")
    assert resp.status_code == 404 and "nobody" in resp.json()["detail"]


def test_same_artist_with_and_without_id_is_added_up():
    def by_id(r):
        return r["mbid"]

    rows = [{"name": "Kevin Morby", "mbid": "k", "listen_count": 49},
            {"name": "Hudson Freeman", "mbid": None, "listen_count": 38},
            {"name": "hudson  freeman", "mbid": "h", "listen_count": 12},
            {"name": "Low", "mbid": "a", "listen_count": 5}, {"name": "Low", "mbid": "b", "listen_count": 4},
            {"name": "Low", "mbid": None, "listen_count": 3}]  # which of the two is unknown: stays apart
    merged = merge_same(rows, ("name",), by_id)
    assert [(r["mbid"], r["listen_count"]) for r in merged] == [("h", 50), ("k", 49), ("a", 5), ("b", 4), (None, 3)]
    editions = [{"t": "Kid A", "mbid": None, "listen_count": 2}, {"t": "Kid A (Deluxe)", "mbid": "d", "listen_count": 1}]
    assert len(merge_same(editions, ("t",), by_id)) == 2


class Account:
    """A ListenBrainz that only knows single listens (its statistics are missing)."""

    def __init__(self, listens):
        self.listens, self.asked, self.down, self.checks_after = listens, [], False, None

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if self.down or not req.url.path.endswith("/listens"):
            return httpx.Response(500 if self.down else 204)
        if self.checks_after is not None and len(self.asked) >= self.checks_after:
            return httpx.Response(200, html="<title>Verifying your browser</title>")
        q = {k: int(v) for k, v in req.url.params.items()}
        self.asked.append(q)
        rows = sorted((x for x in self.listens if q.get("min_ts", 0) < x[0] < q.get("max_ts", 10**12)), reverse=True)
        rows = rows[-q["count"]:] if "min_ts" in q else rows[:q["count"]]
        return httpx.Response(200, json={"payload": {"listens": [
            {"listened_at": at, "track_metadata": {"track_name": title, "artist_name": "Low", "release_name": "Hey What"}}
            for at, title in rows]}})


def _service(account, monkeypatch, page=3, data_dir=None):
    http = ProviderHttp("t", transport=httpx.MockTransport(account))
    monkeypatch.setattr(user_stats, "LISTENS_PAGE", page)
    monkeypatch.setattr(user_stats, "PAGE_INTERVAL_S", 0)
    return UserStatsService(http, "me", data_dir)


def test_listens_are_read_once_and_then_topped_up(monkeypatch):
    account = Account([(i * 100, f"t{i}") for i in range(1, 9)])
    svc = _service(account, monkeypatch)

    async def run():
        assert [x.at for x in await svc.listens(datetime.fromtimestamp(700, UTC))] == [800, 700]
        assert len(account.asked) == 1
        assert len(await svc.listens(None)) == 8  # the rest is read back
        asked = len(account.asked)
        await svc.listens(None)
        assert len(account.asked) == asked
        account.listens += [(i * 100, f"t{i}") for i in range(9, 14)]
        svc._topped_at = float("-inf")
        assert [x.title for x in await svc.listens(None)] == [f"t{i}" for i in range(13, 0, -1)]
        assert all("min_ts" in q for q in account.asked[asked:])
        account.down, svc._topped_at = True, float("-inf")
        assert len(await svc.listens(None)) == 13  # not reachable: what is here
        account.down = False
        account.listens.append((50, "imported later"))
        svc._read_at = 0
        await svc.listens(None)
        await svc._reread_task
        assert [x.title for x in await svc.listens(None)][-1] == "imported later"
    asyncio.run(run())


def test_the_play_index_is_counted_from_the_listens(monkeypatch):
    svc = _service(Account([(100, "a"), (200, "b"), (300, "a")]), monkeypatch)
    asyncio.run(svc.build_index())
    assert svc.artist_listens(None, "Low") == {"count": 3, "rank": 1, "of": 1}
    assert svc.album_listens(None, "Hey What", "Low") == {"count": 3, "rank": 1}
    assert svc.artist_listens(None, "Can")["count"] == 0


def test_counting_up():
    guest = [("r", "Radiohead"), ("g", "Guest")]
    got = count_up([
        Listen(4, "Radiohead", "OK Computer", [("r", "Radiohead")], "Airbag", "rel"),
        Listen(3, "Radiohead feat. Guest", "OK Computer", guest, "Lucky", "rel"),
        Listen(2, "radiohead", "OK computer", [(None, "radiohead")], "Airbag"),
        Listen(1, "Low", "", [(None, "Low")], "Monkey"),
    ])
    assert [(a["name"], a["mbid"], a["listen_count"]) for a in got["artists"]] == [
        ("Radiohead", "r", 3), ("Guest", "g", 1), ("Low", None, 1)]
    assert [(a["title"], a["artist_credit"], a["release_mbid"], a["listen_count"]) for a in got["albums"]] == [
        ("OK Computer", "Radiohead", "rel", 3)]
    assert [(t["title"], t["listen_count"], t["album"]) for t in got["tracks"]] == [
        ("Airbag", 2, "OK Computer"), ("Lucky", 1, "OK Computer"), ("Monkey", 1, None)]


def test_reading_goes_on_where_it_broke_off_and_survives_a_restart(monkeypatch, tmp_path):
    account = Account([(i * 100, f"t{i}") for i in range(1, 9)])
    account.checks_after = 2
    svc = _service(account, monkeypatch, data_dir=str(tmp_path))
    with pytest.raises(ProviderError):
        asyncio.run(svc.listens(None))
    with pytest.raises(RateLimitedError):  # left alone for a while
        asyncio.run(svc.listens(None))
    assert len(account.asked) == 2
    account.checks_after = None
    svc = _service(account, monkeypatch, data_dir=str(tmp_path))
    assert len(asyncio.run(svc.listens(None))) == 8
    assert account.asked[2]["max_ts"] == 300  # not from the start again
    account.down = True
    svc = _service(account, monkeypatch, data_dir=str(tmp_path))
    assert asyncio.run(svc.listens(None))[0].title == "t8"
    other = _service(account, monkeypatch, data_dir=str(tmp_path))
    other.user = "someone else"
    with pytest.raises(ProviderError):
        asyncio.run(other.listens(None))


def test_guests_and_samplers_do_not_split_albums():
    raye, both = [("ra", "RAYE")], "RAYE w/ The Heritage Orchestra"
    got = count_up([
        Listen(9, "RAYE", "Live", raye, "a"), Listen(8, both, "Live", [(None, both)], "b"), Listen(7, both, "Live", [(None, both)], "a"),
        Listen(6, "Queen", "Greatest Hits", [(None, "Queen")], "x"), Listen(5, "Queen Latifah", "Greatest Hits", [(None, "Queen Latifah")], "x"),
        *(Listen(4, n, "Sampler", [(None, n)], n, "rel") for n in ("A", "B", "C")),
        Listen(1, "Bonobo", "", [("b1", "Bonobo")], "k"), Listen(1, "Bonobo", "", [("b2", "Bonobo")], "l"),
    ])
    assert [(a["title"], a["artist_credit"], a["listen_count"]) for a in got["albums"]] == [
        ("Live", both, 3), ("Sampler", "Verschiedene Interpreten", 3), ("Greatest Hits", "Queen", 1),
        ("Greatest Hits", "Queen Latifah", 1)]
    assert [a["listen_count"] for a in got["artists"] if a["name"] == "Bonobo"] == [2]


def test_counted_albums_link_to_the_library(client, monkeypatch):
    now = int(datetime.now(UTC).timestamp())
    client.app.state.user_stats = _service(Account([(now - 5, "a"), (now - 9, "b")]), monkeypatch)

    async def seed():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            session.add(Album(title="HEY WHAT", artist_credit="Low", lms_album_id=42, in_library=True))
            session.add(Album(title="HEY WHAT", artist_credit="Lower", lms_album_id=43, in_library=True))
    client.portal.call(seed)
    data = client.get("/api/me/stats?range=all_time").json()
    assert data["live"] and data["activity"]["total"] == 2
    assert [a["album"]["lms_album_id"] for a in data["albums"]] == [42]
