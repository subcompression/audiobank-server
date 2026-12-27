"""Shared logic for press-review scrapers.

Lookup order per album:
  1. site RSS feed (cheap, covers recent reviews)
  2. guessed canonical URLs (slug patterns)
  3. site search (provider-specific, optional)
Every candidate article is parsed via JSON-LD/OpenGraph and re-verified
against artist+album before it is accepted, so a redesign or soft-404 page
produces "not found" instead of a wrong review.

Only score, a short excerpt (<= 300 chars) and the link are kept.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import ClassVar
from urllib.parse import urlsplit

import feedparser

from app.providers.base import (
    AlbumQuery,
    ProviderDisabledError,
    ProviderError,
    RateLimitedError,
    ReviewProvider,
    ReviewResult,
)
from app.providers.http import ProviderHttp
from app.providers.jsonld import ArticleData, extract_article
from app.providers.matching import album_match_confidence, truncate

log = logging.getLogger(__name__)


@dataclass(slots=True)
class FeedEntry:
    title: str
    link: str


class HtmlReviewProvider(ReviewProvider):
    feed_url: ClassVar[str | None] = None
    default_score_max: ClassVar[float | None] = 10.0
    min_confidence: ClassVar[float] = 0.8
    feed_ttl_s: ClassVar[float] = 6 * 3600

    def __init__(
        self, http: ProviderHttp, *, min_interval_s: float = 5.0, enabled: bool = True,
        forbidden_backoff_s: float | None = None,
    ) -> None:
        self.http = http
        self.min_interval_s = min_interval_s
        self.enabled = enabled
        # sites that answer too much crawling with 403 (Uncut): pause the whole host instead of
        # recording an error for every album – the albums are retried once the pause is over
        self.forbidden_backoff_s = forbidden_backoff_s
        self._feed_cache: tuple[float, list[FeedEntry]] | None = None

    # ---- hooks for subclasses ------------------------------------------

    def candidate_urls(self, query: AlbumQuery) -> list[str]:
        return []

    async def search_urls(self, query: AlbumQuery) -> list[str]:
        return []

    def parse_extra(self, html: str, art: ArticleData) -> str | None:
        """Site-specific additions; may fill art.rating etc. in place. Returns an accolade."""
        return None

    async def background_step(self) -> bool:
        """Optional slow background work (e.g. index building). Returns True if work was done."""
        return False

    def check_forbidden(self, resp) -> None:
        if resp.status_code == 403 and self.forbidden_backoff_s:
            host = urlsplit(str(resp.url)).netloc
            log.warning("%s: 403 from %s – pausing requests for %.0f min", self.name, host, self.forbidden_backoff_s / 60)
            self.http.limiter.block(host, self.forbidden_backoff_s)
            raise RateLimitedError(self.name, self.forbidden_backoff_s)

    # ---- main flow -------------------------------------------------------

    async def find_review(self, query: AlbumQuery) -> ReviewResult | None:
        if not self.enabled:
            raise ProviderDisabledError(self.name, "scrapers disabled")

        tried: set[str] = set()

        async def try_urls(urls: list[str]) -> ReviewResult | None:
            """Evaluate every candidate and keep the best match (stop early on a clean hit)."""
            best: ReviewResult | None = None
            for url in urls:
                if url in tried:
                    continue
                tried.add(url)
                review = await self.fetch_review(url, query)
                if review and (best is None or review.match_confidence > best.match_confidence):
                    best = review
                if best and best.match_confidence >= 0.95:
                    break
            return best

        feed_hits = sorted(
            (
                (album_match_confidence(query.artist, query.title, e.title), e.link)
                for e in await self._feed_entries()
            ),
            reverse=True,
        )
        feed_urls = [link for conf, link in feed_hits[:2] if conf >= self.min_confidence]

        return (
            await try_urls(feed_urls)
            or await try_urls(self.candidate_urls(query))
            or await try_urls(await self.search_urls(query))
        )

    async def fetch_review(self, url: str, query: AlbumQuery) -> ReviewResult | None:
        resp = await self.http.get(self.name, url, min_interval_s=self.min_interval_s, respect_robots=True)
        if resp.status_code in (404, 410):
            return None
        self.check_forbidden(resp)
        if resp.is_error:
            raise ProviderError(self.name, f"HTTP {resp.status_code} for {url}")

        art = extract_article(resp.text)
        accolade = self.parse_extra(resp.text, art)
        final_url = str(resp.url)
        text_evidence = " ".join(filter(None, [art.item_name, art.headline]))
        confidence = album_match_confidence(query.artist, query.title, text_evidence)
        # Slug evidence only counts together with a real rating (guards against soft-404 pages).
        if art.rating is not None:
            path = urlsplit(final_url).path.replace("-", " ").replace("/", " ")
            confidence = max(confidence, album_match_confidence(query.artist, query.title, path) - 0.05)

        if confidence < self.min_confidence:
            log.debug("%s: rejected %s (confidence %.2f)", self.name, final_url, confidence)
            return None

        return ReviewResult(
            source=self.name,
            url=final_url,
            headline=art.headline,
            author=art.author,
            published_at=art.published_at,
            score=art.rating,
            score_max=(art.best_rating or self.default_score_max) if art.rating is not None else None,
            accolade=accolade,
            excerpt=truncate(art.description),
            match_confidence=round(confidence, 3),
        )

    async def _feed_entries(self) -> list[FeedEntry]:
        if not self.feed_url:
            return []
        if self._feed_cache and time.monotonic() - self._feed_cache[0] < self.feed_ttl_s:
            return self._feed_cache[1]
        entries: list[FeedEntry] = []
        try:
            resp = await self.http.get(self.name, self.feed_url, min_interval_s=self.min_interval_s)
            self.check_forbidden(resp)
            if resp.is_success:
                parsed = feedparser.parse(resp.content)
                entries = [
                    FeedEntry(title=e.get("title", ""), link=e.get("link", ""))
                    for e in parsed.entries
                    if e.get("link")
                ]
            else:
                log.warning("%s feed returned HTTP %s", self.name, resp.status_code)
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001 - feed is an optimisation, never fatal
            log.warning("%s feed failed: %r", self.name, exc)
        self._feed_cache = (time.monotonic(), entries)
        return entries
