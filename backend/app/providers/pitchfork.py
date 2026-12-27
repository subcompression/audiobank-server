"""Pitchfork album reviews (markup verified 2026-12).

* Newer reviews: /reviews/albums/<artist-slug>-<album-slug>/  (guessable)
* Older reviews: /reviews/albums/<numeric-id>-<album-slug>/   (no artist in slug)
* /search is disallowed by robots.txt, so older reviews are found through a
  local index built from the monthly sitemaps (/sitemap-YYYY-MM.xml, allowed).
  Past months never change and are cached on disk forever; the background
  worker fills the index slowly, lookups fetch the release year on demand.
* JSON-LD Review carries headline/author/date and itemReviewed.name
  ("Artist: Album") but NO rating. Score and Best New Music flags live in the
  embedded __PRELOADED_STATE__:
  "musicRating":{"isBestNewMusic":true,"isBestNewReissue":false,"score":9.3}
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from app.providers.base import AlbumQuery, ProviderError
from app.providers.http import ProviderHttp
from app.providers.jsonld import ArticleData
from app.providers.matching import normalize, similarity, slugify, strip_edition
from app.providers.review_common import HtmlReviewProvider

log = logging.getLogger(__name__)

BASE = "https://pitchfork.com"
FIRST_MONTH = (1999, 1)
_MUSIC_RATING = re.compile(
    r'"musicRating"\s*:\s*\{\s*"isBestNewMusic"\s*:\s*(true|false)\s*,'
    r'\s*"isBestNewReissue"\s*:\s*(true|false)\s*,\s*"score"\s*:\s*([0-9.]+)'
)
_LOC = re.compile(r"<loc>\s*(https://pitchfork\.com/reviews/albums/[^<\s]+)\s*</loc>")
_ID_PREFIX = re.compile(r"^\d+-")


def _months_until_now() -> list[str]:
    now = datetime.now(UTC)
    y, m = FIRST_MONTH
    out = []
    while (y, m) <= (now.year, now.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _slug_title(url: str) -> str:
    slug = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
    return _ID_PREFIX.sub("", slug).replace("-", " ")


class PitchforkSitemapIndex:
    """month ("2007-10") -> list of album review URLs; persisted as JSON."""

    CURRENT_MONTH_TTL_S = 24 * 3600

    def __init__(self, http: ProviderHttp, cache_file: Path | None, min_interval_s: float) -> None:
        self.http = http
        self.cache_file = cache_file
        self.min_interval_s = min_interval_s
        self.months: dict[str, list[str]] = {}
        self._fetched_at: dict[str, float] = {}
        if cache_file and cache_file.exists():
            try:
                self.months = json.loads(cache_file.read_text("utf-8"))
            except (OSError, ValueError) as exc:
                log.warning("pitchfork sitemap cache unreadable: %r", exc)

    def _save(self) -> None:
        if self.cache_file:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            self.cache_file.write_text(json.dumps(self.months), "utf-8")

    def _is_open_month(self, month: str) -> bool:
        now = datetime.now(UTC)
        return month >= f"{now.year:04d}-{now.month:02d}"

    async def ensure_month(self, month: str) -> bool:
        """Fetch a month's sitemap if missing (or stale for the current month). True if fetched."""
        if month in self.months:
            if not self._is_open_month(month):
                return False
            if time.monotonic() - self._fetched_at.get(month, -1e9) < self.CURRENT_MONTH_TTL_S:
                return False
        resp = await self.http.get(
            "pitchfork", f"{BASE}/sitemap-{month}.xml", min_interval_s=self.min_interval_s, respect_robots=True
        )
        if resp.status_code == 404:
            self.months[month] = []
        elif resp.is_error:
            raise ProviderError("pitchfork", f"sitemap {month}: HTTP {resp.status_code}")
        else:
            self.months[month] = list(dict.fromkeys(_LOC.findall(resp.text)))
        self._fetched_at[month] = time.monotonic()
        self._save()
        return True

    async def ensure_years(self, years: list[int]) -> None:
        for month in _months_until_now():
            if int(month[:4]) in years:
                await self.ensure_month(month)

    async def crawl_step(self) -> bool:
        for month in reversed(_months_until_now()):
            if month not in self.months:
                return await self.ensure_month(month)
        return False

    def candidates(self, query: AlbumQuery, limit: int = 4) -> list[str]:
        title = normalize(strip_edition(query.title))
        artist_title = f"{normalize(query.artist)} {title}"
        title_tokens = set(title.split())
        scored = []
        for urls in self.months.values():
            for url in urls:
                slug = normalize(_slug_title(url))
                if not title_tokens & set(slug.split()):
                    continue
                # old slugs: "in-rainbows"; new slugs: "radiohead-in-rainbows"
                score = max(similarity(slug, title), similarity(slug, artist_title))
                if score >= 0.85:
                    scored.append((score, url))
        scored.sort(reverse=True)
        return [url for _, url in scored[:limit]]


class PitchforkProvider(HtmlReviewProvider):
    name = "pitchfork"
    feed_url = f"{BASE}/feed/feed-album-reviews/rss"
    default_score_max = 10.0

    def __init__(self, http: ProviderHttp, *, data_dir: Path | None = None, **kwargs) -> None:
        super().__init__(http, **kwargs)
        cache = data_dir / "pitchfork_sitemaps.json" if data_dir else None
        self.index = PitchforkSitemapIndex(http, cache, self.min_interval_s)

    def candidate_urls(self, query: AlbumQuery) -> list[str]:
        artist = slugify(query.artist)
        titles = dict.fromkeys([slugify(strip_edition(query.title)), slugify(query.title)])
        return [f"{BASE}/reviews/albums/{artist}-{t}/" for t in titles if t]

    async def search_urls(self, query: AlbumQuery) -> list[str]:
        if query.year:
            await self.index.ensure_years([query.year, query.year + 1])
        return self.index.candidates(query)

    async def background_step(self) -> bool:
        if not self.enabled:
            return False
        return await self.index.crawl_step()

    def parse_extra(self, html: str, art: ArticleData) -> str | None:
        # The first musicRating block belongs to the article itself (recirculation follows later).
        m = _MUSIC_RATING.search(html)
        if not m:
            return None
        best_new_music, best_new_reissue, score = m.groups()
        art.rating = float(score)
        art.best_rating = 10.0
        if best_new_music == "true":
            return "Best New Music"
        if best_new_reissue == "true":
            return "Best New Reissue"
        return None
