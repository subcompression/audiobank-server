"""Render the PWA PNG icons (same motif as public/icon.svg) without extra dependencies.

    python frontend/scripts/make_icons.py
"""

import math
import struct
import zlib
from pathlib import Path

BG = (0x0F, 0x0E, 0x0C)
DISC = (0x1C, 0x19, 0x15)
GROOVE = (0x2C, 0x27, 0x21)
BRASS = (0xC9, 0xA2, 0x5B)

OUT = Path(__file__).resolve().parent.parent / "public"


def shade(size: int, x: float, y: float, maskable: bool) -> tuple[int, int, int, int]:
    s = size / 512
    cx = cy = 256
    px, py = x / s, y / s
    # icon is drawn on a 512 grid; maskable variant shrinks the motif into the safe zone
    k = 0.78 if maskable else 1.0
    r = math.hypot(px - cx, py - cy) / k
    if not maskable:
        # rounded square background with transparent corners
        rr = 112
        qx = max(abs(px - cx) - (256 - rr), 0)
        qy = max(abs(py - cy) - (256 - rr), 0)
        if math.hypot(qx, qy) > rr:
            return (0, 0, 0, 0)
    if r <= 9:
        return (*BG, 255)
    if r <= 46:
        return (*BRASS, 255)
    if abs(r - 96) <= 2 or abs(r - 128) <= 2:
        return (*GROOVE, 255)
    if abs(r - 168) <= 5:
        return (*BRASS, 255)
    if r < 168:
        return (*DISC, 255)
    return (*BG, 255)


def render(size: int, maskable: bool = False) -> bytes:
    ss = 3  # supersampling for smooth edges
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            r_sum = g_sum = b_sum = a_sum = 0
            for sy in range(ss):
                for sx in range(ss):
                    r, g, b, a = shade(size, x + (sx + 0.5) / ss, y + (sy + 0.5) / ss, maskable)
                    r_sum += r * a
                    g_sum += g * a
                    b_sum += b * a
                    a_sum += a
            if a_sum:
                row += bytes((r_sum // a_sum, g_sum // a_sum, b_sum // a_sum, a_sum // (ss * ss)))
            else:
                row += b"\0\0\0\0"
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


if __name__ == "__main__":
    for name, size, maskable in [
        ("icon-192.png", 192, False),
        ("icon-512.png", 512, False),
        ("icon-maskable-512.png", 512, True),
        ("apple-touch-icon.png", 180, True),
    ]:
        (OUT / name).write_bytes(render(size, maskable))
        print("wrote", name)
