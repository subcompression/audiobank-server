"""Own listening statistics from ListenBrainz."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx

from app.db.models import Album, Artist
from app.providers.http import ProviderHttp
from app.services.user_stats import UserStatsService, merge_same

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
    assert {(p, q["range"]) for p, q in calls} == {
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
