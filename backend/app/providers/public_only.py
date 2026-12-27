"""Addresses that come from outside (podcast feeds, venue pages, their redirects) may only lead to the internet,
never to the home network or this machine. Checked when connecting, for every redirect again, and the connection
goes to exactly the address that was checked, so a name that changes its mind in between does not help."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Iterable

import httpx

Resolve = Callable[[str, int], Awaitable[list[str]]]


async def _resolve(host: str, port: int) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(entry[4][0] for entry in found))


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


class PublicOnly(httpx.AsyncBaseTransport):
    """`allowed`: hosts from the server's own settings, which may well be at home."""

    def __init__(self, inner: httpx.AsyncBaseTransport | None = None, *, allowed: Iterable[str] = (),
                 resolve: Resolve = _resolve) -> None:
        self.inner = inner or httpx.AsyncHTTPTransport()
        self.allowed = {h.lower() for h in allowed}
        self.resolve = resolve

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
        addresses.sort(key=lambda a: ":" in a)  # IPv4 first: Docker often has no IPv6
        for n, address in enumerate(addresses, 1):
            try:
                return await self.inner.handle_async_request(httpx.Request(
                    request.method, url.copy_with(host=address), headers=request.headers, stream=request.stream,
                    extensions={**request.extensions, "sni_hostname": url.host}))  # the certificate is still the name's
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if n == len(addresses):
                    raise
        raise AssertionError("unreachable")

    async def aclose(self) -> None:
        await self.inner.aclose()
