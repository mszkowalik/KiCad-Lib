"""Controlled-impedance line for the Layout Workbench: the copper and its surroundings from guides.

The designer routes a thin guide track for each connection of the net class. The generator draws,
for every guide inside the area:

With copper=tracks the designer routes the line as plain tracks of width w, and the generator
draws items 2 to 4 only. KiCad can then tune the length and shove the line with its router.

1. The line copper (copper=zones only): one zone of width w per chain of guides, with mitred or
   round bends. At a pad it ends flat where the whole width still lies in the pad, or at the pad
   edge for a narrower pad. It always reaches into the pad, from the pad centre to the pad edge,
   as wide as the line or the pad, whichever is narrower. A pad
   narrower than neck_pad across the guide gets a neck: the zone is as wide as the pad inside the
   pad, then widens like a teardrop to w at the first bend of the guide at least neck_len from the
   pad edge.
2. The solder mask opening over the line and its coplanar gaps, kept pad_keep from every pad.
3. The cut-out on the copper layers between the line layer and its reference: a rule area that
   keeps pours and tracks out.
4. The via fence on both sides of a coplanar line, fence_dist from the edge of the gap.

The coplanar ground itself is the pour of the board. The clearance of the net class, which the
panel sets to gap, makes the zone filler keep the gap.

It uses pcbnew for the geometry only. The panel writes the result through the IPC API.
"""
import math

import wx

wx.Log.EnableLogging(False)     # pcbnew prints wx debug lines on import otherwise
import pcbnew  # noqa: E402

LINE_PRIORITY = 60      # above every pour: the pours keep the coplanar gap from the line

from wb_edge import ERR, FM, ROUND, add, circle, closed, grown, mm, opened, pieces, place_vias, rect, rings  # noqa: E402

STEP = FM(0.005)        # the step that finds where a guide leaves a pad


def _unit(a, b):
    dx, dy = b.x - a.x, b.y - a.y
    n = math.hypot(dx, dy)
    return (dx / n, dy / n, n) if n else (0.0, 0.0, 0.0)


def _pad_poly(pad, layer):
    p = pcbnew.SHAPE_POLY_SET()
    pad.TransformShapeToPolygon(p, layer, 0, ERR, pcbnew.ERROR_INSIDE)
    return p


def _pad_box(pad, layer):
    """The pad outline with square corners: a round-rectangle pad grown by its corner radius."""
    poly = _pad_poly(pad, layer)
    try:
        r = pad.GetRoundRectCornerRadius(layer) if pad.GetShape(layer) == pcbnew.PAD_SHAPE_ROUNDRECT else 0
    except TypeError:
        r = 0
    if r:
        poly.Inflate(int(r), pcbnew.CORNER_STRATEGY_CHAMFER_ALL_CORNERS, ERR)
    return poly


def _width_across(poly, nx, ny):
    """The width of a polygon along the direction (nx, ny)."""
    d = []
    for i in range(poly.OutlineCount()):
        ch = poly.COutline(i)
        d += [ch.CPoint(k).x * nx + ch.CPoint(k).y * ny for k in range(ch.PointCount())]
    return max(d) - min(d) if d else 0


def _quad(pts):
    p = pcbnew.SHAPE_POLY_SET()
    p.NewOutline()
    for x, y in pts:
        p.Append(int(x), int(y))
    return p


def _capsule(a, b, width, layer, board):
    t = pcbnew.PCB_TRACK(board)
    t.SetStart(a)
    t.SetEnd(b)
    t.SetWidth(int(width))
    t.SetLayer(layer)
    p = pcbnew.SHAPE_POLY_SET()
    t.TransformShapeToPolygon(p, layer, 0, ERR, pcbnew.ERROR_OUTSIDE)
    return p


def _chains(segs):
    """Join the guide segments of one net into chains: lists of points from one end or junction
    to the next. segs is a list of (start, end) VECTOR2I."""
    key = lambda v: (v.x // 1000, v.y // 1000)          # noqa: E731  1 um
    at, pt = {}, {}
    for i, (a, c) in enumerate(segs):
        for v in (a, c):
            at.setdefault(key(v), []).append(i)
            pt[key(v)] = v
    used, out = set(), []

    def walk(k, i):
        pts = [pt[k]]
        while True:
            used.add(i)
            a, c = segs[i]
            k = key(c) if key(a) == k else key(a)
            pts.append(pt[k])
            nxt = [j for j in at[k] if j not in used]
            if len(at[k]) != 2 or not nxt:
                return pts
            i = nxt[0]

    for k, ids in at.items():          # start at the ends and the junctions
        if len(ids) != 2:
            for i in ids:
                if i not in used:
                    out.append(walk(k, i))
    for i in range(len(segs)):         # what is left is a closed loop
        if i not in used:
            out.append(walk(key(segs[i][0]), i))
    return out


def _cum(pts):
    c = [0.0]
    for a, b in zip(pts, pts[1:]):
        c.append(c[-1] + math.hypot(b.x - a.x, b.y - a.y))
    return c


def _at(pts, cum, d):
    for k in range(len(pts) - 1):
        if d <= cum[k + 1] or k == len(pts) - 2:
            seg = (cum[k + 1] - cum[k]) or 1
            q = min(max((d - cum[k]) / seg, 0.0), 1.0)
            a, b = pts[k], pts[k + 1]
            return pcbnew.VECTOR2I(int(a.x + (b.x - a.x) * q), int(a.y + (b.y - a.y) * q))
    return pts[-1]


def _sub(pts, cum, d0, d1):
    """The points of the chain from distance d0 to d1."""
    out = [_at(pts, cum, d0)]
    out += [pts[k] for k in range(1, len(pts) - 1) if d0 < cum[k] < d1]
    out.append(_at(pts, cum, d1))
    return out


def _exit(pts, cum, poly):
    """The distance along the chain where it leaves the polygon."""
    d = 0.0
    while d < cum[-1] and poly.Contains(_at(pts, cum, d)):
        d += STEP
    return d


def _flat_end(q, qc, poly, width, ex):
    """Where a strip of this width ends flat at the pad at the start of the chain q: the point
    furthest from the pad centre at which the whole width still lies in the pad. A pad narrower
    than the strip gets the flat end at its edge, ex."""
    best, d = None, 0.0
    while d <= ex:
        x = _at(q, qc, d)
        y = _at(q, qc, min(d + FM(0.01), qc[-1]))
        ux, uy, n = _unit(x, y)
        if n:
            nx, ny = -uy, ux
            if all(poly.Contains(pcbnew.VECTOR2I(int(x.x + nx * k * width / 2), int(x.y + ny * k * width / 2)))
                   for k in (-1, 0, 1)):
                best = d
        d += FM(0.002)
    return ex if best is None else best


def _round(pts, radius):
    """The polyline with each bend replaced by an arc of this centre-line radius. The radius gets
    smaller where a segment is too short for two arcs."""
    if radius <= 0 or len(pts) < 3:
        return pts
    out = [pts[0]]
    for k in range(1, len(pts) - 1):
        a, v, c = pts[k - 1], pts[k], pts[k + 1]
        u1, u2 = _unit(a, v), _unit(v, c)
        if not u1[2] or not u2[2]:
            out.append(v)
            continue
        dot = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))
        th = math.acos(dot)                         # the deflection angle
        if th < math.radians(1) or th > math.radians(179):
            out.append(v)
            continue
        tn = math.tan(th / 2)
        t = min(radius * tn, u1[2] / 2, u2[2] / 2)
        r = t / tn
        p1 = (v.x - u1[0] * t, v.y - u1[1] * t)
        side = 1 if u1[0] * u2[1] - u1[1] * u2[0] > 0 else -1
        cx, cy = p1[0] - u1[1] * r * side, p1[1] + u1[0] * r * side
        a0 = math.atan2(p1[1] - cy, p1[0] - cx)
        n = max(2, int(math.ceil(math.degrees(th) / 5)))
        for i in range(n + 1):
            ang = a0 + side * th * i / n
            out.append(pcbnew.VECTOR2I(int(cx + r * math.cos(ang)), int(cy + r * math.sin(ang))))
    out.append(pts[-1])
    return out


def _strip(pts, width, radius=0):
    """A copper strip along a polyline: flat ends, and a mitred corner at each bend. With a
    radius, each bend is an arc first."""
    pts = _round(pts, radius)
    out = pcbnew.SHAPE_POLY_SET()
    h = width / 2
    for a, c in zip(pts, pts[1:]):
        ux, uy, n = _unit(a, c)
        if n == 0:
            continue
        nx, ny = -uy, ux
        add(out, _quad([(a.x + nx * h, a.y + ny * h), (c.x + nx * h, c.y + ny * h),
                        (c.x - nx * h, c.y - ny * h), (a.x - nx * h, a.y - ny * h)]))
    for k in range(1, len(pts) - 1):
        u1 = _unit(pts[k - 1], pts[k])
        u2 = _unit(pts[k], pts[k + 1])
        if not u1[2] or not u2[2]:
            continue
        n1, n2 = (-u1[1], u1[0]), (-u2[1], u2[0])
        dot = n1[0] * n2[0] + n1[1] * n2[1]
        if dot <= -0.99:            # a U-turn: no mitre
            continue
        if abs(n1[0] * n2[1] - n1[1] * n2[0]) < 1e-4:
            continue                # no bend: a mitre would be a sliver that stays a zone of its own
        v = pts[k]
        for sg in (1, -1):
            m = (n1[0] + n2[0]) / (1 + dot), (n1[1] + n2[1]) / (1 + dot)
            add(out, _quad([(v.x, v.y), (v.x + sg * n1[0] * h, v.y + sg * n1[1] * h),
                            (v.x + sg * m[0] * h, v.y + sg * m[1] * h),
                            (v.x + sg * n2[0] * h, v.y + sg * n2[1] * h)]))
    out.Simplify()
    return out


def _to_pad_centre(pts, code, pad_at, skip=()):
    """A guide may end anywhere in its pad. Extend each end that lies in a pad along its segment,
    to the point nearest the pad centre: the flat end then has the whole pad to fit in. The ends
    in skip (0 the start, 1 the end) stay."""
    pts = list(pts)
    for side, (i, j) in enumerate(((0, 1), (-1, -2))):
        if side in skip:
            continue
        pad = pad_at(pts[i], code)
        if pad is None or len(pts) < 2:
            continue
        a, b = pts[i], pts[j]
        ux, uy, n = _unit(b, a)                 # outwards, past the end
        if not n:
            continue
        c = pad.GetPosition()
        t = (c.x - a.x) * ux + (c.y - a.y) * uy
        if t > 0:
            pts[i] = pcbnew.VECTOR2I(int(a.x + ux * t), int(a.y + uy * t))
    return pts


def _taper(pts, w0, w1, step=FM(0.01)):
    """A strip along a polyline whose width grows from w0 at the first point to w1 at the last,
    along a smoothstep curve: the sides meet the pad and the line with no kink. One outline, offset at each sample
    along the local normal, so the sides stay smooth through a bend."""
    cum = _cum(pts)
    total = cum[-1]
    out = pcbnew.SHAPE_POLY_SET()
    if not total:
        return out
    left, right = [], []

    def put(x, y, nx, ny, d):
        f = d / total
        h = (w0 + (w1 - w0) * f * f * (3 - 2 * f)) / 2
        left.append((x + nx * h, y + ny * h))
        right.append((x - nx * h, y - ny * h))
    for k in range(len(pts) - 1):
        a, c = pts[k], pts[k + 1]
        ux, uy, n = _unit(a, c)
        if not n:
            continue
        nx, ny = -uy, ux
        if k == 0:
            put(a.x, a.y, nx, ny, 0.0)
        m = max(1, int(math.ceil(n / step)))
        for i in range(1, m):
            put(a.x + ux * n * i / m, a.y + uy * n * i / m, nx, ny, cum[k] + n * i / m)
        if k + 1 < len(pts) - 1:                # a bend: the mitre normal
            u2 = _unit(c, pts[k + 2])
            if u2[2]:
                n2 = (-u2[1], u2[0])
                dot = nx * n2[0] + ny * n2[1]
                if dot > -0.99:
                    put(c.x, c.y, (nx + n2[0]) / (1 + dot), (ny + n2[1]) / (1 + dot), cum[k + 1])
                    continue
        put(c.x, c.y, nx, ny, cum[k + 1])
    ring = _quad(left + right[::-1])
    ring.BooleanAdd(pcbnew.SHAPE_POLY_SET())     # resolve a self-crossing on the inner side
    ring.Simplify()
    return ring


def _hull(points):
    """The convex hull of points, counter-clockwise (monotone chain)."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _series_parts(b, line_pads, layer, is_diff=False):
    """{reference: hull polygon} of the parts with two or more pads on the line nets: a part in
    series with the line, or a part that joins two lines. No pour and no via goes between its pads.
    For differential pairs, skip large ICs/connectors (>6 pads) so two pins on a chip do not put a
    keepout across its body."""
    by_fp = {}
    for p in line_pads:
        fp = p.GetParentFootprint()
        if is_diff and len(list(fp.Pads())) > 6:
            continue
        by_fp.setdefault(fp.GetReference(), []).append(p)
    out = {}
    for ref, pads in by_fp.items():
        if len(pads) < 2:
            continue
        pts = []
        for p in pads:
            poly = _pad_poly(p, layer)
            for k in range(poly.OutlineCount()):
                ch = poly.COutline(k)
                pts += [(ch.CPoint(j).x, ch.CPoint(j).y) for j in range(ch.PointCount())]
        out[ref] = _quad(_hull(pts))
    return out


def _copper_between(b, top, ref):
    """The copper layers strictly between two copper layers, in stack order."""
    stack = list(b.GetEnabledLayers().CuStack())
    i, j = sorted((stack.index(top), stack.index(ref)))
    return stack[i + 1:j]


def _mid(t):
    """The middle of a track along its length."""
    if t.Type() == pcbnew.PCB_ARC_T:
        return t.GetMid()
    a, c = t.GetStart(), t.GetEnd()
    return pcbnew.VECTOR2I((a.x + c.x) // 2, (a.y + c.y) // 2)


def in_area(t, area):
    """A track belongs to the area when the middle of its length lies in it. A track that crosses
    the line between two areas then belongs to one of them, never to both."""
    return area is None or area.Contains(_mid(t))


def _key(v):
    return (v.x // 1000, v.y // 1000)       # 1 um, as in _chains


def _open_ends(tracks):
    """{(net code, point key): (end, far end, track id)} for each end of a straight track of the
    area where exactly one other straight track of the same net continues, and the area did not
    take it.

    tracks is a list of (id, net code, start, end, straight, taken): every candidate track of the
    class nets on the line layer."""
    at = {}
    for tid, code, a, c, straight, taken in tracks:
        for v, w in ((a, c), (c, a)):
            at.setdefault((code, _key(v)), []).append((tid, v, w, straight, taken))
    out = {}
    for k, ends in at.items():
        own = [e for e in ends if e[4]]
        rest = [e for e in ends if not e[4]]
        if len(own) == 1 and len(rest) == 1 and own[0][3] and rest[0][3]:
            out[k] = (rest[0][1], rest[0][2], rest[0][0])
    return out


def _turns(cand, area, others):
    """{(net code, segment key): 0 or 1}: which of two priorities the line zone over a guide gets.

    Two line zones of one net that meet at a joint need different priorities: with the same
    priority the KiCad DRC reports zones_intersect (KiCad 10.0.8, 2026-12-12). Each area works
    alone, so each finds the same answer from the whole board: along each chain of guides, from the
    end with the smaller coordinates, the guides change hands between this area, each other line
    area of the class (others) and no area. The count of changes before a guide, modulo 2, is its
    turn. Two pieces that meet at a joint are one change apart."""
    by_net = {}
    for _tid, code, a, c, _straight, _taken in cand:
        by_net.setdefault(code, []).append((a, c))
    out = {}
    for code, segs in by_net.items():
        for pts in _chains(segs):
            if (pts[0].x, pts[0].y) > (pts[-1].x, pts[-1].y):
                pts = pts[::-1]
            last, n = (), -1
            for a, c in zip(pts, pts[1:]):
                mid = pcbnew.VECTOR2I((a.x + c.x) // 2, (a.y + c.y) // 2)
                if area is None or area.Contains(mid):
                    owner = -1
                else:
                    owner = next((i for i, o in enumerate(others) if o.Contains(mid)), None)
                if owner != last:
                    n, last = n + 1, owner
                out[(code, frozenset((_key(a), _key(c))))] = n % 2
    return out


def _beyond(prev, p, q, reach, back=0.0):
    """The region past the joint p of the chain prev-p and the next track p-q, on the side of q:
    where the area of the next track draws. Its edge runs through p along the mitre line of the
    bend, so two areas that meet at p draw up to the same line. The region reaches reach across
    the line p-q and past q. back moves the edge towards prev. None for a U-turn."""
    u1, u2 = _unit(prev, p), _unit(p, q)
    if not u1[2] or not u2[2]:
        return None
    mx, my = u1[0] + u2[0], u1[1] + u2[1]
    n = math.hypot(mx, my)
    if n < 1e-3:
        return None
    mx, my = mx / n, my / n
    dx, dy = -my, mx
    ox, oy = p.x - mx * back, p.y - my * back
    ln = u2[2] + reach + back
    ex, ey = u2[0] * ln, u2[1] * ln
    poly = _quad([(ox + dx * reach, oy + dy * reach), (ox + dx * reach + ex, oy + dy * reach + ey),
                  (ox - dx * reach + ex, oy - dy * reach + ey), (ox - dx * reach, oy - dy * reach)])
    poly.Simplify()
    return poly


def selection_area(tracks, margin=FM(0.05)):
    """The outline of a line area for the selected tracks: a rectangle over each straight track,
    margin wider than the track on each side and with flat ends at the track ends, so that it holds
    the middle of no track that only touches one of them. An arc gets its own outline, grown by margin."""
    out = pcbnew.SHAPE_POLY_SET()
    for t in tracks:
        if t.Type() == pcbnew.PCB_ARC_T:
            t.TransformShapeToPolygon(out, t.GetLayer(), int(margin), ERR, pcbnew.ERROR_OUTSIDE)
            continue
        a, c = t.GetStart(), t.GetEnd()
        ux, uy, n = _unit(a, c)
        if not n:
            continue
        h = t.GetWidth() / 2 + margin
        nx, ny = -uy, ux
        add(out, _quad([(a.x + nx * h, a.y + ny * h), (c.x + nx * h, c.y + ny * h),
                        (c.x - nx * h, c.y - ny * h), (a.x - nx * h, a.y - ny * h)]))
    out.Simplify()
    return out


SEL_TOL = 0.001         # mm: the outline of an area from a selection leaves the exact shape by no more
SEL_GRID = 0.001        # mm: its corners sit on this grid. The coarse grid of the other areas would
                        # move a side of this narrow area over the guide.


def selection_rings(tracks) -> list:
    """The polygons of a new line area for the selected tracks, as the panel writes them: a list
    of [outline, hole, ...], each a list of (x, y) in mm."""
    from wb_edge import chain
    from wb_outline import simplify_ring
    poly = selection_area(tracks)
    out = []
    for i in range(poly.OutlineCount()):
        rings_ = [simplify_ring(chain(poly.COutline(i)), SEL_TOL, SEL_GRID)]
        rings_ += [simplify_ring(chain(poly.CHole(i, h)), SEL_TOL, SEL_GRID) for h in range(poly.HoleCount(i))]
        rings_ = [r for r in rings_ if len(r) >= 3]
        if rings_ and len(rings_[0]) >= 3:
            out.append(rings_)
    return out


def shared_tracks(b, s, area, others, nets) -> int:
    """How many tracks of the line that this area takes another area of the class takes too.
    Both areas then draw them: two line zones over each other, of which KiCad fills one only."""
    if area is None or not others:
        return 0
    codes = {b.FindNet(n).GetNetCode() for n in nets if b.FindNet(n) is not None}
    layer, guide_max = b.GetLayerID(s["layer"]), FM(s["guide_max"]) + 1
    n = 0
    for t in b.GetTracks():
        if t.Type() not in (pcbnew.PCB_TRACE_T, pcbnew.PCB_ARC_T) or t.GetNetCode() not in codes \
                or t.GetLayer() != layer:
            continue
        if s["copper"] == "zones" and (t.Type() != pcbnew.PCB_TRACE_T or t.GetWidth() > guide_max):
            continue
        if in_area(t, area) and any(in_area(t, o) for o in others):
            n += 1
    return n


def compute_line(b, s, area, nets, others=()):
    """Return (vias, zones, notes, tracks) for one line area.

    s holds the parameters, area is a SHAPE_POLY_SET or None, nets are the names of the nets of
    the net class. others are the outlines of the other enabled line areas of the class: they
    decide the priority of a line zone that meets the zone of another area. A track is
    (x0, y0, x1, y1, width, layer name, net name) in mm."""
    notes = []
    layer, ref = b.GetLayerID(s["layer"]), b.GetLayerID(s["ref"])
    stack = list(b.GetEnabledLayers().CuStack())
    for name, lid in ((s["layer"], layer), (s["ref"], ref)):
        if lid not in stack:
            raise ValueError(f"the board has no copper layer {name}")
    codes = {}
    for n in nets:
        ni = b.FindNet(n)
        if ni is not None:
            codes[ni.GetNetCode()] = n
    if not codes:
        return [], [], [f"no net of class {s['class']} on the board"], []
    W, guide_max = FM(s["w"]), FM(s["guide_max"]) + 1

    if s["copper"] == "tracks":
        return _around_tracks(b, s, area, codes, layer, ref, notes)
    guides, elsewhere, cand = [], 0, []
    for t in b.GetTracks():
        if t.Type() != pcbnew.PCB_TRACE_T or t.GetNetCode() not in codes or t.GetWidth() > guide_max:
            continue
        taken = in_area(t, area)
        if t.GetLayer() == layer:
            cand.append((t.m_Uuid.AsString(), t.GetNetCode(), t.GetStart(), t.GetEnd(), True, taken))
        if not taken:
            continue
        if t.GetLayer() != layer:
            elsewhere += 1
            continue
        guides.append(t)
    open_at = _open_ends(cand)
    turn = _turns(cand, area, others)
    if elsewhere:
        notes.append(f"{elsewhere} guide track(s) on another layer than {s['layer']}: skipped")
    if not guides:
        notes.append(f"no guide track of class {s['class']} (a track up to {s['guide_max']} mm wide)")

    line_pads = [p for p in b.GetPads() if p.GetNetCode() in codes and p.IsOnLayer(layer)]

    def pad_at(pt, code):
        for p in line_pads:
            if p.GetNetCode() == code and p.HitTest(pt):
                return p
        return None

    # The line runs at full width along the guides, from pad centre to pad centre, also over a
    # 0402 pad. A pad narrower than neck_pad gets a neck: a plain track as wide as the pad, from
    # the pad to the first bend of the guide at least neck_len from the pad edge. This is the
    # V3.4 feed to U1.1 (the board, 2026-12-10): a 0.2 mm track over 0.83 mm, then 0.65 mm.
    tracks, zones, used_pads, joints_all = [], [], {}, []
    copper = pcbnew.SHAPE_POLY_SET()        # the line copper: tracks and the pads it ends on
    full = pcbnew.SHAPE_POLY_SET()          # the tracks at full width only: the mask opening
    neck_cu = pcbnew.SHAPE_POLY_SET()       # the necks
    L = FM(s["neck_len"])
    by_net = {}
    for t in guides:
        by_net.setdefault(t.GetNetCode(), []).append((t.GetStart(), t.GetEnd()))
    for code, segs in by_net.items():
        for pts in _chains(segs):
            prio = LINE_PRIORITY + turn.get((code, frozenset((_key(pts[0]), _key(pts[1])))), 0)
            # A chain end where a guide that the area did not take continues is a joint: the
            # chain runs on over that guide, and is cut on the mitre line at the joint below.
            joints = {}                 # side: (the point before the joint, the joint, the far end)
            for side, (i, j) in enumerate(((0, 1), (-1, -2))):
                o = open_at.get((code, _key(pts[i])))
                if o is not None and len(pts) >= 2:
                    joints[side] = (pts[j], pts[i], o[1])
            pts = _to_pad_centre(pts, code, pad_at, skip=joints)
            if 0 in joints:
                pts = [joints[0][2]] + pts
            if 1 in joints:
                pts = pts + [joints[1][2]]
            cum = _cum(pts)
            total = cum[-1]
            if total == 0:
                continue
            cut = [0.0, total]          # the full-width part, as distances along the chain
            narrow = []                 # (d0, d1, width)
            inner = []                  # ((d0, d1), width): the fill of a pad narrower than the line
            chamfers = []               # (distance, side, width): a 45-degree step from w down to width
            chain_cu = pcbnew.SHAPE_POLY_SET()      # all the copper of this chain: one zone
            anchors = []                # (pad, d0, d1, width): the chain inside an end pad
            for side, p in enumerate((pts[0], pts[-1])):
                if side in joints:
                    continue
                pad = pad_at(p, code)
                if pad is None:
                    continue
                used_pads[pad.m_Uuid.AsString()] = pad
                q = pts if side == 0 else pts[::-1]
                qc = _cum(q)
                poly = _pad_poly(pad, layer)
                ex = _exit(q, qc, poly)
                ux, uy, _n = _unit(q[0], _at(q, qc, min(ex + FM(0.01), qc[-1])))
                pw = _width_across(poly, -uy, ux)
                anchors.append((pad, 0.0, ex, min(W, pw)) if side == 0 else (pad, total - ex, total, min(W, pw)))
                if s["neck"] == "on" and pw < FM(s["neck_pad"]):
                    d = next((c for c in qc[1:-1] if c >= ex + L), min(ex + L, qc[-1]))
                    span = (_flat_end(q, qc, poly, pw, ex), d)
                else:
                    span = (_flat_end(q, qc, poly, W, ex), None)
                    if span[0] >= ex and pw <= W:
                        # A pad narrower than (or equal to) the line: a 45-degree chamfer from the
                        # line down to the pad width at the pad edge (when narrower), and a strip as
                        # wide as the pad from there into the pad, bridging any STEP gap at ex.
                        ln = min((W - pw) / 2, max(qc[-1] - ex, 0))
                        span = (ex + ln, None)
                        if ln > 0:
                            chamfers.append((ex + ln if side == 0 else total - ex - ln, side, pw))
                        inner.append(((0.0, ex) if side == 0 else (total - ex, total), pw))
                if side == 0:
                    if span[1] is not None:
                        narrow.append((span[0], span[1], pw, 0, ex))
                    cut[0] = span[1] if span[1] is not None else span[0]
                else:
                    if span[1] is not None:
                        narrow.append((total - span[1], total - span[0], pw, 1, total - ex))
                    cut[1] = total - (span[1] if span[1] is not None else span[0])
            radius = FM(s["bend_r"]) if s["bends"] == "round" else 0
            # A neck: as wide as the pad inside the pad, then a teardrop that widens from the pad
            # width at the pad edge to w at the end of the neck, along a smoothstep curve.
            parts = []
            for d0, d1, pw, side, de in narrow:
                if side == 0:
                    parts.append((d0, de, pw, neck_cu))
                    drop = _taper(_round(_sub(pts, cum, de, d1), radius), pw, W)
                else:
                    parts.append((de, d1, pw, neck_cu))
                    drop = _taper(_round(_sub(pts, cum, d0, de), radius)[::-1], pw, W)
                add(chain_cu, drop)
                add(neck_cu, drop)
            parts += [(d0, d1, w, None) for (d0, d1), w in inner]
            if cut[1] > cut[0]:
                parts.append((cut[0], cut[1], W, full))
            elif narrow:
                notes.append(f"a guide of {codes[code]} is too short for the line at full width")
            # A 45-degree chamfer from the full width down to each neck, not a square step.
            if cut[1] > cut[0]:
                for dj, side, pw in chamfers:
                    toward = -1 if side == 0 else 1         # along the chain, towards the pad
                    j = _at(pts, cum, dj)
                    k = _at(pts, cum, min(max(dj + toward * FM(0.01), 0.0), total))
                    ux, uy, n = _unit(j, k)
                    if not n:
                        continue
                    nx, ny = -uy, ux
                    ln = (W - pw) / 2
                    ch = _quad([(j.x + nx * W / 2, j.y + ny * W / 2), (j.x + ux * ln + nx * pw / 2, j.y + uy * ln + ny * pw / 2),
                                (j.x + ux * ln - nx * pw / 2, j.y + uy * ln - ny * pw / 2), (j.x - nx * W / 2, j.y - ny * W / 2)])
                    add(chain_cu, ch)
                    add(neck_cu, ch)
            for d0, d1, width, store in parts:
                if d1 - d0 <= 0:
                    continue
                strip = _strip(_sub(pts, cum, d0, d1), width, radius)
                add(chain_cu, strip)
                if store is not None:
                    add(store, strip)
            # The copper always reaches into each end pad: a strip along the chain from the pad
            # centre to the pad edge, as wide as the line or the pad, whichever is narrower. Its
            # corners stay square where the pad corners are round, so the line meets the pad
            # over the whole pad width, with no notch at the pad edge.
            for pad, d0, d1, width in anchors:
                if d1 - d0 <= 0:
                    continue
                anchor = _strip(_sub(pts, cum, d0, d1), width)
                anchor.BooleanIntersection(_pad_box(pad, layer))
                add(chain_cu, anchor)
            # One zone for the whole chain: separate zones leave slivers where they meet, because
            # the zone filler rounds every corner by half the minimum thickness.
            chain_cu.Simplify()
            add(copper, chain_cu.CloneDropTriangulation())      # the surroundings see past a joint
            for joint in joints.values():
                joints_all.append(joint)
                past = _beyond(*joint, 2 * W + radius)
                if past is not None:
                    chain_cu.BooleanSubtract(past)
            cu_clr = min(s["s"], s["gap"]) if s["type"] in ("diff", "diff_cpw") else s["gap"]
            for piece in pieces(chain_cu):
                zones.append(("LINE_CU", codes[code], [s["layer"]], prio, rings(piece, 0.001),
                              {"clearance": cu_clr, "min_thickness": 0.05}))
    return _surround(b, s, codes, layer, ref, notes, zones, used_pads, line_pads, copper, full,
                     neck_cu, tracks, joints_all)


def _around_tracks(b, s, area, codes, layer, ref, notes):
    """copper=tracks: the designer routes the line as plain tracks. The generator draws only what
    goes around them: the mask opening, the cut-out, the series keepouts and the via fence. A track
    narrower than 0.9 w is a neck: it keeps the solder mask."""
    W = FM(s["w"])
    copper, full, neck_cu = pcbnew.SHAPE_POLY_SET(), pcbnew.SHAPE_POLY_SET(), pcbnew.SHAPE_POLY_SET()
    line_pads = [p for p in b.GetPads() if p.GetNetCode() in codes and p.IsOnLayer(layer)]
    used_pads, n, elsewhere, fixes = {}, 0, 0, []
    mine, cand, by_id = [], [], {}
    for t in b.GetTracks():
        if t.Type() not in (pcbnew.PCB_TRACE_T, pcbnew.PCB_ARC_T) or t.GetNetCode() not in codes:
            continue
        taken = in_area(t, area)
        if t.GetLayer() == layer:
            by_id[t.m_Uuid.AsString()] = t
            cand.append((t.m_Uuid.AsString(), t.GetNetCode(), t.GetStart(), t.GetEnd(),
                         t.Type() == pcbnew.PCB_TRACE_T, taken))
        if not taken:
            continue
        if t.GetLayer() != layer:
            elsewhere += 1
            continue
        mine.append(t)
    # A track end where a track that the area did not take continues is a joint: the mask, the
    # cut-out and the fence see that track too, and stop on the mitre line at the joint.
    joints, beyond = [], []
    for (code, k), (p, q, tid) in _open_ends(cand).items():
        own = next(t for t in mine if t.GetNetCode() == code and k in (_key(t.GetStart()), _key(t.GetEnd())))
        prev = own.GetEnd() if _key(own.GetStart()) == k else own.GetStart()
        joints.append((prev, p, q))
        beyond.append(by_id[tid])
    past = {t.m_Uuid.AsString() for t in beyond}
    key = lambda v: (v.x // 1000, v.y // 1000)          # noqa: E731  1 um
    ends = {}                                   # {point: [(track, end index)]} of the class nets
    for t in b.GetTracks():
        if t.GetNetCode() in codes:
            for i, e in ((0, t.GetStart()), (1, t.GetEnd())):
                ends.setdefault(key(e), []).append((t, i))
    gone = set()
    for t in mine:
        if t.Type() != pcbnew.PCB_TRACE_T or t.m_Uuid.AsString() in gone:
            continue
        for i in (0, 1):
            end = t.GetStart() if i == 0 else t.GetEnd()
            if len(ends.get(key(end), [])) > 1:
                continue                        # another track or a via joins here: keep the end
            pad = next((p for p in line_pads if p.GetNetCode() == t.GetNetCode() and p.HitTest(end)), None)
            if pad is None:
                continue
            target, j = t, i
            if t.GetLength() < FM(0.02):        # a stub of a few um: its direction means nothing
                other = (t.GetEnd() if i == 0 else t.GetStart())
                joined = [(u, k) for u, k in ends.get(key(other), []) if u.m_Uuid != t.m_Uuid]
                if (len(joined) == 1 and joined[0][0].Type() == pcbnew.PCB_TRACE_T
                        and joined[0][0].GetLayer() == layer):
                    target, j = joined[0]
            new = _end_in_pad(target, j, pad, layer)
            here = target.GetStart() if j == 0 else target.GetEnd()
            if new is None:
                notes.append(f"the track end at ({mm(end.x):.3f}, {mm(end.y):.3f}) cannot keep its "
                             f"round end inside {pad.GetParentFootprint().GetReference()}.{pad.GetNumber()}")
                continue
            if target.m_Uuid != t.m_Uuid:       # remove the stub, move the track it joins
                gone.add(t.m_Uuid.AsString())
                fixes.append((t.m_Uuid.AsString(), None, 0.0, 0.0))
            if new != here:
                (target.SetStart if j == 0 else target.SetEnd)(new)
                fixes.append((target.m_Uuid.AsString(), j, mm(new.x), mm(new.y)))
    for t in mine + beyond:
        if t.m_Uuid.AsString() in gone:
            continue
        n += t.m_Uuid.AsString() not in past
        shape = pcbnew.SHAPE_POLY_SET()
        t.TransformShapeToPolygon(shape, layer, 0, ERR, pcbnew.ERROR_OUTSIDE)
        add(copper, shape)
        add(full if t.GetWidth() >= 0.9 * W else neck_cu, shape)
        if t.m_Uuid.AsString() in past:
            continue
        for end in (t.GetStart(), t.GetEnd()):
            for p in line_pads:
                if p.GetNetCode() == t.GetNetCode() and p.HitTest(end):
                    used_pads[p.m_Uuid.AsString()] = p
    if elsewhere:
        notes.append(f"{elsewhere} track(s) of class {s['class']} on another layer than {s['layer']}: skipped")
    if not n:
        notes.append(f"no track of class {s['class']} on {s['layer']} in the area")
    moved = sum(1 for f in fixes if f[1] is not None)
    notes.insert(0, f"copper=tracks: {n} line tracks, {moved} track ends moved into their pads, "
                    f"{len(fixes) - moved} stub tracks removed")
    return _surround(b, s, codes, layer, ref, notes, [], used_pads, line_pads, copper, full,
                     neck_cu, [], joints) + (fixes,)


def _end_in_pad(t, i, pad, layer):
    """The end point of track t (end i) nearest to where it is now, at which the round end of the
    track lies inside the pad: no copper past the far edge of the pad. None if no such point."""
    poly = pcbnew.SHAPE_POLY_SET()
    pad.TransformShapeToPolygon(poly, layer, FM(0.005), ERR, pcbnew.ERROR_INSIDE)   # 5 um tolerance
    end, other = (t.GetStart(), t.GetEnd()) if i == 0 else (t.GetEnd(), t.GetStart())
    ux, uy, length = _unit(other, end)          # towards the end
    if not length:
        return end
    r = t.GetWidth() / 2
    nx, ny = -uy, ux
    cap = [(math.cos(math.radians(a)), math.sin(math.radians(a))) for a in range(-45, 46, 15)]
    back = 0.0
    while back < length:
        e = pcbnew.VECTOR2I(int(end.x - ux * back), int(end.y - uy * back))
        if not poly.Contains(e):
            return None                         # the end would leave the pad
        if all(poly.Contains(pcbnew.VECTOR2I(int(e.x + r * (c * ux + s_ * nx)), int(e.y + r * (c * uy + s_ * ny))))
               for c, s_ in cap):
            return e
        back += FM(0.002)
    return None


def _surround(b, s, codes, layer, ref, notes, zones, used_pads, line_pads, copper, full,
              neck_cu, tracks, joints=()):
    """The mask opening, the cut-out, the series keepouts and the via fence around the line copper.

    copper and full hold the line past each joint too, so these items have the shape that one area
    over the whole line gives them. They then stop on the mitre line of each joint: the area of the
    next track draws the rest, up to the same line. A series part gets a keepout only from an area
    whose line ends on one of its pads, and up to the middle of the part when the line on its other
    pad is not this area's."""
    W = FM(s["w"])
    is_diff = s["type"] in ("diff", "diff_cpw")
    coplanar = s["type"] in ("cpw", "diff_cpw")
    bridge = (s["s"] / 2 + 0.05) if is_diff else 0.0
    extra_w = (s["w"] + s["s"]) if is_diff else 0.0
    reach = FM(s["w"] + extra_w + 2 * s["gap"] + s["mask_exp"] + s["fence_dist"] + s["via_d"] + s["cut_w"] + 1)
    used = {p.GetParentFootprint().GetReference() for p in used_pads.values()}
    series = {r: h for r, h in _series_parts(b, line_pads, layer, is_diff=is_diff).items() if r in used}
    # A series part with a pad that this area's line does not end on is a joint too: the area of
    # the line on that pad draws the other half of the keepout, the cut-out and the fence. The
    # cut runs across the middle between the two pads.
    joints = list(joints)
    for part in series:
        pads_ = [p for p in line_pads if p.GetParentFootprint().GetReference() == part]
        mine = [p for p in pads_ if p.m_Uuid.AsString() in used_pads]
        for v in pads_:
            if v.m_Uuid.AsString() in used_pads:
                continue
            c = v.GetPosition()
            u = min(mine, key=lambda p: (p.GetPosition() - c).EuclideanNorm()).GetPosition()
            joints.append((u, pcbnew.VECTOR2I((u.x + c.x) // 2, (u.y + c.y) // 2), c))
    past = pcbnew.SHAPE_POLY_SET()          # the side of the next area at each joint
    for j in joints:
        q = _beyond(*j, reach)
        if q is not None:
            add(past, q)
    past.Simplify()
    line_cu = copper.CloneDropTriangulation()       # the keepouts must not cut the line zones
    line_cu.Simplify()
    for hull in series.values():
        add(copper, hull)
        keep = hull.CloneDropTriangulation()
        if line_cu.OutlineCount():
            keep.BooleanSubtract(line_cu)
        if past.OutlineCount():
            keep.BooleanSubtract(past)
        for piece in pieces(keep):
            zones.append(("LINE_SERIES", None, [s["layer"]], 0, rings(piece, 0.005), {"keepout": ("copper", "vias")}))
    body = copper.CloneDropTriangulation()          # without the end pads: the path of the fence
    body.Simplify()
    for p in used_pads.values():
        add(copper, _pad_poly(p, layer))
    copper.Simplify()
    if not copper.OutlineCount():
        return [], zones, notes, tracks

    # The solder mask opening, after the solver: for coplanar lines the coplanar edge plus mask_exp,
    # for microstrip/diff the copper envelope plus mask_exp. For diff pairs, close across spacing s.
    if s["mask"] == "open":
        side = "F" if layer == pcbnew.F_Cu else "B" if layer == pcbnew.B_Cu else None
        if side is None:
            notes.append("mask=open has no effect on an inner layer")
        else:
            # Only over the line at full width: the necks and the pads keep the mask.
            full.Simplify()
            env_full = closed(full, bridge) if (bridge > 0 and full.OutlineCount()) else full
            m_grow = (s["gap"] + s["mask_exp"]) if coplanar else s["mask_exp"]
            m = grown(env_full, m_grow)
            neck_cu.Simplify()
            if neck_cu.OutlineCount():
                m.BooleanSubtract(grown(neck_cu, s["pad_keep"]))
            keep = pcbnew.SHAPE_POLY_SET()
            for p in b.GetPads():
                if p.IsOnLayer(layer):
                    p.TransformShapeToPolygon(keep, layer, FM(s["pad_keep"]), ERR, pcbnew.ERROR_OUTSIDE)
            keep.Simplify()
            m.BooleanSubtract(keep)
            m = opened(m, 0.1)
            min_area = W * (W + 2 * FM(s["gap"])) if coplanar else W * W
            for p in pieces(m):
                if p.Area() < min_area:                         # no slivers
                    continue
                # Cut at a joint after the sliver test: the piece of the next area is the rest of
                # the same opening, and together they pass the test as one area does.
                if past.OutlineCount():
                    p.BooleanSubtract(past)
                for q in pieces(p):
                    if q.Area() >= FM(0.01) ** 2:
                        zones.append(("LINE_MASK", None, [side + ".Mask"], 0, rings(q, 0.005)))

    # The cut-out on the copper layers between the line and its reference.
    between = _copper_between(b, layer, ref)
    env_copper = closed(copper, bridge) if bridge > 0 else copper
    if between and s["cut"] != "none":
        half_span = (s["w"] + s["s"] / 2) if is_diff else (s["w"] / 2)
        grow = {"coplanar": s["gap"] if coplanar else 0.0,
                "fence": (s["gap"] + s["fence_dist"]) if coplanar else s["fence_dist"],
                "width": max(s["cut_w"] / 2 - half_span, 0.0)}[s["cut"]]
        cut = grown(env_copper, grow) if grow > 0 else env_copper.CloneDropTriangulation()
        if past.OutlineCount():
            cut.BooleanSubtract(past)
        for p in pieces(cut):
            zones.append(("LINE_CUT", None, [b.GetLayerName(l) for l in between], 0, rings(p, 0.005),
                          {"keepout": True}))

    # The reference layer: report another net under the line, and a line with no reference.
    # This reads the fill of the last redraw: the outline of a zone says nothing, because a
    # zone of higher priority can cover it.
    under = 0.0
    mine = copper.CloneDropTriangulation()
    if past.OutlineCount():
        mine.BooleanSubtract(past)
    for z in b.Zones():
        if z.GetIsRuleArea() or not z.IsOnLayer(ref):
            continue
        o = z.GetFilledPolysList(ref).CloneDropTriangulation()
        o.BooleanIntersection(mine)
        if o.Area() <= 0:
            continue
        if z.GetNetname() == s["net"]:
            under += o.Area()
        else:
            notes.append(f"{s['ref']} under the line holds {z.GetNetname()} copper, not {s['net']}")
    if under < 0.95 * mine.Area():
        notes.append(f"{s['ref']} has {s['net']} copper under {100 * under / mine.Area():.0f} % "
                     f"of the line only (the fill of the last redraw)")

    vias = []
    if coplanar and s["fence"] == "on":
        env_body = closed(body, bridge) if bridge > 0 else body
        vias = _fence(b, s, env_body, env_copper, codes, notes, joints, past, reach)
    return vias, zones, notes, tracks


def _fence(b, s, body, copper, codes, notes, joints=(), past=None, reach=0):
    via_r = s["via_d"] / 2
    gnd = b.FindNet(s["net"])
    gnd = gnd.GetNetCode() if gnd is not None else -1
    clr = max(s["gap"], 0.2)
    keep = pcbnew.SHAPE_POLY_SET()
    lim = copper.BBox()
    lim.Inflate(FM(s["gap"] + s["fence_dist"] + s["via_d"] + 3))

    def near(item):
        return lim.Intersects(item.GetBoundingBox())

    add(keep, grown(copper, s["gap"] + via_r))     # never in the line or its gap
    for fp in b.GetFootprints():
        if not near(fp):
            continue
        for pad in fp.Pads():
            if pad.GetNetCode() == gnd:
                continue
            for lay in b.GetEnabledLayers().CuStack():
                if pad.IsOnLayer(lay):
                    pad.TransformShapeToPolygon(keep, lay, FM(clr + via_r), ERR, pcbnew.ERROR_OUTSIDE)
            if pad.HasHole():
                r = max(pad.GetDrillSize().x, pad.GetDrillSize().y) / 2
                add(keep, circle(pad.GetPosition(), r + FM(0.3 + via_r)))
        if not fp.GetReference().startswith("J"):
            for lay in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
                cy = fp.GetCourtyard(lay)
                if cy.OutlineCount():
                    add(keep, cy)
    for t in b.GetTracks():
        if not near(t):
            continue
        if t.GetClass() == "PCB_VIA":
            add(keep, circle(t.GetPosition(), max(t.GetDrillValue(), t.GetWidth(pcbnew.F_Cu)) / 2 + FM(0.25 + via_r)))
            continue
        if t.GetNetCode() == gnd:
            continue
        t.TransformShapeToPolygon(keep, t.GetLayer(), FM(clr + via_r), ERR, pcbnew.ERROR_OUTSIDE)
    for z in b.Zones():
        if not near(z):
            continue
        if z.GetIsRuleArea():
            if z.GetDoNotAllowVias():
                add(keep, grown(z.Outline(), via_r))
            continue
        if z.GetNetCode() != gnd and z.GetNetCode() not in codes:
            add(keep, grown(z.Outline(), clr + via_r))
    edge = pcbnew.SHAPE_POLY_SET()
    if b.GetBoardPolygonOutlines(edge, True):
        box = b.GetBoardEdgesBoundingBox()
        out = rect(box.GetLeft() - FM(10), box.GetTop() - FM(10), box.GetRight() + FM(10), box.GetBottom() + FM(10))
        inner = edge.CloneDropTriangulation()
        inner.Deflate(FM(0.3 + via_r), ROUND, ERR)
        out.BooleanSubtract(inner)
        add(keep, out)
    # At a joint, no via within half the minimum via gap of the mitre line: the fence of the next
    # area keeps the same distance on its side, so the two fences meet at least min_gap apart.
    # Half the pitch left gaps of 1.5 mm beside the series parts of the CE Dongle V3.4 board.
    for j in joints:
        q = _beyond(*j, reach, back=FM(s["via_min_gap"] / 2))
        if q is not None:
            add(keep, q)
    keep.Simplify()
    path = grown(body, s["gap"] + s["fence_dist"] + via_r)
    if past is not None and past.OutlineCount():
        path.BooleanSubtract(past)
    kept, n_free = place_vias(path, keep, s)
    if not kept:
        notes.append("no room for a fence via")
    return [(mm(x), mm(y)) for x, y in kept]
