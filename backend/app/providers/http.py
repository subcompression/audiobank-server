"""Shared outbound HTTP client: per-host rate limiting, robots.txt, 429 handling."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.providers.base import BlockedByRobotsError, ProviderError, RateLimitedError

log = logging.getLogger(__name__)


class HostRateLimiter:
    """Guarantees a minimum interval between requests to the same host."""

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}
        self._blocked_until: dict[str, float] = {}

    def block(self, host: str, seconds: float) -> None:
        """The host asked us to back off (429/503 + Retry-After): send nothing until then."""
        self._blocked_until[host] = max(self._blocked_until.get(host, 0.0), time.monotonic() + seconds)

    def blocked_for(self, host: str) -> float:
        return max(0.0, self._blocked_until.get(host, 0.0) - time.monotonic())

    def quiet_for(self, host: str) -> float:
        """Seconds since the last paced request to this host."""
        return time.monotonic() - self._last.get(host, float("-inf"))

    async def wait(self, host: str, min_interval_s: float) -> None:
        if min_interval_s <= 0:
            return
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            elapsed = time.monotonic() - self._last.get(host, 0.0)
            if elapsed < min_interval_s:
                await asyncio.sleep(min_interval_s - elapsed)
            self._last[host] = time.monotonic()


class ProviderHttp:
    def __init__(
        self,
        user_agent: str,
        *,
        timeout: float = 30.0,  # some magazine sites answer slowly
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.user_agent = user_agent
        self.client = httpx.AsyncClient(
            headers={"User-Agent": user_agent},
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
        )
        self.limiter = HostRateLimiter()
        self._robots: dict[str, RobotFileParser | None] = {}

    async def aclose(self) -> None:
        await self.client.aclose()

    async def get(
        self,
        provider: str,
        url: str,
        *,
        params: dict | None = None,
        headers: dict | None = None,
        min_interval_s: float = 0.0,
        respect_robots: bool = False,
        timeout_s: float | None = None,
    ) -> httpx.Response:
        return await self._send("GET", provider, url, params=params, headers=headers,
                                min_interval_s=min_interval_s, respect_robots=respect_robots, timeout_s=timeout_s)

    async def post(
        self, provider: str, url: str, *, json: Any, headers: dict | None = None, min_interval_s: float = 0.0
    ) -> httpx.Response:
        """For read-only APIs that take their arguments as a JSON body (ListenBrainz batch lookups)."""
        return await self._send("POST", provider, url, json=json, headers=headers, min_interval_s=min_interval_s)

    async def _send(
        self,
        method: str,
        provider: str,
        url: str,
        *,
        params: dict | None = None,
        headers: dict | None = None,
        json: Any = None,
        min_interval_s: float = 0.0,
        respect_robots: bool = False,
        timeout_s: float | None = None,
    ) -> httpx.Response:
        host = urlsplit(url).netloc
        if respect_robots and not await self._allowed(url, min_interval_s, headers):
            raise BlockedByRobotsError(provider, f"robots.txt disallows {url}")
        attempts = 3
        for attempt in range(attempts):
            blocked = self.limiter.blocked_for(host)
            if blocked > 5:
                # still inside the host's back-off window: fail fast without another request
                raise RateLimitedError(provider, round(blocked))
            if blocked > 0:
                await asyncio.sleep(blocked)
            await self.limiter.wait(host, min_interval_s)
            try:
                resp = await self.client.request(
                    method, url, params=params, headers=headers, json=json,
                    timeout=timeout_s or httpx.USE_CLIENT_DEFAULT)
            except httpx.HTTPError as exc:
                # a connection that was not made or had been closed meanwhile: once more
                lost = isinstance(exc, httpx.ConnectError) or (
                    method == "GET" and isinstance(exc, (httpx.RemoteProtocolError, httpx.ReadError)))
                if lost and attempt == 0:
                    continue
                raise ProviderError(provider, f"{type(exc).__name__} for {host}") from exc  # not the path: it can be secret
            if resp.status_code not in (429, 503):
                return resp
            retry = resp.headers.get("Retry-After")
            retry_s = float(retry) if retry and retry.isdigit() else None
            if retry_s and retry_s > 5:
                self.limiter.block(host, retry_s)
            # Polite retries for short back-offs (MusicBrainz sends 503 + Retry-After: 1),
            # waiting a little longer each time.
            if attempt < attempts - 1 and (retry_s is None or retry_s <= 5):
                await asyncio.sleep((retry_s or 2.0) * (attempt + 1))
                continue
            raise RateLimitedError(provider, retry_s)
        raise RateLimitedError(provider)  # pragma: no cover - loop always returns/raises

    async def _allowed(self, url: str, min_interval_s: float, headers: dict | None = None) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            parser: RobotFileParser | None = None
            try:
                await self.limiter.wait(parts.netloc, min_interval_s)
                resp = await self.client.get(f"{origin}/robots.txt", headers=headers)
                if resp.status_code == 200:
                    parser = RobotFileParser()
                    parser.parse(resp.text.splitlines())
            except httpx.HTTPError as exc:
                log.warning("robots.txt for %s unavailable: %r", origin, exc)
            self._robots[origin] = parser
        parser = self._robots[origin]
        return parser is None or parser.can_fetch(self.user_agent, url)
