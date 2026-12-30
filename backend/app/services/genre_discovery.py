"""Artists of a genre that are not in the library ("Neu für dich" on the genre page).

Asking ListenBrainz takes a dozen requests, so the search runs in the background and its interim results
can be read at once: first what the own database knows, then every batch as it arrives. A finished search is
kept in DATA_DIR/genre_discover.json. After a week it is still shown at once and renewed behind the scenes.
The genres most common in the library are looked up ahead of time.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import func, select

from app.api.home import genres_for_you, name_key, popularity_weight
from app.db.models import Artist, ArtistSimilar, ArtistTag
from app.providers import Providers
from app.providers.base import ProviderError
from app.providers.listenbrainz import METADATA_BATCH

log = logging.getLogger(__name__)

LIMIT = 60
NEIGHBOURS = 120  # artists similar to yours in this genre whose tags are checked
TTL_S = 7 * 24 * 3600
MAX_TAGS_KEPT = 400
FAILED_FOR_S = 5  # a failed search is reported to those waiting for it, then tried again
VARIOUS_ARTISTS = "89ad4ac3-39f7-470e-963a-56509c546377"

AHEAD_FOR_YOU = 24
AHEAD_COMMON = 30
AHEAD_START_S = 180.0
AHEAD_PAUSE_S = 30.0
AHEAD_ROUND_S = 6 * 3600.0


class Search:
    """One running (or just failed) search."""

    def __init__(self) -> None:
        self.found: dict[str, dict] = {}  # mbid -> name, mbid, share
        self.near: dict[str, dict] = {}  # mbid -> name, score, links
        self.listeners: dict[str, tuple[int | None, int | None]] = {}
        self.started = asyncio.Event()  # what the database knows is in
        self.failed = False
        self.ended: float | None = None
        self.task: asyncio.Task | None = None

    def ranked(self) -> list[dict]:
        """By how strongly the genre applies, how many people listen and how close they are to your artists."""
        top = max((n["score"] for n in self.near.values()), default=0) or 1.0

        def rank(a: dict) -> float:
            users = (self.listeners.get(a["mbid"]) or (None, None))[0] or 0
            closeness = self.near[a["mbid"]]["score"] / top if a["mbid"] in self.near else 0.0
            heard = math.log1p(users) * math.sqrt(popularity_weight(users)) if self.listeners else 1.0
            return (0.3 + 0.7 * a["share"]) * heard * (1 + closeness)

        out = []
        for a in sorted(self.found.values(), key=lambda a: (-rank(a), a["name"].lower()))[:LIMIT]:
            links = self.near[a["mbid"]]["links"] if a["mbid"] in self.near else []
            out.append({"name": a["name"], "mbid": a["mbid"], "like": max(links)[1] if links else None})
        return out


class GenreDiscovery:
    def __init__(self, sessionmaker, providers: Callable[[], Providers], data_dir: str) -> None:
        self.sm = sessionmaker
        self.providers = providers
        self.path = Path(data_dir) / "genre_discover.json"
        self.kept: dict[str, dict] = self._load()  # tag -> {"fetched", "artists"}
        self.running: dict[str, Search] = {}

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _keep(self, tag: str, artists: list[dict]) -> None:
        self.kept[tag] = {"fetched": time.time(), "artists": artists}
        for old in sorted(self.kept, key=lambda t: self.kept[t]["fetched"])[:-MAX_TAGS_KEPT]:
            del self.kept[old]
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.kept, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.warning("genre results not saved: %r", exc)

    def _fresh(self, tag: str) -> bool:
        return tag in self.kept and time.time() - self.kept[tag]["fetched"] < TTL_S

    async def _is_new(self, session) -> Callable[[str, str | None], bool]:
        library = (await session.execute(
            select(Artist.name, Artist.mbid).where(Artist.in_library.is_(True)))).all()
        names, mbids = {name_key(n) for n, _ in library}, {m for _, m in library if m}
        return lambda name, mbid: mbid != VARIOUS_ARTISTS and mbid not in mbids and name_key(name) not in names

    # ------------------------------------------------------------ reading

    async def view(self, tag: str) -> dict:
        """What is known right now. `searching`: more is on its way, ask again."""
        search = self.running.get(tag)
        if tag in self.kept:
            if not self._fresh(tag):
                self._start(tag)
            artists, searching, complete = self.kept[tag]["artists"], False, True
        else:
            search = self._start(tag)
            await search.started.wait()
            searching = search.ended is None
            if tag in self.kept:  # finished in the meantime
                artists, complete = self.kept[tag]["artists"], True
            else:
                artists, complete = search.ranked(), False
        async with self.sm() as session:
            is_new = await self._is_new(session)
        return {"tag": tag, "complete": complete, "searching": searching,
                "artists": [a for a in artists if is_new(a["name"], a["mbid"])]}

    # ---------------------------------------------------------- searching

    def _start(self, tag: str) -> Search:
        search = self.running.get(tag)
        if search and (search.ended is None or time.monotonic() - search.ended < FAILED_FOR_S):
            return search
        search = self.running[tag] = Search()
        search.task = asyncio.create_task(self._run(tag, search), name=f"genre {tag}")
        return search

    async def _run(self, tag: str, search: Search) -> None:
        try:
            await self._search(tag, search)
        except asyncio.CancelledError:
            search.failed = True
            raise
        except Exception:
            log.exception("genre search for %s failed", tag)
            search.failed = True
        finally:
            search.ended = time.monotonic()
            if not search.failed:
                self._keep(tag, search.ranked())
                self.running.pop(tag, None)
            search.started.set()

    async def _search(self, tag: str, search: Search) -> None:
        has_tag = select(ArtistTag.artist_id).where(func.lower(ArtistTag.tag) == tag)
        async with self.sm() as session:
            is_new = await self._is_new(session)
            links = (await session.execute(
                select(ArtistSimilar.similar_name, ArtistSimilar.similar_mbid, ArtistSimilar.match, Artist.name)
                .join(Artist, Artist.id == ArtistSimilar.artist_id)
                .where(Artist.in_library.is_(True), ArtistSimilar.similar_mbid.is_not(None), Artist.id.in_(has_tag))
            )).all()
            known = (await session.execute(
                select(Artist.name, Artist.mbid, ArtistTag.tag, ArtistTag.weight)
                .join(ArtistTag, ArtistTag.artist_id == Artist.id)
                .where(Artist.in_library.is_(False), Artist.mbid.is_not(None), Artist.id.in_(has_tag))
            )).all()
        for name, mbid, match, source in links:
            if is_new(name, mbid):
                n = search.near.setdefault(mbid, {"name": name, "score": 0.0, "links": []})
                n["score"] += match or 0
                n["links"].append((match or 0, source))
        strongest: dict[str, int] = {}
        for _, mbid, _, weight in known:
            strongest[mbid] = max(strongest.get(mbid, 1), weight or 1)
        for name, mbid, other, weight in known:
            if other.lower() == tag and is_new(name, mbid):
                search.found[mbid] = {"name": name, "mbid": mbid, "share": (weight or 1) / strongest[mbid]}
        search.started.set()

        context = self.providers().context
        if not hasattr(context, "artists_with_tag"):
            search.failed = True
            return

        async def check(mbids: list[str]) -> None:
            async def batch(ids: list[str]) -> None:
                for a in await context.artists_with_tag(tag, ids):
                    if is_new(a["name"], a["mbid"]):
                        search.found[a["mbid"]] = a

            await self._all(search, tag, *(
                batch(mbids[i:i + METADATA_BATCH]) for i in range(0, len(mbids), METADATA_BATCH)))

        async def wider() -> None:
            await check([m for m in await context.tag_radio_artists(tag)
                         if m not in search.near and m not in search.found])

        closest = sorted(search.near, key=lambda m: -search.near[m]["score"])[:NEIGHBOURS]
        await self._all(search, tag, check([m for m in closest if m not in search.found]), wider())
        if search.found:
            async def popularity() -> None:
                search.listeners = await context.cached_popularity(list(search.found))

            await self._all(search, tag, popularity())

    @staticmethod
    async def _all(search: Search, tag: str, *jobs) -> None:
        """Run together; what one source does not answer is missing, the rest still counts."""
        for result in await asyncio.gather(*jobs, return_exceptions=True):
            if isinstance(result, ProviderError):
                log.info("genre search for %s: %r", tag, result)
                search.failed = True
            elif isinstance(result, BaseException):
                raise result

    # -------------------------------------------------------- ahead of time

    async def _likely(self) -> list[str]:
        """The genres most likely to be opened: those on the home page and the most common ones."""
        async with self.sm() as session:
            yours = [g["tag"] for g in await genres_for_you(session, AHEAD_FOR_YOU)]
            tag = func.lower(ArtistTag.tag)
            common = (await session.scalars(
                select(tag).join(Artist, Artist.id == ArtistTag.artist_id).where(Artist.in_library.is_(True))
                .group_by(tag).order_by(func.count(func.distinct(Artist.id)).desc(), tag).limit(AHEAD_COMMON)
            )).all()
        return list(dict.fromkeys([*yours, *common]))

    async def look_ahead(self, pause_s: float = AHEAD_PAUSE_S) -> int:
        """Search the likely genres that are missing or old, one after the other. Returns how many."""
        done = 0
        for tag in await self._likely():
            if self._fresh(tag):
                continue
            if (task := self._start(tag).task) is not None:
                await asyncio.wait({task})
            done += 1
            await asyncio.sleep(pause_s)
        return done

    async def run_loop(self) -> None:
        await asyncio.sleep(AHEAD_START_S)
        while True:
            try:
                await self.look_ahead()
            except Exception:
                log.exception("looking up genres ahead of time failed")
            await asyncio.sleep(AHEAD_ROUND_S)

    async def aclose(self) -> None:
        tasks = [s.task for s in self.running.values() if s.task and not s.task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
