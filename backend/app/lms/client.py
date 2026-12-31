"""Async client for the Lyrion Music Server JSON-RPC API. See docs/LMS_JSONRPC_SPEC.md."""

from __future__ import annotations

import itertools
import logging
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Literal

import httpx

from app.lms.models import (
    Album,
    Artist,
    PlayerStatus,
    SearchHit,
    SearchResult,
    ServerStatus,
    SyncGroup,
    Track,
)

log = logging.getLogger(__name__)

SERVER = "-"
STATUS_TAGS = "aAlteysodrTIYXcKuxNJ"
TRACK_TAGS = "aAlteysodrTIYXcKuJ"
ALBUM_TAGS = "alySjXwE"  # w = compilation flag, E = extid (tidal:album:… for streamed albums)

QueueCmd = Literal["load", "add", "insert"]
Arg = str | int | float


class LMSError(Exception):
    """LMS answered, but not as expected (HTTP error, auth, malformed)."""


class LMSUnavailable(LMSError):
    """LMS could not be reached."""


class LMSClient:
    def __init__(
        self,
        base_url: str,
        *,
        username: str | None = None,
        password: str | None = None,
        timeout: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        auth = httpx.BasicAuth(username, password or "") if username else None
        self.base_url = base_url.rstrip("/")
        self._http = httpx.AsyncClient(base_url=self.base_url, auth=auth, timeout=timeout, transport=transport)
        self._ids = itertools.count(1)
        # corrects a status in place before anyone sees it (see services/phone_player.py)
        self.adjust_status: Callable[[str, PlayerStatus], None] | None = None
        self.after_pause: Callable[[str], Awaitable[None]] | None = None  # see PhoneClock.insist_on_pause

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ core

    async def request(self, player_id: str | None, command: Sequence[Arg], *, timeout: float | None = None) -> dict[str, Any]:
        """`timeout` (seconds) for the few queries Lyrion passes on to a slow service."""
        payload = {
            "id": next(self._ids),
            "method": "slim.request",
            "params": [player_id or SERVER, [str(c) for c in command]],
        }
        try:
            resp = await self._http.post("/jsonrpc.js", json=payload, **({"timeout": timeout} if timeout else {}))
        except httpx.TransportError as exc:
            raise LMSUnavailable(f"LMS not reachable at {self.base_url}: {exc!r}") from exc

        if resp.status_code == 401:
            raise LMSError("LMS rejected credentials (check LMS_USERNAME/LMS_PASSWORD)")
        if resp.is_error:
            raise LMSError(f"LMS returned HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise LMSError("LMS returned non-JSON response") from exc

        result = data.get("result")
        return result if isinstance(result, dict) else {}

    async def artwork(self, coverid: str, size: int = 600) -> httpx.Response:
        return await self.get_path(f"/music/{coverid}/cover_{size}x{size}_o.jpg")

    async def get_path(self, path: str) -> httpx.Response:
        """GET an LMS-relative path (artwork, /imageproxy/…). Callers must validate the path."""
        try:
            return await self._http.get(path)
        except httpx.TransportError as exc:
            raise LMSUnavailable(str(exc)) from exc

    async def open_player_stream(self, player_id: str) -> httpx.Response:
        """LMS' built-in HTTP player: whoever reads /stream.mp3?player=<id> becomes a player of that id
        (model "http"), and everything played on it arrives as one continuous MP3 stream.
        The caller must close the returned (streaming) response."""
        req = self._http.build_request(
            "GET", "/stream.mp3", params={"player": player_id},
            timeout=httpx.Timeout(10.0, read=None),  # silence between tracks must not time out
        )
        try:
            resp = await self._http.send(req, stream=True)
        except httpx.TransportError as exc:
            raise LMSUnavailable(str(exc)) from exc
        if resp.is_error:
            await resp.aclose()
            raise LMSError(f"LMS stream returned HTTP {resp.status_code}")
        return resp

    async def open_download(self, track_id: int) -> httpx.Response:
        """The original file of a library track (streaming; the caller must close it)."""
        req = self._http.build_request("GET", f"/music/{int(track_id)}/download",
                                       timeout=httpx.Timeout(10.0, read=60.0))
        try:
            resp = await self._http.send(req, stream=True)
        except httpx.TransportError as exc:
            raise LMSUnavailable(str(exc)) from exc
        if resp.is_error:
            await resp.aclose()
            raise LMSError(f"LMS download returned HTTP {resp.status_code}")
        return resp

    # --------------------------------------------------------- server/zones

    async def server_status(self) -> ServerStatus:
        res = await self.request(SERVER, ["serverstatus", 0, 999])
        if "version" not in res:
            raise LMSError("Unexpected serverstatus response")
        return ServerStatus.model_validate(res)

    async def sync_groups(self) -> list[SyncGroup]:
        res = await self.request(SERVER, ["syncgroups", "?"])
        return [
            SyncGroup(
                member_ids=g.get("sync_members", "").split(","),
                member_names=g.get("sync_member_names", "").split(","),
            )
            for g in res.get("syncgroups_loop", [])
        ]

    async def sync(self, master_id: str, player_id: str) -> None:
        """Make `player_id` join the sync group of `master_id`."""
        await self.request(master_id, ["sync", player_id])

    async def unsync(self, player_id: str) -> None:
        await self.request(player_id, ["sync", "-"])

    async def power(self, player_id: str, on: bool) -> None:
        await self.request(player_id, ["power", int(on)])

    # ---------------------------------------------------------------- status

    async def player_status(self, player_id: str, *, queue: bool = False, limit: int = 200) -> PlayerStatus:
        cmd: list[Arg] = ["status", 0, limit] if queue else ["status", "-", 1]
        res = await self.request(player_id, [*cmd, f"tags:{STATUS_TAGS}"])
        if not res:
            raise LMSError(f"Unknown player {player_id}")
        status = PlayerStatus.model_validate(res)
        if self.adjust_status:
            self.adjust_status(player_id, status)
        return status

    async def replay_gain_mode(self, player_id: str) -> int | None:
        res = await self.request(player_id, ["playerpref", "replayGainMode", "?"])
        value = res.get("_p2")
        return int(value) if value not in (None, "") else None

    # ------------------------------------------------------------- transport

    async def play(self, player_id: str) -> None:
        await self.request(player_id, ["play"])

    async def pause(self, player_id: str, paused: bool | None = None) -> None:
        """paused=None toggles."""
        await self.request(player_id, ["pause"] if paused is None else ["pause", int(paused)])
        if paused and self.after_pause:
            await self.after_pause(player_id)

    async def stop(self, player_id: str) -> None:
        await self.request(player_id, ["stop"])

    async def next(self, player_id: str) -> None:
        await self.request(player_id, ["playlist", "index", "+1"])

    async def previous(self, player_id: str) -> None:
        await self.request(player_id, ["playlist", "index", "-1"])

    async def seek(self, player_id: str, seconds: float) -> None:
        await self.request(player_id, ["time", round(seconds, 2)])

    async def set_volume(self, player_id: str, value: int, *, relative: bool = False) -> None:
        arg = f"{value:+d}" if relative else max(0, min(100, value))
        await self.request(player_id, ["mixer", "volume", arg])

    async def mute(self, player_id: str, muted: bool | None = None) -> None:
        await self.request(player_id, ["mixer", "muting", "toggle" if muted is None else int(muted)])

    # ----------------------------------------------------------------- queue

    async def queue_control(self, player_id: str, cmd: QueueCmd, start: int = 0, **ids: int | str) -> None:
        """playlistcontrol cmd:load|add|insert album_id:/track_id:/artist_id:/playlist_id:/folder_id:
        `start`: a load begins with that track. Never load and then jump: the player would start the first
        track and have it taken away within milliseconds."""
        allowed = {"album_id", "track_id", "artist_id", "playlist_id", "folder_id", "genre_id"}
        args = [f"{k}:{v}" for k, v in ids.items() if k in allowed and v is not None]
        if not args:
            raise ValueError("queue_control needs at least one id")
        await self.request(player_id, ["playlistcontrol", f"cmd:{cmd}", *args, *([f"play_index:{start}"] if start else [])])

    async def queue_jump(self, player_id: str, index: int) -> None:
        await self.request(player_id, ["playlist", "index", index])

    async def queue_delete(self, player_id: str, index: int) -> None:
        await self.request(player_id, ["playlist", "delete", index])

    async def queue_move(self, player_id: str, from_index: int, to_index: int) -> None:
        await self.request(player_id, ["playlist", "move", from_index, to_index])

    async def queue_clear(self, player_id: str) -> None:
        await self.request(player_id, ["playlist", "clear"])

    # --------------------------------------------------------------- library

    async def search(self, term: str, limit: int = 20) -> SearchResult:
        res = await self.request(SERVER, ["search", 0, limit, f"term:{term}", "extended:1"])
        return SearchResult(
            artists=[
                SearchHit(id=r["contributor_id"], name=r.get("contributor", ""), kind="artist")
                for r in res.get("contributors_loop", [])
            ],
            albums=[
                SearchHit(
                    id=r["album_id"],
                    name=r.get("album", ""),
                    kind="album",
                    artist=r.get("artist"),
                    coverid=r.get("artwork_track_id") or r.get("artwork"),
                )
                for r in res.get("albums_loop", [])
            ],
            tracks=[
                SearchHit(
                    id=r["track_id"],
                    name=r.get("track", ""),
                    kind="track",
                    coverid=r.get("coverid"),
                )
                for r in res.get("tracks_loop", [])
            ],
        )

    async def artists(
        self, *, query: str | None = None, start: int = 0, limit: int = 100, album_artists: bool = False,
    ) -> list[Artist]:
        """`album_artists`: only who has albums of their own, not everyone credited on a track."""
        cmd: list[Arg] = ["artists", start, limit, "tags:s"]
        if query:
            cmd.append(f"search:{query}")
        if album_artists:
            cmd.append("role_id:ALBUMARTIST")
        res = await self.request(SERVER, cmd)
        return [Artist.model_validate(a) for a in res.get("artists_loop", [])]

    async def artist(self, contributor_id: int) -> Artist | None:
        """Any contributor (album artist, track artist, composer …) by LMS id."""
        res = await self.request(SERVER, ["artists", 0, 1, f"artist_id:{contributor_id}", "tags:s"])
        loop = res.get("artists_loop") or []
        return Artist.model_validate(loop[0]) if loop else None

    async def albums(
        self,
        *,
        artist_id: int | None = None,
        query: str | None = None,
        sort: str = "artistalbum",
        start: int = 0,
        limit: int = 100,
    ) -> list[Album]:
        cmd: list[Arg] = ["albums", start, limit, f"tags:{ALBUM_TAGS}", f"sort:{sort}"]
        if artist_id is not None:
            cmd.append(f"artist_id:{artist_id}")
        if query:
            cmd.append(f"search:{query}")
        res = await self.request(SERVER, cmd)
        return [Album.model_validate(a) for a in res.get("albums_loop", [])]

    async def genres(self) -> dict[int, str]:
        """The genres in the files, as they are written there."""
        res = await self.request(SERVER, ["genres", 0, 2000])
        return {int(g["id"]): str(g["genre"]) for g in res.get("genres_loop", []) if g.get("genre")}

    async def genre_album_ids(self, genre_id: int) -> list[int]:
        res = await self.request(SERVER, ["albums", 0, 5000, f"genre_id:{int(genre_id)}", "tags:l"])
        return [int(a["id"]) for a in res.get("albums_loop", [])]

    async def album_count(self, *, artist_id: int | None = None, query: str | None = None) -> int:
        """How many albums a listing with these filters has (for paging from its end)."""
        cmd: list[Arg] = ["albums", 0, 1]
        if artist_id is not None:
            cmd.append(f"artist_id:{artist_id}")
        if query:
            cmd.append(f"search:{query}")
        res = await self.request(SERVER, cmd)
        try:
            return int(res.get("count") or 0)
        except (TypeError, ValueError):
            return 0

    async def album(self, album_id: int) -> Album | None:
        res = await self.request(SERVER, ["albums", 0, 1, f"album_id:{album_id}", f"tags:{ALBUM_TAGS}"])
        loop = res.get("albums_loop", [])
        return Album.model_validate(loop[0]) if loop else None

    async def album_artist_votes(
        self, album_id: int | None = None, page: int = 5000
    ) -> dict[int, Counter[tuple[str, str]]]:
        """album_id -> Counter of (albumartist_ids, albumartist) over its tracks.

        LMS gives an album ONE contributor even when the files' ALBUMARTIST tags disagree
        (e.g. one remix track tagged with a guest), which would derail MusicBrainz/review
        matching. Bulk query: ~0.4 s per 5000 tracks."""
        votes: dict[int, Counter[tuple[str, str]]] = defaultdict(Counter)
        start = 0
        while True:
            cmd: list[Arg] = ["titles", start, page, "tags:eAS"]
            if album_id is not None:
                cmd.append(f"album_id:{album_id}")
            res = await self.request(SERVER, cmd)
            loop = res.get("titles_loop", [])
            for t in loop:
                if t.get("album_id") and t.get("albumartist"):
                    votes[int(t["album_id"])][(str(t.get("albumartist_ids") or ""), t["albumartist"])] += 1
            if len(loop) < page:
                return votes
            start += page

    async def track(self, track_id: int) -> Track | None:
        res = await self.request(SERVER, ["titles", 0, 1, f"track_id:{int(track_id)}", f"tags:{TRACK_TAGS}"])
        loop = res.get("titles_loop", [])
        return Track.model_validate(loop[0]) if loop else None

    async def artist_tracks(self, contributor_id: int, limit: int = 300) -> list[Track]:
        """The artist's tracks in the library (for mixes)."""
        res = await self.request(SERVER, ["titles", 0, limit, f"artist_id:{int(contributor_id)}", f"tags:{TRACK_TAGS}"])
        return [Track.model_validate(t) for t in res.get("titles_loop", []) if t.get("id") is not None]

    async def album_tracks(self, album_id: int, *, discs: bool = False) -> list[Track]:
        res = await self.request(
            SERVER, ["titles", 0, 500, f"album_id:{album_id}", "sort:tracknum",
                     f"tags:{TRACK_TAGS}{'i' if discs else ''}"]
        )
        return [Track.model_validate(t) for t in res.get("titles_loop", [])]
