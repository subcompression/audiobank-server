"""Keeps other websites out. The app has no login, so a page open in a browser at home could otherwise use it:

- under a name of its own that it points at this server (DNS rebinding): only addresses that can be ours are answered
- by sending requests from its own page: changes are only taken from our own pages
- by getting its own content delivered from here: nothing under /api can run as a page
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

HOME = (".local", ".localhost", ".lan", ".home", ".internal", ".box", ".home.arpa", ".ts.net")


class Guard:
    def __init__(self, app: ASGIApp, *, hosts: Iterable[str] = (), origins: Iterable[str] = ()) -> None:
        self.app = app
        self.hosts = {h.lower() for h in hosts}
        self.origins = set(origins)

    def _ours(self, host: str) -> bool:
        try:
            name = (urlsplit(f"//{host}").hostname or "").rstrip(".")
        except ValueError:
            return False
        if "." not in name or name in self.hosts or name.endswith(HOME):  # one word: a computer's name at home
            return bool(name)
        try:
            ipaddress.ip_address(name)
            return True
        except ValueError:
            return False

    def _refused(self, scope: Scope) -> str | None:
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        if not self._ours(host):
            return "Unbekannter Name. Eigene Namen des Servers gehören in ALLOWED_HOSTS."
        origin = headers.get("origin")
        if origin and scope["method"] not in ("GET", "HEAD", "OPTIONS") and origin not in self.origins \
                and urlsplit(origin).netloc.lower() != host.lower():
            return "Anfragen von anderen Seiten sind nicht erlaubt."
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if reason := self._refused(scope):
            return await JSONResponse({"detail": reason}, 403)(scope, receive, send)

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "SAMEORIGIN"
                if scope["path"].startswith("/api/"):
                    headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
            await send(message)

        await self.app(scope, receive, with_headers)
