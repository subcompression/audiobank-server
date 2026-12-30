"""Keeps the connection to MusicBrainz and ListenBrainz open while somebody uses the app.

Both often need several seconds to accept a connection and close an unused one after 20 to 40 s. So while pages
are being opened, and for a few minutes after, a connection that was quiet for a while gets a tiny request.
Nobody using the app: nothing is sent.
"""

from __future__ import annotations

import asyncio
import contextlib
import time

from starlette.types import ASGIApp, Receive, Scope, Send

from app.providers.base import ProviderError
from app.providers.http import ProviderHttp

ADDRESSES = {  # -> pace of the host
    "https://musicbrainz.org/robots.txt": 1.1,
    "https://api.listenbrainz.org/robots.txt": 0.5,
}
IN_USE_S = 180.0
QUIET_S = 13.0
LOOK_S = 3.0
PAGES = ("/api/home", "/api/genres", "/api/artists", "/api/albums", "/api/search", "/api/suggest")


class KeepWarm:
    def __init__(self, http: ProviderHttp) -> None:
        self.http = http
        self._used = asyncio.Event()
        self._until = 0.0

    def touch(self) -> None:
        self._until = time.monotonic() + IN_USE_S
        self._used.set()

    async def _host(self, url: str, pace: float) -> None:
        host = url.split("/")[2]
        while True:
            await self._used.wait()
            if time.monotonic() > self._until:
                self._used.clear()
                continue
            if self.http.limiter.quiet_for(host) > QUIET_S and not self.http.limiter.blocked_for(host):
                with contextlib.suppress(ProviderError):  # the page's own request will say what is wrong
                    await self.http.get("warm", url, min_interval_s=pace)
            await asyncio.sleep(LOOK_S)

    async def run(self) -> None:
        await asyncio.gather(*(self._host(url, pace) for url, pace in ADDRESSES.items()))


class NoticePages:
    """Middleware: a page that may need these services was opened."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith(PAGES):
            if (warm := getattr(scope["app"].state, "keep_warm", None)) is not None:
                warm.touch()
        await self.app(scope, receive, send)
