from __future__ import annotations

import asyncio

import httpx
import pytest

from app.providers.public_only import PublicOnly, is_public
from tests.conftest import PLAYER

NAMES = {"feeds.example.com": ["93.184.216.34"], "intern.example.com": ["192.168.178.20"], "beides.example.com": ["93.184.216.34", "127.0.0.1"]}


async def _names(host: str, port: int) -> list[str]:
    return NAMES.get(host, [host])


def _get(url: str, seen: list[httpx.Request], **kw) -> httpx.Response:
    def inner(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/weiter":
            return httpx.Response(302, headers={"location": "http://intern.example.com/"})
        return httpx.Response(200, content=b"ok")

    async def go() -> httpx.Response:
        async with httpx.AsyncClient(transport=PublicOnly(httpx.MockTransport(inner), resolve=_names, **kw), follow_redirects=True) as c:
            return await c.get(url)

    return asyncio.run(go())


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.1", "192.168.178.20", "172.17.0.1", "169.254.169.254", "100.64.0.5",
                                     "0.0.0.0", "::1", "::ffff:127.0.0.1", "fe80::1", "fd00::1", "224.0.0.1"])
def test_private_addresses(address):
    assert not is_public(address)


def test_public_only():
    seen: list[httpx.Request] = []
    assert _get("https://feeds.example.com/a", seen).text == "ok"
    assert (seen[0].url.host, seen[0].headers["host"], seen[0].extensions["sni_hostname"]) == (
        "93.184.216.34", "feeds.example.com", "feeds.example.com")
    for url in ("http://intern.example.com/", "http://beides.example.com/", "http://127.0.0.1/", "http://feeds.example.com/weiter"):
        seen.clear()
        with pytest.raises(httpx.ConnectError):
            _get(url, seen)
        assert all(r.headers["host"] == "feeds.example.com" for r in seen)
    assert _get("http://intern.example.com/", [], allowed=["intern.example.com"]).text == "ok"


def test_kept_hosts_have_connections_of_their_own():
    """Both names lead to one address: a connection made for one must never serve the other."""
    pools = []

    def pool():
        pools.append([])
        return httpx.MockTransport(lambda r, mine=pools[-1]: mine.append(r.headers["host"]) or httpx.Response(200))

    async def names(host, port):
        return ["93.184.216.34"]

    async def go():
        transport = PublicOnly(httpx.MockTransport(lambda r: httpx.Response(204)), resolve=names,
                               keep=["a.example.com", "b.example.com"], kept=pool)
        async with httpx.AsyncClient(transport=transport) as c:
            return [(await c.get(f"https://{h}.example.com/")).status_code for h in "abac"]

    assert asyncio.run(go()) == [200, 200, 200, 204]
    assert pools == [["a.example.com", "a.example.com"], ["b.example.com"]]


def test_kept_hosts_give_up_connecting_early():
    limits = []

    def hang(request):
        limits.append(request.extensions["timeout"])
        raise httpx.ConnectTimeout("hangs", request=request)

    async def names(host, port):
        return ["93.184.216.34", "2606:2800:220:1::1"]

    async def go():
        transport = PublicOnly(httpx.MockTransport(hang), resolve=names, keep=["a.example.com"],
                               kept=lambda: httpx.MockTransport(hang))
        async with httpx.AsyncClient(transport=transport, timeout=30) as c:
            await c.get("https://a.example.com/")

    with pytest.raises(httpx.ConnectError):  # not a timeout: ProviderHttp tries it once more
        asyncio.run(go())
    assert [(t["connect"], t["read"]) for t in limits] == [(12.0, 30)]


@pytest.mark.parametrize("host,ok", [
    ("192.168.178.20:8000", True), ("[fd00::1]:8000", True), ("nuc:8000", True), ("nuc.fritz.box", True), ("nuc.tail1234.ts.net", True),
    ("boese.example", False), ("192.168.178.20.boese.example", False), ("fritz.box.boese.example:8000", False), ("", False)])
def test_only_our_names(client, host, ok):
    assert client.get("/api/health/live", headers={"host": host}).status_code == (200 if ok else 403)


def test_other_sites_change_nothing(client, fake_lms):
    url = f"/api/players/{PLAYER}/transport"
    host = {"host": "192.168.1.5:8000"}
    for origin in ("https://boese.example", "null", "http://192.168.1.5:9000"):
        assert client.post(url, json={"action": "stop"}, headers={**host, "origin": origin}).status_code == 403
        assert client.post("/api/settings/lyrion/rescan", headers={**host, "origin": origin}).status_code == 403
    assert not fake_lms.calls
    assert client.post(url, json={"action": "stop"}, headers={**host, "origin": "http://192.168.1.5:8000"}).status_code == 200
    assert client.post(url, json={"action": "stop"}, headers=host).status_code == 200  # Home Assistant, the Android app


def test_nothing_runs_as_a_page(client):
    r = client.get("/api/health/live")
    assert r.headers["content-security-policy"].startswith("sandbox") and r.headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/lms/image", params={"path": "/music/%252e%252e/x"}).status_code == 400


def test_calendar_entry(client):
    show = {"artist": "Молчат Дома\r\nX-FREMD:1", "date": "2099-05-01", "sources": [{"source": "x", "url": "https://a.example/\r\nX-FREMD:1"}]}
    ics = client.get(f"/api/concerts/saved/{client.post('/api/concerts/saved', json=show).json()['id']}/ics")
    assert ics.status_code == 200 and not any(line.startswith("X-FREMD") for line in ics.text.splitlines())
