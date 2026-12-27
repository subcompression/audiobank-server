"""Upcoming concerts: MusicBrainz events (free), the user's Songkick calendar feed, Ticketmaster, Bandsintown.

Ticketmaster and Bandsintown need a key of the user's own (TICKETMASTER_API_KEY, BANDSINTOWN_APP_ID);
without one that source is simply not used. Results are normalised to Concert; only events whose line-up really
names the artist are kept (a keyword search for "Low" finds a lot of other things).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date
from urllib.parse import quote

from app.providers.base import ProviderError, RateLimitedError
from app.providers.http import ProviderHttp
from app.providers.matching import normalize, similarity

TICKETMASTER = "https://app.ticketmaster.com/discovery/v2/events.json"
BANDSINTOWN = "https://rest.bandsintown.com/artists/{name}/events"


@dataclass(slots=True)
class Concert:
    artist: str
    date: str  # YYYY-MM-DD (local date of the show)
    time: str | None
    venue: str | None
    city: str | None
    country: str | None  # ISO code, e.g. "DE"
    lat: float | None
    lon: float | None
    url: str | None
    source: str
    title: str | None = None
    place: str | None = None  # "44894 Bochum" – for geocoding when there are no coordinates

    def as_dict(self) -> dict:
        return asdict(self)


def names_artist(candidate: str, artist: str) -> bool:
    a, b = normalize(candidate), normalize(artist)
    return bool(a and b) and (a == b or similarity(a, b) >= 0.92)


def _float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class TicketmasterConcerts:
    name = "ticketmaster"

    def __init__(self, http: ProviderHttp, api_key: str, country: str = "DE") -> None:
        self.http = http
        self.api_key = api_key
        self.country = country

    async def upcoming(self, artist: str, mbid: str | None = None) -> list[Concert]:
        resp = await self.http.get(self.name, TICKETMASTER, min_interval_s=0.25, params={
            "apikey": self.api_key, "keyword": artist, "classificationName": "music",
            "countryCode": self.country, "size": 100, "sort": "date,asc",
        })
        if resp.status_code == 429:
            raise RateLimitedError(self.name)
        if resp.is_error:
            raise ProviderError(self.name, f"HTTP {resp.status_code}")
        out: list[Concert] = []
        for ev in resp.json().get("_embedded", {}).get("events", []):
            if ev.get("dates", {}).get("status", {}).get("code") in ("cancelled", "canceled", "postponed"):
                continue
            attractions = ev.get("_embedded", {}).get("attractions", [])
            if not any(names_artist(a.get("name", ""), artist) for a in attractions):
                continue
            start = ev.get("dates", {}).get("start", {})
            venue = (ev.get("_embedded", {}).get("venues") or [{}])[0]
            loc = venue.get("location", {})
            if not start.get("localDate"):
                continue
            out.append(Concert(
                artist=artist, date=start["localDate"], time=(start.get("localTime") or "")[:5] or None,
                venue=venue.get("name"), city=venue.get("city", {}).get("name"),
                country=venue.get("country", {}).get("countryCode"),
                lat=_float(loc.get("latitude")), lon=_float(loc.get("longitude")),
                url=ev.get("url"), source=self.name, title=ev.get("name"),
            ))
        return out


class BandsintownConcerts:
    name = "bandsintown"

    def __init__(self, http: ProviderHttp, app_id: str) -> None:
        self.http = http
        self.app_id = app_id

    async def upcoming(self, artist: str, mbid: str | None = None) -> list[Concert]:
        # Bandsintown wants "/" etc. escaped twice-safe; quote everything
        url = BANDSINTOWN.format(name=quote(artist, safe=""))
        resp = await self.http.get(self.name, url, min_interval_s=1.0,
                                   params={"app_id": self.app_id, "date": "upcoming"})
        if resp.status_code in (404, 400):
            return []
        if resp.status_code == 429:
            raise RateLimitedError(self.name)
        if resp.is_error:
            raise ProviderError(self.name, f"HTTP {resp.status_code}")
        data = resp.json()
        if not isinstance(data, list):  # {"errorMessage": "[NotFound] …"} for unknown artists
            return []
        out: list[Concert] = []
        for ev in data:
            lineup = ev.get("lineup") or [artist]
            if not any(names_artist(n, artist) for n in lineup):
                continue
            dt = ev.get("datetime") or ""
            venue = ev.get("venue") or {}
            offers = ev.get("offers") or []
            out.append(Concert(
                artist=artist, date=dt[:10], time=dt[11:16] or None,
                venue=venue.get("name"), city=venue.get("city"), country=_country_code(venue.get("country")),
                lat=_float(venue.get("latitude")), lon=_float(venue.get("longitude")),
                url=(offers[0].get("url") if offers else None) or ev.get("url"), source=self.name,
                title=ev.get("title") or None,
            ))
        return [c for c in out if c.date]


class MusicBrainzConcerts:
    """Events entered at MusicBrainz (free, no key; community data, so incomplete).

    Search `arid:<mbid> AND begin:[today TO …]` gives date, performers and the place's name; the
    place lookup adds coordinates and its city, the city's "part of" chain the country. Places and
    areas are cached in `cache` (persisted by the caller), so repeat lookups cost nothing. Requests
    share Crate's MusicBrainz rate limit (same host, same client)."""

    name = "musicbrainz"
    API = "https://musicbrainz.org/ws/2"
    MIN_INTERVAL_S = 2.0  # slower than the enrichment (1.1 s): concerts are background work, albums come first
    MAX_AREA_HOPS = 6

    def __init__(self, http: ProviderHttp, cache: dict | None = None) -> None:
        self.http = http
        self.cache = cache if cache is not None else {}

    async def _get(self, path: str, **params) -> dict | None:
        resp = await self.http.get(self.name, f"{self.API}/{path}", params={"fmt": "json", **params},
                                   min_interval_s=self.MIN_INTERVAL_S)
        if resp.status_code == 404:
            return None
        if resp.is_error:
            raise ProviderError(self.name, f"HTTP {resp.status_code}")
        return resp.json()

    async def _country(self, area_id: str) -> str | None:
        areas = self.cache.setdefault("areas", {})
        chain: list[str] = []
        current: str | None = area_id
        code = None
        for _ in range(self.MAX_AREA_HOPS):
            if current is None:
                break
            if current in areas:
                code = areas[current]
                break
            chain.append(current)
            data = await self._get(f"area/{current}", inc="area-rels")
            if data is None:
                break
            iso1, iso2 = data.get("iso-3166-1-codes") or [], data.get("iso-3166-2-codes") or []
            if iso1 or iso2:
                code = (iso1 or [iso2[0][:2]])[0]
                break
            current = next((r["area"]["id"] for r in data.get("relations", [])
                            if r.get("type") == "part of" and r.get("direction") == "backward" and r.get("area")), None)
        for a in chain:
            areas[a] = code
        return code

    async def _place(self, place_id: str) -> dict:
        places = self.cache.setdefault("places", {})
        if place_id not in places:
            data = await self._get(f"place/{place_id}") or {}
            coords = data.get("coordinates") or {}
            area = data.get("area") or {}
            places[place_id] = {
                "name": data.get("name"), "lat": _float(coords.get("latitude")), "lon": _float(coords.get("longitude")),
                "city": area.get("name"), "country": await self._country(area["id"]) if area.get("id") else None,
            }
        return places[place_id]

    async def upcoming(self, artist: str, mbid: str | None = None, today: str | None = None) -> list[Concert]:
        if not mbid:
            return []
        today = today or date.today().isoformat()
        data = await self._get("event", query=f"arid:{mbid} AND begin:[{today} TO 2100-01-01]", limit=25) or {}
        out: list[Concert] = []
        for ev in data.get("events", []):
            begin = (ev.get("life-span") or {}).get("begin") or ""
            if ev.get("cancelled") or len(begin) != 10 or begin < today:
                continue
            if (ev.get("type") or "Concert") not in ("Concert", "Festival"):
                continue
            rels = ev.get("relations") or []
            place_rel = next((r["place"] for r in rels if r.get("place")), None)
            area_rel = next((r["area"] for r in rels if r.get("area")), None)
            place = await self._place(place_rel["id"]) if place_rel else {}
            country = place.get("country") or (await self._country(area_rel["id"]) if area_rel else None)
            out.append(Concert(
                artist=artist, date=begin, time=(ev.get("time") or "")[:5] or None,
                venue=place.get("name") or (place_rel or {}).get("name"),
                city=place.get("city") or (area_rel or {}).get("name"), country=country,
                lat=place.get("lat"), lon=place.get("lon"),
                url=f"https://musicbrainz.org/event/{ev['id']}", source=self.name, title=ev.get("name"),
            ))
        return out


_SK_TITLE = re.compile(r"^(?P<artist>.+?) at (?P<venue>.+?) \(\d{1,2} \w{3} \d{2}\)(?: with (?P<support>.+))?$")


def _ics_unescape(value: str) -> str:
    return value.replace("\\n", " ").replace("\\N", " ").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def parse_ics(text: str) -> list[dict[str, str]]:
    """VEVENTs as {PROPERTY: value} (unfolded, unescaped; parameters like ;VALUE=DATE dropped)."""
    text = re.sub(r"\r?\n[ \t]", "", text)
    events, current = [], None
    for line in text.splitlines():
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT" and current is not None:
            events.append(current)
            current = None
        elif current is not None and ":" in line:
            key, _, value = line.partition(":")
            current[key.split(";")[0].upper()] = _ics_unescape(value)
    return events


def _ics_date(value: str | None) -> str | None:
    if not value or not re.match(r"^\d{8}", value):
        return None
    return f"{value[:4]}-{value[4:6]}-{value[6:8]}"


class SongkickCalendar:
    """The user's own Songkick calendar feed ("tracked artists"): concerts of the artists they
    follow, in their Songkick region. One request for everything; no coordinates or times in it.
    LOCATION is "Venue, Street, ZIP, City, Country"."""

    name = "songkick"

    def __init__(self, http: ProviderHttp, url: str) -> None:
        self.http = http
        self.url = url

    async def fetch(self) -> list[Concert]:
        resp = await self.http.get(self.name, self.url, min_interval_s=5.0)
        if resp.is_error:
            raise ProviderError(self.name, f"HTTP {resp.status_code}")
        out: list[Concert] = []
        for ev in parse_ics(resp.text):
            day = _ics_date(ev.get("DTSTART"))
            summary = (ev.get("SUMMARY") or "").strip()
            if not day or not summary:
                continue
            parts = [p.strip() for p in (ev.get("LOCATION") or "").split(",") if p.strip()]
            m = _SK_TITLE.match(summary)
            if m:
                artist, venue, title = m["artist"].strip(), m["venue"].strip(), None
                if m["support"]:
                    title = f"mit {m['support'].strip()}"
            else:  # festivals: "Desertfest Berlin 2027"
                artist, venue, title = summary, (parts[0] if parts else None), None
            country = _country_code(parts[-1]) if parts else None
            city = parts[-2] if len(parts) >= 2 else None
            zip_code = parts[-3] if len(parts) >= 3 and re.fullmatch(r"\d{4,5}", parts[-3]) else None
            out.append(Concert(
                artist=artist, date=day, time=None, venue=venue, city=city, country=country, lat=None, lon=None,
                url=ev.get("URL") or ev.get("DESCRIPTION"), source=self.name, title=title,
                place=" ".join(p for p in (zip_code, city) if p) or None,
            ))
        return out


_COUNTRIES = {"germany": "DE", "deutschland": "DE", "austria": "AT", "österreich": "AT", "switzerland": "CH",
              "schweiz": "CH", "netherlands": "NL", "denmark": "DK", "poland": "PL", "czech republic": "CZ",
              "czechia": "CZ", "france": "FR", "belgium": "BE", "luxembourg": "LU"}


def _country_code(name: str | None) -> str | None:
    if not name:
        return None
    return _COUNTRIES.get(name.strip().casefold(), name if len(name) == 2 else None)
