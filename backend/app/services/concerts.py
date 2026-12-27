"""Upcoming concerts of the artists you listen to, for the home page.

Which artists: the library's artists ranked by your ListenBrainz listens, then by how many of their
albums you own – the top CONCERT_ARTISTS take part. Each artist is looked up at most every
REFRESH_DAYS at MusicBrainz (and Ticketmaster / Bandsintown if there is a key), in small batches in the
background. Your Songkick calendar feed (SONGKICK_CALENDAR_URL) adds the shows of the artists you
follow there, refreshed every FEED_REFRESH_S. The programmes of the venues around you add everybody
else in your library (venue_programs.py). Everything is kept in a JSON file in DATA_DIR.

Place and radius are set in the app; CONCERTS_CITY and CONCERTS_RADIUS_KM are the starting values.

The page gets two lists: shows within the radius ("in deiner Nähe"),
then the other shows in Germany. The same show from both sources counts once.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import Album, AlbumArtist, Artist
from app.providers.base import ProviderError
from app.providers.concerts import (
    BandsintownConcerts,
    MusicBrainzConcerts,
    SongkickCalendar,
    TicketmasterConcerts,
)
from app.providers.http import ProviderHttp
from app.providers.matching import normalize
from app.services.show_titles import artist_key
from app.services.venue_programs import VenueSearch

log = logging.getLogger(__name__)

REFRESH_DAYS = 3
BATCH = 60
CYCLE_S = 600
START_DELAY_S = 90
LIST_LIMIT = 150
FEED_REFRESH_S = 3 * 3600
GEOCODE_PER_RUN = 40
SAME_SHOW_KM = 30  # an artist plays one show a day: this close, two sources mean the same one


def songkick_feed_url(value: str | None) -> str | None:
    """webcal:// -> https://; only songkick.com feeds are accepted."""
    url = (value or "").strip()
    if not url:
        return None
    if url.startswith("webcal://"):
        url = "https://" + url.removeprefix("webcal://")
    if url.startswith("http://"):
        url = "https://" + url.removeprefix("http://")
    host = urlsplit(url).hostname or ""
    if not url.startswith("https://") or not (host == "songkick.com" or host.endswith(".songkick.com")):
        log.warning("concerts: SONGKICK_CALENDAR_URL is not a songkick.com feed – ignored")
        return None
    return url


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


class ConcertService:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], http: ProviderHttp, settings: Settings,
                 user_stats=None) -> None:
        self.sm = sessionmaker
        self.http = http
        self.settings = settings
        self.user_stats = user_stats
        self.path = Path(settings.data_dir) / "concerts.json"
        self.state: dict = self._load()
        self.sources: list = []
        if settings.contact != "unset":  # MusicBrainz wants a contact in the User-Agent
            self.sources.append(MusicBrainzConcerts(http, self.state.setdefault("mb_cache", {})))
        tm_key = settings.ticketmaster_api_key.get_secret_value().strip() if settings.ticketmaster_api_key else ""
        if tm_key:
            self.sources.append(TicketmasterConcerts(http, tm_key))
        if (settings.bandsintown_app_id or "").strip():
            self.sources.append(BandsintownConcerts(http, settings.bandsintown_app_id.strip()))
        feed_url = songkick_feed_url(settings.songkick_calendar_url)
        self.feed = SongkickCalendar(http, feed_url) if feed_url else None
        self.venues = VenueSearch(self, http, settings)

    # -------------------------------------------------------------- storage

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"artists": {}, "geo": None}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    @property
    def configured(self) -> bool:
        return bool(self.sources or self.feed or self.venues.active)

    # ------------------------------------------------------------- settings

    @property
    def city(self) -> str | None:
        return self.state.get("prefs", {}).get("city") or (self.settings.concerts_city or "").strip() or None

    @property
    def radius_km(self) -> int:
        return self.state.get("prefs", {}).get("radius_km") or self.settings.concerts_radius_km

    @property
    def search_venues(self) -> bool:
        return self.state.get("prefs", {}).get("search_venues", True)

    @property
    def geo(self) -> dict | None:
        """Where home is; None until the place has been located."""
        geo = self.state.get("geo")
        return geo if geo and geo.get("city") == self.city else None

    def distance(self, lat: float | None, lon: float | None) -> float | None:
        geo = self.geo
        return distance_km(geo["lat"], geo["lon"], lat, lon) if geo and lat is not None and lon is not None else None

    async def set_prefs(self, city: str, radius_km: int, search_venues: bool) -> bool:
        """Saves place and radius; False (and nothing changed) when the place can't be found."""
        before = (self.city, self.radius_km, self.search_venues)
        old = dict(self.state.get("prefs", {}))
        self.state["prefs"] = {"city": city.strip(), "radius_km": radius_km, "search_venues": search_venues}
        await self.ensure_geo()
        if self.geo is None:
            self.state["prefs"] = old
            return False
        self._save()
        if before != (self.city, self.radius_km, self.search_venues):
            self.venues.restart()
        return True

    # -------------------------------------------------------------- artists

    async def ranked_artists(self) -> list[tuple[int, str, str | None]]:
        async with self.sm() as session:
            rows = (await session.execute(
                select(Artist.id, Artist.name, Artist.mbid, func.count(Album.id))
                .join(AlbumArtist, AlbumArtist.artist_id == Artist.id)
                .join(Album, Album.id == AlbumArtist.album_id)
                .where(Artist.in_library.is_(True), Album.in_library.is_(True))
                .group_by(Artist.id)
            )).all()
        listens = {}
        if self.user_stats is not None:
            for artist_id, name, mbid, _ in rows:
                info = self.user_stats.artist_listens(mbid, name)
                if info:
                    listens[artist_id] = info.get("count") or 0
        rows = [r for r in rows if r[1] and normalize(r[1]) not in ("various artists", "verschiedene interpreten")]
        rows.sort(key=lambda r: (-listens.get(r[0], 0), -r[3], r[1].casefold()))
        return [(r[0], r[1], r[2]) for r in rows[: self.settings.concert_artists]]

    # ---------------------------------------------------------------- fetch

    async def refresh_batch(self, limit: int = BATCH) -> int:
        """Look up the artists whose data is missing or older than REFRESH_DAYS. Returns how many."""
        if not self.sources:
            return 0
        await self.ensure_geo()
        now = time.time()
        done = 0
        known = self.state.setdefault("artists", {})
        for artist_id, name, mbid in await self.ranked_artists():
            entry = known.get(name)
            if entry and now - entry.get("fetched", 0) < REFRESH_DAYS * 86400:
                continue
            events: list[dict] = []
            ok = False
            for source in self.sources:
                try:
                    events += [c.as_dict() for c in await source.upcoming(name, mbid)]
                    ok = True
                except ProviderError as exc:
                    log.info("concerts: %s for %s: %s", source.name, name, exc)
            if ok:
                known[name] = {"id": artist_id, "fetched": now, "events": events}
            done += 1
            if done >= limit:
                break
        self.state["updated"] = now
        self._save()
        return done

    async def ensure_geo(self) -> None:
        city = self.city
        if not city or self.geo:
            return
        try:
            resp = await self.http.get("nominatim", self.settings.nominatim_url, min_interval_s=1.0,
                                       params={"q": city, "format": "json", "limit": 1})
            hits = resp.json() if resp.is_success else []
        except (ProviderError, ValueError) as exc:
            log.warning("concerts: could not locate %r: %s", city, exc)
            return
        if hits:
            self.state["geo"] = {"city": city, "lat": float(hits[0]["lat"]), "lon": float(hits[0]["lon"])}
            self._save()
            log.info("concerts: home %s -> %.3f, %.3f", city, self.state["geo"]["lat"], self.state["geo"]["lon"])

    # ----------------------------------------------------------------- feed

    async def _library_artist_ids(self) -> dict[str, int]:
        async with self.sm() as session:
            rows = (await session.execute(select(Artist.id, Artist.name).where(Artist.in_library.is_(True)))).all()
        return {normalize(name): artist_id for artist_id, name in rows if name}

    async def locate(self, query: str) -> tuple[float, float] | None:
        cache = self.state.setdefault("geocode", {})
        if query in cache:
            return tuple(cache[query]) if cache[query] else None
        try:
            resp = await self.http.get("nominatim", self.settings.nominatim_url, min_interval_s=1.1,
                                       params={"q": query, "format": "json", "limit": 1, "countrycodes": "de,at,ch,nl,be,lu,dk,pl,cz,fr"})
            hits = resp.json() if resp.is_success else []
        except (ProviderError, ValueError):
            return None  # not cached: try again next time
        cache[query] = [float(hits[0]["lat"]), float(hits[0]["lon"])] if hits else None
        return tuple(cache[query]) if cache[query] else None

    async def refresh_feed(self, force: bool = False) -> int | None:
        """Reload the Songkick feed when it is older than FEED_REFRESH_S; returns the number of shows."""
        if self.feed is None:
            return None
        feeds = self.state.setdefault("feeds", {})
        entry = feeds.get("songkick")
        now = time.time()
        await self.ensure_geo()
        if not entry or force or now - entry.get("fetched", 0) >= FEED_REFRESH_S:
            try:
                concerts = await self.feed.fetch()
            except ProviderError as exc:
                log.warning("concerts: songkick feed: %s", exc)
                concerts = None
            if concerts is not None:
                ids = await self._library_artist_ids()
                events = []
                for c in concerts:
                    ev = c.as_dict()
                    ev["artist_id"] = ids.get(normalize(c.artist))
                    events.append(ev)
                entry = feeds["songkick"] = {"fetched": now, "events": events}
                log.info("concerts: songkick feed -> %d shows", len(events))
        if entry is None:
            return None
        # distances only matter once there is a home; places are located once, a few per run
        if self.geo:
            todo = dict.fromkeys(e["place"] for e in entry["events"] if e.get("place"))
            missing = [q for q in todo if q not in self.state.get("geocode", {})][:GEOCODE_PER_RUN]
            for q in missing:
                await self.locate(q)
        self._save()
        return len(entry["events"])

    async def run_loop(self) -> None:
        if not (self.sources or self.feed):
            log.info("concerts: no source besides the venues (CONTACT, SONGKICK_CALENDAR_URL, keys)")
            return
        await asyncio.sleep(START_DELAY_S if not self.feed else 5)
        while True:
            try:
                await self.refresh_feed()
                if self.sources:
                    n = await self.refresh_batch()
                    log.info("concerts: looked up %d artists", n)
            except Exception:
                log.exception("concerts refresh failed")
            await asyncio.sleep(CYCLE_S)

    # ----------------------------------------------------------------- view

    def view(self, today: date | None = None) -> dict:
        today_s = (today or date.today()).isoformat()
        geo = self.geo
        radius = self.radius_km
        geocode = self.state.get("geocode", {})
        seen: dict[tuple, dict] = {}

        def add(name: str, artist_id: int | None, ev: dict) -> None:
            if ev.get("date", "") < today_s:
                return
            if ev.get("lat") is None and ev.get("place") and geocode.get(ev["place"]):
                ev = {**ev, "lat": geocode[ev["place"]][0], "lon": geocode[ev["place"]][1]}
            key = (normalize(name), ev["date"], normalize(ev.get("city") or ""))
            item = seen.get(key)
            if item is None:
                item = {**ev, "artist": name, "artist_id": artist_id, "sources": []}
                seen[key] = item
            if not any(s["source"] == ev["source"] for s in item["sources"]):
                item["sources"].append({"source": ev["source"], "url": ev.get("url")})
            for k in ("lat", "lon", "venue", "time", "title", "artist_id"):
                item[k] = item.get(k) or (artist_id if k == "artist_id" else ev.get(k))

        for name, entry in self.state.get("artists", {}).items():
            for ev in entry.get("events", []):
                add(name, entry.get("id"), ev)
        feed = self.state.get("feeds", {}).get("songkick") if self.feed else None
        for ev in (feed or {}).get("events", []):
            add(ev["artist"], ev.get("artist_id"), ev)

        by_day: dict[tuple, list[dict]] = {}
        for item in seen.values():
            by_day.setdefault((artist_key(item["artist"]), item["date"]), []).append(item)
        for ev in self.venues.hits:
            # "Köln" and "Cologne" are one show: compare places by distance, not by name
            same = next((i for i in by_day.get((artist_key(ev["artist"]), ev["date"]), [])
                         if None in (i.get("lat"), i.get("lon"), ev["lat"], ev["lon"])
                         or distance_km(i["lat"], i["lon"], ev["lat"], ev["lon"]) <= SAME_SHOW_KM), None)
            if same is None:
                add(ev["artist"], ev["artist_id"], ev)
                key = (normalize(ev["artist"]), ev["date"], normalize(ev.get("city") or ""))
                if key in seen:
                    by_day.setdefault((artist_key(ev["artist"]), ev["date"]), []).append(seen[key])
                continue
            if not any(s["source"] == ev["source"] for s in same["sources"]):
                same["sources"].append({"source": ev["source"], "url": ev["url"]})
            for k in ("lat", "lon", "venue", "time", "artist_id"):
                same[k] = same.get(k) or ev[k]

        near, germany = [], []
        for item in sorted(seen.values(), key=lambda e: (e["date"], e.get("time") or "", e["artist"])):
            dist = None
            if geo and item.get("lat") is not None and item.get("lon") is not None:
                dist = round(distance_km(geo["lat"], geo["lon"], item["lat"], item["lon"]))
            item["distance_km"] = dist
            item.pop("place", None)
            if dist is not None and dist <= radius:
                near.append(item)
            elif (item.get("country") or "").upper() == "DE":
                germany.append(item)
        sources = [s.name for s in self.sources] + (["songkick"] if self.feed else []) + (["venues"] if self.venues.active else [])
        return {
            "configured": self.configured,
            "sources": sources,
            "city": self.city,
            "located": bool(geo),
            "radius_km": radius,
            "near": near[:LIST_LIMIT],
            "germany": germany[:LIST_LIMIT],
            "checked_artists": len(self.state.get("artists", {})),
            "songkick_shows": len((feed or {}).get("events", [])) if feed else None,
            "total": len(near) + len(germany),
        }
