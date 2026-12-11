"""Draw the Gloss toolbar icons (24 and 48 px, light and dark themes) and the
64 px package icon that the Plugin and Content Manager lists.

    python3 tools/make_icons.py

The icon shows two parallel tracks with a 45 degree bend and a via.
"""
import math
import os
import struct
import zlib

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def png(path, w, h, px):
    raw = b"".join(b"\x00" + bytes(px[y * w * 4:(y + 1) * w * 4]) for y in range(h))

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(data)


def dseg(px, py, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def draw(size, track, via):
    s = size / 24.0
    paths = [[(3, 8), (10, 8), (16, 14), (21, 14)], [(3, 13), (8, 13), (14, 19), (21, 19)]]
    paths = [[(x * s, y * s) for x, y in p] for p in paths]
    hw = 1.25 * s
    vc, vr, vh = (19 * s, 6 * s), 3.2 * s, 1.4 * s
    px = []
    for y in range(size):
        for x in range(size):
            acc = [0.0, 0.0, 0.0, 0.0]
            for sy in range(4):
                for sx in range(4):
                    fx, fy = x + (sx + 0.5) / 4, y + (sy + 0.5) / 4
                    col = None
                    if any(dseg(fx, fy, p[i], p[i + 1]) <= hw for p in paths for i in range(len(p) - 1)):
                        col = track
                    d = math.hypot(fx - vc[0], fy - vc[1])
                    if d <= vr:
                        col = via if d > vh else None
                    if col:
                        for i in range(3):
                            acc[i] += col[i]
                        acc[3] += 255
            n = acc[3] / 255 if acc[3] else 1
            px += [int(acc[0] / n), int(acc[1] / n), int(acc[2] / n), int(acc[3] / 16)]
    return px


png(os.path.join(OUT, "icon-pcm.png"), 64, 64, draw(64, (200, 52, 52), (60, 60, 60)))  # PCM list icon

for theme, track, via in (("light", (200, 52, 52), (60, 60, 60)), ("dark", (235, 90, 90), (220, 220, 220))):
    for size in (24, 48):
        png(os.path.join(OUT, f"icon-{theme}-{size}.png"), size, size, draw(size, track, via))
