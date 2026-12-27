"""Concert programmes from the venues' own websites; OpenStreetMap knows which venues there are.

OpenStreetMap lists clubs, concert halls, theatres and cultural centres with their position and website.
On a website the programme page is found by its link ("Programm", "Termine", "Konzerte" …). Shows come
from schema.org events and from headings and links that stand next to exactly one date. Nothing here knows
about artists: every show is returned with its title, matching is done in services/venue_programs.py.
"""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup, Tag

from app.config import APP_NAME, APP_VERSION
from app.providers.base import BotCheckError, ProviderError
from app.providers.http import ProviderHttp

# The app's normal User-Agent names the owner's contact address; these sites don't need it.
HEADERS = {"User-Agent": f"{APP_NAME}/{APP_VERSION} (self-hosted music library)"}
MAX_HTML = 3_000_000
MAX_SHOWS = 1500  # per page


@dataclass(slots=True)
class Venue:
    name: str
    city: str | None
    lat: float
    lon: float
    site: str


@dataclass(slots=True)
class Show:
    title: str
    date: str  # YYYY-MM-DD
    time: str | None
    url: str | None


@dataclass(slots=True)
class Programme:
    name: str | None = None
    shows: list[Show] = field(default_factory=list)


# ------------------------------------------------------------------ which venues there are

_NO_SITE = ("facebook.com", "instagram.com", "twitter.com", "x.com", "youtube.com", "tiktok.com", "google.com", "linktr.ee",
            "wikipedia.org", "tripadvisor.de", "eventim.de")


def _overpass_query(lat: float, lon: float, radius_km: int) -> str:
    here = f"(around:{radius_km * 1000},{lat:.4f},{lon:.4f})"
    kinds = "music_venue|concert_hall|arts_centre|theatre|events_venue|nightclub"
    return f"""[out:json][timeout:90];
(nwr{here}["amenity"~"^({kinds})$"]["name"];
 nwr{here}["live_music"="yes"]["name"];
 nwr{here}["amenity"="community_centre"]["community_centre"~"cultur"]["name"];
 nwr{here}["leisure"="stadium"]["building"="arena"]["name"];
 node{here}["place"~"^(city|town)$"];);
out center tags;"""


def parse_venues(elements: list[dict]) -> list[Venue]:
    """Venues with a website, one per website; a missing city is the nearest one (big ones reach further)."""
    towns = [(e["tags"]["name"], e["lat"], e["lon"], 3 if e["tags"]["place"] == "city" else 1)
             for e in elements if e.get("tags", {}).get("place") in ("city", "town") and e["tags"].get("name") and "lat" in e]
    out: dict[str, Venue] = {}
    for e in elements:
        tags, spot = e.get("tags") or {}, e.get("center") or e
        site = public_page(tags.get("website") or tags.get("contact:website") or tags.get("url") or "")
        if tags.get("place") or not tags.get("name") or not site or "lat" not in spot:
            continue
        host = site_host(site)
        if any(host == h or host.endswith("." + h) for h in _NO_SITE):
            continue
        lat, lon = float(spot["lat"]), float(spot["lon"])
        near = min(towns, key=lambda t: ((t[1] - lat) ** 2 + (0.63 * (t[2] - lon)) ** 2) ** 0.5 / t[3], default=None)
        out.setdefault(host + urlsplit(site).path.rstrip("/"),
                       Venue(tags["name"], tags.get("addr:city") or (near[0] if near else None), lat, lon, site))
    return list(out.values())


async def find_venues(http: ProviderHttp, overpass_url: str, lat: float, lon: float, radius_km: int) -> list[Venue]:
    resp = await http.get("openstreetmap", overpass_url, params={"data": _overpass_query(lat, lon, radius_km)}, headers=HEADERS,
                          min_interval_s=5, timeout_s=120)
    if resp.is_error:
        raise ProviderError("openstreetmap", f"HTTP {resp.status_code}")
    try:
        return parse_venues(resp.json()["elements"])
    except (ValueError, KeyError) as exc:
        raise ProviderError("openstreetmap", "unreadable answer") from exc


# ------------------------------------------------------------------ addresses


def site_host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def public_page(url: str) -> str | None:
    """A cleaned http(s) address on the internet, or None (home network and bare IPs are refused)."""
    url = url.split(";")[0].strip()
    if not url:
        return None
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        _ = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or "." not in host or parts.username or parts.password:
        return None
    if host.endswith((".local", ".localhost", ".lan", ".home", ".internal", ".box", ".arpa")):
        return None
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        return parts._replace(fragment="").geturl()


# ------------------------------------------------------------------ reading a page

_MONTHS = {"jan": 1, "feb": 2, "mär": 3, "mae": 3, "mar": 3, "mrz": 3, "apr": 4, "mai": 5, "may": 5, "jun": 6, "jul": 7,
           "aug": 8, "sep": 9, "okt": 10, "oct": 10, "nov": 11, "dez": 12, "dec": 12}
_DATE = re.compile(
    r"(?P<iso>20\d{2}-[01]\d-[0-3]\d)"
    r"|(?<![\d.:/-])(?P<d>[0-3]?\d)(?:"
    r"\.\s?(?P<m>[01]?\d)\.|[/-](?P<m2>[01]?\d)(?=[/-]20\d\d)[/-]"
    r"|\.?\s?(?P<mon>jan|feb|mär|mae|mar|mrz|apr|mai|may|jun|jul|aug|sep|okt|oct|nov|dez|dec)[a-zä]{0,6}\b\.?)"
    r"(?:\s?(?P<y>20\d{2}|\d{2})(?![\d:.]))?", re.IGNORECASE)
MAX_CLIMB = 5


def _dates(text: str, today: date) -> set[str]:
    """Dates in a text; one without a year is the next time that day comes round."""
    out = set()
    for m in _DATE.finditer(text):
        try:
            if m["iso"]:
                out.add(date.fromisoformat(m["iso"]).isoformat())
                continue
            month = int(m["m"] or m["m2"] or _MONTHS[(m["mon"] or "").lower()])
            if m["y"]:
                day = date(int(m["y"]) + (2000 if len(m["y"]) == 2 else 0), month, int(m["d"]))
            else:
                day = date(today.year, month, int(m["d"]))
                if day < today:
                    day = date(today.year + 1, month, int(m["d"]))
            out.add(day.isoformat())
        except (ValueError, KeyError):
            continue
    return out


def _ld_nodes(soup: BeautifulSoup) -> list[dict]:
    """All schema.org objects of a page, nested ones included."""
    out: list[dict] = []

    def walk(data) -> None:
        if isinstance(data, list):
            for item in data:
                walk(item)
        elif isinstance(data, dict):
            out.append(data)
            for value in data.values():
                if isinstance(value, (dict, list)):
                    walk(value)

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            walk(json.loads(script.string or "", strict=False))
        except ValueError:
            continue
    return out


def _structured(nodes: list[dict], base: str) -> tuple[list[Show], set[str]]:
    """(shows, titles of cancelled ones) from schema.org events"""
    shows: list[Show] = []
    cancelled: set[str] = set()
    for node in nodes:
        kind, start = node.get("@type") or "", node.get("startDate")
        if not any(str(k).endswith(("Event", "Festival")) for k in (kind if isinstance(kind, list) else [kind])):
            continue
        if not node.get("name") or not isinstance(start, str) or not re.match(r"^\d{4}-\d{2}-\d{2}", start):
            continue
        title = " ".join(BeautifulSoup(str(node["name"]), "html.parser").get_text(" ").split())
        if str(node.get("eventStatus") or "").endswith(("EventCancelled", "EventPostponed")):
            cancelled.add(title.casefold())
            continue
        clock = start[11:16] if re.match(r"^\d{2}:\d{2}$", start[11:16]) else None
        url = node.get("url") if isinstance(node.get("url"), str) else None
        shows.append(Show(title, start[:10], None if clock == "00:00" else clock, urljoin(base, url) if url else base))
    return shows, cancelled


# what else is bold or linked next to a date
_NO_TITLE = re.compile(r"[\W\d]*$|https?:|www\.|(?:einlass|beginn|doors|veranstalter|foto|fotocredit|präsentiert von)\b"
                       r"|(?:zu den |zum )?(?:tickets?|mehr|mehr infos?|weiterlesen|details|infos?)$"
                       r"|(?:mon|diens|donners|frei|sams|sonn)tag$|mittwoch$", re.IGNORECASE)
_WORKS = re.compile(r"(?:programm|werke|works|programma)(?: von)?:?$", re.IGNORECASE)
_TITLE_HINT = re.compile(r"title|titel|headline|artist|\bact\b|(?:event|eve)-?_?name|\bh[1-6]\b", re.IGNORECASE)


def _is_title(tag: Tag) -> bool:
    """Headings, links and bold text; other elements only when their class or id calls them a title."""
    if tag.name in ("h1", "h2", "h3", "h4", "h5", "h6", "a", "strong", "b"):
        return True
    if tag.name not in ("div", "span", "p", "td", "li"):
        return False
    return bool(_TITLE_HINT.search(" ".join([*tag.get("class", []), str(tag.get("id") or "")])))


def _all(box: Tag, name: str | None = None, **attrs) -> list[Tag]:
    """The box itself and everything in it that fits."""
    own = [box] if (name is None or box.name == name) and all(
        box.get(k) if v is True else box.get(k) == v for k, v in attrs.items()) else []
    return own + box.find_all(name, attrs=attrs)


def _stamps(values: list) -> set[str]:
    return {v[:10] for v in values if isinstance(v, str) and re.match(r"^20\d\d-\d\d-\d\d", v)}


_CANCELLED = re.compile(r"\b(?:abgesagt|cancell?ed|entfällt|fällt aus)\b", re.IGNORECASE)


def parse_programme(html: str, base: str, today: date | None = None) -> Programme:
    today = today or date.today()
    today_s = today.isoformat()
    soup = BeautifulSoup(html[:MAX_HTML], "html.parser")
    site = soup.find("meta", attrs={"property": "og:site_name"})
    title = (site.get("content") if site else None) or (soup.title.get_text(strip=True) if soup.title else None)
    structured, cancelled = _structured(_ld_nodes(soup), base)
    found = {(s.title.casefold(), s.date): s for s in structured if s.date >= today_s}

    for tag in soup(["script", "style", "nav", "footer", "noscript", "svg"]):
        tag.decompose()
    boxes: dict[int, tuple[set[str], bool]] = {}  # an element's dates; neighbours share their boxes

    def look(box: Tag) -> tuple[set[str], bool]:
        if id(box) not in boxes:
            text = box.get_text(" ", strip=True)
            # what the page itself marks as the start beats dates in a description
            dates = _stamps([t.get("content") or t.get("datetime") for t in _all(box, itemprop="startDate")])
            if not dates:  # a box this long is the page, not one show
                dates = _dates(text, today) if len(text) < 3000 else {"", "-"}
            dates = dates or _stamps([t["datetime"] for t in _all(box, "time", datetime=True)])
            boxes[id(box)] = dates, bool(_CANCELLED.search(text)) and len(dates) < 2
        return boxes[id(box)]

    def just_before(branch: Tag) -> set[str]:
        """The date above a title when the page is one flat run of dates and titles."""
        for n, sibling in enumerate(branch.find_previous_siblings()):
            if n >= 4 or (sibling.name == branch.name and branch.name.startswith("h")):
                break
            if dates := look(sibling)[0]:
                return dates if len(dates) == 1 else set()
        return set()

    works: Tag | None = None  # the box of a concert whose list of works has begun
    for el in soup.find_all(_is_title):
        text = " ".join(el.get_text(" ", strip=True).split())
        name = _DATE.sub(" ", text).strip(" -–|,.:")
        if not 2 <= len(name) <= 200 or name.casefold() in cancelled or _NO_TITLE.match(name):
            continue
        box = branch = el
        dates, off = look(el)
        steps = 0
        while steps < MAX_CLIMB and not dates and box.parent is not None and box.parent.name not in ("body", "html", "[document]"):
            branch, box = box, box.parent
            dates, off = look(box)
            steps += len(branch.find_next_siblings()) + len(branch.find_previous_siblings()) > 0  # mere wrappers don't count
        if len(dates) > 1 and branch is not box:
            dates = just_before(branch)
            box = branch
        if len(dates) != 1 or off:  # no date, a whole list of them, or cancelled
            continue
        day = next(iter(dates))
        if _WORKS.match(name) and (el.name != "a" or el.get("href", "#").startswith("#")):  # from here on composers, no longer performers
            works = box
        if day < today_s or works is box:
            continue
        link = el if el.name == "a" and el.get("href") else (
            el.find("a", href=True) or el.find_parent("a", href=True) or box.find("a", href=True))
        href = urljoin(base, link["href"]) if link else base
        found.setdefault((name.casefold(), day), Show(name, day, None, href if href.startswith("http") else base))
    return Programme(name=" ".join(title.split())[:120] if title else None, shows=list(found.values())[:MAX_SHOWS])


_PROGRAMME = re.compile(r"programm|termine|events?\b|konzerte|kalender|veranstaltung|spielplan|agenda|concerts?\b|live\b", re.IGNORECASE)
_BEST = re.compile(r"^(?:unser |zum |das |alle |live[- ]?)?(?:programm|termine|events?|konzerte|kalender|veranstaltungen|spielplan|agenda"
                   r"|programmübersicht|veranstaltungskalender|concerts)$", re.IGNORECASE)
_NOT = re.compile(r"archiv|programmheft|vermiet|gutschein|newsletter|location|catering|förder|mieten|eventdetail|impressum|datenschutz"
                  r"|veranstalter|planen|anfrage|kurse|kategorie|\.pdf|\.jpg|\.ics", re.IGNORECASE)


def programme_links(html: str, base: str, limit: int = 2) -> list[str]:
    """Pages of the same website that look like its programme, best first."""
    rated: dict[str, tuple] = {}
    for a in BeautifulSoup(html[:MAX_HTML], "html.parser").find_all("a", href=True):
        url = urljoin(base, a["href"]).split("#")[0]
        text, path = " ".join(a.get_text(" ", strip=True).split()), urlsplit(url).path
        if not url.startswith("http") or site_host(url) != site_host(base) or len(text) > 40 or _NOT.search(text) or _NOT.search(url):
            continue
        if url.rstrip("/") == base.rstrip("/") or not (_PROGRAMME.search(text) or _PROGRAMME.search(path)):
            continue
        rate = (0 if _BEST.match(text) else 1 if _PROGRAMME.search(text) else 2, path.strip("/").count("/"), len(url))
        rated[url] = min(rate, rated.get(url, rate))
    return sorted(rated, key=rated.get)[:limit]


# "The Events Calendar" for WordPress, widespread among clubs, offers its programme as open data
_TRIBE = re.compile(r"https?:(?:\\?/){2}[^\s\"'<>]+?/wp-json\\?/tribe\\?/events\\?/v1")


def calendar_feed(html: str, base: str) -> str | None:
    m = _TRIBE.search(html)
    url = m.group().replace("\\/", "/") + "/events?per_page=50" if m else None
    return url if url and site_host(url) == site_host(base) else None


def parse_feed(text: str) -> tuple[list[Show], str | None]:
    """(shows, address of the next page)"""
    try:
        data = json.loads(text)
        shows = [Show(" ".join(BeautifulSoup(e["title"], "html.parser").get_text(" ").split()), e["start_date"][:10],
                      None if e.get("all_day") else e["start_date"][11:16], e.get("url")) for e in data.get("events") or []]
        return [s for s in shows if s.title and not _CANCELLED.search(s.title)], data.get("next_rest_url")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ProviderError("venue", "unreadable calendar") from exc


async def fetch_page(http: ProviderHttp, url: str, min_interval_s: float) -> tuple[str, str]:
    """(final address, HTML). A refusal is a BotCheckError and is never worked around."""
    try:
        resp = await http.get("venue", url, headers=HEADERS, min_interval_s=min_interval_s, respect_robots=True)
    except (httpx.InvalidURL, UnicodeError) as exc:
        raise ProviderError("venue", f"invalid address {url}") from exc
    if resp.status_code in (401, 403) or resp.headers.get("cf-mitigated"):
        raise BotCheckError("venue", f"HTTP {resp.status_code}: automated requests are refused")
    if resp.is_error:
        overloaded = httpx.HTTPStatusError("", request=resp.request, response=resp) if resp.is_server_error else None
        raise ProviderError("venue", f"HTTP {resp.status_code}") from overloaded
    if not re.search("html|json", resp.headers.get("content-type", "html")):
        raise ProviderError("venue", "not a web page")
    return str(resp.url), resp.text
