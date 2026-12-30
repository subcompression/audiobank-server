"""The device as a zone: right position after a seek, change signal, one stream per device."""

from __future__ import annotations

import asyncio
from itertools import pairwise

import httpx

from app.lms.events import SUBSCRIBE, parse_cli_line
from app.lms.models import PlayerStatus, ServerStatus
from app.services import phone_player
from app.services.events import EventBus, LMSEvent
from app.services.phone_player import PhoneClock, Relays, _Heard, is_cut
from tests.conftest import PLAYER

PHONE, ROOM = "02:4c:4e:a1:b2:c3", "aa:bb:cc:dd:ee:03"


class FakePlayer:
    """LMS with its own idea of the position (999), and a clock that is set by hand."""

    def __init__(self) -> None:
        self.now, self.mode, self.duration, self.seeks = 100.0, "play", 300.0, []
        self.opens, self.paused = True, []
        self.clock = PhoneClock(self, clock=lambda: self.now)

    async def player_status(self, player_id: str) -> PlayerStatus:
        status = PlayerStatus.model_validate({"mode": self.mode, "time": 999.0, "duration": self.duration})
        self.clock.adjust(player_id, status)
        return status

    async def seek(self, player_id: str, seconds: float) -> None:
        self.seeks.append(round(seconds, 1))

    async def server_status(self) -> ServerStatus:
        player = {"playerid": PHONE, "name": "Handy", "isplaying": self.mode == "play"}
        return ServerStatus.model_validate({"version": "9", "players_loop": [player, {**player, "playerid": ROOM}]})

    async def pause(self, player_id: str, paused: bool) -> None:
        self.paused.append(player_id)
        self.mode = "pause"

    async def events(self, *cmds: tuple[str, ...], player: str = PHONE) -> None:
        for cmd in cmds:
            await self.clock.handle_event(LMSEvent(player, cmd))
            if self.opens and is_cut(LMSEvent(player, cmd)):  # the device opens its new stream at once
                await self.clock.opening(player, None)
                self.clock.opened(player)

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
        assert lms.seeks == []  # the stream opened because of that very seek
        lms.now += 29.2
        last = lms.now + 3  # what it still had to play
        lms.now += 40  # hanging
        await lms.clock.opening(PHONE, last)
        lms.clock.opened(PHONE)
        assert lms.seeks == [81.5]  # better a second twice than one missing
        await lms.clock.opening(PHONE, last)  # and only once
        assert lms.seeks == [81.5]  # better a second twice than one missing
    asyncio.run(run())


def test_slow_network_gets_the_music_from_its_beginning_and_is_not_sent_round_again():
    async def run():
        lms, bus = FakePlayer(), EventBus()
        heard = bus.subscribe()
        lms.clock._bus, lms.opens = bus, False
        await lms.events(("time", "50"), OPEN, SONG)
        assert heard.get_nowait().command == ("phone", "cut")
        lms.now += 15  # the device's request is still on its way
        assert await lms.shown() == 50
        await lms.clock.opening(PHONE, None)
        lms.clock.opened(PHONE)
        assert lms.seeks == []  # LMS had nobody to send to and still stands there
        lms.now += 10.2
        assert await lms.shown() == 60
        # a lost connection: LMS is sent back, but the device, which is just opening, hears nothing of it
        await lms.clock.opening(PHONE, lms.now + 3)
        assert lms.seeks == [60]
        await lms.events(("time", "60.0"), OPEN, SONG)
        assert heard.empty()
        lms.clock.opened(PHONE)
        await lms.events(("time", "20"))  # somebody moves it at the same moment
        assert heard.get_nowait().command == ("phone", "cut")
    asyncio.run(run())


def test_position_stops_when_nobody_takes_the_music():
    async def run():
        lms = FakePlayer()
        await lms.events(("time", "50"), OPEN, SONG)
        relay = lms.clock.relays.add(PHONE, httpx.Response(200, content=b""))
        relay.until = lms.now + 13.2
        lms.now += 3600
        assert await lms.shown() == 65
    asyncio.run(run())


def test_a_device_that_has_left_is_paused_where_it_stopped():
    async def run():
        lms = FakePlayer()
        await lms.events(("time", "50"), OPEN, SONG)
        relay = lms.clock.relays.add(PHONE, httpx.Response(200, content=b""))
        for _ in range(20):  # it listens
            lms.now += 10
            relay.last_sent, relay.until = lms.now, lms.now + 3
            await lms.clock.pause_gone()
        assert lms.paused == []
        lms.now += 110  # a long tunnel
        await lms.clock.pause_gone()
        assert lms.paused == []
        lms.now += 10
        await lms.clock.pause_gone()
        assert lms.paused == [PHONE]  # and never a room
        await lms.events(("pause", "1"))
        assert await lms.shown() == 254.8  # 200 s heard, 5 s of grace
    asyncio.run(run())


def test_a_pause_after_a_track_that_began_by_itself(monkeypatch):
    """Measured with Lyrion 9.1.2: it ignores the pause until there has been a seek and somebody listens."""
    monkeypatch.setattr(phone_player, "PAUSE_WAIT_S", 0.01)

    async def run():
        lms = FakePlayer()
        listened = []

        async def request(player_id, cmd):
            assert cmd == ["pause", 1]
            if lms.seeks and listened:
                lms.mode = "pause"

        async def open_player_stream(player_id):
            listened.append(player_id)
            return httpx.Response(200, content=b"")

        lms.request, lms.open_player_stream = request, open_player_stream
        await lms.events(("time", "290"), OPEN, SONG)
        lms.now += 10.2
        await lms.events(OPEN, SONG)  # the next one
        lms.now += 30
        await lms.clock.insist_on_pause(ROOM)
        assert lms.seeks == []
        await lms.clock.insist_on_pause(PHONE)
        assert lms.mode == "pause" and lms.seeks == [30.0]
        assert not lms.clock.relays._active
        seek = LMSEvent(PHONE, ("time", "30.0"))
        await lms.clock.handle_event(seek)  # the device is not told to open a new stream
        await lms.events(OPEN, SONG, ("pause", "1"))
        lms.now += 3
        assert await lms.shown() == 30
        lms.mode = "play"
        await lms.events(("pause", "0"))
        assert lms.seeks == [30.0, 30.0]  # goes on where it was heard last
        await lms.events(("time", "30.0"), OPEN, SONG)  # and this one the device does hear of
        lms.now += 4.2
        assert await lms.shown() == 34
    asyncio.run(run())


def test_much_music_in_stock_but_little_at_the_end_of_a_track():
    async def run():
        lms = FakePlayer()
        lead = lambda: round(lms.clock.lead(PHONE), 1)
        assert lead() == 3  # nothing known
        await lms.events(("playlist", "index", "+1"))
        assert lead() == 3  # LMS has not begun
        await lms.events(OPEN, SONG)
        lms.now += 0.8
        assert lead() == 25
        shares = []
        for _ in range(292):
            lms.now += 1
            shares.append(lead())
        assert shares[200] == 25 and shares[-1] == 3
        assert max(a - b for a, b in pairwise(shares)) <= 0.5  # the music goes on flowing
        await lms.events(OPEN, SONG)  # LMS is at the next track, the device 8 s before its beginning
        assert lead() == 25
        lms.mode = "pause"
        await lms.events(("pause", "1"))
        assert lead() == 3
    asyncio.run(run())


def test_silence_on_the_device_does_not_move_the_position():
    async def run():
        lms, bus = FakePlayer(), EventBus()
        lms.clock._bus = bus
        await lms.events(("time", "50"), OPEN, SONG)
        heard = bus.subscribe()
        lms.now += 40.2
        lms.clock.stalled(PHONE, 10)
        assert await lms.shown() == 80
        assert heard.get_nowait().command == ("phone", "stalled")
        await lms.events(("time", "60"), OPEN, SONG)
        lms.now += 2.2
        lms.clock.stalled(PHONE, 30)  # most of it was before the seek
        assert await lms.shown() == 60
    asyncio.run(run())


def test_the_device_knows_best_what_it_has_heard():
    async def run():
        lms = FakePlayer()
        clock, relays = lms.clock, lms.clock.relays
        await lms.events(("time", "50"), OPEN, SONG)
        relay = relays.add(PHONE, httpx.Response(200, content=b""), 1000)
        clock.opened(PHONE)
        relay.until = lms.now + 25
        lms.now += 60  # a long gap
        assert clock.heard(PHONE, 999, 12.5) is None and clock.heard(PHONE, None, None) is None
        await clock.opening(PHONE, relay.until, clock.heard(PHONE, 1000, 12.5))
        assert lms.seeks == [62.5]
        relays.add(PHONE, httpx.Response(200, content=b""), 2000)
        clock.opened(PHONE)
        await lms.events(SONG)
        lms.now += 40
        clock.heard_until(PHONE, 2000, 7.5)
        assert await lms.shown() == 70
        # on into the next track: the stream stays the same
        relays.add(PHONE, httpx.Response(200, content=b""), 3000)  # came to nothing, so the one before counts
        clock.heard_until(PHONE, 2000, 230)
        await lms.events(("playlist", "newsong", "y", "1"))
        assert clock.heard(PHONE, 2000, 230) == 0 and round(clock.heard(PHONE, 2000, 250), 1) == 12.5
    asyncio.run(run())


def test_a_track_announced_twice_does_not_begin_again():
    async def run():
        lms = FakePlayer()
        await lms.events(("time", "50"), OPEN, SONG)
        lms.now += 10.2
        await lms.events(OPEN, SONG)
        assert await lms.shown() == 60
        lms.now += 235  # at its end the same one again: repeated
        await lms.events(OPEN, SONG)
        lms.now += 10
        assert await lms.shown() == 5
    asyncio.run(run())


def test_requests_the_device_has_given_up_are_outdated():
    relays = Relays()
    assert not relays.outdated(PHONE, 2_000_000)
    assert not relays.outdated(PHONE, 2_000_000)  # the same one, asked again after waiting its turn
    assert relays.outdated(PHONE, 1_990_000)
    assert not relays.outdated(ROOM, 1_990_000) and not relays.outdated(PHONE, None)
    assert not relays.outdated(PHONE, 1_000_000)  # its clock was put back


def test_left_over_from_before_the_server_started():
    async def run():
        lms = FakePlayer()
        await lms.clock.pause_gone()
        assert lms.paused == []  # it may be on its way back
        lms.now += 121
        await lms.clock.pause_gone()
        assert lms.paused == [PHONE]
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
        first = relays.add(PHONE, httpx.Response(200, stream=streams[0]))
        got = []

        async def read():
            async for chunk in first.chunks():
                got.append(chunk)

        reader = asyncio.create_task(read())
        await asyncio.sleep(0.05)
        second = relays.add(PHONE, httpx.Response(200, stream=streams[1]))
        await asyncio.wait_for(reader, 1)  # ended although LMS' stream did not
        await asyncio.sleep(0.05)
        assert got == [b"a"] and streams[0].closed
        relays.done(PHONE, first)  # a late farewell of the old one does not touch the new one
        # `second` handed out data to a dead connection and never came back: closed all the same
        gen = second.chunks()
        await anext(gen)
        third = relays.add(PHONE, httpx.Response(200, stream=streams[2]))
        await asyncio.sleep(0.05)
        assert streams[1].closed and not streams[2].closed
        await gen.aclose()
        # other music: a stream from before ends, so it swallows nothing; one opened since stays
        await relays.cut(PHONE, third.opened_at - 1)
        assert not streams[2].closed
        await relays.cut(PHONE, third.opened_at + 1)
        assert streams[2].closed
    asyncio.run(run())


def test_status_of_the_app_is_corrected(client, fake_lms):
    clock = client.app.state.phone_clock
    assert client.app.state.lms.adjust_status == clock.adjust
    before = client.get(f"/api/players/{PLAYER}/status").json()["time"]
    clock._heard[PLAYER] = _Heard(base=12.0, since=0, cut_at=clock.clock())
    assert client.get(f"/api/players/{PLAYER}/status").json()["time"] == 12.0 != before
