"""Listening statistics in the shape of the home page's "Deine Statistik" block (à la Roon):
plays per day/month/year for the chosen range, the same span of the previous range for comparison,
top artists / albums / tracks and the genres behind them.

Two sources, one shape:
- ListenBrainz (LISTENBRAINZ_USER): your whole history incl. an imported Last.fm history; buckets in UTC.
- Crate's own play history: what was played through the app's zones since it runs; local time.
"""

from __future__ import annotations

import calendar
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import PlayHistory
from app.services.audiobooks import not_in_albums

UNITS = {"this_week": "day", "this_month": "day", "this_year": "month", "all_time": "year"}
TOP_N = 12
TOP_TRACKS = 10


@dataclass
class Period:
    unit: str
    keys: list[str]  # all buckets of the current range (future ones included: a full week, month, year)
    elapsed: int  # buckets up to and including today
    previous_keys: list[str]  # the same span of the previous range
    start: datetime | None  # start of the current range (None: all time)
    previous_start: datetime | None


def _day(d: date) -> str:
    return d.isoformat()


def _month(y: int, m: int) -> str:
    return f"{y:04d}-{m:02d}"


def period(range_: str, now: datetime, first_year: int | None = None) -> Period:
    """Bucket keys for a range, in `now`'s time zone. first_year: oldest year with plays (all time)."""
    today = now.date()
    midnight = datetime.combine(today, datetime.min.time(), tzinfo=now.tzinfo)
    if range_ == "this_week":
        start = midnight - timedelta(days=today.weekday())
        keys = [_day(start.date() + timedelta(days=i)) for i in range(7)]
        elapsed = today.weekday() + 1
        prev_start = start - timedelta(days=7)
        prev = [_day(prev_start.date() + timedelta(days=i)) for i in range(elapsed)]
        return Period("day", keys, elapsed, prev, start, prev_start)
    if range_ == "this_month":
        start = midnight.replace(day=1)
        days = calendar.monthrange(today.year, today.month)[1]
        keys = [_day(date(today.year, today.month, d)) for d in range(1, days + 1)]
        py, pm = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
        prev_days = calendar.monthrange(py, pm)[1]
        prev = [_day(date(py, pm, d)) for d in range(1, min(today.day, prev_days) + 1)]
        return Period("day", keys, today.day, prev, start, start.replace(year=py, month=pm))
    if range_ == "this_year":
        start = midnight.replace(month=1, day=1)
        keys = [_month(today.year, m) for m in range(1, 13)]
        prev = [_month(today.year - 1, m) for m in range(1, today.month + 1)]
        return Period("month", keys, today.month, prev, start, start.replace(year=today.year - 1))
    first = min(first_year or today.year, today.year)
    keys = [f"{y:04d}" for y in range(first, today.year + 1)]
    return Period("year", keys, len(keys), [], None, None)


def bucket_key(ts: datetime, unit: str) -> str:
    if unit == "day":
        return _day(ts.date())
    if unit == "month":
        return _month(ts.year, ts.month)
    return f"{ts.year:04d}"


def activity(p: Period, counts: dict[str, int], now: datetime) -> dict:
    """Chart + headline numbers from per-bucket play counts."""
    buckets = [{"key": k, "count": counts.get(k, 0), "future": i >= p.elapsed} for i, k in enumerate(p.keys)]
    total = sum(b["count"] for b in buckets)
    previous = sum(counts.get(k, 0) for k in p.previous_keys) if p.previous_keys else None
    days = (now.date() - p.start.date()).days + 1 if p.start else None
    return {
        "unit": p.unit,
        "buckets": buckets,
        "total": total,
        "previous": previous,
        "per_day": round(total / days, 1) if days else None,
    }


def genres(top_artists: Iterable[tuple[int, list[tuple[str, int]]]], limit: int = 6) -> list[dict]:
    """Genre shares of the plays: per artist (plays, [(tag, weight)…]) its plays are split evenly across
    its 3 strongest tags, so the shares of all genres add up to 1."""
    score: Counter[str] = Counter()
    weighted = 0
    for plays, tags in top_artists:
        strongest = sorted(tags, key=lambda t: -t[1])[:3]
        if not strongest or not plays:
            continue
        weighted += plays
        for tag, _ in strongest:
            score[tag] += plays / len(strongest)
    if not weighted:
        return []
    return [{"tag": tag, "share": round(n / weighted, 3)} for tag, n in score.most_common(limit)]


# ----------------------------------------------------------------- covers


def caa_cover(kind: str, mbid: str | None) -> str | None:
    return f"/api/covers/{kind}/{mbid}" if mbid else None


def lms_cover(coverid: str | None, artwork_url: str | None, size: int = 300) -> str | None:
    if artwork_url and artwork_url.startswith(("/imageproxy/", "/music/")):
        return "/api/lms/image?" + urlencode({"path": artwork_url, "size": size})
    if coverid and coverid.replace("-", "").isalnum() and len(coverid) <= 64:
        return f"/api/lms/artwork/{coverid}?size={size}"
    return None


# ------------------------------------------------------------ ListenBrainz


def listenbrainz_counts(entries: list[dict], unit: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for e in entries:
        key = bucket_key(datetime.fromtimestamp(int(e["from_ts"]), UTC), unit)
        counts[key] = counts.get(key, 0) + int(e.get("listen_count") or 0)
    return counts


def first_year(counts: dict[str, int]) -> int | None:
    years = [int(k[:4]) for k, n in counts.items() if n]
    return min(years) if years else None


# ----------------------------------------------------------- own history


async def local_overview(session: AsyncSession, range_: str, now: datetime, books: set[int] = frozenset()) -> dict:
    """The same numbers from Crate's play history (now: aware datetime in the wanted time zone).
    books: Lyrion albums that are audiobooks and do not count."""
    tz: tzinfo = now.tzinfo or UTC
    oldest = await session.scalar(select(PlayHistory.played_at).where(not_in_albums(books))
                                  .order_by(PlayHistory.played_at).limit(1))
    if oldest is None:
        return {"empty": True}
    oldest = _aware(oldest).astimezone(tz)
    p = period(range_, now, first_year=oldest.year)
    query = select(PlayHistory).where(not_in_albums(books)).order_by(PlayHistory.played_at.desc())
    if p.previous_start is not None:
        query = query.where(PlayHistory.played_at >= p.previous_start.astimezone(UTC))
    rows = (await session.scalars(query)).all()

    counts: Counter[str] = Counter()
    current = []
    for row in rows:
        at = _aware(row.played_at).astimezone(tz)
        counts[bucket_key(at, p.unit)] += 1
        if p.start is None or at >= p.start:
            current.append(row)

    artists: Counter[str] = Counter()
    albums: Counter[tuple[str, str]] = Counter()
    tracks: Counter[tuple[str, str, str]] = Counter()
    album_row: dict[tuple[str, str], PlayHistory] = {}
    track_row: dict[tuple[str, str, str], PlayHistory] = {}
    for row in current:  # newest first: the first row seen per key gives its cover
        if row.artist:
            artists[row.artist] += 1
        if row.album:
            key = (row.album, row.artist or "")
            albums[key] += 1
            album_row.setdefault(key, row)
        if row.title:
            tkey = (row.title, row.artist or "", row.album or "")
            tracks[tkey] += 1
            track_row.setdefault(tkey, row)

    artist_cover: dict[str, str | None] = {}
    for title, artist in (key for key, _ in albums.most_common()):  # an artist's most played album
        if artist and artist not in artist_cover:
            r = album_row[(title, artist)]
            artist_cover[artist] = lms_cover(r.coverid, r.artwork_url)

    return {
        "since": oldest.date().isoformat(),
        "activity": activity(p, dict(counts), now),
        "total_artists": len(artists),
        "artists": [
            {"name": name, "mbid": None, "listen_count": n, "cover": artist_cover.get(name)}
            for name, n in artists.most_common(TOP_N)
        ],
        "albums": [
            {"title": title, "artist_credit": artist, "release_group_mbid": None, "listen_count": n,
             "album_id": album_row[(title, artist)].album_id,
             "lms_album_id": album_row[(title, artist)].lms_album_id,
             "cover": lms_cover(album_row[(title, artist)].coverid, album_row[(title, artist)].artwork_url)}
            for (title, artist), n in albums.most_common(TOP_N)
        ],
        "tracks": [
            {"title": title, "artist": artist, "album": album or None, "listen_count": n,
             "cover": lms_cover(track_row[(title, artist, album)].coverid, track_row[(title, artist, album)].artwork_url)}
            for (title, artist, album), n in tracks.most_common(TOP_TRACKS)
        ],
    }


def _aware(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)  # SQLite returns naive UTC
