"""Artist biographies from Wikipedia (preferred language order, e.g. en -> de).

Resolution:
  * with wikidata_id (from MusicBrainz url-rels): exact sitelink per language
  * without: try "<name> (band)", "<name> (musician)", "<name>" and accept the
    first non-disambiguation page whose short description looks musical.

Besides the plain summary, the lead section is fetched with its links. Wikidata tells
which link targets are people or musical groups – only those become artist links in
the app (places, labels, genres stay plain text).
"""

from __future__ import annotations

import hashlib
import logging
import re
from urllib.parse import quote, unquote, urlsplit

from bs4 import BeautifulSoup, NavigableString, Tag

from app.providers.base import ArtistQuery, BioProvider, BioResult, ProviderError, RateLimitedError
from app.providers.http import ProviderHttp

log = logging.getLogger(__name__)

_MUSIC_HINT = re.compile(
    r"band|musician|singer|rapper|composer|songwriter|producer|\bdj\b|group|duo|trio|quartet|ensemble|"
    r"orchestra|pianist|guitarist|saxophonist|trumpeter|drummer|bassist|violinist|vocalist|"
    r"musiker|sänger|komponist|rapper|produzent|pianist|gitarrist|schlagzeuger|bassist",
    re.IGNORECASE,
)
_QID = re.compile(r"^Q\d+$")
_FEAT = re.compile(r" (feat\.?|featuring|ft\.) ", re.IGNORECASE)


_ARTICLE_LAST = re.compile(r"^(?P<rest>[^,]+), (?P<article>The|Die|Der|Das|Les|Los|Las|La|Le|El|Il)$", re.IGNORECASE)


def display_name(name: str) -> str:
    """Lyrion's sort form back to the name: "Allman Brothers Band, The" -> "The Allman Brothers Band"."""
    m = _ARTICLE_LAST.match(name.strip())
    return f"{m.group('article')} {m.group('rest')}" if m else name


def is_combined_name(name: str) -> bool:
    """LMS joins several track artists as "A, B"; band names with commas end in "& X" / "and X"
    (Earth, Wind & Fire; Crosby, Stills, Nash & Young). "Band, The" is one band in sort form."""
    name = display_name(name)
    if _FEAT.search(name):
        return True
    return ", " in name and not re.search(r" (&|and|und) ", name)


_COMMONS_THUMBABLE = (".jpg", ".jpeg", ".png", ".webp", ".gif")
WIKIDATA_THUMB = 500  # Wikidata gives no image size; 500 px exists for nearly every photo (larger can be refused)


def wikidata_image(entity: dict) -> tuple[str | None, str | None]:
    """The item's main image (P18). It always lives on Wikimedia Commons, so it is freely licensed –
    the fallback when the Wikipedia article leads with a non-free picture or none."""
    for claim in (entity.get("claims") or {}).get("P18") or []:
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if not isinstance(value, str) or not value.strip():
            continue
        filename = value.strip().replace(" ", "_")
        if not filename.lower().endswith(_COMMONS_THUMBABLE):
            continue  # tif/svg/pdf: no plain photo thumbnail
        h = hashlib.md5(filename.encode("utf-8")).hexdigest()
        q = quote(filename)
        url = f"{COMMONS_PREFIX}thumb/{h[0]}/{h[:2]}/{q}/{WIKIDATA_THUMB}px-{q}"
        return url, f"https://commons.wikimedia.org/wiki/File:{q}"
    return None, None
_PAREN = re.compile(r"\s*\([^)]*\)$")
_WS = re.compile(r"\s+")
MAX_PARAGRAPHS = 6
MAX_LINKS = 120
IMAGE_WIDTH = 960  # Wikimedia only renders listed thumbnail steps (…, 500, 960, 1280 …); 800 is refused with 400
_THUMB_STEPS = (120, 250, 330, 500, 960, 1280, 1920)
COMMONS_PREFIX = "https://upload.wikimedia.org/wikipedia/commons/"
IMAGE_HOSTS = ("upload.wikimedia.org", "thumb.wikimedia.org")  # the only hosts the image proxy fetches from
SPARQL_URL = "https://query.wikidata.org/sparql"
WIKI_INTERVAL_S = 1.0  # Wikimedia answers 429 (Retry-After 15 s) to faster bulk clients


def artist_name_from_title(title: str) -> str:
    """'Nirvana (band)' -> 'Nirvana'."""
    return _PAREN.sub("", title).strip()


def is_wiki_error(text: str) -> bool:
    """MediaWiki's own complaints about a broken page ("Cite error: …", "Script error: …") – not article text."""
    return bool(_WIKI_ERROR.match(text.strip()))


_WIKI_ERROR = re.compile(
    r"^(Cite error|Script error|Lua error|Expression error|Einzelnachweisfehler|Fehler bei Vorlage)\b", re.IGNORECASE
)


def parse_lead(html: str) -> list[list[dict]]:
    """Paragraphs of the lead section as text segments; article links keep their target title."""
    soup = BeautifulSoup(html, "html.parser")
    for junk in soup.select(
        "sup, style, .mw-ref, .noprint, .mw-empty-elt, .IPA, .rt-commentedText, .error, .mw-ext-cite-error, .scribunto-error"
    ):
        junk.decompose()
    root = soup.select_one(".mw-parser-output") or soup
    paragraphs: list[list[dict]] = []

    def walk(node, out: list[dict]) -> None:
        for child in node.children:
            if isinstance(child, NavigableString):
                out.append({"t": str(child)})
            elif isinstance(child, Tag):
                target = _wiki_target(child.get("href")) if child.name == "a" else None
                if target:
                    out.append({"t": child.get_text(), "w": target})
                else:
                    walk(child, out)

    for p in root.find_all("p", recursive=False):
        segs: list[dict] = []
        walk(p, segs)
        segs = _merge(segs)
        text = "".join(s["t"] for s in segs).strip()
        if text and not is_wiki_error(text):
            paragraphs.append(segs)
        if len(paragraphs) >= MAX_PARAGRAPHS:
            break
    return paragraphs


def _wiki_target(href) -> str | None:
    if not isinstance(href, str) or not href.startswith("/wiki/"):
        return None
    title = unquote(href[len("/wiki/"):].split("#")[0]).replace("_", " ").strip()
    if not title or ":" in title:  # File:, Help:, Category: …
        return None
    return title


def _merge(segs: list[dict]) -> list[dict]:
    """Collapse whitespace and join neighbouring plain-text pieces."""
    out: list[dict] = []
    for seg in segs:
        seg = {**seg, "t": _WS.sub(" ", seg["t"])}
        if not seg["t"]:
            continue
        if out and "w" not in seg and "w" not in out[-1]:
            out[-1]["t"] += seg["t"]
        else:
            out.append(seg)
    if out:
        out[0]["t"] = out[0]["t"].lstrip()
        out[-1]["t"] = out[-1]["t"].rstrip()
    return [s for s in out if s["t"]]


def allowed_thumb(url: str) -> str:
    """Move a Commons thumbnail URL to a width Wikimedia still renders (stored URLs used 800px)."""
    m = re.search(r"/(\d+)px-", url)
    if not m or int(m.group(1)) in _THUMB_STEPS:
        return url
    width = next((s for s in _THUMB_STEPS if s >= int(m.group(1))), _THUMB_STEPS[-1])
    return url[: m.start()] + f"/{width}px-" + url[m.end():]


def commons_image(data: dict) -> tuple[str | None, str | None]:
    """Freely licensed image (Wikimedia Commons) from a REST summary – local non-free files are skipped."""
    original = ((data.get("originalimage") or {}).get("source") or "").split("?")[0]
    if not original.startswith(COMMONS_PREFIX):
        return None, None
    filename = unquote(original.rsplit("/", 1)[-1])
    page = f"https://commons.wikimedia.org/wiki/File:{quote(filename)}"
    thumb = ((data.get("thumbnail") or {}).get("source") or "").split("?")[0]
    width = int((data.get("originalimage") or {}).get("width") or 0)
    if width > IMAGE_WIDTH and re.search(r"/\d+px-", thumb):
        return re.sub(r"/\d+px-", f"/{IMAGE_WIDTH}px-", thumb), page
    return original, page


class WikipediaProvider(BioProvider):
    name = "wikipedia"

    def __init__(self, http: ProviderHttp, langs: list[str]) -> None:
        self.http = http
        self.langs = langs

    async def get_bio(self, query: ArtistQuery) -> BioResult | None:
        name = display_name(query.name)
        if not query.wikidata_id and is_combined_name(name):
            return None  # "Bill Evans, Jim Hall" / "A feat. B": several people, no single article
        entity = await self._entity(query.wikidata_id) if query.wikidata_id else {}
        sitelinks = {k: v["title"] for k, v in (entity.get("sitelinks") or {}).items()}
        for lang in self.langs:
            if query.wikidata_id:
                title = sitelinks.get(f"{lang}wiki")
                candidates = [title] if title else []
            else:
                candidates = [f"{name} (band)", f"{name} (musician)", name]
            for title in candidates:
                bio = await self._summary(lang, title, require_music_hint=not query.wikidata_id)
                if bio:
                    bio.wikidata_id = query.wikidata_id or bio.wikidata_id
                    bio.paragraphs = await self._linked_lead(lang, bio.title)
                    if not bio.image_url and bio.wikidata_id and _QID.match(bio.wikidata_id):
                        await self._wikidata_photo(bio, entity if query.wikidata_id else None)
                    return bio
        return None

    async def _wikidata_photo(self, bio: BioResult, entity: dict | None) -> None:
        """No free picture in the article: take Wikidata's main image. A failure keeps the bio."""
        try:
            if entity is None:
                entity = await self._entity(bio.wikidata_id)
        except RateLimitedError:
            raise
        except ProviderError as exc:
            log.info("wikidata image for %s unavailable: %r", bio.wikidata_id, exc)
            return
        bio.image_url, bio.image_page = wikidata_image(entity)

    async def item_of(self, mbid: str) -> str | None:
        """The Wikidata item that names this MusicBrainz artist id: the exact person without asking MusicBrainz.
        None when there is none, or more than one."""
        resp = await self.http.get(
            self.name, "https://www.wikidata.org/w/api.php", min_interval_s=WIKI_INTERVAL_S,
            params={"action": "query", "list": "search", "srsearch": f"haswbstatement:P434={mbid}",
                    "srlimit": 2, "format": "json"},
        )
        if resp.is_error:
            raise ProviderError(self.name, f"wikidata HTTP {resp.status_code}")
        found = [r["title"] for r in (resp.json().get("query") or {}).get("search") or []]
        return found[0] if len(found) == 1 and _QID.match(found[0]) else None

    async def _entity(self, qid: str) -> dict:
        resp = await self.http.get(
            self.name, f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json", min_interval_s=WIKI_INTERVAL_S
        )
        if resp.status_code == 404:
            return {}
        if resp.is_error:
            raise ProviderError(self.name, f"wikidata HTTP {resp.status_code}")
        data = resp.json().get("entities", {})
        # a redirected item comes back under its new id
        return data.get(qid) or next(iter(data.values()), {})

    async def _summary(self, lang: str, title: str, *, require_music_hint: bool) -> BioResult | None:
        url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote(title.replace(' ', '_'), safe='')}"
        resp = await self.http.get(self.name, url, min_interval_s=WIKI_INTERVAL_S)
        if resp.status_code == 404:
            return None
        if resp.is_error:
            raise ProviderError(self.name, f"HTTP {resp.status_code} for {url}")
        data = resp.json()
        if data.get("type") == "disambiguation" or not data.get("extract"):
            return None
        if require_music_hint and not _MUSIC_HINT.search(f"{data.get('description', '')} {data['extract'][:300]}"):
            return None
        image_url, image_page = commons_image(data)
        return BioResult(
            source=self.name,
            lang=lang,
            title=data.get("title", title),
            summary=data["extract"],
            content_html=data.get("extract_html"),
            source_url=data.get("content_urls", {}).get("desktop", {}).get("page", url),
            license="CC BY-SA 4.0",
            wikidata_id=data.get("wikibase_item"),
            image_url=image_url,
            image_page=image_page,
        )

    # ------------------------------------------------------------ linked lead

    async def _linked_lead(self, lang: str, title: str) -> list[list[dict]] | None:
        """Lead section with person/band links resolved; None if Wikipedia does not deliver it
        (the plain summary is shown then). A failing Wikidata lookup only drops the links."""
        try:
            api = f"https://{lang}.wikipedia.org/w/api.php"
            resp = await self.http.get(self.name, api, min_interval_s=WIKI_INTERVAL_S, params={
                "action": "parse", "page": title, "prop": "text", "section": 0, "redirects": 1,
                "format": "json", "formatversion": 2, "disableeditsection": 1, "disablelimitreport": 1,
            })
            if resp.is_error:
                return None
            html = (resp.json().get("parse") or {}).get("text")
            if not html:
                return None
            paragraphs = parse_lead(html)
        except RateLimitedError:
            raise
        except (ProviderError, ValueError) as exc:
            log.info("lead section for %s:%s unavailable: %r", lang, title, exc)
            return None

        targets = list(dict.fromkeys(s["w"] for p in paragraphs for s in p if "w" in s))[:MAX_LINKS]
        try:
            kinds = await self._classify(lang, targets) if targets else {}
        except RateLimitedError:
            raise  # retried in a few minutes – the stored bio stays until then, instead of 30 days without links
        except (ProviderError, ValueError, KeyError) as exc:
            log.info("link classification for %s:%s failed: %r", lang, title, exc)
            kinds = {}
        for p in paragraphs:
            for seg in p:
                target = seg.pop("w", None)
                if target and target in kinds:
                    final_title, mbid = kinds[target]
                    seg["a"] = artist_name_from_title(final_title)
                    if mbid:
                        seg["mbid"] = mbid
        return paragraphs

    async def _classify(self, lang: str, titles: list[str]) -> dict[str, tuple[str, str | None]]:
        """link title -> (final article title, MusicBrainz id) for people and musical groups."""
        api = f"https://{lang}.wikipedia.org/w/api.php"
        qid_of: dict[str, tuple[str, str]] = {}  # link title -> (final title, qid)
        for i in range(0, len(titles), 50):
            batch = titles[i:i + 50]
            resp = await self.http.get(self.name, api, min_interval_s=WIKI_INTERVAL_S, params={
                "action": "query", "titles": "|".join(batch), "redirects": 1, "prop": "pageprops",
                "ppprop": "wikibase_item", "format": "json", "formatversion": 2,
            })
            if resp.is_error:
                raise ProviderError(self.name, f"pageprops HTTP {resp.status_code}")
            q = resp.json().get("query", {})
            hop = {n["from"]: n["to"] for n in q.get("normalized", [])}
            hop.update({r["from"]: r["to"] for r in q.get("redirects", [])})
            pages = {p["title"]: (p.get("pageprops") or {}).get("wikibase_item") for p in q.get("pages", [])}
            for original in batch:
                final = original
                for _ in range(3):  # normalized -> redirect
                    final = hop.get(final, final)
                qid = pages.get(final)
                if qid and _QID.match(qid):
                    qid_of[original] = (final, qid)
        if not qid_of:
            return {}

        values = " ".join(f"wd:{qid}" for _, qid in set(qid_of.values()))
        # people (Q5) and anything with a MusicBrainz artist id (bands, orchestras, choirs …);
        # direct statements only – subclass paths cost Wikidata too much query time
        sparql = (
            "SELECT DISTINCT ?item ?mbid WHERE { VALUES ?item { " + values + " } "
            "{ ?item wdt:P31 wd:Q5 } UNION { ?item wdt:P434 [] } "
            "OPTIONAL { ?item wdt:P434 ?mbid } }"
        )
        resp = await self.http.get(
            self.name, SPARQL_URL, params={"query": sparql, "format": "json"},
            headers={"Accept": "application/sparql-results+json"}, min_interval_s=1.0, timeout_s=12.0,
        )
        if resp.is_error:
            raise ProviderError(self.name, f"wikidata sparql HTTP {resp.status_code}")
        found: dict[str, str | None] = {}
        for row in resp.json()["results"]["bindings"]:
            qid = urlsplit(row["item"]["value"]).path.rsplit("/", 1)[-1]
            found[qid] = (row.get("mbid") or {}).get("value") or found.get(qid)
        return {
            original: (final, found[qid]) for original, (final, qid) in qid_of.items() if qid in found
        }
