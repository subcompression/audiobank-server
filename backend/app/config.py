from __future__ import annotations

from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_NAME = "audiobank"
APP_VERSION = "0.4.0"
LICENSE = "AGPL-3.0-or-later"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Lyrion Music Server
    lms_url: str = "http://localhost:9000"
    lms_username: str | None = None
    lms_password: SecretStr | None = None
    lms_timeout_s: float = 5.0
    lms_cli_port: int = 9090
    lms_events_enabled: bool = True

    # TIDAL via the LMS TIDAL plugin
    tidal_enabled: bool = True
    # player whose TIDAL account is used for search/browse (default: first connected player)
    tidal_player_id: str | None = None

    # Free wishes by voice ("was Jazziges aus den Sechzigern"): a language model on your own computer, run by
    # Ollama. Empty = off. Nothing leaves your network.
    ollama_url: str | None = None  # e.g. http://localhost:11434
    ollama_model: str = "qwen3.5:4b"
    ollama_timeout_s: float = 15.0

    # Backend
    database_url: str = "sqlite+aiosqlite:///./data/linernotes.db"
    data_dir: str = "./data"
    # Upcoming concerts on the home page (keys of your own; without one the section stays off)
    ticketmaster_api_key: SecretStr | None = None
    bandsintown_app_id: str | None = None
    songkick_calendar_url: str | None = None  # your Songkick "tracked artists" iCal feed (webcal:// or https://)
    concerts_city: str | None = None  # "nah" = within concerts_radius_km of this place
    concerts_radius_km: int = 100
    # OpenStreetMap services: place names -> coordinates, and which venues there are. The public servers are
    # shared and limited; whoever runs this for many people needs servers of their own.
    nominatim_url: str = "https://nominatim.openstreetmap.org/search"
    overpass_url: str = "https://overpass-api.de/api/interpreter"
    concert_artists: int = 200  # how many of your most-played/-owned artists are checked
    # ffmpeg for compact offline copies (Opus); empty = look it up on PATH
    ffmpeg_path: str | None = None
    log_level: str = "INFO"
    cors_origins: str = ""
    # public names this server is reached by (comma-separated); addresses and names of the home network always work
    allowed_hosts: str = ""
    # Built PWA (frontend/dist). Empty = auto-detect (../frontend/dist or ./static); "off" = API only.
    frontend_dir: str = ""

    # The music folder as this app sees it, read only, to look for broken files (Settings > Bibliothek).
    # Docker sets it to /music. Not MUSIC_DIR: that is the path on the host.
    music_path: str | None = None

    # Background jobs
    background_enabled: bool = True
    library_sync_interval_s: int = 3600
    # Reviews for the whole library in the background (slow, polite); otherwise only on demand
    background_reviews: bool = True

    # Providers
    contact: str = "unset"
    # where this version's source code is (AGPL section 13); change it when you run a modified version for others
    source_url: str = "https://github.com/subcompression/audiobank-server"
    # your ListenBrainz user name: listening statistics on the home page and artist/album pages
    listenbrainz_user: str | None = None
    # your ListenBrainz user token (listenbrainz.org/settings): real listen counts per album for
    # "Empfohlene Alben"; without it the band falls back to MusicBrainz (number of editions)
    listenbrainz_token: str | None = None
    wikipedia_langs: str = "en,de"
    scraper_min_interval_s: float = 5.0
    # Uncut answers fast crawling with 403: one request every 20 s, and after a 403 a 30 min pause
    uncut_min_interval_s: float = 20.0
    uncut_forbidden_backoff_s: float = 1800.0
    # everything read from ordinary web pages: concert programmes of the venues, and the press reviews below
    scrapers_enabled: bool = True
    # Reviews read directly from the Pitchfork and Uncut sites: off unless you switch them on, their terms are yours to
    # check. The ratings quoted in Wikipedia articles don't depend on this.
    press_reviews_enabled: bool = False

    @field_validator("lms_username", "lms_password", "tidal_player_id", "music_path", "listenbrainz_user", "listenbrainz_token", "ollama_url", mode="before")
    @classmethod
    def _empty_is_none(cls, v):
        return v or None

    @field_validator("nominatim_url", "overpass_url", "source_url", "ollama_model", mode="before")
    @classmethod
    def _empty_is_default(cls, v, info):
        return v or cls.model_fields[info.field_name].default

    @field_validator("lms_url")
    @classmethod
    def _strip_slash(cls, v: str) -> str:
        return v.rstrip("/")

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def allowed_host_list(self) -> list[str]:
        return [h.strip() for h in self.allowed_hosts.split(",") if h.strip()]

    @property
    def wikipedia_lang_list(self) -> list[str]:
        return [lang.strip() for lang in self.wikipedia_langs.split(",") if lang.strip()] or ["en"]

    @property
    def lms_host(self) -> str:
        return urlsplit(self.lms_url).hostname or "localhost"

    @property
    def user_agent(self) -> str:
        # MusicBrainz and Wikimedia require a descriptive UA with contact info.
        return f"{APP_NAME}/{APP_VERSION} (self-hosted music library; {self.contact})"


@lru_cache
def get_settings() -> Settings:
    return Settings()
