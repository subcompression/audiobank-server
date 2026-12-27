"""Concerts found in the programmes of the venues around you – no artist has to be followed anywhere.

Only your place and a radius are needed. OpenStreetMap gives the venues with a website (plus a few clubs
it lacks, app/seeds/venues.json), each venue's own website its programme, and every show's title is
compared with the artists in your library (show_titles.py). Missing clubs can be added by the address of
their programme page; venues can be switched off.

Everything runs slowly in the background and is kept in DATA_DIR/venues.json: the list of venues is
asked for every LIST_DAYS, a venue with a readable programme every READ_DAYS, the others every
RETRY_DAYS (many are event halls or theatres without concerts). Sites that refuse robots are left alone.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import time
from concurrent.futures.process import BrokenProcessPool
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
from sqlalchemy import select

from app.config import Settings
from app.db.models import Artist
from app.providers.base import BlockedByRobotsError, BotCheckError, ProviderError, RateLimitedError
from app.providers.http import ProviderHttp
from app.providers.matching import normalize
from app.providers.venue_pages import (
    Programme,
    calendar_feed,
    fetch_page,
    find_venues,
    parse_feed,
    parse_programme,
    programme_links,
    public_page,
    site_host,
)
from app.services.aside import Aside
from app.services.show_titles import ArtistIndex

if TYPE_CHECKING:
    from app.services.concerts import ConcertService

log = logging.getLogger(__name__)

LIST_DAYS = 30
READ_DAYS = 2
RETRY_DAYS = 30
CYCLE_S = 3600
START_DELAY_S = 60
FEED_PAGES = 6
RETRY_S = 5
WORKERS = 10  # different websites at the same time; each one gets a request every SCRAPER_MIN_INTERVAL_S
SAVE_EVERY = 25
MIN_SHOWS = 3  # fewer dates than this on a page: rather a news item than a programme
MAX_OWN = 50
SEEDS = Path(__file__).parent.parent / "seeds" / "venues.json"

NOT_ALLOWED = "Diese Seite möchte nicht automatisch gelesen werden."
NOT_REACHED = "Die Seite war nicht erreichbar."
NOTHING_FOUND = "Auf dieser Seite sind keine Termine zu erkennen."


def _seeds() -> list[dict]:
    try:
        return json.loads(SEEDS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.warning("venues: %s is missing", SEEDS)
        return []


def _key(prefix: str, url: str) -> str:
    return prefix + hashlib.sha1(url.encode()).hexdigest()[:12]


def _passing(exc: ProviderError) -> bool:
    """No answer this time (timeout, broken connection, server error), as opposed to a page that isn't there."""
    return isinstance(exc, RateLimitedError) or isinstance(exc.__cause__, httpx.HTTPError)


class VenueSearch:
    def __init__(self, concerts: ConcertService, http: ProviderHttp, settings: Settings) -> None:
        self.concerts = concerts  # place, radius, geocoding and the database session live there
        self.http = http
        self.settings = settings
        self.interval_s = settings.scraper_min_interval_s
        self.path = Path(settings.data_dir) / "venues.json"
        self.state = self._load()
        self.phase = "idle"  # idle | list | venues
        self._aside = Aside()
        self._wake = asyncio.Event()
        self._generation = 0  # goes up when place or radius change: a running search starts over

    # -------------------------------------------------------------- storage

    def _load(self) -> dict:
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        for key, empty in (("venues", {}), ("own", {}), ("off", []), ("hits", [])):
            state.setdefault(key, empty)
        return state

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    @property
    def active(self) -> bool:
        return bool(self.settings.scrapers_enabled and self.concerts.city and self.concerts.search_venues)

    @property
    def hits(self) -> list[dict]:
        return self.state["hits"] if self.active else []

    def restart(self) -> None:
        self._generation += 1
        self._wake.set()

    def _distance(self, venue: dict) -> float | None:
        return self.concerts.distance(venue.get("lat"), venue.get("lon"))

    def _in_radius(self, venue: dict) -> bool:
        d = self._distance(venue)
        return d is not None and d <= self.concerts.radius_km

    # --------------------------------------------------------------- venues

    def _area(self) -> list:
        geo = self.concerts.geo
        return [round(geo["lat"], 3), round(geo["lon"], 3), self.concerts.radius_km]

    async def _list_venues(self) -> None:
        """Which venues there are; programmes read so far are kept."""
        listed = [{"name": v.name, "city": v.city, "lat": v.lat, "lon": v.lon, "site": v.site}
                  for v in await find_venues(self.http, self.settings.overpass_url, *self._area())]
        hosts = {site_host(v["site"]) for v in listed}
        listed += [v for v in _seeds() if site_host(v["site"]) not in hosts and self._in_radius(v)]
        old = self.state["venues"]
        self.state["venues"] = {key: {**old.get(key, {}), **v} for v in listed for key in [_key("osm-", v["site"])]}
        self.state["area"], self.state["listed"] = self._area(), time.time()
        log.info("venues: %d with a website within %d km", len(listed), self.concerts.radius_km)

    async def _parse(self, html: str, url: str) -> Programme:
        if "/wp-json/" in url:
            shows, following = parse_feed(html)
            for _ in range(FEED_PAGES - 1):
                if not following or site_host(following) != site_host(url):
                    break
                more, following = parse_feed((await fetch_page(self.http, following, self.interval_s))[1])
                shows += more
            return Programme(shows=shows)
        return await self._aside.run(parse_programme, html, url)

    async def _fetch_twice(self, url: str) -> tuple[str, str]:
        try:
            return await fetch_page(self.http, url, self.interval_s)
        except ProviderError as exc:
            if not _passing(exc) or isinstance(exc, RateLimitedError):
                raise
            await asyncio.sleep(RETRY_S)
            return await fetch_page(self.http, url, self.interval_s)

    async def _read(self, venue: dict) -> None:
        """Read a venue's programme: the page that worked last time, else look for it from the start page."""
        best: tuple[str, Programme] | None = None
        silent = False  # a page that should have been compared did not answer
        name = None
        try:
            if venue.get("page") and not venue.get("unsure"):
                try:
                    url, html = await fetch_page(self.http, venue["page"], self.interval_s)
                    programme = await self._parse(html, url)
                    name = programme.name
                    if len(programme.shows) >= MIN_SHOWS:
                        best = venue["page"], programme
                except ProviderError as exc:
                    silent = _passing(exc)
            if best is None:
                url, html = await fetch_page(self.http, venue["site"], self.interval_s)
                programme = await self._parse(html, url)
                best, name = (url, programme), programme.name
                links = await self._aside.run(programme_links, html, url)
                feed = calendar_feed(html, url)
                for link in [feed, *links] if feed else links:
                    try:
                        page_url, html = await self._fetch_twice(link)
                        programme = await self._parse(html, page_url)
                    except BotCheckError:
                        if link == feed:  # only the data is closed, not the website
                            continue
                        raise
                    except ProviderError as exc:
                        silent = silent or _passing(exc)
                        continue
                    if len({s.date for s in programme.shows}) > len({s.date for s in best[1].shows}):
                        best = page_url, programme
                        if link == feed:
                            break
        except (BlockedByRobotsError, BotCheckError):
            venue.update(error=NOT_ALLOWED, shows=[])
            return
        except (ProviderError, BrokenProcessPool) as exc:
            log.info("venues: %s: %s", venue["site"], exc)
            venue["error"] = NOT_REACHED  # what was read before stays
            return
        venue["unsure"] = silent  # then the best page is looked for again next time
        today = date.today().isoformat()
        known = {s["date"] for s in venue.get("shows") or [] if s["date"] >= today}
        if silent and len(known) > len({s.date for s in best[1].shows}):
            venue["error"] = None
            return  # what was read before says more
        venue["shows"] = [{"title": s.title, "date": s.date, "time": s.time, "url": s.url} for s in best[1].shows]
        venue["page"] = best[0] if len(best[1].shows) >= MIN_SHOWS else None
        venue["error"] = None if venue["shows"] else NOTHING_FOUND
        venue["title"] = name or venue.get("title")

    def _due(self, key: str, venue: dict, now: float) -> bool:
        if key in self.state["off"]:
            return False
        days = READ_DAYS if venue.get("page") or key in self.state["own"] else RETRY_DAYS
        if venue.get("error") == NOT_REACHED or venue.get("unsure"):
            days = READ_DAYS
        return now - venue.get("read", 0) >= days * 86400

    # --------------------------------------------------------------- shows

    async def _index(self) -> ArtistIndex:
        async with self.concerts.sm() as session:
            rows = (await session.execute(
                select(Artist.id, Artist.name).where(Artist.in_library.is_(True)).order_by(Artist.id))).all()
        return ArtistIndex((r[0], r[1]) for r in rows)

    async def match(self) -> list[dict]:
        """Compare every known show with the library; only sure matches count, each artist once per evening."""
        index = await self._index()
        programmes = [(k, dict(v)) for k, v in (self.state["own"] | self.state["venues"]).items()
                      if v.get("shows") and k not in self.state["off"] and (k in self.state["own"] or self._in_radius(v))]
        self.state["hits"] = await asyncio.to_thread(self._compare, index, programmes)
        return self.state["hits"]

    @staticmethod
    def _compare(index: ArtistIndex, programmes: list[tuple[str, dict]]) -> list[dict]:
        today = date.today().isoformat()
        hits: dict[tuple, dict] = {}
        for key, venue in programmes:
            for show in venue["shows"]:
                if show["date"] < today:
                    continue
                for m in index.find(show["title"]):
                    seen = hits.get((key, m.artist_id, show["date"]))
                    if not m.sure or (seen and len(seen["title"] or "") <= len(show["title"])):
                        continue
                    hits[key, m.artist_id, show["date"]] = {
                        "artist": m.artist, "artist_id": m.artist_id, "date": show["date"], "time": show["time"],
                        "venue": venue.get("name"), "city": venue.get("city"),
                        "country": "DE" if site_host(venue["site"]).endswith(".de") else None,
                        "lat": venue.get("lat"), "lon": venue.get("lon"), "url": show["url"] or venue["site"],
                        "source": "venue",
                        "title": show["title"] if normalize(show["title"]) != normalize(m.artist) else None}
        return list(hits.values())

    # ----------------------------------------------------------------- run

    async def refresh(self) -> bool:
        """One round: list of venues, then the programmes that are due. False: place changed meanwhile."""
        generation = self._generation
        await self.concerts.ensure_geo()
        if not self.active or self.concerts.geo is None:
            return True
        now = time.time()
        try:
            if self.state.get("area") != self._area() or now - self.state.get("listed", 0) >= LIST_DAYS * 86400:
                self.phase = "list"
                try:
                    await self._list_venues()
                    self.state.pop("problem", None)
                except ProviderError as exc:
                    log.warning("venues: OpenStreetMap: %s", exc)
                    self.state["problem"] = "list"
            self.phase = "venues"
            everything = self.state["own"] | self.state["venues"]
            due = [v for k, v in everything.items() if self._due(k, v, now)]
            due.sort(key=lambda v: self._distance(v) or 0)
            done = failed = 0

            async def worker() -> None:
                nonlocal done, failed
                while due and generation == self._generation:
                    venue = due.pop(0)
                    try:  # one odd page must not end the round
                        await self._read(venue)
                    except Exception:
                        log.exception("venues: %s", venue.get("site"))
                        venue["error"] = NOT_REACHED
                    venue["read"] = time.time()  # only now: a restart in the middle reads it again
                    done += 1
                    failed += venue.get("error") == NOT_REACHED
                    if done % SAVE_EVERY == 0:  # first results appear while the rest is still being read
                        with contextlib.suppress(Exception):
                            await self.match()
                        self._save()

            await asyncio.gather(*(worker() for _ in range(WORKERS)))
            if generation != self._generation:
                return False
            await self.match()
            self._tidy()
            if done > 5 and failed == done:  # nothing could be read: that is not "no concerts"
                self.state["problem"] = "offline"
                for venue in everything.values():
                    if venue.get("error") == NOT_REACHED:
                        venue["read"] = 0
            elif done:
                if self.state.get("problem") == "offline":
                    self.state.pop("problem")
                self.state["updated"] = time.time()
                log.info("venues: read %d (%d unreachable), %d concerts of your artists", done, failed, len(self.state["hits"]))
        finally:
            self.phase = "idle"
            self._aside.close()
            self._save()
        return True

    def _tidy(self) -> None:
        today = date.today().isoformat()
        for venue in (*self.state["venues"].values(), *self.state["own"].values()):
            venue["shows"] = [s for s in venue.get("shows") or [] if s["date"] >= today]

    async def run_loop(self) -> None:
        await asyncio.sleep(START_DELAY_S)
        while True:
            self._wake.clear()
            done = True
            try:
                done = await self.refresh()
            except Exception:
                log.exception("venues: refresh failed")
            if done:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), CYCLE_S)

    # ------------------------------------------------------------ settings

    async def set_enabled(self, key: str, enabled: bool) -> bool:
        if key not in self.state["venues"] and key not in self.state["own"]:
            return False
        off = [k for k in self.state["off"] if k != key]
        self.state["off"] = off if enabled else [*off, key]
        await self.match()
        self._save()
        if enabled:
            self._wake.set()
        return True

    async def add(self, url: str, name: str | None, city: str | None) -> dict:
        """Add a club by its programme page and read it at once. ValueError carries a message for the user."""
        site = public_page(url)
        if site is None:
            raise ValueError("Das ist keine gültige Internetadresse.")
        if len(self.state["own"]) >= MAX_OWN:
            raise ValueError(f"Mehr als {MAX_OWN} eigene Häuser sind nicht vorgesehen.")
        geo = self.concerts.geo or {}
        place = (city or "").strip() or self.concerts.city
        spot = (geo.get("lat"), geo.get("lon"))
        if place and place != self.concerts.city:
            spot = await self.concerts.locate(place) or (None, None)
        own = {"site": site, "page": site, "city": place, "lat": spot[0], "lon": spot[1]}
        await self._read(own)
        if self.phase == "idle":
            self._aside.close()
        own["read"] = time.time()
        own["name"] = (name or "").strip() or own.get("title") or site_host(site)
        key = _key("own-", site)
        self.state["own"][key] = own
        await self.match()
        self._save()
        return self._entry(key, own)

    async def remove(self, key: str) -> bool:
        if self.state["own"].pop(key, None) is None:
            return False
        self.state["off"] = [k for k in self.state["off"] if k != key]
        await self.match()
        self._save()
        return True

    def _entry(self, key: str, venue: dict) -> dict:
        d = self._distance(venue)
        return {"id": key, "name": venue.get("name"), "city": venue.get("city"), "own": key in self.state["own"],
                "distance_km": None if d is None else round(d), "enabled": key not in self.state["off"],
                "days": len({s["date"] for s in venue.get("shows") or []}),
                "url": venue["site"] if "/wp-json/" in (venue.get("page") or "") else venue.get("page") or venue["site"],
                "error": venue.get("error")}

    def view(self) -> dict:
        """Venues whose programme can be read (or that were switched off); the rest only as a number."""
        near = {k: v for k, v in self.state["venues"].items() if self._in_radius(v)}
        venues = [self._entry(k, v) for k, v in near.items() if v.get("page") or k in self.state["off"]]
        venues.sort(key=lambda v: (v["distance_km"] or 0, (v["name"] or "").casefold()))
        return {
            "active": self.active,
            "phase": self.phase,
            "known": len(near),
            "read": sum(1 for v in near.values() if v.get("read")),
            "found": len(self.hits),
            "updated": self.state.get("updated"),
            "problem": self.state.get("problem"),
            "venues": [self._entry(k, v) for k, v in self.state["own"].items()] + venues,
        }
