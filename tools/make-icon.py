#!/usr/bin/env python3
"""Draw the integration's brand icon with the standard library only.

The icon is original artwork made for this project: a house (the home this
integration lives in) whose front holds a short queue of print jobs, the top
one highlighted as the next to go, with an arrow showing the queue flowing on.
It reproduces no vendor's logo. Running this script regenerates both sizes
byte-for-byte, so the artwork's origin is the code in this repository.

    python3 tools/make-icon.py
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

BRAND = Path(__file__).resolve().parent.parent / "custom_components" / "flowq" / "brand"

BG = (22, 82, 128)
HOUSE = (255, 255, 255)
ACCENT = (255, 176, 64)
SAMPLES = 4  # per axis: 16 samples per pixel for smooth edges

# Everything is drawn on a 256-unit canvas and scaled.
HOUSE_OUTLINE = [
    (128, 34),
    (226, 120),
    (200, 120),
    (200, 216),
    (56, 216),
    (56, 120),
    (30, 120),
]
# (x0, y0, x1, y1): queue bars cut out of the house front, longest first.
BARS = [
    (76, 132, 164, 152),
    (76, 162, 148, 182),
    (76, 192, 132, 210),
]
# A small arrow after the top bar: the queue flows on.
ARROW = [(170, 128), (186, 142), (170, 156)]


def _in_polygon(x: float, y: float, points: list[tuple[float, float]]) -> bool:
    inside = False
    j = len(points) - 1
    for i, (xi, yi) in enumerate(points):
        xj, yj = points[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _in_rounded(x: float, y: float, x0: float, y0: float, x1: float, y1: float, r: float) -> bool:
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def _colour_at(x: float, y: float) -> tuple[int, int, int, int]:
    """Colour of one sample point on the 256-unit canvas."""
    if not _in_rounded(x, y, 0, 0, 256, 256, 48):
        return (0, 0, 0, 0)
    if _in_polygon(x, y, ARROW):
        return (*ACCENT, 255)
    if _in_polygon(x, y, HOUSE_OUTLINE):
        for n, (x0, y0, x1, y1) in enumerate(BARS):
            if _in_rounded(x, y, x0, y0, x1, y1, (y1 - y0) / 2):
                return (*(ACCENT if n == 0 else BG), 255)
        return (*HOUSE, 255)
    return (*BG, 255)


def render(size: int) -> bytes:
    unit = 256 / size
    step = 1 / SAMPLES
    rows = []
    for py in range(size):
        row = bytearray([0])  # filter type 0
        for px in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(SAMPLES):
                for sx in range(SAMPLES):
                    x = (px + (sx + 0.5) * step) * unit
                    y = (py + (sy + 0.5) * step) * unit
                    r, g, b, a = _colour_at(x, y)
                    # Premultiplied, so transparent samples add no colour.
                    acc[0] += r * a
                    acc[1] += g * a
                    acc[2] += b * a
                    acc[3] += a
            alpha = acc[3]
            if alpha == 0:
                row.extend((0, 0, 0, 0))
            else:
                row.extend(
                    (
                        round(acc[0] / alpha),
                        round(acc[1] / alpha),
                        round(acc[2] / alpha),
                        round(alpha / SAMPLES**2),
                    )
                )
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


def main() -> None:
    BRAND.mkdir(parents=True, exist_ok=True)
    (BRAND / "icon.png").write_bytes(render(256))
    (BRAND / "icon@2x.png").write_bytes(render(512))


if __name__ == "__main__":
    main()
