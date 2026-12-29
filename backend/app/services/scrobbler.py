"""Reports what was heard, in whatever room, to the listener's ListenBrainz account.

Off until a user token is entered in the settings. The token is kept in a file of its own that only the
server's user can read, and is never shown again.

A track counts as ListenBrainz asks for it: heard for half its length or for four minutes, whichever comes
first. Only music counts: files and streaming services, no radio, podcasts or audiobooks. Lyrion's own
plugin does not know our audiobooks, has to be set up for every new phone, and repeats a failed report
without a pause.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app.config import APP_NAME, APP_VERSION
from app.lms.client import LMSClient, LMSError
from app.lms.models import Player, Track
from app.providers.base import ProviderError
from app.providers.http import ProviderHttp
from app.services.audiobooks import AudiobookService, is_named
from app.services.events import LMSEvent

log = logging.getLogger(__name__)

API = "https://api.listenbrainz.org/1"
PROVIDER = "listenbrainz"
FILE_NAME = "listenbrainz.json"
SERVICES = {"tidal": "tidal.com", "wimp": "tidal.com", "qobuz": "qobuz.com", "spotify": "spotify.com", "deezer": "deezer.com"}
PLAYER_EVENTS = {"playlist", "pause", "play", "stop", "time", "sync", "power"}
CHECK_S = 15
MAX_STEP_S = 3 * CHECK_S  # more time than this between two looks was not all listening (Lyrion or we were away)
MIN_TRACK_S = 30
ENOUGH_S = 240
REPEAT_S = 20  # the same track, back from this close to its end: heard once more
BATCH = 50
MAX_PENDING = 5000
RETRY_S = 60
RETRY_MAX_S = 3600


class InvalidTokenError(ValueError):
    pass


@dataclass
class _Hearing:
    """One track being played in one zone (or group)."""

    track: Track
    duration: float
    started: int  # unix seconds
    seen: float  # monotonic time of the last look
    position: float
    playing: bool
    heard: float = 0.0
    done: bool = False  # reported, or not to be reported

    @property
    def enough(self) -> bool:
        return self.duration >= MIN_TRACK_S and self.heard >= min(self.duration / 2, ENOUGH_S)


def service_of(url: str | None) -> str | None:
    """'file', 'tidal', …; None for what is no music of one's own choice (radio, podcasts)."""
    scheme = (url or "").split(":", 1)[0].lower()
    return scheme if scheme == "file" or scheme in SERVICES else None


def listen_of(track: Track, duration: float, started: int) -> dict | None:
    """What ListenBrainz is told; None without a title or an artist."""
    title, artist, album = ((v or "").strip() for v in (track.title, track.artist or track.albumartist, track.album))
    if not title or not artist:
        return None
    info: dict[str, Any] = {
        "media_player": "Lyrion Music Server", "submission_client": APP_NAME, "submission_client_version": APP_VERSION,
        "duration_ms": round(duration * 1000),
    }
    if track.tracknum:
        info["tracknumber"] = track.tracknum
    if service := SERVICES.get(service_of(track.url) or ""):
        info["music_service"] = service
    meta = {"artist_name": artist, "track_name": title, "additional_info": info}
    if album:
        meta["release_name"] = album
    return {"listened_at": started, "track_metadata": meta}


def _accepted(resp: httpx.Response) -> bool:
    try:
        return resp.json().get("status") == "ok"
    except (ValueError, AttributeError):
        return False


class Scrobbler:
    def __init__(self, http: ProviderHttp, lms: LMSClient, books: AudiobookService, data_dir: str,
                 on_token: Callable[[str | None], None] = lambda token: None, clock=time.monotonic) -> None:
        self.http, self.lms, self.books, self.clock = http, lms, books, clock
        self.on_token = on_token
        self.path = Path(data_dir) / FILE_NAME
        self.token: str | None = None
        self.user: str | None = None
        self.enabled = True
        self.off: set[str] = set()  # players that are not reported
        self.pending: list[dict] = []
        self.sent = 0
        self.last: dict | None = None
        self.problem: str | None = None  # "token" | "offline"
        self._active: dict[str, _Hearing] = {}
        self._lock = asyncio.Lock()
        self._waiting: set[str] = set()
        self._wake = asyncio.Event()
        self._load()

    # ------------------------------------------------------------------ what is kept

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.token, self.user = data["token"], data["user"]
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("ListenBrainz settings in %s are unreadable: %s", self.path, type(exc).__name__)
            return
        self.enabled = data.get("enabled", True)
        self.off = set(data.get("off") or [])
        self.pending = list(data.get("pending") or [])
        self.sent = data.get("sent", 0)
        self.last = data.get("last")
        self.on_token(self.token)

    def _save(self) -> None:
        data = {"token": self.token, "user": self.user, "enabled": self.enabled, "off": sorted(self.off),
                "pending": self.pending, "sent": self.sent, "last": self.last}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = self.path.with_suffix(".new")
        new.unlink(missing_ok=True)
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        new.replace(self.path)

    # ------------------------------------------------------------------ settings

    async def connect(self, token: str) -> None:
        resp = await self.http.get(PROVIDER, f"{API}/validate-token", headers={"Authorization": f"Token {token}"})
        try:
            answer = resp.json()
        except ValueError as exc:
            raise ProviderError(PROVIDER, f"HTTP {resp.status_code} for validate-token") from exc
        if resp.status_code >= 500 or not isinstance(answer, dict):
            raise ProviderError(PROVIDER, f"HTTP {resp.status_code} for validate-token")
        if not answer.get("valid") or not answer.get("user_name"):
            raise InvalidTokenError
        if answer["user_name"] != self.user:  # what waits belongs to the other account
            self.pending, self.sent, self.last = [], 0, None
        self.token, self.user, self.enabled, self.problem = token, answer["user_name"], True, None
        self._save()
        self.on_token(token)
        self._wake.set()

    def disconnect(self) -> None:
        """Forget the account. What ListenBrainz already has stays there."""
        self.token = self.user = self.last = self.problem = None
        self.pending, self.sent = [], 0
        self._active.clear()
        self.path.unlink(missing_ok=True)
        self.on_token(None)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        if not enabled:
            self._active.clear()
        self._save()

    def set_player(self, player_id: str, enabled: bool) -> None:
        (self.off.discard if enabled else self.off.add)(player_id)
        self._save()

    def view(self, players: list[Player]) -> dict:
        return {
            "connected": self.token is not None, "user": self.user, "enabled": self.enabled,
            "players": [{"id": p.playerid, "name": p.name, "enabled": p.playerid not in self.off} for p in players],
            "pending": len(self.pending), "sent": self.sent, "last": self.last, "problem": self.problem,
        }

    # ------------------------------------------------------------------ listening along

    @property
    def _on(self) -> bool:
        return self.token is not None and self.enabled

    async def handle_event(self, event: LMSEvent) -> None:
        if self._on and event.player_id and event.kind in PLAYER_EVENTS:
            await self.check(event.player_id)

    async def check(self, player_id: str) -> None:
        if player_id in self._waiting:  # events come in bursts: one look answers all that wait
            return
        self._waiting.add(player_id)
        async with self._lock:
            self._waiting.discard(player_id)
            try:
                status = await self.lms.player_status(player_id)
            except LMSError:
                return
            if not self._on:
                return
            old = self._active.pop(player_id, None)
            track, now = status.current, self.clock()
            if old and old.playing:
                old.heard += min(now - old.seen, MAX_STEP_S)
                old.position += now - old.seen
            if old:
                old.seen = now
                await self._report(player_id, old)
            master = status.sync_master
            if master and master != player_id:  # the group is one listener, its first player stands for it
                if old and master not in self._active:
                    self._active[master] = old
                return
            if track is None or status.mode == "stop":
                return
            position, playing = float(status.time or 0), status.mode == "play"
            again = old is not None and old.position >= old.duration - REPEAT_S and position < REPEAT_S
            if old and old.track.url == track.url and not again:
                old.position, old.playing = position, playing
                self._active[player_id] = old
                return
            duration = status.duration or track.duration or 0
            self._active[player_id] = _Hearing(track, duration, int(time.time()), now, position, playing,
                                              done=service_of(track.url) is None)

    async def _report(self, player_id: str, hearing: _Hearing) -> None:
        if hearing.done or not hearing.enough:
            return
        track = hearing.track
        try:
            book = track.url in (await self.books.index()).by_url
        except LMSError:
            return  # decided at the next look
        hearing.done = True
        if player_id in self.off or book or is_named((), track.artist or track.albumartist, track.album):
            return
        if listen := listen_of(track, hearing.duration, hearing.started):
            self.pending = [*self.pending, listen][-MAX_PENDING:]
            self._save()
            self._wake.set()

    async def track_loop(self) -> None:
        """Time also passes without events from Lyrion."""
        fresh = True  # what already plays when we start sends no event
        while True:
            try:
                if self._on:
                    players = list(self._active)
                    if fresh:
                        players = [p.playerid for p in (await self.lms.server_status()).players if p.isplaying]
                        fresh = False
                    for player_id in players:
                        await self.check(player_id)
                else:
                    fresh = True
            except LMSError:
                pass
            except Exception:  # never stop listening along
                log.exception("listening along failed")
            await asyncio.sleep(CHECK_S)

    # ------------------------------------------------------------------ sending

    async def send(self, limit: int = BATCH) -> None:
        """One request with what waits. Sending a listen twice does no harm, ListenBrainz keeps it once."""
        token, batch = self.token, self.pending[:limit]
        if not token or not batch:
            return
        resp = await self.http.post(
            PROVIDER, f"{API}/submit-listens", headers={"Authorization": f"Token {token}"}, min_interval_s=1.0,
            json={"listen_type": "single" if len(batch) == 1 else "import", "payload": batch})
        if token != self.token:  # another account meanwhile
            return
        if resp.status_code in (401, 403):
            self.problem = "token"
            log.warning("ListenBrainz refuses the token; %d listens wait", len(self.pending))
            return
        if resp.status_code == 400:
            if len(batch) > 1:  # one of them is not accepted: find it
                return await self.send(1)
            log.warning("ListenBrainz does not take a listen, dropped")
        elif resp.is_error:
            raise ProviderError(PROVIDER, f"HTTP {resp.status_code} for submit-listens")
        elif not _accepted(resp):  # a page for browsers instead of an answer
            raise ProviderError(PROVIDER, "no answer to submit-listens")
        else:
            meta = batch[-1]["track_metadata"]
            self.sent += len(batch)
            self.last = {"title": meta["track_name"], "artist": meta["artist_name"], "at": batch[-1]["listened_at"]}
        self.problem = None
        gone = {id(x) for x in batch}
        self.pending = [x for x in self.pending if id(x) not in gone]
        self._save()

    async def send_loop(self) -> None:
        wait = RETRY_S
        while True:
            if not self.pending or not self.token or self.problem == "token":
                self._wake.clear()
                await self._wake.wait()
                if self.problem == "token":  # only a new token helps
                    continue
            try:
                await self.send()
                wait = RETRY_S
                continue
            except ProviderError as exc:
                log.info("ListenBrainz not reachable, %d listens wait: %r", len(self.pending), exc)
            except Exception:  # never stop sending
                log.exception("reporting to ListenBrainz failed")
            self.problem = "offline"
            await asyncio.sleep(wait)
            wait = min(wait * 2, RETRY_MAX_S)
