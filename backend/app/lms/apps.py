"""Radio & podcast sources that live as plugins in LMS: ARD Audiothek, TuneIn, KEXP, Bandcamp.

All of them are LMS "xmlbrowser" menus and work the same way (verified live):

* browse:  `<player> <cmd> items <start> <count> [item_id:…] [search:…]` → `loop_loop` with
  id / name / type (link, audio, playlist, search, text) / isaudio / hasitems / image
* play:    `<player> <cmd> playlist <play|add|insert> item_id:…`

A node in Crate's API is "<cmd>" (top level) or "<cmd>:<item_id>". Item ids are LMS session
cache ids (TuneIn's carry a hash prefix) and stay valid for a while, like TIDAL's.

TuneIn is not one menu but several "radios" commands (local, music, news, presets, search …):
the source "radio" gets a top level made of those, so it browses like the others.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import quote

from app.lms.client import LMSClient
from app.providers.matching import normalize

log = logging.getLogger(__name__)

APPS = {  # source -> (display name, LMS command)
    "ardaudiothek": ("ARD Audiothek", "ardaudiothek"),
    "kexp": ("KEXP", "kexp"),
    "bandcamp": ("Bandcamp", "bandcamp"),
}
# Streaming services that come as LMS plugins, besides TIDAL (which has its own, deeper client).
# They show up in search and get an album page once the plugin is installed in Lyrion; nothing
# changes for anyone without them. source -> (display name, LMS command); the commands are the
# plugins' documented CLI names. Bandcamp stays under radio & podcasts only: its plugin's search
# returned unrelated albums that could not be opened (seen live, 2026-12).
MUSIC_SERVICES = {
    "qobuz": ("Qobuz", "qobuz"),
    "spotty": ("Spotify", "spotty"),
    "deezer": ("Deezer", "deezer"),
    "youtube": ("YouTube", "youtube"),
    "soundcloud": ("SoundCloud", "squeezecloud"),
}
# A service counts only once an account is set up: plugins without one show a hint or settings
# entry instead of their menu, so "has a search" stands for "logged in". Checked at most this often.
SERVICE_CHECK_TTL_S = 300
# folder names a search result may be split into (normalised, en/de)
SEARCH_FOLDERS = {
    "albums": {"albums", "alben", "releases", "veroffentlichungen"},
    "artists": {"artists", "interpreten", "kunstler", "kuenstler"},
    "tracks": {"tracks", "titel", "songs", "lieder"},
    "playlists": {"playlists", "wiedergabelisten"},
}
RADIO_SOURCE = "radio"
RADIO_NAME = "Internetradio"
RADIO_SEARCH_CMD = "search"
RADIO_SKIP = {"kexp", "radionowplaying"}  # KEXP is a source of its own; "now playing" is a status view
CMD_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
# "3.6.0.0", "07e595c2.1", "0_Krimi.0" – search ids carry the raw query (spaces, umlauts, "&"), so only
# control characters are refused; the id travels as one JSON-RPC array element, never through a shell
ITEM_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,400}$")


class SourceError(Exception):
    pass


@dataclass(slots=True)
class AppItem:
    node: str
    title: str
    type: str | None = None
    image: str | None = None
    playable: bool = False
    has_items: bool = False
    search: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


def lms_image(path: str | None) -> str | None:
    """An LMS-relative image path Crate's /api/lms/image proxy can serve."""
    if not path:
        return None
    if path.startswith(("http://", "https://")):
        return f"/imageproxy/{quote(path, safe='')}/image.png"
    if path.startswith(("plugins/", "html/")):
        return "/" + path
    return path if path.startswith(("/imageproxy/", "/music/", "/plugins/", "/html/")) else None


def split_node(node: str) -> tuple[str, str | None]:
    cmd, _, item_id = node.partition(":")
    if not CMD_RE.match(cmd) or (item_id and not ITEM_RE.match(item_id)):
        raise SourceError("invalid node")
    return cmd, item_id or None


def parse_loop(cmd: str, result: dict) -> list[AppItem]:
    items = []
    for it in result.get("loop_loop", []):
        if "id" not in it:
            continue
        kind = it.get("type")
        title = (it.get("name") or it.get("title") or "").strip()
        if not title:
            continue
        items.append(AppItem(
            node=f"{cmd}:{it['id']}", title=title, type=kind, image=lms_image(it.get("image")),
            playable=bool(it.get("isaudio")), has_items=bool(it.get("hasitems")) and kind != "search",
            search=kind == "search",
        ))
    return items


class AppSources:
    def __init__(self, lms: LMSClient) -> None:
        self.lms = lms
        self._services: tuple[float, list[dict]] | None = None

    async def _menus(self) -> tuple[dict[str, str], dict[str, str]]:
        apps = await self.lms.request(None, ["apps", 0, 100])
        radios = await self.lms.request(None, ["radios", 0, 100])
        return (
            {a.get("cmd"): a.get("name") for a in apps.get("appss_loop", []) if a.get("cmd")},
            {r.get("cmd"): r.get("name") for r in radios.get("radioss_loop", []) if r.get("cmd")},
        )

    async def sources(self) -> list[dict]:
        apps, radios = await self._menus()
        out = [{"id": sid, "name": name, "search": sid != "kexp"}
               for sid, (name, cmd) in APPS.items() if cmd in apps or cmd in radios]
        if any(c not in RADIO_SKIP for c in radios):
            out.insert(1, {"id": RADIO_SOURCE, "name": RADIO_NAME, "search": RADIO_SEARCH_CMD in radios})
        return out

    async def music_services(self, player: str) -> list[dict]:
        """The streaming services of MUSIC_SERVICES that are installed in Lyrion and logged in."""
        now = time.monotonic()
        if self._services and now - self._services[0] < SERVICE_CHECK_TTL_S:
            return self._services[1]
        apps, radios = await self._menus()
        out = []
        for sid, (name, cmd) in MUSIC_SERVICES.items():
            if cmd not in apps and cmd not in radios:
                continue
            try:
                if any(i.search for i in await self.root(sid, player)):
                    out.append({"id": sid, "name": name})
            except Exception:  # a broken plugin must not hide the others
                log.info("service %s: menu not readable, left out", sid, exc_info=True)
        self._services = (now, out)
        return out

    async def music_search(self, source: str, query: str, player: str, *, limit: int = 12) -> dict[str, list[AppItem]]:
        """A service's own search, sorted into albums / artists / tracks / playlists.

        Plugins answer either with folders ("Alben", "Interpreten" …, like TIDAL) or with the hits
        directly (Bandcamp: albums as type "playlist"). Folders are opened; direct hits are sorted by type."""
        if source not in MUSIC_SERVICES:
            raise SourceError("unknown service")
        hits = await self.search(source, query, player)
        out: dict[str, list[AppItem]] = {"albums": [], "artists": [], "tracks": [], "playlists": []}
        folders = {kind: next((h for h in hits if h.has_items and normalize(h.title) in names), None)
                   for kind, names in SEARCH_FOLDERS.items()}
        if any(folders.values()):
            for kind, folder in folders.items():
                if folder is not None:
                    out[kind] = (await self.items(source, folder.node, player, count=limit))[:limit]
            return out
        for h in hits:
            if h.type == "audio" or (h.playable and not h.has_items):
                out["tracks"].append(h)
            elif h.type == "playlist":
                out["albums"].append(h)
            elif h.has_items:
                out["artists"].append(h)
        return {kind: items[:limit] for kind, items in out.items()}

    async def allowed_cmds(self, source: str) -> set[str]:
        if source in APPS:
            return {APPS[source][1]}
        if source in MUSIC_SERVICES:
            return {MUSIC_SERVICES[source][1]}
        if source == RADIO_SOURCE:
            _, radios = await self._menus()
            return {c for c in radios if c not in RADIO_SKIP}
        raise SourceError("unknown source")

    async def root(self, source: str, player: str) -> list[AppItem]:
        if source == RADIO_SOURCE:
            _, radios = await self._menus()
            items = [AppItem(node=cmd, title=name, type="link", has_items=True)
                     for cmd, name in radios.items() if cmd not in RADIO_SKIP and cmd != RADIO_SEARCH_CMD]
            # "Eigene Voreinstellungen" first: the stations you saved in LMS
            items.sort(key=lambda i: i.node != "presets")
            return items
        cmd = APPS[source][1] if source in APPS else MUSIC_SERVICES[source][1] if source in MUSIC_SERVICES else None
        if cmd is None:
            raise SourceError("unknown source")
        return await self.items(source, cmd, player)

    async def items(self, source: str, node: str, player: str, *, search: str | None = None,
                    start: int = 0, count: int = 100, timeout: float | None = None) -> list[AppItem]:
        cmd, item_id = split_node(node)
        if cmd not in await self.allowed_cmds(source):
            raise SourceError("node does not belong to this source")
        if source == RADIO_SOURCE and cmd == RADIO_SEARCH_CMD and not search:
            return []
        args: list[Any] = [cmd, "items", start, count]
        if item_id:
            args.append(f"item_id:{item_id}")
        if search:
            args.append(f"search:{search}")
        res = await self.lms.request(player, args, **({"timeout": timeout} if timeout else {}))
        if res.get("networkerror"):
            raise SourceError(str(res["networkerror"]))
        return parse_loop(cmd, res)

    async def search(self, source: str, query: str, player: str) -> list[AppItem]:
        """Search where the source has one: a top-level "search" item, or TuneIn's search command."""
        if source == RADIO_SOURCE:
            return await self.items(source, RADIO_SEARCH_CMD, player, search=query)
        top = await self.root(source, player)
        node = next((i for i in top if i.search), None)
        if node is None:
            raise SourceError("no search in this source")
        return await self.items(source, node.node, player, search=query)

    async def play(self, source: str, node: str, player: str, cmd: str) -> None:
        app_cmd, item_id = split_node(node)
        if app_cmd not in await self.allowed_cmds(source) or not item_id:
            raise SourceError("not playable")
        await self.lms.request(player, [app_cmd, "playlist", cmd, f"item_id:{item_id}"])
