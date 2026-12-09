"""Plane geometry for Gloss. Units are KiCad nanometres. No KiCad import.

Octilinear lines: every track segment at a multiple of 45 degrees lies on a line
of one of four kinds. The y axis points down, as in KiCad.

    kind 0  horizontal   y = c
    kind 1  diagonal     y = x + c     (dx == dy)
    kind 2  vertical     x = c
    kind 3  diagonal     y = -x + c    (dx == -dy)
"""
from __future__ import annotations

import math
from typing import List, Optional, Sequence, Tuple

Pt = Tuple[float, float]

ANGLE_TOL = math.radians(0.1)   # a segment this close to 45 degrees counts as octilinear


def sub(a: Pt, b: Pt) -> Pt:
    return (a[0] - b[0], a[1] - b[1])


def dist(a: Pt, b: Pt) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def kind_of(a: Pt, b: Pt) -> Optional[int]:
    """The octilinear kind of segment a-b, or None."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dx == 0 and dy == 0:
        return None
    ang = math.atan2(dy, dx) % math.pi            # 0 .. pi
    k = int(round(ang / (math.pi / 4))) % 4       # 0, 45, 90, 135 degrees
    if abs(ang - round(ang / (math.pi / 4)) * (math.pi / 4)) > ANGLE_TOL:
        return None
    return k


def offset(k: int, p: Pt) -> float:
    x, y = p
    if k == 0:
        return y
    if k == 1:
        return y - x
    if k == 2:
        return x
    return y + x


def normal_scale(k: int) -> float:
    """Perpendicular distance per unit of offset c."""
    return 1.0 if k in (0, 2) else 1.0 / math.sqrt(2.0)


def unit(k: int) -> Pt:
    s = 1.0 / math.sqrt(2.0)
    return [(1.0, 0.0), (s, s), (0.0, 1.0), (s, -s)][k]


def normal(k: int) -> Pt:
    """Unit normal that points to increasing c."""
    s = 1.0 / math.sqrt(2.0)
    return [(0.0, 1.0), (-s, s), (1.0, 0.0), (s, s)][k]


def intersect(k1: int, c1: float, k2: int, c2: float) -> Optional[Pt]:
    if k1 == k2:
        return None
    lines = {k1: c1, k2: c2}
    if 0 in lines and 2 in lines:
        return (lines[2], lines[0])
    if 0 in lines and 1 in lines:
        y = lines[0]
        return (y - lines[1], y)
    if 0 in lines and 3 in lines:
        y = lines[0]
        return (lines[3] - y, y)
    if 2 in lines and 1 in lines:
        x = lines[2]
        return (x, x + lines[1])
    if 2 in lines and 3 in lines:
        x = lines[2]
        return (x, -x + lines[3])
    # 1 and 3: y = x + a, y = -x + b
    a, b = lines[1], lines[3]
    x = (b - a) / 2.0
    return (x, x + a)


def octo(a: Pt, b: Pt, straight_first: bool) -> List[Pt]:
    """Points of an octilinear path from a to b: one segment, or a straight and a diagonal."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    adx, ady = abs(dx), abs(dy)
    if adx < 1 or ady < 1 or abs(adx - ady) < 1:
        return [a, b]
    d = min(adx, ady)
    sx = 1 if dx > 0 else -1
    sy = 1 if dy > 0 else -1
    if straight_first:
        if adx > ady:
            m = (a[0] + sx * (adx - d), a[1])
        else:
            m = (a[0], a[1] + sy * (ady - d))
    else:
        m = (a[0] + sx * d, a[1] + sy * d)
    return [a, m, b]


def path_len(pts: Sequence[Pt]) -> float:
    return sum(dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def dist_pt_seg(p: Pt, a: Pt, b: Pt) -> float:
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    l2 = dx * dx + dy * dy
    if l2 == 0:
        return math.hypot(p[0] - ax, p[1] - ay)
    t = ((p[0] - ax) * dx + (p[1] - ay) * dy) / l2
    t = 0.0 if t < 0 else 1.0 if t > 1 else t
    return math.hypot(p[0] - ax - t * dx, p[1] - ay - t * dy)


def _orient(a: Pt, b: Pt, c: Pt) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def segs_cross(a: Pt, b: Pt, c: Pt, d: Pt) -> bool:
    o1, o2 = _orient(a, b, c), _orient(a, b, d)
    o3, o4 = _orient(c, d, a), _orient(c, d, b)
    if ((o1 > 0 > o2) or (o1 < 0 < o2)) and ((o3 > 0 > o4) or (o3 < 0 < o4)):
        return True
    return False


def dist_seg_seg(a: Pt, b: Pt, c: Pt, d: Pt) -> float:
    if segs_cross(a, b, c, d):
        return 0.0
    return min(dist_pt_seg(a, c, d), dist_pt_seg(b, c, d),
               dist_pt_seg(c, a, b), dist_pt_seg(d, a, b))


def point_in_poly(p: Pt, poly: Sequence[Pt]) -> bool:
    x, y = p
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y):
            xc = xi + (y - yi) * (xj - xi) / (yj - yi)
            if x < xc:
                inside = not inside
        j = i
    return inside


def dist_seg_poly(a: Pt, b: Pt, poly: Sequence[Pt]) -> float:
    """0 when the segment touches or enters the polygon."""
    if point_in_poly(a, poly) or point_in_poly(b, poly):
        return 0.0
    best = math.inf
    n = len(poly)
    for i in range(n):
        c, d = poly[i], poly[(i + 1) % n]
        v = dist_seg_seg(a, b, c, d)
        if v < best:
            best = v
            if best == 0:
                return 0.0
    return best


def dist_pt_poly(p: Pt, poly: Sequence[Pt]) -> float:
    if point_in_poly(p, poly):
        return 0.0
    n = len(poly)
    return min(dist_pt_seg(p, poly[i], poly[(i + 1) % n]) for i in range(n))


def bbox_pts(pts: Sequence[Pt]) -> Tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def snap(v: float, grid: float) -> float:
    return round(v / grid) * grid


def on_grid(v: float, grid: float, tol: float = 1.0) -> bool:
    return abs(v - snap(v, grid)) <= tol
