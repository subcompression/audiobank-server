"""Real-time pacing for LMS' HTTP player stream (this device as a zone).

LMS sends an HTTP player its audio as fast as the client reads – minutes of music within seconds –
and advances its playlist accordingly. The phone's <audio> element buffers all of it, so pause,
skip or a new album reach the ear only after that buffer has played: the "extreme latency".

Relaying at real time plus a small lead keeps LMS (and what the app shows) within a few seconds
of what is heard. Audio duration is read from the MP3 frame headers; if the stream is no MP3,
bytes are paced as 320 kbit/s.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable

LEAD_S = 3.0  # how far the relay may run ahead of real time (the phone's buffer); within a track more, see PhoneClock.lead
FALLBACK_BYTES_PER_S = 40_000  # 320 kbit/s

_BITRATES = {  # kbit/s, Layer III
    1: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
    2: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
}
_RATES = {1: [44100, 48000, 32000], 2: [22050, 24000, 16000], 25: [11025, 12000, 8000]}


def frame_info(header: bytes) -> tuple[int, float] | None:
    """(frame length in bytes, seconds) of an MPEG audio Layer III frame header, else None."""
    if len(header) < 4 or header[0] != 0xFF or header[1] & 0xE0 != 0xE0:
        return None
    version_bits = (header[1] >> 3) & 0b11
    layer_bits = (header[1] >> 1) & 0b11
    if version_bits == 0b01 or layer_bits != 0b01:  # reserved version / not Layer III
        return None
    version = {0b11: 1, 0b10: 2, 0b00: 25}[version_bits]
    bitrate_idx, rate_idx = header[2] >> 4, (header[2] >> 2) & 0b11
    if bitrate_idx in (0, 15) or rate_idx == 3:
        return None
    bitrate = _BITRATES[1 if version == 1 else 2][bitrate_idx] * 1000
    rate = _RATES[version][rate_idx]
    padding = (header[2] >> 1) & 1
    samples = 1152 if version == 1 else 576
    length = (samples // 8) * bitrate // rate + padding
    return length, samples / rate


class Mp3Clock:
    """Feeds stream bytes, returns the seconds of audio they complete."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._unparsed = 0  # bytes skipped without finding frames (not MP3?)

    def feed(self, data: bytes) -> float:
        self._buf += data
        seconds, pos, buf = 0.0, 0, self._buf
        while pos + 4 <= len(buf):
            info = frame_info(bytes(buf[pos:pos + 4]))
            if info is None:
                pos += 1
                self._unparsed += 1
                continue
            length, duration = info
            if pos + length > len(buf):
                break
            seconds += duration
            pos += length
            self._unparsed = 0
        del buf[:pos]
        if self._unparsed > 64_000:  # no MP3 in sight: pace by bytes
            seconds += self._unparsed / FALLBACK_BYTES_PER_S
            self._unparsed = 0
            del buf[:]
        return seconds


async def paced(chunks: AsyncIterator[bytes], lead_s: float | Callable[[], float] = LEAD_S, clock=time.monotonic,
                sleep=asyncio.sleep, passed_on: Callable[[float, float], None] | None = None) -> AsyncIterator[bytes]:
    """Yield `chunks` no faster than real time + `lead_s`, which may change on the way. After a gap (pause in
    LMS, no network) the lead is allowed to refill, but never more than `lead_s`.
    `passed_on(until, stalled)`: the device has music until then, and has just been without for `stalled` seconds."""
    mp3 = Mp3Clock()
    sent = 0.0  # seconds of audio passed on
    start: float | None = None
    async for chunk in chunks:
        now = clock()
        if start is None:
            start = now
        stalled = max(0.0, now - start - sent)  # it ran dry: what it hears is late by that much from now on
        start += stalled
        lead = lead_s() if callable(lead_s) else lead_s
        ahead = sent - (now - start)
        if ahead > lead:
            await sleep(ahead - lead)
        yield chunk
        sent += mp3.feed(chunk)
        if passed_on:
            passed_on(start + sent, stalled)
