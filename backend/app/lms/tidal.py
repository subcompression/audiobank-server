"""TIDAL via the LMS TIDAL plugin (michaelherger/lms-plugin-tidal), over the generic
XMLBrowser CLI that every OPML-based LMS plugin exposes.

Facts this module relies on (read from the plugin and LMS 9.2 source, 2026-12):

* CLI: `<player> tidal items <start> <count> [item_id:…] [search:…] [want_url:1] [menu:1]`
  and `<player> tidal playlist <play|add|insert|load> item_id:…`. Both REQUIRE a player
  (the TIDAL account is a per-player pref).
* item ids: `<8-hex session id>.<index>.<index>…`; a search term is appended to the
  search node's segment as `_<uri-escaped term>`. Sessions are cached 1 h; a request
  with `search:` always starts a fresh session.
* Top menu: Home, Features, My Mix, Playlists, Albums, Songs, Artists, **Search
  (the only type=search item)**, Genres, Moods [, Select account]. Without a TIDAL
  account the menu is a single textarea.
* Search node children, fixed order: Everything, Playlists, Artists, Albums, Songs.
* Artist node children, fixed order: Top tracks, Albums, EPs & Singles, Compilations, …
* Non-menu output (`loop_loop`): id, name, type, title, image, url (only with want_url
  and only for string urls – tracks, not albums), isaudio, hasitems. line2 (artist) is
  dropped. Menu mode (`item_loop`): text = "line1\\nline2", item params under `params`
  (UNVERIFIED live), favorites under `presetParams` (UNVERIFIED live).
* Playable URLs: tidal://<track id>.<flc|mp4>, tidal://album:<id>, tidal://playlist:<uuid>,
  tidal://mix:<id>, tidal://artist:<id> (top tracks).

Folder names are localised, so categories are resolved by name (en/de) with the
known position as fallback. `GET /api/tidal/browse` exposes raw results for checking
against a real server.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from app.lms.client import LMSClient, LMSError
from app.providers.matching import normalize, similarity

log = logging.getLogger(__name__)

TAG = "tidal"
DISCOVERY_TTL_S = 3600
PLAYER_TTL_S = 60
DISCOGRAPHY_TTL_S = 3600  # Max Richter took 2.1 s live

SEARCH_CATEGORIES = {  # kind -> (position in search menu, accepted names)
    "playlists": (1, {"playlists", "wiedergabelisten"}),
    "artists": (2, {"artists", "kunstler", "interpreten"}),
    "albums": (3, {"albums", "alben"}),
    "tracks": (4, {"songs", "titel", "tracks", "lieder"}),
}
ARTIST_FOLDERS = {
    "albums": (1, {"albums", "alben"}),
    # normalize() turns "&" into "and"
    # the plugin has no German string for it: LMS shows the raw token (seen live)
    "eps_singles": (2, {"eps and singles", "eps und singles", "eps singles", "ep and singles", "plugin tidal ep singles"}),
    "compilations": (3, {"compilations", "kompilationen", "zusammenstellungen"}),
}

# TIDAL's personal mixes, found by name in the plugin's menu (German and English, normalised)
MAIN_MENU_NAMES = {"hauptmenu", "home", "main menu"}
MY_MIX_NAMES = {"mein mix", "my mix", "my mixes", "meine mixe"}
CUSTOM_MIX_NAMES = {"individuelle mixe", "custom mixes", "personal mixes", "deine mixe", "your mixes"}
MY_MIXES_TTL_S = 1800  # TIDAL renews them daily (Daily Discovery) or weekly

_TRACK_URL = re.compile(r"^tidal://(\d+)\.\w+$")
_RESOURCE_URL = re.compile(r"^tidal://(album|playlist|mix|artist):([0-9A-Za-z\-]+)$")
PLAYABLE_URL = re.compile(r"^tidal://(?:(?:album|playlist|mix|artist):[0-9A-Za-z\-]+|\d+\.\w+)$")


class TidalUnavailable(Exception):
    """Plugin missing, no TIDAL account, or no player to run the request on."""

    def __init__(self, status: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status


@dataclass(slots=True)
class TidalItem:
    item_id: str
    title: str
    subtitle: str | None = None  # artist (menu mode only)
    type: str | None = None
    url: str | None = None  # tidal://… if the plugin exposed it
    tidal_id: str | None = None
    image: str | None = None
    playable: bool = False
    has_items: bool = False
    in_library: bool | None = None
    explicit: bool = False
    raw: dict = field(default_factory=dict, repr=False)

    def public(self) -> dict:
        d = asdict(self)
        d.pop("raw")
        return d


def _find_item_id(item: dict) -> str | None:
    params = item.get("params")
    if isinstance(params, dict) and params.get("item_id"):
        return str(params["item_id"])
    for action in (item.get("actions") or {}).values():
        if isinstance(action, dict):
            p = action.get("params") or {}
            if isinstance(p, dict) and p.get("item_id"):
                return str(p["item_id"])
    return None


_EXPLICIT = re.compile(r"\s*\[E\]\s*$")  # the plugin appends " [E]" to explicit titles (seen live)


def _clean_title(title: str) -> tuple[str, bool]:
    title = title.strip()
    cleaned = _EXPLICIT.sub("", title)
    return cleaned, cleaned != title


def _ids_from_url(url: str | None) -> tuple[str | None, str | None]:
    """-> (normalised playable url, tidal id)"""
    if not url:
        return None, None
    if m := _TRACK_URL.match(url):
        return url, m.group(1)
    if m := _RESOURCE_URL.match(url):
        return url, m.group(2)
    return None, None


ALBUM_URL = re.compile(r"^tidal://album:(\d+)$")


PLAYLIST_URL = re.compile(r"^tidal://playlist:([0-9A-Za-z\-]{8,64})$")


def favorite_state(result: dict, kind: str = "album") -> bool | None:
    """tidal_info context menu -> True (offers remove), False (offers add), None (neither)."""
    for it in result.get("item_loop") or []:
        go = ((it.get("actions") or {}).get("go") or {})
        cmd = go.get("cmd") or []
        if len(cmd) == 2 and cmd[0] == "tidal_action" and (go.get("params") or {}).get("type") == kind:
            if cmd[1] == "remove":
                return True
            if cmd[1] == "add":
                return False
    return None


def parse_items(result: dict) -> list[TidalItem]:
    items: list[TidalItem] = []
    if "item_loop" in result:  # menu mode
        for it in result["item_loop"]:
            item_id = _find_item_id(it)
            if not item_id:
                continue
            title, _, subtitle = (it.get("text") or "").partition("\n")
            preset = it.get("presetParams") or {}
            url, tidal_id = _ids_from_url(preset.get("favorites_url") or (it.get("params") or {}).get("url"))
            if tidal_id is None:  # artists: no favorites_url, id only in the context-menu action
                more = ((it.get("actions") or {}).get("more") or {}).get("params") or {}
                if more.get("id") is not None and more.get("type") in ("artist", "album", "playlist", "track"):
                    tidal_id = str(more["id"])
            title, explicit = _clean_title(title)
            items.append(TidalItem(
                item_id=item_id, title=title, subtitle=subtitle.strip() or None, type=it.get("type"), explicit=explicit,
                url=url, tidal_id=tidal_id, image=it.get("icon") or it.get("image"),
                playable=bool(it.get("isaudio")) or it.get("type") in ("audio", "playlist"),
                has_items=bool(it.get("hasitems", it.get("type") not in ("audio", "text"))), raw=it,
            ))
    elif "loop_loop" in result:  # non-menu mode
        for it in result["loop_loop"]:
            if "id" not in it:
                continue
            url, tidal_id = _ids_from_url(it.get("url"))
            title, explicit = _clean_title(it.get("name") or it.get("title") or "")
            items.append(TidalItem(
                item_id=str(it["id"]), title=title, explicit=explicit,
                type=it.get("type"), url=url, tidal_id=tidal_id, image=it.get("image"),
                playable=bool(it.get("isaudio")) or it.get("type") in ("audio", "playlist"),
                has_items=bool(it.get("hasitems")), raw=it,
            ))
    return items


def _pick_folder(children: list[TidalItem], position: int, names: set[str]) -> TidalItem | None:
    for child in children:
        if normalize(child.title) in names:
            return child
    if len(children) > position:
        log.info("tidal: folder %s not found by name, using position %d (%r)", names, position,
                 children[position].title)
        return children[position]
    return None


class TidalClient:
    def __init__(self, lms: LMSClient, *, default_player: str | None = None) -> None:
        self.lms = lms
        self.default_player = default_player
        self._search_cache: tuple[float, str, str] | None = None  # (ts, player, item_id)
        self._player_cache: tuple[float, str | None] | None = None
        self._installed: bool | None = None
        self._disco_cache: dict[tuple[str, str], tuple[float, dict]] = {}
        self._mix_cache: dict[tuple[str, str], tuple[float, str | None]] = {}
        self._my_mixes: dict[str, tuple[float, list[TidalItem]]] = {}

    # ----------------------------------------------------------- plumbing

    async def installed(self) -> bool:
        if not self._installed:  # only "yes" is cached – the plugin may be installed later
            res = await self.lms.request(None, ["can", TAG, "items", "?"])
            self._installed = str(res.get("_can", "0")) == "1"
        return self._installed

    async def pick_player(self, requested: str | None = None) -> str:
        if requested:
            return requested
        if self.default_player:
            return self.default_player
        now = time.monotonic()
        if self._player_cache and now - self._player_cache[0] < PLAYER_TTL_S and self._player_cache[1]:
            return self._player_cache[1]
        status = await self.lms.server_status()
        # browsing works on a known but disconnected player too (verified live: WiiM in standby)
        player = next((p.playerid for p in status.players if p.connected), None) or next(
            (p.playerid for p in status.players), None
        )
        self._player_cache = (now, player)
        if not player:
            raise TidalUnavailable("no_player", "TIDAL-Abfragen brauchen einen in LMS bekannten Player")
        return player

    async def items(
        self,
        player: str,
        item_id: str | None = None,
        *,
        search: str | None = None,
        count: int = 50,
        menu: bool = True,
    ) -> list[TidalItem]:
        """One browse level. Menu mode first (has artist names + favorites urls), then plain mode."""
        modes = [True, False] if menu else [False]
        for menu_mode in modes:
            cmd: list[Any] = [TAG, "items", 0, count, "want_url:1"]
            if item_id:
                cmd.append(f"item_id:{item_id}")
            if search:
                cmd.append(f"search:{search}")
            if menu_mode:
                cmd.append("menu:1")
            res = await self.lms.request(player, cmd)
            if res.get("networkerror"):
                raise LMSError(f"TIDAL: {res['networkerror']}")
            parsed = parse_items(res)
            if parsed or not menu_mode:
                return parsed
        return []

    async def search_node(self, player: str) -> str:
        now = time.monotonic()
        if self._search_cache and self._search_cache[1] == player and now - self._search_cache[0] < DISCOVERY_TTL_S:
            return self._search_cache[2]
        if not await self.installed():
            raise TidalUnavailable("not_installed", "TIDAL-Plugin ist in LMS nicht installiert")
        top = await self.items(player, menu=False)
        node = next((i for i in top if i.type == "search"), None)
        if node is None:
            raise TidalUnavailable("not_configured", "Kein TIDAL-Konto in LMS eingerichtet (Plugin-Einstellungen)")
        self._search_cache = (now, player, node.item_id)
        return node.item_id

    # ------------------------------------------------------------- search

    async def search(
        self, query: str, *, player_id: str | None = None, limit: int = 20,
        kinds: tuple[str, ...] = ("artists", "albums", "tracks", "playlists"),
    ) -> dict[str, list[TidalItem]]:
        player = await self.pick_player(player_id)
        node = await self.search_node(player)
        categories = await self.items(player, node, search=query, menu=False)
        if not categories:
            self._search_cache = None  # menu changed – rediscover next time
            raise LMSError("TIDAL search returned no categories")

        async def load(kind: str) -> tuple[str, list[TidalItem]]:
            position, names = SEARCH_CATEGORIES[kind]
            folder = _pick_folder(categories, position, names)
            if folder is None:
                return kind, []
            return kind, (await self.items(player, folder.item_id, count=limit))[:limit]

        return dict(await asyncio.gather(*(load(k) for k in kinds)))

    async def artist_albums(self, artist_name: str, *, player_id: str | None = None, limit: int = 100) -> dict:
        """Discography of the best-matching TIDAL artist: albums, EPs & singles, compilations.

        "Compilations" are TIDAL's *appears on* list (samplers, mood playlists) – label it so."""
        player = await self.pick_player(player_id)
        key = (player, normalize(artist_name))
        cached = self._disco_cache.get(key)
        if cached and time.monotonic() - cached[0] < DISCOGRAPHY_TTL_S:
            return cached[1]
        found = await self.search(artist_name, player_id=player, limit=10, kinds=("artists",))
        artists = found["artists"]
        best = max(artists, key=lambda a: similarity(a.title, artist_name), default=None)
        if best is None or similarity(best.title, artist_name) < 0.85:
            return {"artist": None, "albums": [], "eps_singles": [], "compilations": []}
        folders = await self.items(player, best.item_id, menu=False)

        async def load(position: int, names: set[str]) -> list[TidalItem]:
            folder = _pick_folder(folders, position, names)
            return (await self.items(player, folder.item_id, count=limit)) if folder else []

        loaded = await asyncio.gather(*(load(pos, names) for pos, names in ARTIST_FOLDERS.values()))
        out: dict[str, Any] = {"artist": best, **dict(zip(ARTIST_FOLDERS, loaded, strict=True))}
        self._disco_cache[key] = (time.monotonic(), out)
        return out

    async def best_artist(self, player: str, name: str) -> TidalItem | None:
        found = await self.search(name, player_id=player, limit=10, kinds=("artists",))
        best = max(found["artists"], key=lambda a: similarity(a.title, name), default=None)
        return best if best is not None and similarity(best.title, name) >= 0.85 else None

    async def my_mixes(self, *, player_id: str | None = None) -> list[TidalItem]:
        """TIDAL's personal mixes: My Daily Discovery, My Mix 1–8, My New Arrivals.

        "Individuelle Mixe" (under the main menu) has them all; the top-level "Mein Mix" adds
        the artists each My Mix is made of (its subtitles)."""
        player = await self.pick_player(player_id)
        cached = self._my_mixes.get(player)
        if cached and time.monotonic() - cached[0] < MY_MIXES_TTL_S:
            return cached[1]
        top = await self.items(player)
        main = next((i for i in top if normalize(i.title) in MAIN_MENU_NAMES), None)
        mine = next((i for i in top if normalize(i.title) in MY_MIX_NAMES), None)
        mixes: list[TidalItem] = []
        if main is not None:
            sections = await self.items(player, main.item_id)
            custom = next((i for i in sections if normalize(i.title) in CUSTOM_MIX_NAMES), None)
            if custom is not None:
                mixes = [m for m in await self.items(player, custom.item_id) if m.url]
        mine_items = [m for m in await self.items(player, mine.item_id) if m.url] if mine else []
        artists = {m.url: m.subtitle for m in mine_items}
        if not mixes:  # menu without "Individuelle Mixe": My Mix 1–8 only
            mixes = mine_items
        for m in mixes:
            m.subtitle = artists.get(m.url) or m.subtitle
        self._my_mixes[player] = (time.monotonic(), mixes)
        return mixes

    async def artist_mix(self, artist_name: str, *, player_id: str | None = None) -> str | None:
        """tidal://mix:<id> of TIDAL's artist mix ("Interpretenmix") – the artist radio."""
        player = await self.pick_player(player_id)
        key = (player, normalize(artist_name))
        cached = self._mix_cache.get(key)
        if cached and time.monotonic() - cached[0] < DISCOGRAPHY_TTL_S:
            return cached[1]
        best = await self.best_artist(player, artist_name)
        url = None
        if best is not None:
            folders = await self.items(player, best.item_id)
            url = next((f.url for f in folders if f.url and f.url.startswith("tidal://mix:")), None)
        self._mix_cache[key] = (time.monotonic(), url)
        return url

    async def find_album(self, artist: str, title: str, *, player_id: str | None = None) -> TidalItem | None:
        """Best TIDAL album for artist + title (title must match closely, artist roughly)."""
        player = await self.pick_player(player_id)
        found = await self.search(f"{artist} {title}", player_id=player, limit=10, kinds=("albums",))

        def score(a: TidalItem) -> float:
            t = similarity(a.title, title)
            if a.subtitle and not (similarity(a.subtitle, artist) >= 0.6 or normalize(artist) in normalize(a.subtitle)):
                return 0.0
            return t

        best = max(found["albums"], key=score, default=None)
        return best if best is not None and score(best) >= 0.85 else None

    # ---------------------------------------------------------- favorites

    async def album_favorite(self, album_id: str, *, player_id: str | None = None) -> bool | None:
        """Is the album in the TIDAL collection ("Meine Sammlung")? Read from the plugin's context menu,
        which offers either `tidal_action add` or `tidal_action remove` (seen live: "Zu TIDAL Favoriten
        hinzufügen"). None when the menu offers neither."""
        player = await self.pick_player(player_id)
        res = await self.lms.request(player, ["tidal_info", "items", 0, 50, "menu:1", f"id:{album_id}", "type:album"])
        return favorite_state(res)

    async def set_album_favorite(self, album_id: str, on: bool, *, player_id: str | None = None) -> None:
        if not await self.installed():
            raise TidalUnavailable("not_installed", "TIDAL-Plugin ist in LMS nicht installiert")
        player = await self.pick_player(player_id)
        await self.lms.request(player, ["tidal_action", "add" if on else "remove", "type:album", f"id:{album_id}"])

    async def playlist_favorite(self, playlist_id: str, *, player_id: str | None = None) -> bool | None:
        """Is the playlist under "Meine Playlists" in TIDAL? Same context menu as for albums (seen live:
        "Aus TIDAL Favoriten entfernen" for a saved playlist)."""
        player = await self.pick_player(player_id)
        res = await self.lms.request(player, ["tidal_info", "items", 0, 50, "menu:1", f"id:{playlist_id}", "type:playlist"])
        return favorite_state(res, "playlist")

    async def set_playlist_favorite(self, playlist_id: str, on: bool, *, player_id: str | None = None) -> None:
        if not await self.installed():
            raise TidalUnavailable("not_installed", "TIDAL-Plugin ist in LMS nicht installiert")
        player = await self.pick_player(player_id)
        await self.lms.request(
            player, ["tidal_action", "add" if on else "remove", "type:playlist", f"id:{playlist_id}"]
        )

    # --------------------------------------------------------------- play

    async def play(self, player_id: str, cmd: str, *, url: str | None = None, item_id: str | None = None) -> None:
        if url:
            if not PLAYABLE_URL.match(url):
                raise ValueError("not a tidal:// url")
            await self.lms.request(player_id, ["playlist", cmd, url])
        elif item_id:
            if not await self.installed():
                raise TidalUnavailable("not_installed", "TIDAL-Plugin ist in LMS nicht installiert")
            await self.lms.request(player_id, [TAG, "playlist", cmd, f"item_id:{item_id}"])
        else:
            raise ValueError("url or item_id required")
