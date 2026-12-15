"""Edge stitching for the Layout Workbench: the ground strip along the board edge, inside one area.

This is the method of the shared script `scripts/edge_strip.py` of the team boards (CE Dongle V3.4,
EVSE_20_CTRL, EVSE_20_DIO), with three changes:

1. The strip stays inside the area that the designer drew. A via row ends at the area boundary, and
   the vias of each free stretch keep an even pitch from end to end.
2. A "keep mask" area keeps the solder mask over the strip. It replaces `metal_connectors`.
3. The net is a parameter, not always GND.

It uses pcbnew for the geometry only (SHAPE_POLY_SET). It reads the board and returns the vias and
the zones. The caller writes them: tools/wb_file.py into a board file, the panel through the IPC API.
"""
import bisect
import json
import math

import wx

wx.Log.EnableLogging(False)     # pcbnew prints wx debug lines on import otherwise
import pcbnew  # noqa: E402

FM, mm = pcbnew.FromMM, pcbnew.ToMM
ERR = FM(0.005)
ROUND = pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS


# ---------------------------------------------------------------- geometry helpers
def circle(c, r, n=48):
    p = pcbnew.SHAPE_POLY_SET()
    p.NewOutline()
    for k in range(n):
        a = 2 * math.pi * k / n
        p.Append(int(c.x + r * math.cos(a)), int(c.y + r * math.sin(a)))
    return p


def grown(poly, amount):
    p = poly.CloneDropTriangulation()
    p.Inflate(FM(amount), ROUND, ERR)
    return p


def opened(poly, amount):
    """Remove every part of a polygon that is narrower than twice the amount."""
    p = poly.CloneDropTriangulation()
    p.Deflate(FM(amount), ROUND, ERR)
    p.Inflate(FM(amount), ROUND, ERR)
    return p


def closed(poly, amount):
    """Fill every gap in a polygon that is narrower than twice the amount."""
    p = poly.CloneDropTriangulation()
    p.Inflate(FM(amount), ROUND, ERR)
    p.Deflate(FM(amount), ROUND, ERR)
    return p


def chain(c):
    return [(round(mm(c.CPoint(k).x), 6), round(mm(c.CPoint(k).y), 6)) for k in range(c.PointCount())]


def pieces(poly):
    for i in range(poly.OutlineCount()):
        p = pcbnew.SHAPE_POLY_SET()
        p.AddOutline(poly.COutline(i))
        for h in range(poly.HoleCount(i)):
            p.AddHole(poly.CHole(i, h))
        yield p


def simplified(ring, tol):
    """Drop the points of a closed ring that lie within tol mm of the line through their
    neighbours (Douglas-Peucker). Only the mask zones use a tolerance. On the copper even
    0.005 mm leaves sharp tips where the strip meets other copper, which the DRC reports as slivers."""
    def dp(pts):
        keep = {0, len(pts) - 1}
        stack = [(0, len(pts) - 1)]
        while stack:
            a, e = stack.pop()
            if e - a < 2:
                continue
            (ax, ay), (bx, by) = pts[a], pts[e]
            dx, dy = bx - ax, by - ay
            n = math.hypot(dx, dy)
            best, i_best = -1.0, a
            for i in range(a + 1, e):
                x, y = pts[i]
                d = abs(dy * (x - ax) - dx * (y - ay)) / n if n else math.hypot(x - ax, y - ay)
                if d > best:
                    best, i_best = d, i
            if best > tol:
                keep.add(i_best)
                stack += [(a, i_best), (i_best, e)]
        return [pts[i] for i in sorted(keep)]
    if len(ring) < 4:
        return ring
    far = max(range(len(ring)), key=lambda k: math.dist(ring[0], ring[k]))
    out = dp(ring[:far + 1])[:-1] + dp(ring[far:] + [ring[0]])[:-1]
    return out if len(out) >= 3 else ring


def rings(p, tol=0.0):
    return [simplified(chain(p.COutline(0)), tol)] + \
        [simplified(chain(p.CHole(0, h)), tol) for h in range(p.HoleCount(0))]


def breakers(outer, s):
    """Cut rectangles across the strip, every break_pitch mm along the straight board edges.

    A ring zone around the whole board has a bounding box as large as the board, so the zone
    filler computes a clearance against every item on the board. The cuts split the strip
    into pieces that see only the items near them. KiCad needs a distinct priority for two
    zones that touch, so a piece keeps the strip priority and a cut piece takes the next one.
    Returns the exact cuts and the cuts grown along the edge by break_overlap, which join the
    copper of two pieces.
    """
    E = pcbnew.SHAPE_POLY_SET
    cut, joint = E(), E()
    half, ov, depth = s["break_len"] / 2, s["break_overlap"], s["ring_w"] + 0.5
    for k in range(outer.OutlineCount()):
        ch = outer.COutline(k)
        for i in range(ch.SegmentCount()):
            sg = ch.CSegment(i)
            ax, ay, bx, by = mm(sg.A.x), mm(sg.A.y), mm(sg.B.x), mm(sg.B.y)
            length = math.hypot(bx - ax, by - ay)
            if length < 2 * s["break_margin"] + 2 * half:
                continue
            ux, uy = (bx - ax) / length, (by - ay) / length
            nx, ny = -uy, ux
            if not outer.Contains(pcbnew.VECTOR2I(FM(ax + ux * length / 2 + nx * 0.3), FM(ay + uy * length / 2 + ny * 0.3))):
                nx, ny = -nx, -ny
            n_cuts = int((length - 2 * s["break_margin"]) // s["break_pitch"])
            if n_cuts < 1:
                continue
            first = (length - (n_cuts - 1) * s["break_pitch"]) / 2
            for c in range(n_cuts):
                d = first + c * s["break_pitch"]
                cx, cy = ax + ux * d, ay + uy * d
                for poly, h in ((cut, half), (joint, half + ov)):
                    r = E()
                    r.NewOutline()
                    for a, w in ((-h, -0.5), (h, -0.5), (h, depth), (-h, depth)):
                        r.Append(FM(cx + ux * a + nx * w), FM(cy + uy * a + ny * w))
                    poly.BooleanAdd(r)
    return cut, joint


def split(poly, cut, joint):
    """The pieces of a strip between the cuts, and the joints that bridge them."""
    a = poly.CloneDropTriangulation()
    a.BooleanSubtract(cut)
    j = poly.CloneDropTriangulation()
    j.BooleanIntersection(joint)
    return list(pieces(a)), list(pieces(j))


def rect(x0, y0, x1, y1):
    r = pcbnew.SHAPE_POLY_SET()
    r.NewOutline()
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        r.Append(int(x), int(y))
    return r


def vcut_cells(b, s):
    """The cells of the V-cut grid that hold a pad, one for each board of the panel."""
    if "vcut_layer" not in s:
        return []
    layer = getattr(pcbnew, s["vcut_layer"].replace(".", "_"))
    xs, ys = set(), set()
    for d in b.GetDrawings():
        if d.GetLayer() != layer or d.GetClass() != "PCB_SHAPE" or d.GetShape() != pcbnew.SHAPE_T_SEGMENT:
            continue
        a, e = d.GetStart(), d.GetEnd()
        if a.x == e.x:
            xs.add(a.x)
        elif a.y == e.y:
            ys.add(a.y)
    xs, ys = sorted(xs), sorted(ys)
    pads = [p.GetPosition() for f in b.GetFootprints() for p in f.Pads()]
    return [(x0, y0, x1, y1) for x0, x1 in zip(xs, xs[1:]) for y0, y1 in zip(ys, ys[1:])
            if any(x0 < p.x < x1 and y0 < p.y < y1 for p in pads)]


def outer_outlines(b, s):
    board = pcbnew.SHAPE_POLY_SET()
    b.GetBoardPolygonOutlines(board, False)
    cells = vcut_cells(b, s)
    if cells:
        boards = pcbnew.SHAPE_POLY_SET()
        for c in cells:
            q = board.CloneDropTriangulation()
            q.BooleanIntersection(rect(*c))
            boards.BooleanAdd(q)
        board = boards
    outer = pcbnew.SHAPE_POLY_SET()
    for i in range(board.OutlineCount()):
        outer.AddOutline(board.COutline(i))     # an internal cut-out gets no strip
    return board, outer, cells


# ---------------------------------------------------------------- step 2: new strip
NEAR_MM = 5.0      # an item farther than this from the area bounding box cannot change the area


def add(dst, src):
    """Append the polygons of src to dst with no union. The caller calls dst.Simplify() once."""
    for i in range(src.OutlineCount()):
        dst.AddOutline(src.COutline(i))
        for h in range(src.HoleCount(i)):
            dst.AddHole(src.CHole(i, h))


def place_vias(path, via_keep, s):
    """Fill every free stretch of the via row, end to end.

    A fixed walk along the edge loses a via at each obstacle, because the obstacle shifts
    nothing and the next position can fall short of it. Each free stretch therefore starts and
    ends at its own limit, and the pitch inside it is the set pitch, stretched or squeezed to
    fit, never below the minimum gap. A via also sits on each corner of the row, so the row
    does not drop one beside the corner.
    """
    via_keep.BuildBBoxCaches()
    # Two 0402 LEDs at a 2.0 mm pitch leave a free gap of 0.01 mm on the row, between the two
    # keep-outs of 0.5 mm. A coarser step misses that gap on some boards and keeps it on others.
    step, pitch, gap = FM(0.005), FM(s["via_pitch"]), FM(s["via_min_gap"])
    kept, grid, n_free = [], {}, 0

    def take(x, y):
        gx, gy = x // gap, y // gap
        if any(math.hypot(qx - x, qy - y) < gap
               for dx in (-1, 0, 1) for dy in (-1, 0, 1) for qx, qy in grid.get((gx + dx, gy + dy), ())):
            return
        grid.setdefault((gx, gy), []).append((x, y))
        kept.append((x, y))

    for i in range(path.OutlineCount()):
        ch = path.COutline(i)
        p = [(ch.CPoint(k).x, ch.CPoint(k).y) for k in range(ch.PointCount())]
        p.append(p[0])
        cum = [0.0]
        for k in range(len(p) - 1):
            cum.append(cum[-1] + math.hypot(p[k + 1][0] - p[k][0], p[k + 1][1] - p[k][1]))
        total = cum[-1]

        def at(d):
            d %= total
            k = bisect.bisect_right(cum, d) - 1
            k = min(k, len(p) - 2)
            q = (d - cum[k]) / ((cum[k + 1] - cum[k]) or 1)
            return int(p[k][0] + (p[k + 1][0] - p[k][0]) * q), int(p[k][1] + (p[k + 1][1] - p[k][1]) * q)

        n = int(total / step)
        free = [not via_keep.Contains(pcbnew.VECTOR2I(*at(j * step)), -1, 0, True) for j in range(n)]
        corners = row_corners(at, total)

        if all(free):
            runs = [(0.0, total)]
        elif not any(free):
            runs = []
        else:
            first = next(j for j in range(n) if not free[j])     # start the walk inside an obstacle
            runs, begin = [], None
            for jj in range(n + 1):
                j = (first + jj) % n
                if free[j] and begin is None:
                    begin = first + jj
                elif not free[j] and begin is not None:
                    runs.append((begin * step, (first + jj - 1) * step))
                    begin = None

        for lo, hi in runs:
            n_free += 1
            length = hi - lo
            if length < gap:
                take(*at((lo + hi) / 2))
                continue
            inside = [c + m * total for c in corners for m in (0, 1)
                      if lo + gap <= c + m * total <= hi - gap]
            anchors = [lo] + sorted(inside) + [hi]
            for d in anchors:
                take(*at(d))
            for a0, a1 in zip(anchors, anchors[1:]):
                parts = max(round((a1 - a0) / pitch), 1)
                if parts > 1 and (a1 - a0) / parts < gap:
                    parts -= 1
                for j in range(1, parts):
                    take(*at(a0 + (a1 - a0) * j / parts))
    return kept, n_free


def row_corners(at, total):
    """Return the distance along the row of each corner: 30 degrees or more within 0.6 mm."""
    arm, inc = FM(0.3), FM(0.05)
    turn = []
    for j in range(int(total / inc)):
        d = j * inc
        ax, ay = at(d - arm)
        mx, my = at(d)
        bx, by = at(d + arm)
        v0, v1 = (mx - ax, my - ay), (bx - mx, by - my)
        turn.append(abs(math.degrees(math.atan2(v0[0] * v1[1] - v0[1] * v1[0], v0[0] * v1[0] + v0[1] * v1[1]))))
    corners, n = [], len(turn)
    j = 0
    while j < n:
        if turn[j] < 30:
            j += 1
            continue
        e = j
        while e + 1 < n and turn[e + 1] >= 30:
            e += 1
        corners.append(max(range(j, e + 1), key=lambda k: turn[k]) * inc)
        j = e + 1
    return corners


def compute_strip(b, s, area=None, keep_mask=()):
    """Return the vias, the zones and the count of free stretches of one edge area.

    s holds the parameters (the keys of edge_strip.json). area is a SHAPE_POLY_SET, or None for
    the whole board edge. keep_mask is a list of SHAPE_POLY_SET where the mask stays closed.
    """
    net = s.get("net", "GND")
    gnd = b.FindNet(net).GetNetCode()
    _, outer, cells = outer_outlines(b, s)

    def band(width):
        inner = outer.CloneDropTriangulation()
        inner.Deflate(FM(width), ROUND, ERR)
        out = outer.CloneDropTriangulation()
        out.BooleanSubtract(inner)
        return out

    via_r = s["via_d"] / 2
    m_via_cu, m_via_hole, m_via_court = 0.2 + via_r + 0.05, 0.3 + via_r + 0.05, via_r + 0.05
    sides = {"F": (pcbnew.F_Cu, pcbnew.F_CrtYd, pcbnew.F_SilkS), "B": (pcbnew.B_Cu, pcbnew.B_CrtYd, pcbnew.B_SilkS)}
    E = pcbnew.SHAPE_POLY_SET
    court, metal, mask_keep, cu_keep = ({k: E() for k in sides} for _ in range(4))
    via_keep = E()

    # Speed: collect the keep-outs without a boolean per item, and union each set once below.
    # Items far from the area cannot change what the area draws, so they are skipped.
    lim = None
    if area is not None:
        lim = area.BBox()
        lim.Inflate(FM(NEAR_MM))

    def near(item):
        return lim is None or lim.Intersects(item.GetBoundingBox())

    court_skip = set(filter(None, s.get("court_skip", "").split(",")))
    for fp in b.GetFootprints():
        if not near(fp):
            continue
        ref = fp.GetReference()
        for k, (cu, cy_l, _) in sides.items():
            cy = fp.GetCourtyard(cy_l)
            if not cy.OutlineCount():
                continue
            if not ref.startswith(tuple(s.get("connector_prefixes", ["J"]))):
                add(court[k], grown(cy, 0.25))
                if ref not in court_skip:       # court_skip: vias may stand under this part
                    add(via_keep, grown(cy, s["via_to_courtyard"]))
            elif ref in s.get("metal_connectors", ()):
                add(metal[k], cy)
            if ref in s.get("mask_covered_connectors", []):
                for side in sides:
                    add(mask_keep[side], cy)
        for pad in fp.Pads():
            for k, (cu, _, _) in sides.items():
                if pad.IsOnLayer(cu):
                    pad.TransformShapeToPolygon(mask_keep[k], cu, FM(0.5), ERR, pcbnew.ERROR_OUTSIDE)
                    pad.TransformShapeToPolygon(via_keep, cu, FM(m_via_cu), ERR, pcbnew.ERROR_OUTSIDE)
            if pad.HasHole():
                r = max(pad.GetDrillSize().x, pad.GetDrillSize().y) / 2
                for k in sides:
                    add(mask_keep[k], circle(pad.GetPosition(), r + FM(0.5)))
                add(via_keep, circle(pad.GetPosition(), r + FM(m_via_hole)))

    for t in b.GetTracks():
        if not near(t):
            continue
        if t.GetClass() == "PCB_VIA":
            c = circle(t.GetPosition(), max(t.GetDrillValue(), t.GetWidth(pcbnew.F_Cu)) / 2 + FM(0.6))
            for k in sides:
                add(mask_keep[k], c)
            add(via_keep, c)
            continue
        if t.GetNetCode() == gnd:
            continue
        t.TransformShapeToPolygon(via_keep, t.GetLayer(), FM(m_via_cu), ERR, pcbnew.ERROR_OUTSIDE)
        for k, (cu, _, _) in sides.items():
            if t.GetLayer() == cu:
                t.TransformShapeToPolygon(mask_keep[k], cu, FM(0.3), ERR, pcbnew.ERROR_OUTSIDE)

    for z in b.Zones():
        if not near(z):
            continue
        if z.GetIsRuleArea():
            if z.GetDoNotAllowVias() or z.GetDoNotAllowZoneFills():
                for k in sides:
                    add(cu_keep[k], z.Outline())
                    add(mask_keep[k], z.Outline())
                add(via_keep, grown(z.Outline(), m_via_court))
            continue
        if z.GetNetCode() == gnd:
            continue
        for k, (cu, _, _) in sides.items():
            if z.IsOnLayer(cu):
                add(cu_keep[k], grown(z.Outline(), 0.3))
                add(via_keep, grown(z.Outline(), m_via_cu))

    items = list(b.GetDrawings())
    for fp in b.GetFootprints():
        if not near(fp):
            continue
        items += list(fp.GraphicalItems()) + [fp.Reference(), fp.Value()]
    if s.get("silk", "keep") == "ignore":
        items = []          # the designer lets the mask opening run under the silkscreen
    for it in items:
        if not near(it):
            continue
        for k, (_, _, silk) in sides.items():
            if it.GetLayer() == silk and (not hasattr(it, "IsVisible") or it.IsVisible()):
                it.TransformShapeToPolygon(mask_keep[k], silk, FM(0.2), ERR, pcbnew.ERROR_OUTSIDE)

    for km in keep_mask:
        for k in sides:
            add(metal[k], km)
    if area is not None:
        # Outside the area is an obstacle, so each free stretch ends at the area boundary.
        box = b.GetBoardEdgesBoundingBox()
        outside = rect(box.GetLeft() - FM(10), box.GetTop() - FM(10), box.GetRight() + FM(10), box.GetBottom() + FM(10))
        outside.BooleanSubtract(area)
        add(via_keep, outside)

    for poly in [via_keep] + [d[k] for d in (court, metal, mask_keep, cu_keep) for k in sides]:
        poly.Simplify()

    # vias along the edge
    path = outer.CloneDropTriangulation()
    path.Deflate(FM(s["via_offset"]), ROUND, ERR)
    if cells:
        d = FM(s["vcut_via_offset"])
        inset = pcbnew.SHAPE_POLY_SET()
        for x0, y0, x1, y1 in cells:
            inset.BooleanAdd(rect(x0 + d, y0 + d, x1 - d, y1 - d))
        path.BooleanIntersection(inset)
    kept, n_free = place_vias(path, via_keep, s)

    def holds_via(p):
        return any(p.Contains(pcbnew.VECTOR2I(x, y)) for x, y in kept)

    # The copper is a plain band on every copper layer, with no cut-out. The zone filler keeps
    # its own clearance to the board edge, to every pad, track, via and zone of another net, and
    # it drops an island that no via reaches. The
    # outer side lies 0.1 mm outside the board edge, so a simplified outline never cuts into it.
    copper = [b.GetLayerName(l) for l in b.GetEnabledLayers().CuStack()]
    zones = []
    cut, joint = breakers(outer, s)
    tol = s.get("simplify_tol_copper", 0.0)
    cu_zone = outer.CloneDropTriangulation()
    cu_zone.Inflate(FM(0.1), pcbnew.CORNER_STRATEGY_CHAMFER_ALL_CORNERS, ERR)
    if cells:                                   # stop exactly at a V-cut line
        grid = E()
        for c in cells:
            grid.BooleanAdd(rect(*c))
        cu_zone.BooleanIntersection(grid)
    hole = outer.CloneDropTriangulation()
    hole.Deflate(FM(s["ring_w"]), ROUND, ERR)
    cu_zone.BooleanSubtract(hole)
    if area is not None:
        cu_zone.BooleanIntersection(area)
    for z in b.Zones():          # a rule area that forbids pours; KEEPOUT_VCUT lets GND reach the line
        if z.GetIsRuleArea() and z.GetDoNotAllowZoneFills():
            cu_zone.BooleanSubtract(z.Outline())
    body, joints = split(cu_zone, cut, joint)
    for p in body:
        zones.append(("EDGE_GND", net, copper, s["priority"], rings(p, tol)))
    for p in joints:
        zones.append(("EDGE_GND", net, copper, s["priority"] + 1, rings(p, tol)))
    for k, (cu, _, _) in sides.items():
        # The mask opening still needs its cut-outs, because no tool clears a mask zone around
        # a pad, a track or a part. Judge each stretch by the copper it can really get: the filler
        # stays 0.2 mm from the edge and drops a neck under min_thickness.
        cu_band = band(s["ring_w"])
        for keep in (court[k], cu_keep[k], band(s["edge_clearance"])):
            cu_band.BooleanSubtract(keep)
        if area is not None:
            cu_band.BooleanIntersection(area)
        cu_band = opened(cu_band, s["min_thickness"] / 2)
        cu_kept = E()
        for p in pieces(cu_band):
            if holds_via(p):
                cu_kept.BooleanAdd(p)
        m = band(s["mask_w"])
        if area is not None:
            m.BooleanIntersection(area)
        for keep in (court[k], metal[k], mask_keep[k], cu_keep[k]):
            m.BooleanSubtract(keep)
        m = opened(m, s["mask_min_width"] / 2)
        for p in pieces(m):
            over = p.CloneDropTriangulation()
            over.BooleanIntersection(cu_kept)       # no opening over bare laminate
            if over.Area() >= FM(0.3) * FM(0.3):
                zones.append(("EDGE_MASK", None, [k + ".Mask"], 0, rings(p, s.get("simplify_tol_mask", 0.02))))
    vias = [(mm(x), mm(y)) for x, y in kept]
    return vias, zones, n_free
