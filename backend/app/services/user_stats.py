"""Your own listening statistics from ListenBrainz (LISTENBRAINZ_USER in .env).

Statistics of a ListenBrainz user are public: no token, no password. A Last.fm history
gets there through ListenBrainz' own importer (listenbrainz.org → Settings → Import).

Everything is counted here from the single listens (`listens`, `count_up`): ListenBrainz' own statistics are a
day old and at times missing altogether. They (`overview`) only step in when the listens cannot be read, or
are too many. Kept in memory:
- the listens, topped up with the newest ones when asked for;
- all-time play counts per artist and album, so artist and album pages can say "you listened 312 times".
  That index is built in the background; pages never wait for it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
import unicodedata
from collections import Counter
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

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
FRESH_S = 120  # listens younger than this are not asked for again
INDEX_TTL_S = 1800
REREAD_S = 24 * 3600
PAGE_INTERVAL_S = 1.5  # many long pages in a row, and ListenBrainz checks for a browser instead of answering
CHECKED_PAUSE_S = 300  # then it is left alone for this long
FILE_NAME = "listens.json"
JOINED = re.compile(r"\s*(?:[,;/+&]|\b(?:feat|ft|featuring|with|and|und|x|vs)\b\.?|\bw/)\s*", re.IGNORECASE)


class UserNotFoundError(ProviderError):
    pass


class TooManyListensError(ProviderError):
    pass


@dataclass(slots=True)
class Listen:
    at: int  # unix seconds
    artist: str
    album: str
    artists: list[tuple[str | None, str]]  # (mbid, name) of each credited artist
    title: str = ""
    release_mbid: str | None = None  # the one with a cover, if known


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
    return Listen(int(row.get("listened_at") or 0), artist, meta.get("release_name") or "", credited or [(None, artist)],
                  meta.get("track_name") or "", mapped.get("caa_release_mbid") or mapped.get("release_mbid") or None)


def _most(values: Iterable[Any]) -> Any:
    return next((v for v, _ in Counter(v for v in values if v).most_common(1)), None)


def credited(artist: str | None) -> set[str]:
    """The single names in "RAYE w/ The Heritage Orchestra"."""
    return {_plain(n) for n in JOINED.split(artist or "") if n.strip()}


def _same_work(listens: Iterable[Listen], title: Callable[[Listen], tuple[str, ...]]) -> list[list[Listen]]:
    """Listens of one album or track, the most played first: of the same title, and with an artist or the release
    in common. ListenBrainz names some plays of an album by its main artist only, others with all guests."""
    works: dict[tuple[str, ...], list[tuple[set[str], list[Listen]]]] = {}
    marks: dict[tuple[str, str | None], set[str]] = {}
    for x in listens:
        key = (x.artist, x.release_mbid)
        if key not in marks:
            marks[key] = credited(x.artist) | {_plain(n) for _, n in x.artists} | ({x.release_mbid} if x.release_mbid else set())
        mine = (set(marks[key]), [x])
        apart = []
        for work in works.get(title(x), []):
            if work[0] & mine[0]:
                mine = (work[0] | mine[0], work[1] + mine[1])
            else:
                apart.append(work)
        works[title(x)] = [*apart, mine]
    return sorted((plays for same in works.values() for _, plays in same), key=len, reverse=True)


def _credit(plays: list[Listen]) -> str:
    leading = Counter(_plain(x.artists[0][1]) for x in plays)
    if len(leading) > 2 and leading.most_common(1)[0][1] * 2 < len(plays):
        return "Verschiedene Interpreten"
    return _most(x.artist for x in plays) or ""


def count_up(listens: Iterable[Listen]) -> dict:
    """Artists, albums and tracks of these listens, the most played first, in the shape of `overview`.
    Spelled differently in case, accents or punctuation is still the same."""
    listens = list(listens)
    artists: dict[str, list[tuple[str | None, str]]] = {}
    for x in listens:
        for mbid, name in x.artists:
            artists.setdefault(_plain(name), []).append((mbid, name))
    albums = _same_work((x for x in listens if x.album), lambda x: (_plain(x.album),))
    tracks = _same_work((x for x in listens if x.title), lambda x: (_plain(x.title), _plain(x.album)))
    return {
        "artists": [{"name": _most(n for _, n in plays), "mbid": _most(m for m, _ in plays), "listen_count": len(plays)}
                    for plays in sorted(artists.values(), key=len, reverse=True)],
        "total_artists": len(artists),
        "albums": [
            {"title": _most(x.album for x in plays), "artist_credit": _credit(plays), "release_group_mbid": None,
             "release_mbid": _most(x.release_mbid for x in plays), "artist_mbids": [m for m, _ in plays[0].artists if m],
             "listen_count": len(plays)} for plays in albums],
        "tracks": [
            {"title": _most(x.title for x in plays), "artist": _most(x.artist for x in plays) or "",
             "album": _most(x.album for x in plays), "artist_mbids": [m for m, _ in plays[0].artists if m],
             "release_mbid": _most(x.release_mbid for x in plays), "listen_count": len(plays)} for plays in tracks],
    }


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
    def __init__(self, http: ProviderHttp, user: str | None, data_dir: str | None = None) -> None:
        self.http = http
        self.user = (user or "").strip() or None
        self._cache: dict[str, tuple[float, dict]] = {}
        self._listens: list[Listen] = []  # newest first
        self._back_to: float | None = None  # listens since then are here (0: all there are; None: file not read yet)
        self._read_at = 0.0  # unix seconds
        self._topped_at = -math.inf
        self._file = Path(data_dir) / FILE_NAME if data_dir else None
        self._reread_task: asyncio.Task | None = None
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

    async def _get(self, path: str, interval_s: float = INTERVAL_S, /, **params) -> dict | None:
        """payload of an API call; None for 204 (ListenBrainz has no statistics for that range yet)."""
        resp = await self.http.get(PROVIDER, f"{API}{path}", params=params, min_interval_s=interval_s)
        if resp.status_code == 204:
            return None
        if resp.status_code == 404:
            raise UserNotFoundError(PROVIDER, f"ListenBrainz user {self.user!r} not found")
        if resp.is_error:
            raise ProviderError(PROVIDER, f"HTTP {resp.status_code} for {path}")
        try:
            return resp.json().get("payload")
        except ValueError as exc:
            self.http.limiter.block(urlsplit(API).netloc, CHECKED_PAUSE_S)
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
        """The single listens back to `since` (None: all), newest first.

        Read once and kept in a file; then only the newest are fetched. Once a day all are read again in the
        background, because an import can bring older ones. Raises when they cannot be read that far back; what
        was read by then is kept, and the next call goes on from there."""
        start = int(since.timestamp()) if since else 0
        async with self._listens_lock:
            if self._back_to is None:
                self._load()
            if self._back_to and self._back_to > start:
                await self._read_back(start)
            if time.monotonic() - self._topped_at > FRESH_S:
                await self._top_up()
            if time.time() - self._read_at > REREAD_S and (self._reread_task is None or self._reread_task.done()):
                self._reread_task = asyncio.create_task(self._reread(self._back_to or 0))
            return [x for x in self._listens if x.at >= start]

    def _load(self) -> None:
        self._back_to = math.inf
        try:
            data = json.loads(self._file.read_text(encoding="utf-8")) if self._file else {}
            if data.get("user") == self.user:
                self._listens = [Listen(at, artist, album, [(m, n) for m, n in artists], title, release)
                                 for at, artist, album, artists, title, release in data["listens"]]
                self._back_to, self._read_at = data["back_to"], data["read_at"]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            log.warning("the kept listens are unreadable, reading them anew: %r", exc)

    def _keep(self) -> None:
        if not self._file or not self._listens:
            return
        data = {"user": self.user, "back_to": self._back_to, "read_at": self._read_at, "listens": [
            (x.at, x.artist, x.album, x.artists, x.title, x.release_mbid) for x in self._listens]}
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            new = self._file.with_suffix(".new")
            new.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            new.replace(self._file)
        except OSError as exc:
            log.warning("the listens cannot be kept: %r", exc)

    async def _page(self, **window: int) -> list[Listen]:
        user = quote(self.user, safe="")
        rows = ((await self._get(f"/user/{user}/listens", PAGE_INTERVAL_S, count=LISTENS_PAGE, **window)) or {}).get("listens")
        return sorted(map(_listen, rows or []), key=lambda x: -x.at)

    async def _older(self, before: int | None, start: float) -> AsyncIterator[tuple[list[Listen], float]]:
        """Page by page from `before` back to `start`, each with how far back it reaches."""
        for _ in range(LISTENS_MAX_PAGES):
            page = await self._page(**({"max_ts": before} if before else {}))
            if not page:
                yield page, 0
                return
            before = page[-1].at
            yield page, before
            if before < start:
                return

    async def _read_back(self, start: float) -> None:
        if not self._listens:
            self._read_at, self._topped_at = time.time(), time.monotonic()
        try:
            async for page, reached in self._older(self._listens[-1].at if self._listens else None, start):
                self._listens += page
                self._back_to = reached
        finally:
            self._keep()
        if self._back_to > start:
            raise TooManyListensError(PROVIDER, "too many listens to count")

    async def _top_up(self) -> None:
        """What was heard since; if ListenBrainz does not answer, what is here has to do."""
        self._topped_at = time.monotonic()
        try:
            while True:
                newest = next((x.at for x in self._listens if x.at <= time.time()), 0)  # some clocks are ahead
                page = await self._page(**({"min_ts": newest} if newest else {}))
                if page:
                    self._listens = page + [x for x in self._listens if x.at <= newest]
                    self._keep()
                if len(page) < LISTENS_PAGE or not newest:
                    break
        except ProviderError as exc:
            log.info("the newest listens: %r", exc)

    async def _reread(self, back_to: float) -> None:
        now, topped = time.time(), time.monotonic()
        listens: list[Listen] = []
        reached: float = math.inf
        try:
            async for page, reached in self._older(None, back_to):
                listens += page
        except ProviderError as exc:
            log.info("reading the listens again failed: %r", exc)
        async with self._listens_lock:
            if reached <= self._back_to and listens:  # else it broke off, or more was read back meanwhile
                self._listens, self._back_to, self._topped_at = listens, reached, topped
                self._read_at = now
            else:
                self._read_at = now - REREAD_S + TTL_S
            self._keep()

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
        try:
            counted = count_up(await self.listens(None))
        except ProviderError as exc:
            log.info("listens for the play index: %r", exc)
            return await self._index_of_statistics()
        index = PlayIndex(total_artists=counted["total_artists"], built_at=time.monotonic(),
                          artists_complete=True, albums_complete=True)
        for row, value in _rank_entries(counted["artists"]):
            if row["mbid"]:
                index.artists_by_mbid.setdefault(row["mbid"], value)
            index.artists_by_name.setdefault(normalize(row["name"]), value)
        for row, value in _rank_entries(counted["albums"]):
            index.albums_by_name.setdefault((normalize(row["title"]), normalize(row["artist_credit"])), value)
        self._index = index
        return index

    async def _index_of_statistics(self) -> PlayIndex:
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
        stale = self._index is None or time.monotonic() - self._index.built_at > INDEX_TTL_S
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
