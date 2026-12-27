from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Path, Request

from app.config import Settings
from app.lms.client import LMSClient
from app.providers import Providers
from app.services.artist_groups import ArtistGroups
from app.services.enrichment import EnrichmentService
from app.services.events import EventBus
from app.services.library_sync import LibrarySync
from app.services.zones import ZoneSettingsService


def get_lms(request: Request) -> LMSClient:
    return request.app.state.lms


def get_providers(request: Request) -> Providers:
    return request.app.state.providers


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_zones(request: Request) -> ZoneSettingsService:
    return request.app.state.zones


def get_bus(request: Request) -> EventBus:
    return request.app.state.bus


def get_enrichment(request: Request) -> EnrichmentService:
    return request.app.state.enrichment


def get_library_sync(request: Request) -> LibrarySync:
    return request.app.state.library_sync


def get_artist_groups(request: Request) -> ArtistGroups:
    return request.app.state.artist_groups


LMS = Annotated[LMSClient, Depends(get_lms)]
ProvidersDep = Annotated[Providers, Depends(get_providers)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
Zones = Annotated[ZoneSettingsService, Depends(get_zones)]
Bus = Annotated[EventBus, Depends(get_bus)]
Enrichment = Annotated[EnrichmentService, Depends(get_enrichment)]
LibrarySyncDep = Annotated[LibrarySync, Depends(get_library_sync)]
Groups = Annotated[ArtistGroups, Depends(get_artist_groups)]
# Player ids are MAC addresses (UPnP/AirPlay bridges generate pseudo-MACs).
PlayerId = Annotated[str, Path(pattern=r"^[0-9A-Za-z:._\-]{1,64}$")]
