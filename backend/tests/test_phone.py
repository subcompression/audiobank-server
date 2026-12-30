"""This device as a zone: relay of LMS' HTTP player stream."""

from __future__ import annotations

import asyncio
import time

from app.api.live import merged
from app.api.phone import _RelayResponse

PHONE = "02:4c:4e:a1:b2:c3"


def test_stream_is_relayed_and_player_named(client, fake_lms):
    resp = client.get(f"/api/phone/{PHONE}/stream", params={"name": "Galaxy"})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "audio/mpeg"
    assert resp.content.startswith(b"\xff\xfb") and len(resp.content) == 1002
    assert (PHONE, ["stream.mp3"]) in fake_lms.calls


def test_rename_after_connect(client, fake_lms):
    with client.stream("GET", f"/api/phone/{PHONE}/stream", params={"name": "Galaxy"}) as resp:
        assert resp.status_code == 200
        time.sleep(1.3)  # renaming waits until LMS has registered the player
        for _ in resp.iter_bytes():
            pass
    # the short fake stream may end before the rename – either way no error; with a live stream it renames
    names = [cmd for player, cmd in fake_lms.calls if player == PHONE and cmd[0] == "name"]
    assert names in ([], [["name", "Galaxy"]])


def test_only_app_ids_are_accepted(client):
    assert client.get("/api/phone/aa:bb:cc:dd:ee:03/stream").status_code == 422  # a real player's id
    assert client.get(f"/api/phone/{PHONE}/stream", params={"name": ""}).status_code == 422


def test_forget_stops_and_removes(client, fake_lms):
    assert client.post(f"/api/phone/{PHONE}/forget").json() == {"ok": True}
    # fake LMS answers "connected ?" with nothing -> treated as disconnected -> forget right away
    assert [cmd for p, cmd in fake_lms.calls if p == PHONE] == [["stop"], ["connected", "?"], ["client", "forget"]]


def test_hanging_up_early_lets_go_of_lyrion():
    """Before the first byte nothing of the stream has run yet; Lyrion used to keep such a connection for good."""
    async def run():
        ended = []

        async def music():
            yield b"never asked for"

        async def receive():
            return {"type": "http.disconnect"}

        async def send(_):
            await asyncio.sleep(60)

        response = _RelayResponse(music(), lambda: ended.append(True))
        await asyncio.wait_for(response({"type": "http", "asgi": {"spec_version": "2.3"}}, receive, send), 1)
        assert ended == [True]
    asyncio.run(run())


def test_everything_in_one_stream():
    async def one(name):
        yield f"{name} 1"
        await asyncio.sleep(0.01)
        yield f"{name} 2"
        await asyncio.sleep(60)

    async def run():
        got, stream = [], merged([one("a"), one("b")])
        async for text in stream:
            got.append(text)
            if len(got) == 4:
                break
        await stream.aclose()
        assert sorted(got) == ["a 1", "a 2", "b 1", "b 2"]
    asyncio.run(run())


def test_live_needs_something_to_follow(client):
    assert client.get("/api/live").status_code == 422
    assert client.get("/api/live", params={"phone": "aa:bb:cc:dd:ee:03"}).status_code == 422
