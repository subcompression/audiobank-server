"""Markup-independent article extraction via schema.org JSON-LD and OpenGraph.

Relying on structured data instead of CSS selectors keeps review scrapers
working across site redesigns.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from bs4 import BeautifulSoup


@dataclass(slots=True)
class ArticleData:
    headline: str | None = None
    description: str | None = None
    author: str | None = None
    published_at: datetime | None = None
    rating: float | None = None
    best_rating: float | None = None
    item_name: str | None = None  # name of the reviewed item (album)


def _iter_nodes(data: Any):
    if isinstance(data, list):
        for item in data:
            yield from _iter_nodes(item)
    elif isinstance(data, dict):
        yield data
        if "@graph" in data:
            yield from _iter_nodes(data["@graph"])


def _types(node: dict) -> set[str]:
    t = node.get("@type", [])
    return set(t) if isinstance(t, list) else {t}


def _author(value: Any) -> str | None:
    if isinstance(value, list):
        names = [_author(v) for v in value]
        return ", ".join(n for n in names if n) or None
    if isinstance(value, dict):
        return value.get("name")
    return value if isinstance(value, str) else None


def _date(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def extract_article(html: str) -> ArticleData:
    soup = BeautifulSoup(html, "html.parser")
    out = ArticleData()

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for node in _iter_nodes(data):
            types = _types(node)
            if not types & {"Review", "CriticReview", "NewsArticle", "Article", "ReviewNewsArticle"}:
                continue
            out.headline = out.headline or node.get("headline") or node.get("name")
            out.description = out.description or node.get("description")
            out.author = out.author or _author(node.get("author"))
            out.published_at = out.published_at or _date(node.get("datePublished"))
            rating = node.get("reviewRating")
            if isinstance(rating, dict) and out.rating is None:
                out.rating = _float(rating.get("ratingValue"))
                out.best_rating = _float(rating.get("bestRating"))
            item = node.get("itemReviewed")
            if isinstance(item, dict) and not out.item_name:
                out.item_name = item.get("name")

    # schema.org microdata fallback (e.g. WordPress review plugins: itemprop="reviewRating")
    if out.rating is None:
        rating_el = soup.find(attrs={"itemprop": "reviewRating"})
        if rating_el:
            value = rating_el.find(attrs={"itemprop": "ratingValue"})
            best = rating_el.find(attrs={"itemprop": "bestRating"})
            out.rating = _float(value.get("content") or value.get_text()) if value else None
            out.best_rating = _float(best.get("content") or best.get_text()) if best else None
            review_el = rating_el.find_parent(attrs={"itemprop": "review"}) or rating_el.parent
            author_el = review_el.find(attrs={"itemprop": "author"}) if review_el else None
            name_el = author_el.find(attrs={"itemprop": "name"}) if author_el else None
            if name_el and not out.author:
                out.author = name_el.get("content") or name_el.get_text(strip=True)

    def meta(prop: str) -> str | None:
        tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        return tag.get("content") if tag else None

    out.headline = out.headline or meta("og:title") or (soup.title.string.strip() if soup.title else None)
    out.description = out.description or meta("og:description") or meta("description")
    out.published_at = out.published_at or _date(meta("article:published_time"))
    out.author = out.author or meta("author")
    return out
