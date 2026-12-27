"""The device as a zone: right position after a seek, change signal, one stream per device."""

from __future__ import annotations

import asyncio

import httpx

from app.lms.events import SUBSCRIBE, parse_cli_line
from app.lms.models import PlayerStatus
from app.services.events import LMSEvent
from app.services.phone_player import PhoneClock, Relays, _Heard, is_cut

from tests.conftest import PLAYER

PHONE, ROOM = "02:4c:4e:a1:b2:c3", "aa:bb:cc:dd:ee:03"


class FakePlayer:
    """LMS with its own idea of the position (999), and a clock that is set by hand."""

    def __init__(self) -> None:
        self.now, self.mode, self.duration, self.seeks = 100.0, "play", 300.0, []
        self.clock = PhoneClock(self, clock=lambda: self.now)

    async def player_status(self, player_id: str) -> PlayerStatus:
        status = PlayerStatus.model_validate({"mode": self.mode, "time": 999.0, "duration": self.duration})
        self.clock.adjust(player_id, status)
        return status

    async def seek(self, player_id: str, seconds: float) -> None:
        self.seeks.append(round(seconds, 1))

    async def events(self, *cmds: tuple[str, ...], player: str = PHONE) -> None:
        for cmd in cmds:
            await self.clock.handle_event(LMSEvent(player, cmd))

    async def shown(self, player: str = PHONE) -> float:
        return round((await self.player_status(player)).time, 1)


OPEN, SONG = ("playlist", "open", "x"), ("playlist", "newsong", "x", "0")


def ev(player: str, *cmd: str) -> LMSEvent:
    return LMSEvent(player, cmd)


def test_position_follows_what_is_heard():
    async def run():
        lms = FakePlayer()
        assert await lms.shown() == 999  # nothing known yet: as LMS says
        await lms.events(("playlist", "index", "+1"), OPEN, SONG)
        lms.now += 10.8
        assert await lms.shown() == 10
        for to in (90.0, 200.0, 60.0):  # several seeks in a row
            await lms.events(("time", str(to)), OPEN, SONG)
            assert await lms.shown() == to
            lms.now += 6.2
            assert await lms.shown() == to + 6
        # LMS has sent this track and starts the next one 8 s before the first is heard to its end
        lms.now += 300 - 66 - 8
        await lms.events(OPEN, SONG)
        lms.now += 7
        assert await lms.shown() == 0
        lms.now += 4
        assert await lms.shown() == 3
    asyncio.run(run())


def test_pause_holds_the_position_and_goes_on_there():
    async def run():
        lms = FakePlayer()
        await lms.events(("time", "50"), OPEN, SONG)
        lms.now += 10.2
        lms.mode = "pause"
        await lms.events(("pause", "1"))
        lms.now += 60
        assert await lms.shown() == 60 and lms.seeks == []
        lms.mode = "play"
        await lms.events(("pause", "0"))
        assert lms.seeks == [60]
        lms.duration = None  # radio: nothing to go back to
        await lms.events(("playlist", "index", "3"), SONG)
        lms.mode = "pause"
        await lms.events(("pause", "1"))
        lms.mode = "play"
        await lms.events(("pause", "0"))
        assert lms.seeks == [60]
    asyncio.run(run())


def test_lost_connection_goes_on_where_it_stopped():
    async def run():
        lms = FakePlayer()
        await lms.events(("time", "50"), OPEN, SONG)
        lms.now += 1
        await lms.clock.opened(PHONE, None)  # the stream opened because of that very seek
        assert lms.seeks == []
        lms.now += 29.2
        last = lms.now
        lms.now += 40  # hanging: the device played 3 s more, then nothing
        await lms.clock.opened(PHONE, last)
        assert lms.seeks == [83]
        await lms.clock.opened(PHONE, last)  # and only once
        assert lms.seeks == [83]
    asyncio.run(run())


def test_rooms_are_never_corrected():
    async def run():
        lms = FakePlayer()
        await lms.events(("time", "90"), OPEN, SONG, ("pause", "1"), ("pause", "0"), player=ROOM)
        assert await lms.shown(ROOM) == 999 and lms.seeks == [] and not lms.clock._heard
    asyncio.run(run())


def test_what_counts_as_a_cut():
    assert is_cut(ev(PHONE, "time", "100")) and is_cut(ev(PHONE, "playlist", "index", "+1"))
    assert is_cut(ev(PHONE, "playlist", "jump"))
    for natural in (("playlist", "newsong", "x", "2"), ("playlist", "open", "x"), ("pause", "1"), ("playlist", "addtracks")):
        assert not is_cut(ev(PHONE, *natural))


def test_seeks_are_reported_but_not_questions_for_the_time():
    assert "time" in SUBSCRIBE.split(",")
    line = "{} time 100.0\n"
    assert parse_cli_line(line.format(PHONE.replace(":", "%3A"))) == ev(PHONE, "time", "100.0")
    assert parse_cli_line(line.format(ROOM.replace(":", "%3A"))) == ev(ROOM, "time", "100.0")
    assert parse_cli_line(f"{ROOM} time ?\n".replace(":", "%3A")) is None


def test_new_connection_ends_the_old_one():
    class Endless(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b"a"
            await asyncio.sleep(60)

        async def aclose(self):
            self.closed = True

    async def run():
        relays, streams = Relays(), [Endless(), Endless(), Endless()]
        first = await relays.replace(PHONE, httpx.Response(200, stream=streams[0]))
        got = []

        async def read():
            async for chunk in first.chunks():
                got.append(chunk)

        reader = asyncio.create_task(read())
        await asyncio.sleep(0.05)
        second = await relays.replace(PHONE, httpx.Response(200, stream=streams[1]))
        await asyncio.wait_for(reader, 1)  # ended although LMS' stream did not
        assert got == [b"a"] and streams[0].closed
        relays.done(PHONE, first)  # a late farewell of the old one does not touch the new one
        # `second` handed out data to a dead connection and never came back: closed all the same
        gen = second.chunks()
        await anext(gen)
        await relays.replace(PHONE, httpx.Response(200, stream=streams[2]))
        assert streams[1].closed and not streams[2].closed
        await gen.aclose()
    asyncio.run(run())


def test_status_of_the_app_is_corrected(client, fake_lms):
    clock = client.app.state.phone_clock
    assert client.app.state.lms.adjust_status == clock.adjust
    before = client.get(f"/api/players/{PLAYER}/status").json()["time"]
    clock._heard[PLAYER] = _Heard(base=12.0, since=0, cut_at=clock.clock())
    assert client.get(f"/api/players/{PLAYER}/status").json()["time"] == 12.0 != before
