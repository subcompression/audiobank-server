"""The TIDAL page (burger menu): News, Discover, Playlists and My Collection, built from the
TIDAL plugin's own menu (see app.lms.tidal for the CLI).

The plugin's menu, seen live 2026-12 (German, localised by Lyrion):

* Hauptmenü – TIDAL's home feed: "Individuelle Mixe", "Neue Alben-Vorschläge für dich",
  "Beliebte Playlisten bei TIDAL", "Deine Lieblingskünstler" … (folders of albums/playlists/artists)
* Featured – Neu / Empfohlen / Top / Deutsch / Exklusiv, each with Wiedergabelisten / Alben / Titel
* Wiedergabelisten, Alben, Titel, Interpreten – your collection
* Stilrichtungen (genres), Stimmungen (moods) – folders with Wiedergabelisten / Alben / Titel

Folders are found by name (de/en, normalised). Each section shows the first items of one
folder; "Mehr" opens the folder itself (/api/tidal/browse). Item ids carry the plugin's
session and position, so a page is cached briefly and rebuilt from the menu after that.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Literal

from app.lms.tidal import TidalClient, TidalItem
from app.providers.matching import normalize

log = logging.getLogger(__name__)

Tab = Literal["news", "discover", "playlists", "collection"]
TABS: tuple[Tab, ...] = ("news", "discover", "playlists", "collection")
PAGE_TTL_S = 900
SECTION_ITEMS = 15
PARALLEL = 4  # menu requests at once – Lyrion answers them one by one anyway

MAIN = {"hauptmenu", "home", "main menu"}
FEATURED = {"featured", "features"}
PLAYLISTS = {"wiedergabelisten", "playlists", "playlisten"}
ALBUMS = {"alben", "albums"}
ARTISTS = {"interpreten", "artists", "kunstler"}
GENRES = {"stilrichtungen", "genres"}
MOODS = {"stimmungen", "moods"}
# home feed sections left out: the mixes are on the start page already, the history is yours
NEWS_SKIP = {"individuelle mixe", "custom mixes", "dein horverlauf", "your listening history"}
ARTIST_WORDS = ("interpret", "kunstler", "artist")


def kind_of(item: TidalItem, *, artists: bool = False) -> str:
    """album / playlist / mix / track / artist / folder – what tapping the item should open."""
    url = item.url or ""
    for k in ("album", "playlist", "mix", "artist"):
        if url.startswith(f"tidal://{k}:"):
            return k
    if item.type == "audio":
        return "track"
    if artists and item.type == "outline":
        return "artist"
    return "folder"


def _find(items: list[TidalItem], names: set[str]) -> TidalItem | None:
    return next((i for i in items if normalize(i.title) in names), None)


def _is_artists(title: str) -> bool:
    key = normalize(title)
    return any(w in key for w in ARTIST_WORDS)


def card(item: TidalItem, *, artists: bool = False) -> dict:
    return {**item.public(), "kind": kind_of(item, artists=artists)}


class TidalPages:
    def __init__(self, tidal: TidalClient) -> None:
        self.tidal = tidal
        self._cache: dict[tuple[str, Tab], tuple[float, dict]] = {}
        self._sem = asyncio.Semaphore(PARALLEL)

    def forget(self) -> None:
        """Drop the cached pages, e.g. after the user saved a playlist."""
        self._cache.clear()

    async def _items(self, player: str, item_id: str | None) -> list[TidalItem]:
        async with self._sem:
            return await self.tidal.items(player, item_id, count=SECTION_ITEMS)

    async def _section(self, player: str, folder: TidalItem, title: str | None = None) -> dict | None:
        artists = _is_artists(title or folder.title)
        items = await self._items(player, folder.item_id)
        if not items:
            return None
        # in a feed section an "outline" without a link is an artist ("Indie Americana & mehr": Kevin Morby)
        return {"title": title or folder.title, "item_id": folder.item_id, "layout": "artists" if artists else "cards",
                "items": [card(i, artists=True) for i in items[:SECTION_ITEMS]]}

    async def _featured(self, player: str, top: list[TidalItem], wanted: set[str]) -> list[dict]:
        """Featured → (Neu, Empfohlen, …) → the "Alben" or "Wiedergabelisten" folder of each."""
        featured = _find(top, FEATURED)
        if featured is None:
            return []
        groups = await self._items(player, featured.item_id)

        async def one(group: TidalItem) -> dict | None:
            folder = _find(await self._items(player, group.item_id), wanted)
            label = "Alben" if wanted is ALBUMS else "Playlists"
            return await self._section(player, folder, f"{group.title}: {label}") if folder else None

        return [s for s in await asyncio.gather(*(one(g) for g in groups)) if s]

    async def _tiles(self, player: str, top: list[TidalItem], names: set[str], title: str) -> dict | None:
        folder = _find(top, names)
        if folder is None:
            return None
        items = await self._items(player, folder.item_id)
        return {"title": title, "item_id": folder.item_id, "layout": "tiles",
                "items": [card(i) for i in items]} if items else None

    async def page(self, tab: Tab, *, player_id: str | None = None) -> dict:
        player = await self.tidal.pick_player(player_id)
        cached = self._cache.get((player, tab))
        if cached and time.monotonic() - cached[0] < PAGE_TTL_S:
            return cached[1]
        top = await self._items(player, None)
        sections: list[dict | None] = []
        if tab == "news":
            main = _find(top, MAIN)
            folders = [f for f in (await self._items(player, main.item_id) if main else [])
                       if normalize(f.title) not in NEWS_SKIP]
            sections = list(await asyncio.gather(*(self._section(player, f) for f in folders)))
        elif tab == "discover":
            sections = [
                await self._tiles(player, top, GENRES, "Genres"),
                await self._tiles(player, top, MOODS, "Stimmungen"),
                *await self._featured(player, top, ALBUMS),
            ]
        elif tab == "playlists":
            mine = _find(top, PLAYLISTS)
            sections = [
                await self._section(player, mine, "Meine Playlists") if mine else None,
                *await self._featured(player, top, PLAYLISTS),
            ]
        else:
            wanted = [(ARTISTS, "Lieblingsinterpreten"), (ALBUMS, "Lieblingsalben"), (PLAYLISTS, "Meine Playlists")]
            sections = list(await asyncio.gather(*(
                self._section(player, f, title) for names, title in wanted if (f := _find(top, names))
            )))
        result = {"tab": tab, "sections": [s for s in sections if s]}
        self._cache[(player, tab)] = (time.monotonic(), result)
        return result
