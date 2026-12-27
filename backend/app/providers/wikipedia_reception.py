"""Critical reception of an album from its Wikipedia article.

Many album articles have a "Critical reception" section and a ratings box (template "Music ratings",
formerly "Album ratings") with the scores of AllMusic, Rolling Stone, Pitchfork, … – often the only
press voice for older and indie records that Pitchfork never reviewed.

Finding the article:
  1. Wikidata item with the album's MusicBrainz release group id (P436) -> sitelink per language
  2. otherwise a Wikipedia search, accepted only when the page title matches the album and the
     album infobox names the artist
Text is CC BY-SA: Crate shows a short excerpt with a link to the article (attribution).
"""

from __future__ import annotations

import re
from urllib.parse import quote

from app.providers.base import AlbumQuery, ProviderDisabledError, ProviderError, ReviewProvider, ReviewResult
from app.providers.http import ProviderHttp
from app.providers.matching import normalize, similarity, strip_edition

WIKI_INTERVAL_S = 1.0
EXCERPT_CHARS = 700
MAX_RATINGS = 12
SOURCE = "wikipedia"

RECEPTION_HEADINGS = {
    "en": ("critical reception", "reception", "critical response", "reception and legacy", "release and reception",
           "critical reception and legacy", "reviews", "critical reaction"),
    "de": ("rezeption", "kritik", "kritiken", "rezeption und kritik", "resonanz", "rezensionen"),
}
_HEADING = re.compile(r"^(={2,4})\s*(.+?)\s*\1\s*$")
_RATING_TEMPLATE = re.compile(r"\{\{\s*(music|album)[ _]ratings", re.IGNORECASE)
_PARAM = re.compile(r"^\s*\|\s*(rev(\d+)(score)?)\s*=\s*(.*)$", re.IGNORECASE | re.DOTALL)


class WikipediaReceptionProvider(ReviewProvider):
    name = "wikipedia_album"  # fetch_state key; reviews are stored with source "wikipedia"

    def __init__(self, http: ProviderHttp, langs: list[str], *, enabled: bool = True) -> None:
        self.http = http
        self.langs = langs or ["en"]
        # Wikimedia refuses clients without contact info in the User-Agent (403) – off until CONTACT is set
        self.enabled = enabled

    # ------------------------------------------------------------------ lookup

    async def find_review(self, query: AlbumQuery) -> ReviewResult | None:
        if not self.enabled:
            raise ProviderDisabledError(self.name, "CONTACT not set (Wikimedia User-Agent policy)")
        titles = await self._titles_from_wikidata(query.mbid_release_group) if query.mbid_release_group else {}
        for lang in self.langs:
            title = titles.get(lang) or (None if titles else await self._search(lang, query))
            if not title:
                continue
            page = await self._page(lang, title)
            if page is None:
                continue
            result = parse_article(lang, page["title"], page["extract"], page["wikitext"])
            if result:
                return result
        return None

    async def _get(self, url: str, params: dict) -> dict:
        resp = await self.http.get(self.name, url, params={**params, "format": "json", "formatversion": 2},
                                   min_interval_s=WIKI_INTERVAL_S)
        if resp.is_error:
            raise ProviderError(self.name, f"HTTP {resp.status_code} for {url}")
        return resp.json()

    async def _titles_from_wikidata(self, rg_mbid: str) -> dict[str, str]:
        data = await self._get("https://www.wikidata.org/w/api.php", {
            "action": "query", "list": "search", "srsearch": f"haswbstatement:P436={rg_mbid}", "srlimit": 1,
        })
        hits = data.get("query", {}).get("search", [])
        if not hits:
            return {}
        qid = hits[0]["title"]
        data = await self._get("https://www.wikidata.org/w/api.php", {
            "action": "wbgetentities", "ids": qid, "props": "sitelinks",
            "sitefilter": "|".join(f"{lang}wiki" for lang in self.langs),
        })
        links = data.get("entities", {}).get(qid, {}).get("sitelinks", {})
        return {lang: links[f"{lang}wiki"]["title"] for lang in self.langs if f"{lang}wiki" in links}

    async def _search(self, lang: str, query: AlbumQuery) -> str | None:
        album = strip_edition(query.title)
        word = "Album" if lang == "de" else "album"
        data = await self._get(f"https://{lang}.wikipedia.org/w/api.php", {
            "action": "query", "list": "search", "srsearch": f'"{album}" {query.artist} {word}', "srlimit": 5,
        })
        for hit in data.get("query", {}).get("search", []):
            title = hit["title"]
            base = re.sub(r"\s*\(.*\)$", "", title)
            if similarity(base, album) < 0.9:
                continue
            page = await self._page(lang, title)
            if page and infobox_artist_matches(page["wikitext"], query.artist):
                return title
        return None

    async def _page(self, lang: str, title: str) -> dict | None:
        data = await self._get(f"https://{lang}.wikipedia.org/w/api.php", {
            "action": "query", "titles": title, "redirects": 1, "prop": "extracts|revisions",
            "explaintext": 1, "exsectionformat": "wiki", "rvprop": "content", "rvslots": "main",
        })
        pages = data.get("query", {}).get("pages", [])
        if not pages or pages[0].get("missing"):
            return None
        p = pages[0]
        wikitext = (p.get("revisions") or [{}])[0].get("slots", {}).get("main", {}).get("content", "")
        return {"title": p["title"], "extract": p.get("extract", ""), "wikitext": wikitext}


# ---------------------------------------------------------------- parsing


def parse_article(lang: str, title: str, extract: str, wikitext: str) -> ReviewResult | None:
    heading, text = reception_section(lang, extract)
    ratings = parse_ratings(wikitext)
    if not text and not ratings:
        return None
    anchor = f"#{quote(heading.replace(' ', '_'))}" if heading else ""
    return ReviewResult(
        source=SOURCE,
        url=f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}{anchor}",
        headline=title,
        excerpt=excerpt(text) if text else None,
        ratings=ratings or None,
        match_confidence=1.0,
    )


def reception_section(lang: str, extract: str) -> tuple[str | None, str | None]:
    """Plain text of the first reception-like section (its subsections included)."""
    wanted = RECEPTION_HEADINGS.get(lang, RECEPTION_HEADINGS["en"])
    lines = extract.splitlines()
    for i, line in enumerate(lines):
        m = _HEADING.match(line)
        if not m or m.group(2).casefold() not in wanted:
            continue
        level = len(m.group(1))
        body: list[str] = []
        for nxt in lines[i + 1:]:
            h = _HEADING.match(nxt)
            if h and len(h.group(1)) <= level:
                break
            if not h and nxt.strip():
                body.append(nxt.strip())
        if body:
            return m.group(2), "\n\n".join(body)
    return None, None


def excerpt(text: str, limit: int = EXCERPT_CHARS) -> str:
    """Whole paragraphs up to the limit; the last one cut at a sentence end."""
    out = ""
    for para in text.split("\n\n"):
        candidate = f"{out}\n\n{para}" if out else para
        if len(candidate) <= limit:
            out = candidate
            continue
        if not out:  # first paragraph alone is too long: cut at the last sentence that fits
            cut = para[:limit]
            end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
            out = cut[: end + 1] if end > limit // 3 else cut.rsplit(" ", 1)[0] + " …"
        break
    return out


def _template_body(wikitext: str, start: int) -> str:
    depth, i = 0, start
    while i < len(wikitext) - 1:
        pair = wikitext[i:i + 2]
        if pair == "{{":
            depth += 1
            i += 2
            continue
        if pair == "}}":
            depth -= 1
            i += 2
            if depth == 0:
                return wikitext[start + 2:i - 2]
            continue
        i += 1
    return ""


def _split_params(body: str) -> list[str]:
    """Split a template body at top-level pipes (not inside [[…]] or {{…}})."""
    parts, depth, cur = [], 0, []
    i = 0
    while i < len(body):
        two = body[i:i + 2]
        if two in ("{{", "[["):
            depth += 1
            cur.append(two)
            i += 2
            continue
        if two in ("}}", "]]"):
            depth -= 1
            cur.append(two)
            i += 2
            continue
        if body[i] == "|" and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(body[i])
        i += 1
    parts.append("".join(cur))
    return ["|" + p for p in parts[1:]]


def clean_wikitext(s: str) -> str:
    s = re.sub(r"<ref[^>]*/>", "", s)
    s = re.sub(r"<ref[^>]*>.*?</ref>", "", s, flags=re.DOTALL)
    s = re.sub(r"<!--.*?-->", "", s, flags=re.DOTALL)
    s = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", s)
    s = re.sub(r"\{\{(?:nowrap|small)\|([^}]*)\}\}", r"\1", s, flags=re.IGNORECASE)
    s = re.sub(r"\{\{[^}]*\}\}", "", s)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", s.replace("'''", "").replace("''", "")).strip()


def _score(raw: str) -> dict:
    m = re.search(r"\{\{\s*rating\s*\|\s*([\d.]+)\s*\|\s*([\d.]+)", raw, re.IGNORECASE)
    if m:
        return {"score": float(m.group(1)), "max": float(m.group(2))}
    text = clean_wikitext(raw)
    m = re.fullmatch(r"([\d.]+)\s*/\s*([\d.]+)", text)
    if m:
        return {"score": float(m.group(1)), "max": float(m.group(2))}
    return {"text": text[:40]} if text else {}


def parse_ratings(wikitext: str) -> list[dict]:
    m = _RATING_TEMPLATE.search(wikitext)
    if not m:
        return []
    names: dict[int, str] = {}
    scores: dict[int, dict] = {}
    for part in _split_params(_template_body(wikitext, m.start())):
        p = _PARAM.match(part)
        if not p:
            continue
        n = int(p.group(2))
        if p.group(3):
            scores[n] = _score(p.group(4))
        else:
            names[n] = clean_wikitext(p.group(4))
    out = []
    for n in sorted(names):
        score = scores.get(n) or {}
        if names[n] and score:
            out.append({"source": names[n], **score})
    return out[:MAX_RATINGS]


def infobox_artist_matches(wikitext: str, artist: str) -> bool:
    m = re.search(r"\{\{\s*Infobox (?:album|Musikalbum)", wikitext, re.IGNORECASE)
    if not m:
        return False
    for part in _split_params(_template_body(wikitext, m.start())):
        p = re.match(r"\|\s*(artist|Interpret)\s*=\s*(.*)$", part, re.IGNORECASE | re.DOTALL)
        if p:
            got = normalize(clean_wikitext(p.group(2)))
            want = normalize(artist)
            return bool(got and want) and (want in got or got in want or similarity(got, want) >= 0.85)
    return False
