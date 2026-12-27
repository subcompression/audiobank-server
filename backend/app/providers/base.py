"""Provider interfaces and result DTOs.

Contract for every provider method:
  * returns a result            -> found        (fetch_state.status = "ok")
  * returns None / empty list   -> definitively not found (status = "not_found")
  * raises RateLimitedError     -> retry later  (status = "rate_limited")
  * raises ProviderDisabledError-> not configured, do not record a miss
  * raises ProviderError        -> transient or parse failure (status = "error")

Providers never touch the database; the enrichment service (step 2) maps
results onto app.db.models and maintains fetch_state.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import ClassVar

# ----------------------------------------------------------------- errors


class ProviderError(Exception):
    def __init__(self, provider: str, message: str) -> None:
        super().__init__(f"[{provider}] {message}")
        self.provider = provider


class RateLimitedError(ProviderError):
    def __init__(self, provider: str, retry_after_s: float | None = None) -> None:
        super().__init__(provider, f"rate limited (retry after {retry_after_s}s)")
        self.retry_after_s = retry_after_s


class ProviderDisabledError(ProviderError):
    pass


class BlockedByRobotsError(ProviderError):
    pass


class BotCheckError(ProviderError):
    """The site refuses automated requests (bot check or 403). Never worked around: the source is off."""


# ---------------------------------------------------------------- queries


@dataclass(frozen=True, slots=True)
class ArtistQuery:
    name: str
    mbid: str | None = None
    wikidata_id: str | None = None


@dataclass(frozen=True, slots=True)
class AlbumQuery:
    artist: str
    title: str
    year: int | None = None
    mbid_release_group: str | None = None


# ---------------------------------------------------------------- results


@dataclass(slots=True)
class ReviewResult:
    source: str
    url: str
    headline: str | None = None
    author: str | None = None
    published_at: datetime | None = None
    score: float | None = None
    score_max: float | None = None
    accolade: str | None = None
    excerpt: str | None = None
    match_confidence: float = 0.0
    # other outlets' scores quoted by the source (Wikipedia ratings box): {"source", "score"/"max" or "text"}
    ratings: list[dict] | None = None

    @property
    def score_normalized(self) -> int | None:
        if self.score is None or not self.score_max:
            return None
        return round(100 * self.score / self.score_max)


@dataclass(slots=True)
class BioResult:
    source: str
    lang: str
    title: str
    summary: str
    source_url: str
    content_html: str | None = None
    license: str | None = None
    wikidata_id: str | None = None
    # lead section as paragraphs of segments: {"t": text} or {"t": text, "a": artist name, "mbid": …}
    paragraphs: list[list[dict]] | None = None
    image_url: str | None = None  # Wikimedia Commons only (freely licensed)
    image_page: str | None = None  # file description page (author, licence)


@dataclass(slots=True)
class TagResult:
    name: str
    weight: int = 0


@dataclass(slots=True)
class SimilarArtistResult:
    name: str
    mbid: str | None = None
    match: float = 0.0


@dataclass(slots=True)
class ArtistContext:
    source: str
    name: str
    mbid: str | None = None
    url: str | None = None
    listeners: int | None = None
    playcount: int | None = None
    tags: list[TagResult] = field(default_factory=list)
    similar: list[SimilarArtistResult] = field(default_factory=list)


@dataclass(slots=True)
class ArtistInfo:
    mbid: str
    name: str
    sort_name: str | None = None
    disambiguation: str | None = None
    wikidata_id: str | None = None
    credited_as: str | None = None  # name printed on the release, e.g. "Ryo Fukui" for "福居良"


@dataclass(slots=True)
class ReleaseGroupMatch:
    mbid: str
    title: str
    artist_credit: str
    artists: list[ArtistInfo] = field(default_factory=list)
    primary_type: str | None = None
    first_release_year: int | None = None
    score: int = 0  # MusicBrainz search score 0..100


@dataclass(slots=True)
class CreditResult:
    artist_name: str
    artist_mbid: str | None
    role: str
    role_detail: str | None = None
    scope: str = "release"  # release | recording
    recording_mbid: str | None = None
    recording_title: str | None = None
    disc_number: int | None = None
    track_number: int | None = None


@dataclass(slots=True)
class PlaceResult:
    name: str
    mbid: str | None
    role: str
    begin_date: str | None = None
    end_date: str | None = None


@dataclass(slots=True)
class AlbumCredits:
    release_group_mbid: str
    release_mbid: str
    label: str | None = None
    catalog_number: str | None = None
    credits: list[CreditResult] = field(default_factory=list)
    places: list[PlaceResult] = field(default_factory=list)


# ------------------------------------------------------------- interfaces


class Provider(ABC):
    name: ClassVar[str]


class ReviewProvider(Provider):
    """Pitchfork, Uncut, ... – one review per album at most."""

    @abstractmethod
    async def find_review(self, query: AlbumQuery) -> ReviewResult | None: ...


class BioProvider(Provider):
    """Long-form artist biographies (Wikipedia)."""

    @abstractmethod
    async def get_bio(self, query: ArtistQuery) -> BioResult | None: ...


class ArtistContextProvider(Provider):
    """Tags, similar artists, listener stats (ListenBrainz)."""

    @abstractmethod
    async def get_artist_context(self, query: ArtistQuery) -> ArtistContext | None: ...


class CreditsProvider(Provider):
    """Identity resolution and detailed credits (MusicBrainz)."""

    @abstractmethod
    async def search_release_groups(self, query: AlbumQuery, limit: int = 5) -> list[ReleaseGroupMatch]: ...

    @abstractmethod
    async def get_album_credits(self, release_group_mbid: str) -> AlbumCredits | None: ...

    @abstractmethod
    async def lookup_artist(self, mbid: str) -> ArtistInfo | None: ...
