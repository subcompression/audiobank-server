"""Phone stream pacing: LMS sends minutes ahead; the relay keeps to real time + a short lead."""

from __future__ import annotations

import asyncio

from app.services.stream_pacer import Mp3Clock, frame_info, paced

# MPEG-1 Layer III, 320 kbit/s, 44.1 kHz, no padding: 1044 bytes, 1152 samples (26.1 ms)
HEADER = bytes([0xFF, 0xFB, 0xE0, 0x00])
FRAME = HEADER + b"\x00" * 1040
FRAME_S = 1152 / 44100


def test_frame_header():
    assert frame_info(HEADER) == (1044, FRAME_S)
    assert frame_info(bytes([0xFF, 0xFB, 0xE2, 0x00]))[0] == 1045  # padding byte
    assert frame_info(b"ID3\x04") is None


def test_clock_counts_frames_across_chunks_and_skips_junk():
    clock = Mp3Clock()
    data = b"junk" + FRAME * 3
    assert clock.feed(data[:1500]) == FRAME_S  # one whole frame, the second is cut
    assert abs(clock.feed(data[1500:]) - 2 * FRAME_S) < 1e-9


def test_paced_keeps_to_real_time_plus_lead():
    now = [0.0]
    slept: list[float] = []

    async def sleep(s):
        slept.append(s)
        now[0] += s

    async def source():
        for _ in range(400):  # ~10.4 s of audio, delivered instantly
            yield FRAME

    async def run():
        return [c async for c in paced(source(), lead_s=3.0, clock=lambda: now[0], sleep=sleep)]

    out = asyncio.run(run())
    assert len(out) == 400
    # without waiting the relay would be 10.4 s ahead; it waited all but the 3 s lead
    assert abs(sum(slept) - (400 - 1) * FRAME_S + 3.0) < 0.05

def test_a_gap_in_the_network_is_reported_only_when_the_music_ran_out():
    now, reports, lead = [0.0], [], [10.0]

    async def sleep(s):
        now[0] += s

    async def source():
        for i in range(1500):  # ~39 s
            if i in (800, 1200):
                now[0] += 8 if i == 800 else 15  # the first gap is covered by the 10 s in stock
            yield FRAME

    async def run():
        async for _ in paced(source(), lambda: lead[0], clock=lambda: now[0], sleep=sleep,
                             passed_on=lambda until, stalled: reports.append((until, stalled))):
            pass

    asyncio.run(run())
    stalls = [s for _, s in reports if s > 0.1]
    assert len(stalls) == 1 and 4.5 < stalls[0] < 5.5
    assert abs(reports[-1][0] - (1500 * FRAME_S + stalls[0])) < 0.1
