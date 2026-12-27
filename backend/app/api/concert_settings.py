"""Where concerts are looked for: place and radius, and the venues whose programmes are read."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/concerts/search", tags=["concerts"])


class Prefs(BaseModel):
    city: str = Field(min_length=2, max_length=100)
    radius_km: int = Field(ge=5, le=300)
    search_venues: bool = True


class NewVenue(BaseModel):
    url: str = Field(min_length=4, max_length=500)
    name: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=100)


class Toggle(BaseModel):
    id: str = Field(max_length=300)
    enabled: bool


def _view(request: Request) -> dict:
    service = request.app.state.concerts
    return {"city": service.city, "radius_km": service.radius_km, "located": service.geo is not None,
            "search_venues": service.search_venues, **service.venues.view()}


@router.get("")
async def settings(request: Request) -> dict:
    return _view(request)


@router.put("")
async def save(prefs: Prefs, request: Request) -> dict:
    if not await request.app.state.concerts.set_prefs(prefs.city, prefs.radius_km, prefs.search_venues):
        raise HTTPException(400, f"„{prefs.city}“ wurde nicht gefunden.")
    return _view(request)


@router.post("/venues")
async def add_venue(venue: NewVenue, request: Request) -> dict:
    try:
        added = await request.app.state.concerts.venues.add(venue.url, venue.name, venue.city)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {**_view(request), "added": added}


@router.put("/venues")
async def toggle_venue(toggle: Toggle, request: Request) -> dict:
    if not await request.app.state.concerts.venues.set_enabled(toggle.id, toggle.enabled):
        raise HTTPException(404, "Dieses Haus ist nicht mehr in der Liste.")
    return _view(request)


@router.delete("/venues/{venue_id}")
async def remove_venue(venue_id: str, request: Request) -> dict:
    if not await request.app.state.concerts.venues.remove(venue_id):
        raise HTTPException(404, "Dieses Haus ist nicht mehr in der Liste.")
    return _view(request)
