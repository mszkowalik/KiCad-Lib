"""Simplify the outline of a Workbench area or zone, so KiCad fills it fast.

This module has no KiCad import, so wb_pour runs in KiCad's own Python and in the plugin's.
"""

SIMPLIFY_MM = 0.3       # the area outline leaves the exact band by no more than this
GRID_MM = 0.05          # the area corners sit on this grid


def simplify_ring(ring, tol: float = SIMPLIFY_MM, grid: float = GRID_MM) -> list:
    """Drop the points of a closed ring that move it by less than tol, then snap to the grid.

    An arc of radius r then takes segments of about sqrt(8 r tol): 2 to 5 mm on a board corner.
    """
    pts = [tuple(p) for p in ring]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    if len(pts) < 4:
        return [(round(x / grid) * grid, round(y / grid) * grid) for x, y in pts]
    # Split the ring at the point farthest from the first point, and simplify the two halves.
    far = max(range(len(pts)), key=lambda i: (pts[i][0] - pts[0][0]) ** 2 + (pts[i][1] - pts[0][1]) ** 2)
    a = _dp(pts[:far + 1], tol)
    b = _dp(pts[far:] + [pts[0]], tol)
    out = a[:-1] + b[:-1]
    snapped = []
    for x, y in out:
        q = (round(round(x / grid) * grid, 4), round(round(y / grid) * grid, 4))
        if not snapped or q != snapped[-1]:
            snapped.append(q)
    if len(snapped) > 1 and snapped[0] == snapped[-1]:
        snapped.pop()
    return snapped


def _dp(pts, tol):
    """Douglas-Peucker on an open polyline."""
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        (x1, y1), (x2, y2) = pts[i], pts[j]
        dx, dy = x2 - x1, y2 - y1
        n = (dx * dx + dy * dy) ** 0.5
        best, k = -1.0, -1
        for m in range(i + 1, j):
            x, y = pts[m]
            d = abs(dy * (x - x1) - dx * (y - y1)) / n if n else ((x - x1) ** 2 + (y - y1) ** 2) ** 0.5
            if d > best:
                best, k = d, m
        if best > tol:
            keep[k] = True
            stack += [(i, k), (k, j)]
    return [p for p, f in zip(pts, keep) if f]
