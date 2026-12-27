"""Listening statistics shape: periods, comparison with the previous range, own play history."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.db.models import Artist, ArtistTag, PlayHistory
from app.services import listening

# Wednesday, 17 December 2025, 15:00 UTC
NOW = datetime(2025, 12, 17, 15, 0, tzinfo=UTC)


def test_week_is_monday_to_sunday_and_compares_same_days():
    p = listening.period("this_week", NOW)
    assert p.keys[0] == "2025-12-15" and p.keys[-1] == "2025-12-21" and p.elapsed == 3
    assert p.previous_keys == ["2025-12-08", "2025-12-09", "2025-12-10"]
    counts = {"2025-12-15": 4, "2025-12-17": 2, "2025-12-08": 1, "2025-12-11": 50}  # 11th: after "today" last week
    act = listening.activity(p, counts, NOW)
    assert act["total"] == 6 and act["previous"] == 1 and act["per_day"] == 2.0
    assert [b["future"] for b in act["buckets"]] == [False] * 3 + [True] * 4


def test_month_year_and_all_time():
    m = listening.period("this_month", datetime(2025, 3, 31, tzinfo=UTC))
    assert len(m.keys) == 31 and m.previous_keys[-1] == "2025-02-28"  # February is shorter
    y = listening.period("this_year", NOW)
    assert y.unit == "month" and y.keys[0] == "2025-01" and y.previous_keys[-1] == "2024-12"
    a = listening.period("all_time", NOW, first_year=2019)
    assert a.keys == [str(x) for x in range(2019, 2026)] and a.previous_keys == []
    assert listening.activity(a, {"2019": 3}, NOW)["previous"] is None


def test_listenbrainz_buckets_are_keyed_by_utc_start():
    entries = [{"from_ts": int(datetime(2025, 12, 15, tzinfo=UTC).timestamp()), "listen_count": 7},
               {"from_ts": int(datetime(2013, 1, 1, tzinfo=UTC).timestamp()), "listen_count": 0}]
    counts = listening.listenbrainz_counts(entries, "day")
    assert counts["2025-12-15"] == 7
    assert listening.first_year(listening.listenbrainz_counts(entries, "year")) == 2025  # zero years don't count


def test_genres_weighted_by_plays():
    shares = listening.genres([(30, [("rock", 10), ("art rock", 8)]), (10, [("jazz", 5)]), (5, [])])
    # rock band: 30 plays split over 2 genres; jazz: 10 plays; artist without genres is left out
    assert shares == [{"tag": "rock", "share": 0.375}, {"tag": "art rock", "share": 0.375},
                      {"tag": "jazz", "share": 0.25}]


def test_local_history_stats(client):
    # stored like the app stores plays (UTC); seconds apart, so no play falls on another local day/week
    # (local times read back as UTC used to push plays into next week on Sunday evenings)
    now = datetime.now(UTC)

    async def seed():
        async with client.app.state.db_sessionmaker() as session, session.begin():
            artist = Artist(name="Radiohead", in_library=True)
            session.add(artist)
            await session.flush()
            session.add(ArtistTag(artist_id=artist.id, tag="alternative rock", weight=5, source="listenbrainz"))
            for i in range(3):
                session.add(PlayHistory(played_at=now - timedelta(seconds=i), player_id="p", title="Airbag",
                                        artist="Radiohead", album="OK Computer", lms_album_id=42, coverid="abc123"))
            session.add(PlayHistory(played_at=now - timedelta(seconds=4), player_id="p", title="So What",
                                    artist="Miles Davis", album="Kind of Blue"))
            session.add(PlayHistory(played_at=now - timedelta(days=400), player_id="p", title="Old",
                                    artist="Someone", album="Old Album"))
            return artist.id

    rh_id = client.portal.call(seed)
    body = client.get("/api/me/stats", params={"range": "this_week"}).json()
    assert body["source"] == "local" and body["configured"] is False
    assert body["activity"]["total"] == 4 and body["activity"]["unit"] == "day"
    assert body["artists"][0]["name"] == "Radiohead" and body["artists"][0]["listen_count"] == 3
    assert body["artists"][0]["artist"] == {"id": rh_id, "in_library": True}
    assert body["artists"][0]["cover"] == "/api/lms/artwork/abc123?size=300"
    assert body["albums"][0]["album"] == {"id": None, "lms_album_id": 42}
    assert body["tracks"][0] == {**body["tracks"][0], "title": "Airbag", "listen_count": 3}
    assert body["genres"] == [{"tag": "alternative rock", "share": 1.0}]
    assert body["total_artists"] == 2

    everything = client.get("/api/me/stats", params={"range": "all_time"}).json()
    assert everything["activity"]["total"] == 5 and everything["activity"]["unit"] == "year"
    assert len(everything["activity"]["buckets"]) >= 2  # from the oldest play's year until now
