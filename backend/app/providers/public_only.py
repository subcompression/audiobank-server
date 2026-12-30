"""Addresses that come from outside (podcast feeds, venue pages, their redirects) may only lead to the internet,
never to the home network or this machine. Checked when connecting, for every redirect again, and the connection
goes to exactly the address that was checked, so a name that changes its mind in between does not help."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Iterable

import httpx

# MetaBrainz and the Cover Art Archive often need 2 to 6 s to accept a connection, then answer at once
SLOW_TO_CONNECT = ("musicbrainz.org", "api.listenbrainz.org", "labs.api.listenbrainz.org", "coverartarchive.org")
KEEP_S = 120.0  # they close an unused connection after 20 to 40 s themselves
CONNECT_S = 12.0  # what succeeds needs up to 11 s; the rest hangs, and a second try is quicker

Resolve = Callable[[str, int], Awaitable[list[str]]]


async def _resolve(host: str, port: int) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(entry[4][0] for entry in found))


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


def _patient() -> httpx.AsyncBaseTransport:
    return httpx.AsyncHTTPTransport(limits=httpx.Limits(
        max_connections=3, max_keepalive_connections=3, keepalive_expiry=KEEP_S))


class PublicOnly(httpx.AsyncBaseTransport):
    """`allowed`: hosts from the server's own settings, which may well be at home.
    `keep`: hosts whose connections stay open between requests, each with its own pool, because pools go by
    address and some of these hosts share one."""

    def __init__(self, inner: httpx.AsyncBaseTransport | None = None, *, allowed: Iterable[str] = (),
                 keep: Iterable[str] = (), resolve: Resolve = _resolve,
                 kept: Callable[[], httpx.AsyncBaseTransport] = _patient) -> None:
        self.inner = inner or httpx.AsyncHTTPTransport()
        self.allowed = {h.lower() for h in allowed}
        self.resolve = resolve
        self.kept = {h.lower(): kept() for h in keep}
        self._last: dict[str, str] = {}  # kept host -> address with the open connection

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.host.lower() in self.allowed:
            return await self.inner.handle_async_request(request)
        try:
            addresses = await self.resolve(url.host, url.port or (443 if url.scheme == "https" else 80))
        except (OSError, UnicodeError) as exc:
            raise httpx.ConnectError(f"{url.host} not found", request=request) from exc
        if not addresses or not all(is_public(a) for a in addresses):
            raise httpx.ConnectError(f"{url.host} is not on the internet", request=request)
        extensions = {**request.extensions, "sni_hostname": url.host}  # the certificate is still the name's
        addresses.sort(key=lambda a: ":" in a)  # IPv4 first: Docker often has no IPv6
        host = url.host.lower()
        inner = self.kept.get(host, self.inner)
        if inner is not self.inner:
            addresses.sort(key=lambda a: a != self._last.get(host))
            limits = dict(extensions.get("timeout") or {})
            limits["connect"] = min(limits.get("connect") or CONNECT_S, CONNECT_S)
            limits["pool"] = max(limits.get("pool") or 0, 5 * CONNECT_S)  # few connections: requests line up
            extensions["timeout"] = limits
        for n, address in enumerate(addresses, 1):
            try:
                response = await inner.handle_async_request(httpx.Request(
                    request.method, url.copy_with(host=address), headers=request.headers, stream=request.stream,
                    extensions=extensions))
                if inner is not self.inner:
                    self._last[host] = address
                return response
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                if inner is not self.inner and isinstance(exc, httpx.ConnectTimeout):
                    # not on to the next address (IPv6, often missing): the caller tries once more
                    raise httpx.ConnectError(f"{url.host} takes too long", request=request) from exc
                if n == len(addresses):
                    raise
        raise AssertionError("unreachable")

    async def aclose(self) -> None:
        for transport in (self.inner, *self.kept.values()):
            await transport.aclose()
