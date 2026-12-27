"""Podcasts: RSS feeds, the Apple podcast directory and OPML files – parsing only, no I/O.

The Apple directory (iTunes Search API) is free and needs no key; it only ever sees the search term.
"""

from __future__ import annotations

import calendar
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import escape
from html.parser import HTMLParser
from urllib.parse import urlsplit

import feedparser

APPLE_SEARCH = "https://itunes.apple.com/search"
APPLE_LOOKUP = "https://itunes.apple.com/lookup"
APPLE_LINK = re.compile(r"^https?://(podcasts|itunes)\.apple\.com/.*?/id(\d{3,15})(?:[/?#]|$)")
DESCRIPTION_MAX = 6000
NOTES_MAX = 60000  # long show notes are searched for timecodes before they are shortened
MAX_EPISODES = 1000


class PodcastError(Exception):
    """A feed could not be loaded or is not a podcast; the message is shown to the user (German)."""


@dataclass
class ParsedEpisode:
    guid: str
    title: str
    audio_url: str
    description: str | None = None
    published: datetime | None = None
    duration_s: int | None = None
    mime: str | None = None
    image_url: str | None = None
    chapters: list[tuple[int, str]] = field(default_factory=list)  # (second, title)
    chapters_url: str | None = None  # Podcasting 2.0 chapter file


@dataclass
class ParsedFeed:
    title: str
    author: str | None = None
    description: str | None = None
    image_url: str | None = None
    link: str | None = None
    episodes: list[ParsedEpisode] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)  # itunes:category / category texts


# Apple podcast genres (top level) by the category names feeds use, incl. names of the old spec.
# id -> German name; the chart of a genre is itunes.apple.com/de/rss/toppodcasts/.../genre=<id>/json
APPLE_GENRES: dict[int, str] = {
    1301: "Kunst", 1321: "Wirtschaft", 1303: "Comedy", 1304: "Bildung", 1483: "Fiktion",
    1511: "Politik & Behörden", 1487: "Geschichte", 1512: "Gesundheit & Fitness", 1305: "Kinder & Familie",
    1502: "Freizeit", 1310: "Musik", 1489: "Nachrichten", 1314: "Religion & Spiritualität",
    1533: "Wissenschaft", 1324: "Gesellschaft & Kultur", 1545: "Sport", 1318: "Technologie",
    1488: "True Crime", 1309: "Film & Fernsehen",
}
_GENRE_BY_NAME: dict[str, int] = {
    "arts": 1301, "business": 1321, "comedy": 1303, "education": 1304, "fiction": 1483,
    "government": 1511, "government & organizations": 1511, "history": 1487, "health & fitness": 1512,
    "health": 1512, "kids & family": 1305, "leisure": 1502, "games & hobbies": 1502, "music": 1310,
    "news": 1489, "news & politics": 1489, "religion & spirituality": 1314, "science": 1533,
    "science & medicine": 1533, "society & culture": 1324, "sports": 1545, "sports & recreation": 1545,
    "technology": 1318, "true crime": 1488, "tv & film": 1309,
}
APPLE_CHART = "https://itunes.apple.com/de/rss/toppodcasts/limit={limit}/genre={genre}/json"


def genre_of(category: str) -> int | None:
    """The Apple genre id of a feed category ("Society & Culture", "Society &amp; Culture" …)."""
    return _GENRE_BY_NAME.get(category.replace("&amp;", "&").strip().lower())


def chart_ids(data: dict) -> list[str]:
    """Podcast ids of an Apple chart (legacy RSS JSON), best first."""
    entries = (data.get("feed") or {}).get("entry") or []
    if isinstance(entries, dict):  # a chart with a single entry
        entries = [entries]
    out = []
    for e in entries:
        pid = (((e.get("id") or {}).get("attributes") or {}).get("im:id") or "")
        if pid.isdigit():
            out.append(pid)
    return out


def is_web_url(url: str | None) -> bool:
    if not url or len(url) > 2048:
        return False
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def apple_id(url: str) -> str | None:
    """The podcast id in an Apple Podcasts link (podcasts.apple.com/de/podcast/name/id123456)."""
    m = APPLE_LINK.match(url.strip())
    return m.group(2) if m else None


def parse_duration(value) -> int | None:
    """itunes:duration as seconds: "1:02:03", "62:03", "3723" or "3723.5"."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        if ":" in text:
            seconds = 0
            for part in text.split(":"):
                seconds = seconds * 60 + int(float(part or 0))
            return seconds or None
        return int(float(text)) or None
    except ValueError:
        return None


class _TextOnly(HTMLParser):
    """Collects the text of an HTML fragment, a line break per block element. Builds no tree,
    so feeds with hundreds of long show notes are converted quickly and with little memory."""

    BLOCKS = frozenset({"p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "tr", "pre"})
    SKIP = frozenset({"script", "style"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag, attrs) -> None:
        if tag in self.SKIP:
            self.skipping += 1
        elif tag == "br" or tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs) -> None:
        if tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag) -> None:
        if tag in self.SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data) -> None:
        if not self.skipping:
            self.parts.append(data)


# "00:02:25 Titel", "(01:53) Titel", "[1:02:03] - Titel", "• 00:00 – Titel"
_TIME = r"(?:\d{1,2}:[0-5]\d|\d{1,3}):[0-5]\d"
_CHAPTER_FIRST = re.compile(rf"^[\W_]*?[(\[]?({_TIME})[)\]]?(?![\d:])\s*(?:Uhr\b)?[\s\-–—:|.]*(.*)$")
_CHAPTER_LAST = re.compile(rf"^(.*\S)\s*[(\[]({_TIME})[)\]]\s*$")  # "Titel (04:51)"
MIN_TEXT_CHAPTERS = 2


def text_chapters(text: str | None, duration_s: int | None = None) -> list[tuple[int, str]]:
    """Chapters written as timecodes in the show notes, one per line. A line that does not fit the
    order (a time mentioned in passing, a second list) is left out."""
    lines = [line.strip() for line in (text or "").split("\n")]
    for pattern, time_group, title_group in ((_CHAPTER_FIRST, 1, 2), (_CHAPTER_LAST, 2, 1)):
        found: list[tuple[int, str]] = []
        for line in lines:
            if (m := pattern.match(line)) is None:
                continue
            seconds = parse_duration(m.group(time_group)) or 0
            if (found and seconds <= found[-1][0]) or (duration_s and seconds >= duration_s):
                continue
            found.append((seconds, m.group(title_group).strip()[:300] or f"Kapitel {len(found) + 1}"))
        if len(found) >= MIN_TEXT_CHAPTERS:
            return found
    return []


def _clean_chapters(items) -> list[tuple[int, str]]:
    """(start, title) pairs in order, one per second."""
    out: dict[int, str] = {}
    for start, title in items:
        if isinstance(start, (int, float)) and 0 <= start < 360000:
            out.setdefault(int(start), str(title or "").strip()[:300])
    return [(s, t or f"Kapitel {n}") for n, (s, t) in enumerate(sorted(out.items()), 1)]


def json_chapters(content: bytes) -> list[tuple[int, str]]:
    """A Podcasting 2.0 chapter file; chapters marked toc=false are only pictures or links."""
    try:
        items = json.loads(content).get("chapters") or []
        return _clean_chapters((c.get("startTime"), c.get("title")) for c in items if c.get("toc") is not False)
    except (ValueError, AttributeError, TypeError) as exc:
        raise PodcastError("Die Kapitel sind nicht lesbar.") from exc


def _psc_seconds(value: str | None) -> float | None:
    """Podlove times: "1:02:03.500", "02:03" or "3"."""
    try:
        seconds = 0.0
        for part in (value or "").strip().split(":"):
            seconds = seconds * 60 + float(part)
        return seconds
    except ValueError:
        return None


def _feed_chapters(entry) -> tuple[list[tuple[int, str]], str | None]:
    """What the feed itself offers: Podlove Simple Chapters and the address of a chapter file."""
    podlove = (entry.get("psc_chapters") or {}).get("chapters") or []
    inline = _clean_chapters((_psc_seconds(c.get("start")), c.get("title")) for c in podlove)
    link = entry.get("podcast_chapters")
    url = (link.get("url") or link.get("href")) if isinstance(link, dict) else None
    return inline, url if is_web_url(url) else None


def plain_text(html: str | None, limit: int = DESCRIPTION_MAX) -> str | None:
    """Show notes as text: paragraphs kept, markup and long blank runs removed."""
    if not html:
        return None
    parser = _TextOnly()
    parser.feed(html[: limit * 20])
    parser.close()
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return shorten(text, limit) or None


def shorten(text: str | None, limit: int = DESCRIPTION_MAX) -> str | None:
    return text[: limit - 1].rstrip() + "…" if text and len(text) > limit else text


def _time(parsed) -> datetime | None:
    if not parsed:
        return None
    try:
        return datetime.fromtimestamp(calendar.timegm(parsed), UTC)
    except (OverflowError, ValueError, TypeError):
        return None


def _image(obj) -> str | None:
    image = obj.get("image")
    href = image.get("href") if isinstance(image, dict) else None
    return href if is_web_url(href) else None


def _audio(entry) -> tuple[str | None, str | None]:
    candidates = list(entry.get("enclosures") or [])
    candidates += [link for link in entry.get("links") or [] if link.get("rel") == "enclosure"]
    for enc in candidates:
        url, mime = enc.get("href") or enc.get("url"), (enc.get("type") or "").lower() or None
        if is_web_url(url) and (mime is None or mime.startswith(("audio/", "video/")) or mime == "application/octet-stream"):
            return url, mime
    return None, None


def parse_feed(content: bytes) -> ParsedFeed:
    # feedparser's HTML sanitizer is not needed: show notes become plain text here anyway.
    data = feedparser.parse(content, sanitize_html=False, resolve_relative_uris=False)
    info = data.get("feed") or {}
    episodes = []
    seen: set[str] = set()
    for entry in data.get("entries") or []:
        audio, mime = _audio(entry)
        if not audio:
            continue  # text-only posts in mixed blog feeds
        guid = str(entry.get("id") or entry.get("guid") or audio)[:1024]
        if guid in seen:
            continue
        seen.add(guid)
        description = entry.get("summary")
        if entry.get("content"):  # content:encoded is usually the fuller show notes
            description = max((c.get("value") or "" for c in entry["content"]), key=len) or description
        duration = parse_duration(entry.get("itunes_duration"))
        chapters, chapters_url = _feed_chapters(entry)
        notes = plain_text(description, NOTES_MAX)
        episodes.append(ParsedEpisode(
            guid=guid,
            title=(entry.get("title") or "").strip()[:1024] or "Ohne Titel",
            audio_url=audio,
            description=shorten(notes),
            published=_time(entry.get("published_parsed") or entry.get("updated_parsed")),
            duration_s=duration,
            mime=mime[:64] if mime else None,
            image_url=_image(entry),
            chapters=chapters or text_chapters(notes, duration),
            chapters_url=None if chapters else chapters_url,
        ))
    title = (info.get("title") or "").strip()
    if not title and not episodes:
        raise PodcastError("Unter dieser Adresse ist kein Podcast-Feed.")
    if not episodes:
        raise PodcastError("Der Feed enthält keine Folgen zum Anhören.")
    episodes.sort(key=lambda e: e.published or datetime.min.replace(tzinfo=UTC), reverse=True)
    link = info.get("link")
    categories: list[str] = []
    for tag in info.get("tags") or []:
        term = (tag.get("term") or tag.get("label") or "").strip()[:64]
        if term and term not in categories:
            categories.append(term)
    return ParsedFeed(
        categories=categories[:12],
        title=title[:512] or "Podcast",
        author=((info.get("author") or info.get("itunes_author") or "").strip()[:512] or None),
        description=plain_text(info.get("summary") or info.get("subtitle")),
        image_url=_image(info),
        link=link if is_web_url(link) else None,
        episodes=episodes[:MAX_EPISODES],
    )


def apple_results(data: dict) -> list[dict]:
    """iTunes Search API results as podcasts that can be subscribed (those with a feed)."""
    out = []
    for r in data.get("results") or []:
        feed = r.get("feedUrl")
        if not is_web_url(feed):
            continue
        image = r.get("artworkUrl600") or r.get("artworkUrl100")
        out.append({
            "apple_id": str(r.get("collectionId") or ""),
            "title": r.get("collectionName") or r.get("trackName") or "",
            "author": r.get("artistName") or None,
            "feed_url": feed,
            "image_url": image if is_web_url(image) else None,
            "genre": r.get("primaryGenreName") or None,
            "episodes": r.get("trackCount") or None,
        })
    return out


def parse_opml(content: bytes) -> list[tuple[str, str]]:
    """(title, feed url) of every outline with an xmlUrl, in file order, without duplicates."""
    if b"<!ENTITY" in content or b"<!DOCTYPE" in content:
        raise PodcastError("Die OPML-Datei enthält nicht erlaubte Definitionen.")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise PodcastError("Das ist keine gültige OPML-Datei.") from exc
    feeds, seen = [], set()
    for node in root.iter("outline"):
        url = (node.get("xmlUrl") or node.get("xmlurl") or "").strip()
        if is_web_url(url) and url not in seen:
            seen.add(url)
            feeds.append(((node.get("title") or node.get("text") or url)[:512], url))
    if not feeds:
        raise PodcastError("In der Datei sind keine Podcast-Feeds.")
    return feeds


def build_opml(feeds: list[tuple[str, str]]) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<opml version="2.0">',
        "  <head><title>audiobank Podcasts</title></head>",
        "  <body>",
    ]
    for title, url in feeds:
        t, u = escape(title, quote=True), escape(url, quote=True)
        lines.append(f'    <outline type="rss" text="{t}" title="{t}" xmlUrl="{u}"/>')
    lines += ["  </body>", "</opml>", ""]
    return "\n".join(lines)
