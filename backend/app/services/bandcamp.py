"""New on Bandcamp: releases of the artists and labels you follow there, for the home page.

Comes from the Lyrion plugin "Band's Campout" once your user name and identity cookie are entered in its
settings; the cookie stays in Lyrion, nothing here sees it. The plugin's music feed mixes releases of
followed artists with purchases of followed fans and does not say which is which. So an entry counts only
if its artist, or the Bandcamp page it is on, matches somebody in the plugin's list of followed "Bands"
(which holds labels too).

Menu places ("0.1.5") move whenever something new appears, so an album is addressed by its web address
through the plugin's "Bandcamp URL" entry instead. The list is read once an hour and kept in DATA_DIR.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import quote, urlsplit

from app.lms.apps import AppItem, AppSources
from app.providers.matching import normalize

log = logging.getLogger(__name__)

SOURCE = "bandcamp"
REFRESH_S = 3600
RETRY_S = 300
START_DELAY_S = 45
FEED_COUNT = 200
BANDS_COUNT = 5000
LIMIT = 40
AT_ONCE = 4
TIMEOUT_S = 40  # the plugin asks Bandcamp several times for one feed: 8 s seen live


def _key(name: str) -> str:
    return normalize(name).replace(" ", "")


def page_key(url: str) -> str:
    """"https://thenotwist.bandcamp.com/album/x" -> "notwist"; own domains: "music.band.com" -> "band"."""
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    if host.endswith(".bandcamp.com"):
        name = host.removesuffix(".bandcamp.com")
    else:
        parts = host.split(".")
        name = parts[-2] if len(parts) > 1 else host
    return re.sub(r"[^a-z0-9]", "", name).removeprefix("the")


def _abbreviates(short: str, name: str) -> bool:
    """"intlanthem" for "internationalanthem": the same letters in the same order, some left out."""
    if len(short) < 8 or short[0] != name[:1] or len(short) * 2 < len(name):
        return False
    rest = iter(name)
    return all(c in rest for c in short)


class Followed:
    def __init__(self, names: list[str]) -> None:
        self.names = [n for n in (normalize(x) for x in names) if n]
        self.keys = {_key(n) for n in names} - {""}

    def match(self, artist: str, url: str) -> bool:
        if _key(artist) in self.keys:
            return True
        page = page_key(url)
        if page and any(
            page == k or (min(len(page), len(k)) >= 6 and (page.startswith(k) or k.startswith(page)))
            or _abbreviates(page, k) for k in self.keys
        ):
            return True
        # "Damien Jurado and Lilly Miller"
        words = f" {normalize(artist)} "
        return any(len(n) >= 5 and f" {n} " in words for n in self.names)


def album_node(url_entry: AppItem, url: str) -> str:
    """The plugin's "Bandcamp URL" entry with the address filled in, the way Lyrion writes it into its ids."""
    return f"{url_entry.node}_{quote(url, safe='').replace('.', '%2E').replace('-', '%2D').replace('_', '%5F')}"


class BandcampNews:
    def __init__(self, sources: AppSources, pick_player: Callable[[], Awaitable[str]], data_dir: Path) -> None:
        self.sources = sources
        self.pick_player = pick_player
        self.path = Path(data_dir) / "bandcamp.json"
        self._lock = asyncio.Lock()
        self.state: dict | None = None
        try:
            self.state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

    async def view(self) -> dict:
        """{"status": "off" | "ok" | "login", "items": […]} – "login": Bandcamp no longer takes the cookie."""
        if self.state is None:
            async with self._lock:
                if self.state is None:
                    await self._refresh()
        return {"status": self.state["status"], "items": self.state["items"]}

    async def refresh(self) -> None:
        async with self._lock:
            await self._refresh()

    async def run_loop(self) -> None:
        await asyncio.sleep(START_DELAY_S)
        while True:
            wait = REFRESH_S
            try:
                await self.refresh()
            except Exception:  # Lyrion or Bandcamp not reachable: the old list stays
                log.info("bandcamp: feed not readable", exc_info=True)
                wait = RETRY_S
            await asyncio.sleep(wait)

    async def _refresh(self) -> None:
        status, items = await self._read()
        if status == "login" and self.state:
            items = self.state["items"]
        self.state = {"status": status, "items": items, "fetched": int(time.time())}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    async def _read(self) -> tuple[str, list[dict]]:
        if not any(s["id"] == SOURCE for s in await self.sources.sources()):
            return "off", []
        player = await self.pick_player()

        async def open_(node: str, count: int = 100) -> list[AppItem]:
            return await self.sources.items(SOURCE, node, player, count=count, timeout=TIMEOUT_S)

        root = await self.sources.root(SOURCE, player)
        mine = next((i for i in root if i.has_items and i.title.casefold().endswith(" bandcamp")), None)
        by_url = next((i for i in root if i.search and "url" in i.title.casefold().split()), None)
        if mine is None or by_url is None:
            return "off", []
        menu = await open_(mine.node)
        feed = next((i for i in menu if i.type == "playlist"), None)
        bands = next((i for i in menu if i.title.casefold() == "bands"), None)
        if feed is None:  # no user name or no cookie entered
            return "off", []
        entries = await open_(feed.node, FEED_COUNT)
        if entries and not any(e.has_items for e in entries):
            return "login", []
        followed = Followed([b.title for b in await open_(bands.node, BANDS_COUNT)] if bands else [])

        gate = asyncio.Semaphore(AT_ONCE)

        async def details(entry: AppItem) -> dict | None:
            async with gate:
                rows = await open_(entry.node)
            url = next((r.title for r in rows if r.title.startswith(("https://", "http://"))), None)
            # "Interpret: …" comes first, then "Album: …" (single tracks have none)
            links = [r.title.partition(": ")[2].strip() for r in rows if r.type == "link" and ": " in r.title]
            if not url or not links:
                return None
            return {"node": album_node(by_url, url), "url": url, "artist": links[0],
                    "title": links[1] if len(links) > 1 else entry.title.removeprefix("* "), "image": entry.image}

        found = await asyncio.gather(*(details(e) for e in entries if e.has_items))
        # something new came in while reading: places have moved, covers might be on the wrong album
        if [e.title for e in await open_(feed.node, FEED_COUNT)] != [e.title for e in entries]:
            raise RuntimeError("feed changed while reading")
        items: dict[str, dict] = {}
        for item in found:
            if item and followed.match(item["artist"], item["url"]):
                items.setdefault(item["url"], item)
        return "ok", list(items.values())[:LIMIT]
