"""Your own listening statistics from ListenBrainz (LISTENBRAINZ_USER in .env).

Statistics of a ListenBrainz user are public: no token, no password. A Last.fm history
gets there through ListenBrainz' own importer (listenbrainz.org → Settings → Import).

Two kinds of data, both cached in memory:
- per range ("this_week" … "all_time"): total listens, top artists, top albums – for the home page;
- all-time play counts for up to ALL_TIME_LIMIT artists and albums, so artist and album pages can
  say "you listened 312 times". That index is built in the background; pages never wait for it.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import quote

from app.providers.base import ProviderError
from app.providers.http import ProviderHttp
from app.providers.matching import normalize

log = logging.getLogger(__name__)

API = "https://api.listenbrainz.org/1"
PROVIDER = "listenbrainz"
RANGES = ("this_week", "this_month", "this_year", "all_time")
TOP_N = 12
TOP_TRACKS = 10
GENRE_ARTISTS = 50
FETCH = 100  # the most ListenBrainz returns at once; more than shown, so that merge_same finds both halves
PAGE = 100
ALL_TIME_LIMIT = 1000
TTL_S = 3 * 3600  # ListenBrainz recomputes statistics about once a day
INTERVAL_S = 0.5
LISTENS_PAGE = 1000  # the most ListenBrainz returns at once
LISTENS_MAX_PAGES = 30


class UserNotFoundError(ProviderError):
    pass


@dataclass(slots=True)
class Listen:
    at: int  # unix seconds
    artist: str
    album: str
    artists: list[tuple[str | None, str]]  # (mbid, name) of each credited artist


@dataclass
class PlayIndex:
    artists_by_mbid: dict[str, tuple[int, int]] = field(default_factory=dict)  # mbid -> (listens, rank)
    artists_by_name: dict[str, tuple[int, int]] = field(default_factory=dict)
    albums_by_mbid: dict[str, tuple[int, int]] = field(default_factory=dict)
    albums_by_name: dict[tuple[str, str], tuple[int, int]] = field(default_factory=dict)
    total_artists: int | None = None
    artists_complete: bool = False  # every artist ever played is in the index -> "not found" means 0
    albums_complete: bool = False
    built_at: float = 0.0


def _listen(row: dict) -> Listen:
    meta = row.get("track_metadata") or {}
    mapped = meta.get("mbid_mapping") or {}
    artist = meta.get("artist_name") or ""
    credited = [(a.get("artist_mbid"), a.get("artist_credit_name") or "") for a in mapped.get("artists") or []]
    return Listen(int(row.get("listened_at") or 0), artist, meta.get("release_name") or "", credited or [(None, artist)])


def without(data: dict, listens: list[Listen], is_book: Callable[[str | None, str | None], bool], *,
            start: datetime | None, bucket: Callable[[int], str]) -> tuple[dict, Counter[str]]:
    """An overview without the audiobooks, and how many of their listens fall into each bucket of the
    activity. `listens` reach back over the range before, too; `start` is where the shown range begins."""
    until = data["last_updated"] or math.inf  # what came later is not in the numbers yet
    begin = start.timestamp() if start else 0
    buckets: Counter[str] = Counter()
    gone: Counter[tuple[str | None, str]] = Counter()
    kept: set[tuple[str | None, str]] = set()
    for x in listens:
        if x.at > until:
            continue
        book = is_book(x.artist, x.album)
        if book:
            buckets[bucket(x.at)] += 1
        if x.at >= begin:
            for mbid, name in x.artists:
                key = (mbid, "" if mbid else _plain(name))
                if book:
                    gone[key] += 1
                else:
                    kept.add(key)
    artists = []
    for a in data["artists"]:
        n = int(a["listen_count"] or 0) - (gone[(a["mbid"], "")] if a["mbid"] else 0) - gone[(None, _plain(a["name"]))]
        if n > 0:
            artists.append({**a, "listen_count": n})
    artists.sort(key=lambda a: -a["listen_count"])
    total = data["total_artists"]
    return {
        **data, "artists": artists,
        "albums": [r for r in data["albums"] if not is_book(r["artist_credit"], r["title"])],
        "tracks": [t for t in data["tracks"] if not is_book(t["artist"], t["album"])],
        "total_artists": max(0, total - len(gone.keys() - kept)) if total is not None else None,
    }, buckets


def current(data: dict, start: datetime | None) -> dict:
    """The overview without lists that ListenBrainz still has from the week, month or year before."""
    old = [k for k, to in data["counted_to"].items() if start and to and to <= start.timestamp()]
    return {**data, **{k: [] for k in old}, **({"total_artists": None} if "artists" in old else {})}


def _rank_entries(rows: list[dict]) -> list[tuple[dict, tuple[int, int]]]:
    return [(row, (int(row.get("listen_count") or 0), rank)) for rank, row in enumerate(rows, start=1)]


def _plain(name: str | None) -> str:
    """Case, accents, spaces and punctuation aside; unlike matching.normalize it keeps "(Deluxe Edition)"."""
    text = unicodedata.normalize("NFKD", name or "").casefold().replace("&", " and ")
    return re.sub(r"[\W_]+", "", "".join(c for c in text if not unicodedata.combining(c))) or (name or "")


def merge_same(rows: list[dict], names: tuple[str, ...], id_: Callable[[dict], str | None]) -> list[dict]:
    """ListenBrainz lists plays it could match with MusicBrainz apart from those it could not: one artist,
    once with an id and once without. Adds such rows up and sorts again. Two different ids under one
    name are different artists or albums: then nothing is merged."""
    groups: dict[tuple[str, ...], list[dict]] = {}
    for row in rows:
        groups.setdefault(tuple(_plain(row.get(n)) for n in names), []).append(row)
    out: list[dict] = []
    for same in groups.values():
        if len(same) == 1 or len({i for r in same if (i := id_(r))}) > 1:
            out += same
        else:
            main = next((r for r in same if id_(r)), same[0])
            out.append({**main, "listen_count": sum(int(r.get("listen_count") or 0) for r in same)})
    return sorted(out, key=lambda r: -int(r.get("listen_count") or 0))


class UserStatsService:
    def __init__(self, http: ProviderHttp, user: str | None) -> None:
        self.http = http
        self.user = (user or "").strip() or None
        self._cache: dict[str, tuple[float, dict]] = {}
        self._listens: tuple[float, int, list[Listen]] | None = None  # (read at, back to, newest first)
        self._listens_lock = asyncio.Lock()
        self._index: PlayIndex | None = None
        self._index_task: asyncio.Task | None = None

    @property
    def configured(self) -> bool:
        return self.user is not None

    @property
    def profile_url(self) -> str | None:
        return f"https://listenbrainz.org/user/{quote(self.user)}/" if self.user else None

    # ------------------------------------------------------------------ http

    async def _get(self, path: str, **params) -> dict | None:
        """payload of an API call; None for 204 (ListenBrainz has no statistics for that range yet)."""
        resp = await self.http.get(PROVIDER, f"{API}{path}", params=params, min_interval_s=INTERVAL_S)
        if resp.status_code == 204:
            return None
        if resp.status_code == 404:
            raise UserNotFoundError(PROVIDER, f"ListenBrainz user {self.user!r} not found")
        if resp.is_error:
            raise ProviderError(PROVIDER, f"HTTP {resp.status_code} for {path}")
        try:
            return resp.json().get("payload")
        except ValueError as exc:
            raise ProviderError(PROVIDER, f"non-JSON response for {path}") from exc


    # ---------------------------------------------------------------- ranges

    async def overview(self, range_: str) -> dict:
        """Listening activity, top artists/albums/tracks and listen totals for one range (cached).
        The lists come longer than the page shows them, so that audiobooks can be taken out first."""
        cached = self._cache.get(range_)
        if cached and time.monotonic() - cached[0] < TTL_S:
            return cached[1]
        user = quote(self.user, safe="")
        count = await self._get(f"/user/{user}/listen-count")
        act = await self._get(f"/stats/user/{user}/listening-activity", range=range_)
        artists = await self._get(f"/stats/user/{user}/artists", range=range_, count=FETCH)
        albums = await self._get(f"/stats/user/{user}/release-groups", range=range_, count=FETCH)
        tracks = await self._get(f"/stats/user/{user}/recordings", range=range_, count=FETCH)
        data = {
            "listen_count": (count or {}).get("count"),
            "activity": (act or {}).get("listening_activity") or [],
            "artists": merge_same([
                {"name": a.get("artist_name"), "mbid": (a.get("artist_mbid") or None), "listen_count": a.get("listen_count")}
                for a in (artists or {}).get("artists", [])
            ], ("name",), lambda a: a["mbid"]),
            "albums": merge_same([
                {"title": r.get("release_group_name"), "artist_credit": r.get("artist_name"),
                 "release_group_mbid": r.get("release_group_mbid") or None,
                 "artist_mbids": r.get("artist_mbids") or [], "listen_count": r.get("listen_count")}
                for r in (albums or {}).get("release_groups", [])
            ], ("artist_credit", "title"), lambda r: r["release_group_mbid"]),
            "tracks": merge_same([
                {"title": t.get("track_name"), "artist": t.get("artist_name"), "album": t.get("release_name"),
                 "artist_mbids": t.get("artist_mbids") or [], "listen_count": t.get("listen_count"),
                 "release_mbid": t.get("caa_release_mbid") or t.get("release_mbid") or None}
                for t in (tracks or {}).get("recordings", [])
            ], ("artist", "title", "album"), lambda t: t["release_mbid"]),
            "total_artists": (artists or {}).get("total_artist_count"),
            # up to when each list was counted: on the first days of a week or month it may still be the one before
            "counted_to": {k: (v or {}).get("to_ts") for k, v in (("artists", artists), ("albums", albums), ("tracks", tracks))},
            "last_updated": (act or artists or albums or {}).get("last_updated"),
        }
        self._cache[range_] = (time.monotonic(), data)
        return data

    async def listens(self, since: datetime | None) -> list[Listen]:
        """The single listens back to `since` (None: all), newest first. Read once for all ranges."""
        start = int(since.timestamp()) if since else 0
        async with self._listens_lock:
            if self._listens and time.monotonic() - self._listens[0] < TTL_S and self._listens[1] <= start:
                return [x for x in self._listens[2] if x.at >= start]
            user = quote(self.user, safe="")
            out: list[Listen] = []
            before: dict[str, int] = {}
            for _ in range(LISTENS_MAX_PAGES):
                rows = ((await self._get(f"/user/{user}/listens", count=LISTENS_PAGE, **before)) or {}).get("listens") or []
                out.extend(x for x in map(_listen, rows) if x.at >= start)
                if not rows:
                    break
                oldest = min(int(r.get("listened_at") or 0) for r in rows)
                if oldest < start or before.get("max_ts") == oldest:
                    break
                before = {"max_ts": oldest}
            self._listens = (time.monotonic(), start, out)
            return out

    # ----------------------------------------------------- all-time play index

    async def _all(self, kind: str, key: str) -> tuple[list[dict], int | None]:
        user = quote(self.user, safe="")
        rows: list[dict] = []
        total = None
        while len(rows) < ALL_TIME_LIMIT:
            payload = await self._get(f"/stats/user/{user}/{kind}", range="all_time", count=PAGE, offset=len(rows))
            page = (payload or {}).get(key, [])
            total = (payload or {}).get(f"total_{key[:-1]}_count", total)
            rows += page
            if len(page) < PAGE:
                break
        return rows, total

    async def build_index(self) -> PlayIndex:
        artists, total_artists = await self._all("artists", "artists")
        albums, total_albums = await self._all("release-groups", "release_groups")
        index = PlayIndex(
            total_artists=total_artists, built_at=time.monotonic(),
            artists_complete=total_artists is not None and len(artists) >= total_artists,
            albums_complete=total_albums is not None and len(albums) >= total_albums,
        )
        for row, value in _rank_entries(artists):
            if row.get("artist_mbid"):
                index.artists_by_mbid.setdefault(row["artist_mbid"], value)
            index.artists_by_name.setdefault(normalize(row.get("artist_name") or ""), value)
        for row, value in _rank_entries(albums):
            if row.get("release_group_mbid"):
                index.albums_by_mbid.setdefault(row["release_group_mbid"], value)
            key = (normalize(row.get("release_group_name") or ""), normalize(row.get("artist_name") or ""))
            index.albums_by_name.setdefault(key, value)
        self._index = index
        log.info("listenbrainz play index for %s: %d artists, %d albums", self.user, len(artists), len(albums))
        return index

    def _current_index(self) -> PlayIndex | None:
        """The index if there is one; (re)builds it in the background when missing or stale."""
        if not self.configured:
            return None
        stale = self._index is None or time.monotonic() - self._index.built_at > TTL_S
        if stale and (self._index_task is None or self._index_task.done()):
            self._index_task = asyncio.create_task(self._build_quietly())
        return self._index

    async def _build_quietly(self) -> None:
        try:
            await self.build_index()
        except ProviderError as exc:
            log.info("listenbrainz play index failed: %r", exc)

    def artist_listens(self, mbid: str | None, name: str) -> dict | None:
        index = self._current_index()
        if index is None:
            return None
        value = (index.artists_by_mbid.get(mbid) if mbid else None) or index.artists_by_name.get(normalize(name))
        if value is None:
            return {"count": 0, "rank": None, "of": index.total_artists} if index.artists_complete else None
        return {"count": value[0], "rank": value[1], "of": index.total_artists}

    def album_listens(self, rg_mbid: str | None, title: str, artist: str) -> dict | None:
        index = self._current_index()
        if index is None:
            return None
        value = (index.albums_by_mbid.get(rg_mbid) if rg_mbid else None) or index.albums_by_name.get(
            (normalize(title), normalize(artist))
        )
        if value is None:
            return {"count": 0, "rank": None} if index.albums_complete else None
        return {"count": value[0], "rank": value[1]}
