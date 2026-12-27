"""Uncut album reviews (WordPress, markup verified 2026-12).

* Review URLs end in a numeric post id (/reviews/<slug>-12345/ or
  /reviews/album/<slug>-12345/), so they cannot be guessed; lookup uses the
  RSS feed and the WordPress site search.
* Rating is schema.org microdata (itemprop="reviewRating", ratingValue/bestRating,
  out of 10) – handled generically in jsonld.extract_article.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin

from app.providers.base import AlbumQuery, ProviderError
from app.providers.jsonld import ArticleData
from app.providers.matching import strip_edition
from app.providers.review_common import HtmlReviewProvider

BASE = "https://www.uncut.co.uk"
TEN_POINT_SCALE_FROM = 2013
_REVIEW_LINK = re.compile(r'href="(https://www\.uncut\.co\.uk/reviews/(?:album/)?[a-z0-9\-]+-\d+/)"')


class UncutProvider(HtmlReviewProvider):
    name = "uncut"
    feed_url = f"{BASE}/reviews/album/feed/"
    default_score_max = 10.0

    async def search_urls(self, query: AlbumQuery) -> list[str]:
        resp = await self.http.get(
            self.name,
            f"{BASE}/",
            params={"s": f"{query.artist} {strip_edition(query.title)}"},
            min_interval_s=self.min_interval_s,
            respect_robots=True,
        )
        self.check_forbidden(resp)
        if resp.is_error:
            raise ProviderError(self.name, f"search HTTP {resp.status_code}")
        links = list(dict.fromkeys(_REVIEW_LINK.findall(resp.text)))
        return [urljoin(BASE, link) for link in links[:3]]

    def parse_extra(self, html: str, art: ArticleData) -> str | None:
        # Archive reviews were star ratings out of 5, but the site template always
        # emits bestRating=10 (seen: 2008 review "4" of "10"). ASSUMPTION to verify:
        # everything before TEN_POINT_SCALE_FROM with a value <= 5 is out of 5.
        if (
            art.rating is not None
            and art.rating <= 5
            and art.published_at is not None
            and art.published_at.year < TEN_POINT_SCALE_FROM
        ):
            art.best_rating = 5.0
        return None
