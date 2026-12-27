from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.config import Settings
from app.providers.base import ArtistContextProvider, BioProvider, CreditsProvider, ReviewProvider
from app.providers.http import ProviderHttp
from app.providers.listenbrainz import ListenBrainzProvider
from app.providers.musicbrainz import MusicBrainzProvider
from app.providers.pitchfork import PitchforkProvider
from app.providers.uncut import UncutProvider
from app.providers.wikipedia import WikipediaProvider
from app.providers.wikipedia_reception import WikipediaReceptionProvider


@dataclass(slots=True)
class Providers:
    reviews: list[ReviewProvider]
    bio: BioProvider
    context: ArtistContextProvider
    credits: CreditsProvider


def build_providers(settings: Settings, http: ProviderHttp) -> Providers:
    press = settings.scrapers_enabled and settings.press_reviews_enabled
    return Providers(
        reviews=[
            PitchforkProvider(http, data_dir=Path(settings.data_dir), enabled=press,
                              min_interval_s=settings.scraper_min_interval_s),
            UncutProvider(http, enabled=press, min_interval_s=settings.uncut_min_interval_s,
                          forbidden_backoff_s=settings.uncut_forbidden_backoff_s),
            WikipediaReceptionProvider(http, settings.wikipedia_lang_list, enabled=settings.contact != "unset"),
        ],
        bio=WikipediaProvider(http, settings.wikipedia_lang_list),
        context=ListenBrainzProvider(http, token=settings.listenbrainz_token),
        credits=MusicBrainzProvider(http),
    )
