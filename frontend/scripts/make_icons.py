"""Render the app icon (the o of the wordmark as a volume knob) without extra dependencies.

    python frontend/scripts/make_icons.py

Writes icon.svg, the PNGs and favicon.ico into public/. The Android app draws the same knob in
android/app/src/main/res/drawable/ic_logo.xml.
"""

import math
import struct
import zlib
from pathlib import Path

BLACK = (0x00, 0x00, 0x00)
WHITE = (0xFF, 0xFF, 0xFF)

# in units of the icon's edge length; the proportions come from the lettering:
# knob 570, line as thick as the stem of the i (115.7), 40 % of the diameter long
R = 0.2206
HALF_LINE = R * 115.7 / 570
LINE_END = 0.5 - R + 0.4 * 2 * R
CORNER = 0.18

OUT = Path(__file__).resolve().parent.parent / "public"


def svg() -> str:
    s = 2000
    r, h = R * s, HALF_LINE * s
    top = s / 2 - math.sqrt(r * r - h * h)
    a, b = s / 2 + h, s / 2 - h
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {s} {s}">'
        f'<rect width="{s}" height="{s}" rx="{CORNER * s:.0f}" fill="#000"/>'
        f'<path fill="#fff" d="M{a:.1f} {top:.1f}A{r:.1f} {r:.1f} 0 1 1 {b:.1f} {top:.1f}V{LINE_END * s:.1f}H{a:.1f}Z"/></svg>\n'
    )


def knob(x: float, y: float) -> bool:
    return math.hypot(x - 0.5, y - 0.5) <= R and not (abs(x - 0.5) < HALF_LINE and y < LINE_END)


def inside(x: float, y: float) -> bool:
    qx = max(abs(x - 0.5) - (0.5 - CORNER), 0)
    qy = max(abs(y - 0.5) - (0.5 - CORNER), 0)
    return math.hypot(qx, qy) <= CORNER


def render(size: int, full: bool = False) -> bytes:
    """full: colour up to the edges, for systems that cut the shape themselves"""
    ss = 8 if size <= 64 else 4  # supersampling for smooth edges
    n = ss * ss
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            white = alpha = 0
            for sy in range(ss):
                for sx in range(ss):
                    px, py = (x + (sx + 0.5) / ss) / size, (y + (sy + 0.5) / ss) / size
                    alpha += full or inside(px, py)
                    white += knob(px, py)
            row += bytes(round(b + (w - b) * white / n) for b, w in zip(BLACK, WHITE))
            row.append(round(255 * alpha / n))
        rows.append(bytes(row))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b"")


def ico(sizes: list[int]) -> bytes:
    images = [render(s) for s in sizes]
    offset = 6 + 16 * len(sizes)
    head = struct.pack("<HHH", 0, 1, len(sizes))
    for size, data in zip(sizes, images):
        head += struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return head + b"".join(images)


if __name__ == "__main__":
    (OUT / "icon.svg").write_text(svg(), encoding="utf-8")
    (OUT / "favicon.ico").write_bytes(ico([16, 32, 48]))
    for name, size, full in [
        ("icon-192.png", 192, False),
        ("icon-512.png", 512, False),
        ("icon-maskable-512.png", 512, True),
        ("apple-touch-icon.png", 180, True),
    ]:
        (OUT / name).write_bytes(render(size, full))
        print("wrote", name)
