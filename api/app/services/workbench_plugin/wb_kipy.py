"""Layout Workbench areas on the open board, through the KiCad IPC API.

Decision 0118 of KiCad Lib gives the storage rules:

* An area is a rule area with no keepout flag, named `wb:<generator> <parameters>`.
* What an area drew is the group `wb:<area uuid>`. A redraw deletes only its members.
* The board defaults are a text on User.1 that starts with {"wb".

The generators need the geometry of pads, courtyards and silkscreen, which the IPC API does not
give as polygons. So a redraw takes the board as text (get_as_string), loads it with pcbnew, and
computes there. pcbnew computes only. Every change goes back through the IPC API, so KiCad's
Undo reverts it.
"""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
import time
from dataclasses import dataclass, field

from kipy.board_types import ArcTrack, BoardText, Group, Track, Via, Zone
from kipy.geometry import PolygonWithHoles, PolyLine, PolyLineNode, Vector2
from kipy.proto.board import board_types_pb2 as bt
from kipy.proto.board.board_types_pb2 import BoardLayer
from kipy.proto.common.types import enums_pb2 as en
from kipy.proto.common.types.base_types_pb2 import KIID
from kipy.util.board_layer import layer_from_canonical_name

import wb_areas
from wb_outline import GRID_MM, SIMPLIFY_MM, simplify_ring  # noqa: F401  (used by wb_panel tests)

NM = 1_000_000


@dataclass
class Area:
    id: str
    name: str
    kind: str | None
    params: dict | None
    error: str | None
    signature: str
    route: str = ""             # the key of the tracks and vias near the area
    drawn: list = field(default_factory=list)      # ids of the members of its group
    group_id: str | None = None
    parents: list = field(default_factory=list)    # keep mask: the edge areas it overlaps


def _outline_key(zone: Zone) -> str:
    h = hashlib.sha1()
    h.update(wb_areas.geometry_name(zone.name).encode())    # target= and the like redraw nothing
    h.update(repr(list(zone.layers)).encode())
    for poly in zone._proto.outline.polygons:
        h.update(poly.SerializeToString())
    return h.hexdigest()


def board_defaults(board) -> dict:
    texts = [t.value for t in board.get_text()
             if isinstance(t, BoardText) and t.layer == BoardLayer.BL_User_1]
    return wb_areas.board_defaults(texts)


def workbench_groups(board) -> dict:
    """{area uuid: (group id, [member ids])} for every Workbench group on the board."""
    out = {}
    for g in board.get_items(types=[en.KOT_PCB_GROUP]):
        name = g._proto.name
        if wb_areas.is_area_name(name):
            out[name[len(wb_areas.PREFIX):]] = (g._proto.id.value, [i.value for i in g._proto.items])
    return out


def read_stackup(board) -> tuple:
    """(layers, finish) of the board stackup, for wb_solve.board_stackup: from the top, in mm.

    A dielectric of several sheets lists each sheet. A dielectric layer has no KiCad layer.
    """
    from kipy.proto.board import board_pb2 as bp
    from kipy.util.board_layer import canonical_name
    st = board.get_stackup()
    out = []
    for l in st.layers:
        if not l.enabled:
            continue
        if l.type == bp.BSLT_COPPER:
            out.append({"kind": "copper", "layer": canonical_name(l.layer), "t": l.thickness / NM})
        elif l.type == bp.BSLT_DIELECTRIC and l.dielectric is not None:
            out.append({"kind": "dielectric", "sub": [
                {"t": d.thickness / NM, "dk": d.epsilon_r, "tand": d.loss_tangent,
                 "material": d.material_name} for d in l.dielectric.layers]})
        elif l.type == bp.BSLT_SOLDERMASK and l.soldermask is not None:
            m = l.soldermask
            out.append({"kind": "mask", "layer": canonical_name(l.layer), "t": m.thickness / NM,
                        "dk": m.epsilon_r, "tand": m.loss_tangent})
    return out, st.finish.type_name


def write_stackup(board, sid: str) -> list:
    """Write the library stackup sid into the board: Board Setup > Physical Stackup.

    The IPC API of KiCad 10.0 cannot write a stackup (see wb_stackup). So: save the board, replace
    the (stackup ...) block of the file, and let KiCad load the file again. A copy of the file as
    it was goes to the temporary folder. Returns the report lines.
    """
    import wb_stackup
    board.save()
    path = os.path.join(board.get_project().path, board.name)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    new, report = wb_stackup.rewrite(text, sid)
    stem = os.path.splitext(os.path.basename(path))[0]
    backup = os.path.join(tempfile.gettempdir(), f"{stem}-before-{sid}-{time.strftime('%Y%m%d-%H%M%S')}.kicad_pcb")
    with open(backup, "w", encoding="utf-8") as f:
        f.write(text)
    tmp = path + ".wb-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(new)
    os.replace(tmp, path)
    board.revert()
    # What KiCad loaded must be what the library says.
    stack, _finish = read_stackup(board)
    got = [("copper", l["t"]) if l["kind"] == "copper" else ("dielectric", sum(s["t"] for s in l["sub"]))
           for l in stack if l["kind"] in ("copper", "dielectric")]
    want = wb_stackup.expected(sid)
    if len(got) != len(want) or any(a[0] != b[0] or abs(a[1] - b[1]) > 1e-5 for a, b in zip(got, want)):
        raise RuntimeError(f"KiCad loaded a different stackup than {sid}. The board file before the "
                           f"change is {backup}")
    return report + [f"KiCad loaded the stackup. The board file before the change: {backup}"]


def read_areas(board) -> list[Area]:
    """Every Workbench area of the board, with its parameters or the error in its name."""
    defaults = board_defaults(board)
    groups = workbench_groups(board)
    edge = edge_cuts_key(board)
    zones = [z for z in board.get_zones()]
    near = NearItems(board, groups, zones)
    line_nets = None
    areas = []
    for z in zones:
        if not (z.is_rule_area() and wb_areas.is_area_name(z.name)):
            continue
        try:
            kind, params = wb_areas.parameters(z.name, defaults)
            error = None
        except wb_areas.AreaError as e:
            kind, params, error = None, None, str(e)
        sig = _outline_key(z) + repr(defaults) + (edge if kind in OUTLINE_KINDS else "")
        route = ""
        if kind == "line" and params:
            if line_nets is None:
                line_nets = _class_nets(board)
            params["_nets"] = line_nets.get(params["class"], [])
            sig += _line_key(board, params["_nets"], groups)
            # The other line areas of the class decide where this line ends and the priority of
            # its zones: a change of one of them redraws this one too.
            sig += "".join(sorted(_outline_key(o) for o in zones if o.id.value != z.id.value
                                  and o.is_rule_area() and _line_class(o.name) == params["class"]))
        if kind in NEAR_KINDS:
            parts, route = near.key(z)
            sig += parts
        a = Area(z.id.value, z.name, kind, params, error, sig, route)
        if a.id in groups:
            a.group_id, a.drawn = groups[a.id]
        areas.append(a)
    _find_parents(areas, {z.id.value: z for z in zones})
    return areas


_overlap_cache: dict = {}


def _find_parents(areas, zones) -> None:
    """Give each keep mask area the edge areas it overlaps, for the tree in the panel.

    The generator itself applies every keep mask to every edge area. A keep mask that
    overlaps no edge area changes nothing."""
    edges = [a for a in areas if a.kind == "edge"]
    keys = {a.id: _outline_key(zones[a.id]) for a in areas if a.kind in ("edge", "keepmask")}
    live = set()
    for m in areas:
        if m.kind != "keepmask":
            continue
        for e in edges:
            k = (keys[m.id], keys[e.id])
            live.add(k)
            if k not in _overlap_cache:
                _overlap_cache[k] = rings_overlap(zone_rings(zones[m.id]), zone_rings(zones[e.id]))
            if _overlap_cache[k]:
                m.parents.append(e.id)
    for k in list(_overlap_cache):
        if k not in live:
            del _overlap_cache[k]


def zone_rings(zone) -> list:
    """The outlines and the holes of a zone, as lists of (x, y) in nm."""
    rings = [[(n.point.x_nm, n.point.y_nm) for n in pg.outline.nodes]
             for pg in zone._proto.outline.polygons]
    rings += [[(n.point.x_nm, n.point.y_nm) for n in h.nodes]
              for pg in zone._proto.outline.polygons for h in pg.holes]
    return [r for r in rings if len(r) > 2]


def rings_overlap(a, b) -> bool:
    """True if the polygons a and b (outlines and holes) share area or touch."""
    if not a or not b:
        return False
    ba, bb = _bbox(a), _bbox(b)
    if ba[0] > bb[2] or bb[0] > ba[2] or ba[1] > bb[3] or bb[1] > ba[3]:
        return False
    for ra in a:
        for i in range(len(ra)):
            p, q = ra[i], ra[(i + 1) % len(ra)]
            for rb in b:
                for j in range(len(rb)):
                    if _segs_cross(p, q, rb[j], rb[(j + 1) % len(rb)]):
                        return True
    # No edges cross: one polygon is wholly inside the other, or they are apart.
    return _inside(a[0][0], b) or _inside(b[0][0], a)


def _bbox(rings):
    xs = [x for r in rings for x, _y in r]
    ys = [y for r in rings for _x, y in r]
    return min(xs), min(ys), max(xs), max(ys)


def _segs_cross(p, q, r, s) -> bool:
    def side(a, b, c):
        v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return (v > 0) - (v < 0)

    def on(a, b, c):
        return min(a[0], b[0]) <= c[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= c[1] <= max(a[1], b[1])

    d1, d2, d3, d4 = side(r, s, p), side(r, s, q), side(p, q, r), side(p, q, s)
    if d1 != d2 and d3 != d4 and d1 * d2 <= 0 and d3 * d4 <= 0:
        return True
    return ((d1 == 0 and on(r, s, p)) or (d2 == 0 and on(r, s, q))
            or (d3 == 0 and on(p, q, r)) or (d4 == 0 and on(p, q, s)))


# The generators whose result follows the board outline: a change of Edge.Cuts redraws them.
OUTLINE_KINDS = ("edge", "pour")
DRAWING_KINDS = ("edge", "pour", "line")


def _class_nets(board) -> dict:
    """{net class name: [net names]}. A net in two classes counts in both."""
    out = {}
    for net, nc in board.get_netclass_for_nets(board.get_nets()).items():
        for name in nc.name.split(","):
            out.setdefault(name.strip(), []).append(net)
    return out


def _line_key(board, nets, groups) -> str:
    """The key of what a line area draws from: the guide tracks of its nets and the parts they
    reach. The tracks that a Workbench area drew do not count."""
    drawn = {i for _g, members in groups.values() for i in members}
    wanted = set(nets)
    h = hashlib.sha1()
    for t in board.get_tracks():
        if t.net.name in wanted and t.id.value not in drawn:
            h.update(t._proto.SerializeToString())
    for f in board.get_footprints():
        if any(p.net.name in wanted for p in f.definition.pads):
            h.update(f.reference_field.text.value.encode())
            h.update(f._proto.position.SerializeToString())
            h.update(repr(f.orientation).encode())
    return h.hexdigest()


def edge_cuts_key(board) -> str:
    """A hash of the board-level Edge.Cuts shapes. Edge.Cuts inside footprints is not in it."""
    h = hashlib.sha1()
    for s in board.get_shapes():
        if s.layer == BoardLayer.BL_Edge_Cuts:
            h.update(s._proto.SerializeToString())
    return h.hexdigest()


# The generators whose result depends on the items near the area: parts, tracks, vias, zones.
NEAR_KINDS = ("edge",)
# An item farther than this from the area cannot change what the area draws. The widest keep-out
# of the edge generator is 0.6 mm past an item with the default via (wb_edge.compute_strip).
NEAR_MM = 2.0

_near_cache: dict = {}  # (area id, area outline key) -> {item id: (item key, near)}


class NearItems:
    """The board items, without the Workbench areas and what they drew, keyed for a signature.

    For each area, key() hashes the items within NEAR_MM of the area outline, in two keys: the
    parts, zones, drawings and texts, then the tracks and vias. An item that moves next to an
    area, or away from it, changes a key, so the panel redraws the area. The panel waits longer
    after a change of tracks, so it does not redraw at each click of the router. The fill of a
    zone is not in a key: a refill would otherwise start the next redraw.
    """

    def __init__(self, board, groups, zones):
        ours = {i for _g, members in groups.values() for i in members}
        routes = list(board.get_tracks()) + list(board.get_vias())
        self.route_ids = {r.id.value for r in routes}
        items = list(board.get_footprints()) + routes
        items += [s for s in board.get_shapes()]
        items += [t for t in board.get_text()]
        items += [z for z in zones if not (z.is_rule_area() and wb_areas.is_area_name(z.name))]
        self.board = board
        self.items = {}
        for it in items:
            i = it.id.value
            if i in ours:
                continue
            p = type(it._proto)()
            p.CopyFrom(it._proto)
            for f in ("filled_polygons",):
                if f in p.DESCRIPTOR.fields_by_name:
                    p.ClearField(f)
            self.items[i] = (it, hashlib.sha1(p.SerializeToString()).hexdigest())
        self._boxes = {}

    def _box(self, ids):
        need = [i for i in ids if i not in self._boxes]
        if need:
            objs = [self.items[i][0] for i in need]
            for i, bb in zip(need, self.board.get_item_bounding_box(objs)):
                self._boxes[i] = None if bb is None else (
                    bb.pos.x, bb.pos.y, bb.pos.x + bb.size.x, bb.pos.y + bb.size.y)
        return [self._boxes[i] for i in ids]

    def key(self, zone):
        """(parts key, tracks key) for the items near the area of zone."""
        rings = zone_rings(zone)
        cache = _near_cache.setdefault((zone.id.value, _outline_key(zone)), {})
        changed = [i for i, (_it, k) in self.items.items() if cache.get(i, (None,))[0] != k]
        reach = round(NEAR_MM * NM)
        for i, bb in zip(changed, self._box(changed)):
            cache[i] = (self.items[i][1], bb is not None and _rect_near(bb, rings, reach))
        for i in list(cache):
            if i not in self.items:
                del cache[i]
        parts, route = hashlib.sha1(), hashlib.sha1()
        for i in sorted(i for i, (_k, near) in cache.items() if near):
            (route if i in self.route_ids else parts).update((i + cache[i][0]).encode())
        return parts.hexdigest(), route.hexdigest()


def _rect_near(bb, rings, reach) -> bool:
    """True if the box, grown by reach, touches the polygon (outline and holes, in nm)."""
    x0, y0, x1, y1 = bb[0] - reach, bb[1] - reach, bb[2] + reach, bb[3] + reach
    for ring in rings:
        for k in range(len(ring)):
            ax, ay = ring[k]
            bx, by = ring[(k + 1) % len(ring)]
            if _seg_hits_rect(ax, ay, bx, by, x0, y0, x1, y1):
                return True
    # No edge of the polygon reaches the box: the box is wholly inside or wholly outside.
    return _inside(((x0 + x1) / 2, (y0 + y1) / 2), rings)


def _seg_hits_rect(ax, ay, bx, by, x0, y0, x1, y1) -> bool:
    """Liang-Barsky clip of the segment a-b against the box."""
    t0, t1 = 0.0, 1.0
    dx, dy = bx - ax, by - ay
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if p == 0:
            if q < 0:
                return False
        else:
            r = q / p
            if p < 0:
                t0 = max(t0, r)
            else:
                t1 = min(t1, r)
            if t0 > t1:
                return False
    return True


def _inside(pt, rings) -> bool:
    """Even-odd test over all rings: inside the outline and outside every hole."""
    x, y = pt
    c = False
    for ring in rings:
        n = len(ring)
        for k in range(n):
            (ax, ay), (bx, by) = ring[k], ring[(k + 1) % n]
            if (ay > y) != (by > y) and x < ax + (bx - ax) * (y - ay) / (by - ay):
                c = not c
    return c


def orphan_groups(board, areas) -> dict:
    """The groups of areas that no longer exist: the designer deleted the area."""
    live = {a.id for a in areas}
    return {k: v for k, v in workbench_groups(board).items() if k not in live}


# ------------------------------------------------------------------ pcbnew side
def load_geometry(board, drop_ids):
    """The open board as a pcbnew BOARD, without the items in drop_ids."""
    import wx
    wx.Log.EnableLogging(False)
    import pcbnew
    # Drop the items in the text, not with BOARD.Remove: a removed zone leaves a dead SWIG
    # object in the list that BOARD.Zones() returns (KiCad 10.0.8, 2026-12-10).
    text = drop_items(board.get_as_string(), set(drop_ids))
    path = os.path.join(tempfile.mkdtemp(prefix="workbench-"), "board.kicad_pcb")
    with open(path, "w") as f:
        f.write(text)
    return pcbnew.LoadBoard(path)


_BLOCK = re.compile(r"\t\((via|zone|segment|arc|group)( [^\n]*)?\n.*?\n\t\)\n", re.S)
_UUID = re.compile(r'\n\t\t\(uuid "([0-9a-f-]+)"\)')


def drop_items(text: str, ids: set) -> str:
    """Remove the top-level items whose uuid is in ids from a .kicad_pcb text."""
    if not ids:
        return text
    out, pos = [], 0
    for m in _BLOCK.finditer(text):
        u = _UUID.search(m.group(0))
        if u and u.group(1) in ids:
            out.append(text[pos:m.start()])
            pos = m.end()
    out.append(text[pos:])
    return "".join(out)


def _line_class(name: str):
    """The net class of an enabled line area name, or None."""
    try:
        kind, p = wb_areas.parameters(name)
    except wb_areas.AreaError:
        return None
    return p["class"] if kind == "line" and p["enabled"] else None


def compute(pcb, areas):
    """{area id: (vias, zones, info, tracks)} for the drawing areas, on the pcbnew board."""
    import wb_edge
    import wb_line
    import wb_pour
    keep_mask = [z.Outline().CloneDropTriangulation() for z in pcb.Zones()
                 if z.GetIsRuleArea() and z.GetZoneName().startswith(wb_areas.PREFIX + "keepmask")
                 and "enabled=no" not in z.GetZoneName().split()]
    by_id = {z.m_Uuid.AsString(): z for z in pcb.Zones()}
    out = {}
    for a in areas:
        if a.kind not in DRAWING_KINDS or a.id not in by_id:
            continue
        if not a.params.get("enabled", True):
            out[a.id] = ([], [], [], [])        # write() removes what the area drew
            continue
        outline = by_id[a.id].Outline().CloneDropTriangulation()
        if a.kind == "edge":
            vias, zones, n = wb_edge.compute_strip(pcb, a.params, outline, keep_mask)
            out[a.id] = (vias, zones, n, [])
        elif a.kind == "line":
            nets = a.params.get("_nets", [])
            others = [z.Outline().CloneDropTriangulation() for z in pcb.Zones()
                      if z.GetIsRuleArea() and z.m_Uuid.AsString() != a.id
                      and _line_class(z.GetZoneName()) == a.params["class"]]
            out[a.id] = res = wb_line.compute_line(pcb, a.params, outline, nets, others)
            n = wb_line.shared_tracks(pcb, a.params, outline, others, nets)
            if n:
                res[2].append(f"{n} track(s) of this line lie in another line area of {a.params['class']} too: "
                              f"both areas draw them. Move an area off them, or disable one.")
        else:
            vias, zones, n = wb_pour.compute_pour(pcb, a.params, outline)
            out[a.id] = (vias, zones, n, [])
    return out

def _kiid(value: str) -> KIID:
    k = KIID()
    k.value = value
    return k


def _polyline(ring) -> PolyLine:
    pl = PolyLine()
    for x, y in ring:
        pl.append(PolyLineNode.from_point(Vector2.from_xy(round(x * NM), round(y * NM))))
    pl.closed = True
    return pl


def _zone(name, net, layers, priority, rings, *rest) -> Zone:
    """A copper zone from a generator tuple. An optional dict before nets sets clearance and width."""
    extra, nets = (rest[0], rest[1]) if len(rest) == 2 else ({}, rest[0])
    z = Zone()
    z.type = bt.ZT_RULE_AREA if extra.get("keepout") else bt.ZT_COPPER
    z.layers = [layer_from_canonical_name(l) for l in layers]
    p = PolygonWithHoles()
    p.outline = _polyline(rings[0])
    for hole in rings[1:]:
        p.add_hole(_polyline(hole))
    z.outline = p
    z.name = name
    if extra.get("keepout"):        # a rule area: keepout is True or names what it keeps out
        keep = extra["keepout"]
        keep = ("copper", "tracks") if keep is True else keep
        ra = z._proto.rule_area_settings
        for what in keep:           # copper (pours), tracks, vias, pads, footprints
            setattr(ra, "keepout_" + what, True)
        return z
    z.priority = priority
    cs = z._proto.copper_settings
    cs.connection.zone_connection = bt.ZCS_FULL
    cs.clearance.value_nm = round(extra.get("clearance", 0.2) * NM) if net else 0
    cs.min_thickness.value_nm = round(extra.get("min_thickness", 0.25) * NM)
    cs.island_mode = bt.IRM_ALWAYS
    if net:
        z.net = nets[net]
    return z


def _via(x, y, p, nets) -> Via:
    v = Via()
    v.position = Vector2.from_xy(round(x * NM), round(y * NM))
    v.diameter = round(p["via_d"] * NM)
    v.drill_diameter = round(p["via_drill"] * NM)
    v.net = nets[p["net"]]
    return v


def _track(x0, y0, x1, y1, width, layer, net, nets) -> Track:
    t = Track()
    t.start = Vector2.from_xy(round(x0 * NM), round(y0 * NM))
    t.end = Vector2.from_xy(round(x1 * NM), round(y1 * NM))
    t.width = round(width * NM)
    t.layer = layer_from_canonical_name(layer)
    t.net = nets[net]
    return t


def _track_key(t) -> tuple:
    return (round(t.start.x / 1000), round(t.start.y / 1000), round(t.end.x / 1000), round(t.end.y / 1000),
            round(t.width / 1000), t.layer, t.net.name)


def _ring_key(nodes) -> tuple:
    return tuple((round(n.point.x_nm / 1000), round(n.point.y_nm / 1000)) for n in nodes)


def drawn_key(board, area: Area) -> tuple:
    """What the area drew on the board: its vias and its zone outlines, in micrometres."""
    if not area.drawn:
        return (), ()
    items = board.get_items_by_id([_kiid(i) for i in area.drawn])
    vias, zones = [], []
    for it in items:
        p = it._proto
        if isinstance(it, Track):
            vias.append(_track_key(it))
        elif isinstance(it, Via):
            vias.append((round(p.position.x_nm / 1000), round(p.position.y_nm / 1000),
                         round(it.diameter / 1000), round(it.drill_diameter / 1000), it.net.name))
        elif isinstance(it, Zone):
            for poly in p.outline.polygons:
                zones.append((p.name, tuple(sorted(p.layers)), it.net.name if it.net else "",
                              _ring_key(poly.outline.nodes)) + tuple(_ring_key(h.nodes) for h in poly.holes))
    return tuple(sorted(vias)), tuple(sorted(zones))


def result_key(area: Area, result, nets) -> tuple:
    """The same key for a generator result, built the way write() builds the items."""
    vias, zones, _n, tracks = result[:4]
    new = ([_via(x, y, area.params, nets) for x, y in vias] + [_zone(*z, nets) for z in zones]
           + [_track(*t, nets) for t in tracks])
    v_out, z_out = [], []
    for it in new:
        p = it._proto
        if isinstance(it, Track):
            v_out.append(_track_key(it))
        elif isinstance(it, Via):
            v_out.append((round(p.position.x_nm / 1000), round(p.position.y_nm / 1000),
                          round(it.diameter / 1000), round(it.drill_diameter / 1000), it.net.name))
        else:
            for poly in p.outline.polygons:
                z_out.append((p.name, tuple(sorted(p.layers)), it.net.name if it.net else "",
                              _ring_key(poly.outline.nodes)) + tuple(_ring_key(h.nodes) for h in poly.holes))
    return tuple(sorted(v_out)), tuple(sorted(z_out))


def up_to_date(board, area: Area, result) -> bool:
    """True if the area already drew this result, so a redraw would change nothing."""
    nets = {n.name: n for n in board.get_nets()}
    if not area.params.get("enabled", True):
        return not area.group_id and not area.drawn
    if area.params.get("net") not in nets or (len(result) > 4 and result[4]):
        return False
    return drawn_key(board, area) == result_key(area, result, nets)


FILL_ACTION = "pcbnew.ZoneFiller.zoneFill"


def fill_zones(board, zone_ids, wait_s: float = 30.0) -> None:
    """Fill only these zones with the KiCad zone filler, through the Fill Zone action.

    KiCad 10.0.8 builds no connections from a fill that comes through the API: after a redraw
    with such fills the CE Dongle V3.4 board showed 283 unrouted items, after Fill Zone on the
    strip zones 5 (2026-12-10). RefillZones through the API fills only all zones. The action
    works on the selection, so the designer's selection comes back afterwards.
    """
    from kipy.proto.common import commands
    if not zone_ids:
        return
    before = list(board.get_selection())
    zones = board.get_items_by_id([_kiid(i) for i in zone_ids])
    board.clear_selection()
    try:
        board.add_to_selection(zones)
        cmd = commands.RunAction()
        cmd.action = FILL_ACTION
        board._kicad.send(cmd, commands.RunActionResponse)
        _wait_idle(board, wait_s)
    finally:
        board.clear_selection()
        if before:
            board.add_to_selection(before)


def _wait_idle(board, wait_s):
    from google.protobuf.empty_pb2 import Empty
    from kipy.proto.common.commands.base_commands_pb2 import Ping
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        try:
            board._kicad.send(Ping(), Empty)
            return
        except Exception as e:      # busy while the filler runs
            if "busy" not in str(e).lower():
                raise
            time.sleep(0.05)


def write(board, area: Area, result, wait_s: float = 5.0, zone_ids=None) -> str:
    """Replace what the area drew. Two commits: the items, then their group.

    The ids of the new zones go into zone_ids, if given, for fill_zones."""
    vias, zones, n_free, tracks = result[:4]
    fixes = result[4] if len(result) > 4 else []
    if not area.params.get("enabled", True):
        old = [_kiid(i) for i in area.drawn] + ([_kiid(area.group_id)] if area.group_id else [])
        if old:
            commit = _begin(board, wait_s)
            board.remove_items_by_id(old)
            board.push_commit(commit, f"Layout Workbench: disable {area.name}")
        return f"{area.name}: disabled, removed {len(area.drawn)} items"
    nets = {n.name: n for n in board.get_nets()}
    if area.params["net"] not in nets:
        return f"{area.name}: no net {area.params['net']!r} on the board"
    if fixes:                       # copper=tracks: the line track ends that left their pads
        _move_track_ends(board, fixes, area.name, wait_s)
    new = ([_via(x, y, area.params, nets) for x, y in vias] + [_zone(*z, nets) for z in zones]
           + [_track(*t, nets) for t in tracks])
    old = [_kiid(i) for i in area.drawn] + ([_kiid(area.group_id)] if area.group_id else [])
    commit = _begin(board, wait_s)
    try:
        if old:
            board.remove_items_by_id(old)
        made = board.create_items(new) if new else []
    except Exception:
        board.drop_commit(commit)
        raise
    board.push_commit(commit, f"Layout Workbench: {area.name}")
    if zone_ids is not None:
        zone_ids.extend(m.id.value for m in made if isinstance(m, Zone) and not m.is_rule_area())
    commit = _begin(board, wait_s)
    g = Group()
    g._proto.name = wb_areas.group_name(area.id)
    g.items = made
    board.create_items(g)
    board.push_commit(commit, f"Layout Workbench: group of {area.name}")
    if area.kind == "line":          # n_free holds the notes of the line generator
        text = (f"{area.name}: {len(tracks)} tracks, {len(vias)} fence vias, "
                f"{sum(1 for z in zones if z[0] == 'LINE_CU')} line zones")
        return "\n".join([text] + [f"  note: {w}" for w in n_free])
    if area.kind == "pour":          # n_free holds the warnings of the pour generator
        text = f"{area.name}: {len(zones)} zone{'' if len(zones) == 1 else 's'} on {', '.join(zones[0][2]) if zones else 'no layer'}"
        return "\n".join([text] + [f"  warning: {w}" for w in n_free])
    return f"{area.name}: {len(vias)} vias on {n_free} free stretches, {len(zones)} zones"


def _move_track_ends(board, fixes, label: str, wait_s: float = 5.0) -> None:
    """Move track ends: fixes holds (track id, 0 for the start or 1 for the end, x mm, y mm).
    An end of None removes the track: a stub of a few um at a pad."""
    by_id, gone = {}, []
    for tid, i, x, y in fixes:
        if i is None:
            gone.append(tid)
        else:
            by_id.setdefault(tid, []).append((i, x, y))
    tracks = [t for t in board.get_tracks() if t.id.value in by_id]
    for t in tracks:
        for i, x, y in by_id[t.id.value]:
            v = Vector2.from_xy(round(x * NM), round(y * NM))
            if i == 0:
                t.start = v
            else:
                t.end = v
    if tracks or gone:
        commit = _begin(board, wait_s)
        if gone:
            board.remove_items_by_id([_kiid(i) for i in gone])
        if tracks:
            board.update_items(tracks)
        board.push_commit(commit, f"Layout Workbench: track ends of {label} into their pads")


def erase(board, group_id: str, members: list, label: str, wait_s: float = 5.0) -> None:
    commit = _begin(board, wait_s)
    board.remove_items_by_id([_kiid(i) for i in members] + [_kiid(group_id)])
    board.push_commit(commit, f"Layout Workbench: remove {label}")


def _begin(board, wait_s):
    """Begin a commit. While KiCad is busy (a drag in progress), wait up to wait_s."""
    end = time.monotonic() + wait_s
    while True:
        try:
            return board.begin_commit()
        except Exception as e:
            if "busy" not in str(e).lower() or time.monotonic() > end:
                raise
            time.sleep(0.2)


# ------------------------------------------------------------------ area editing
EDGE_REACH_MM = 2.5     # an edge area reaches this far outside the board edge
INNER_MARGIN_MM = 1.0   # an edge area reaches this far inside the strip
POUR_AREA_MM = 1.0      # a new pour area runs this far outside the board outline


def outlines_from_selection(board, kind: str) -> list:
    """The polygons of a new area, from the selection in the PCB editor.

    Each polygon is a list of rings in mm: the outline, then its holes.
    edge: a band along the selected Edge.Cuts shapes, or along the whole board outline when
    none is selected. The band reaches EDGE_REACH_MM outside the edge and past the strip inside.
    keepmask: the courtyards of the selected footprints.
    linesel: a narrow outline over the selected tracks (wb_line.selection_area).
    """
    import pcbnew
    import wb_edge
    ids = {i.id.value for i in board.get_selection()}
    pcb = load_geometry(board, ())
    FM = pcbnew.FromMM
    if kind == "edge":
        _, params = wb_areas.parameters(wb_areas.PREFIX + "edge", board_defaults(board))
        inner = max(params["ring_w"], params["mask_w"],
                    params["via_offset"] + params["via_d"] / 2) + INNER_MARGIN_MM
        shapes = [d for d in pcb.GetDrawings()
                  if d.GetLayer() == pcbnew.Edge_Cuts and d.m_Uuid.AsString() in ids]
        poly = edge_band(pcb, shapes, EDGE_REACH_MM, inner)
    elif kind in ("pour", "line"):
        # The area follows the whole board outline, 1 mm outside it. The cut-outs stay in the
        # pour outline, which the generator takes from Edge.Cuts at each redraw.
        poly = pcbnew.SHAPE_POLY_SET()
        if not pcb.GetBoardPolygonOutlines(poly, True):
            raise ValueError("KiCad cannot make a closed board outline from Edge.Cuts.")
        poly.Inflate(FM(POUR_AREA_MM), pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS, FM(SIMPLIFY_MM / 2))
        outer = pcbnew.SHAPE_POLY_SET()
        for i in range(poly.OutlineCount()):
            outer.AddOutline(poly.COutline(i))
        poly = outer
    elif kind == "linesel":
        import wb_line
        tracks = [t for t in pcb.GetTracks() if t.m_Uuid.AsString() in ids
                  and t.Type() in (pcbnew.PCB_TRACE_T, pcbnew.PCB_ARC_T)]
        if not tracks:
            raise ValueError("Select the guide tracks of the line, then click again.")
        out = wb_line.selection_rings(tracks)
        if not out:
            raise ValueError("The selection gives no area.")
        return out
    elif kind == "keepmask":
        fps = [f for f in pcb.GetFootprints() if f.m_Uuid.AsString() in ids]
        if not fps:
            raise ValueError("Select the parts whose courtyard keeps the solder mask, then click again.")
        poly = pcbnew.SHAPE_POLY_SET()
        for f in fps:
            for lay in (pcbnew.F_CrtYd, pcbnew.B_CrtYd):
                wb_edge.add(poly, f.GetCourtyard(lay))
        poly.Simplify()
    else:
        raise ValueError(f"no area tool for {kind!r}")
    out = []
    for i in range(poly.OutlineCount()):
        rings = [simplify_ring(wb_edge.chain(poly.COutline(i)))]
        rings += [simplify_ring(wb_edge.chain(poly.CHole(i, h))) for h in range(poly.HoleCount(i))]
        rings = [r for r in rings if len(r) >= 3]
        if rings and len(rings[0]) >= 3:
            out.append(rings)
    if not out:
        raise ValueError("The selection gives no area.")
    return out


def edge_band(pcb, shapes, reach_mm: float, inner_mm: float):
    """The band from reach_mm outside the board edge to inner_mm inside it.

    With shapes, the band follows those Edge.Cuts shapes only. Without, it follows the whole
    board outline, the cut-outs included.
    """
    import pcbnew
    FM = pcbnew.FromMM
    err = FM(SIMPLIFY_MM / 2)
    board = pcbnew.SHAPE_POLY_SET()
    if not pcb.GetBoardPolygonOutlines(board, True):
        raise ValueError("KiCad cannot make a closed board outline from Edge.Cuts.")
    grown = board.CloneDropTriangulation()
    grown.Inflate(FM(reach_mm), pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS, err)
    shrunk = board.CloneDropTriangulation()
    shrunk.Inflate(-FM(inner_mm), pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS, err)
    band = grown
    band.BooleanSubtract(shrunk)
    if shapes:
        near = pcbnew.SHAPE_POLY_SET()
        for d in shapes:
            d.TransformShapeToPolygon(near, pcbnew.Edge_Cuts, FM(max(reach_mm, inner_mm) + 0.5),
                                      err, pcbnew.ERROR_OUTSIDE)
        near.Simplify()
        band.BooleanIntersection(near)
    band.Simplify()
    return band


def class_of_selection(board) -> str:
    """The one net class, other than Default, of the selected tracks and pads."""
    nets = {i.net.name for i in board.get_selection() if getattr(i, "net", None) is not None and i.net.name}
    if not nets:
        raise ValueError("Select a guide track of the net class of the line, then click again.")
    classes = set()
    for nc in board.get_netclass_for_nets([n for n in board.get_nets() if n.name in nets]).values():
        classes |= {c.strip() for c in nc.name.split(",") if c.strip() != "Default"}
    if len(classes) != 1:
        raise ValueError(f"The selection is in the net classes {sorted(classes) or ['Default']}. "
                         f"Select tracks of one class, which the schematic sets.")
    return classes.pop()


has_diff_pairs = wb_areas.has_diff_pairs
line_conflicts = wb_areas.line_conflicts
RULES_BEGIN = wb_areas.RULES_BEGIN
RULES_END = wb_areas.RULES_END
line_rules_text = wb_areas.line_rules_text
write_line_rules = wb_areas.write_line_rules


def line_area_name(board, on_selection: bool) -> str:
    """The name of a new line area: the net class of the selection. Differential pair classes start
    as type=diff_cpw with the class's diff_pair_track_width and diff_pair_gap and target=90.
    An area on the selection of tracks wider than a guide (or a diff pair) gets copper=tracks."""
    cls = class_of_selection(board)
    name = f"{wb_areas.PREFIX}line class={cls}"
    cls_nets = [n for n, nc in board.get_netclass_for_nets([n for n in board.get_nets() if n.name]).items()
                if cls in {c.strip() for c in nc.name.split(",")}]
    is_diff = has_diff_pairs(cls_nets)
    if is_diff:
        found = [nc for nc in board.get_project().get_net_classes() if nc.name == cls]
        w_mm, s_mm = 0.2, 0.15
        if found:
            bs = found[0]._proto.board
            if bs.HasField("diff_pair_track_width") and bs.diff_pair_track_width.value_nm > 0:
                w_mm = round(bs.diff_pair_track_width.value_nm / NM, 4)
            if bs.HasField("diff_pair_gap") and bs.diff_pair_gap.value_nm > 0:
                s_mm = round(bs.diff_pair_gap.value_nm / NM, 4)
        name += f" type=diff_cpw w={w_mm:g} s={s_mm:g} target=90 copper=tracks"
    elif on_selection:
        _, p = wb_areas.parameters(name, board_defaults(board))
        widths = [i.width for i in board.get_selection() if isinstance(i, (Track, ArcTrack))]
        if widths and min(widths) > round(p["guide_max"] * NM):
            name += " copper=tracks"
    return name


def create_areas(board, name: str, polygons: list) -> list:
    """Create one rule area per polygon (outline, then holes), with no keepout flag."""
    layers = [l for l in board.get_enabled_layers() if l in _COPPER]
    if not layers:
        # KiCad drops a zone with no layer and reports no error (KiCad 10.0.8, 2026-12-10).
        raise ValueError("The board has no enabled copper layer.")
    zones = []
    for rings in polygons:
        z = Zone()
        z.type = bt.ZT_RULE_AREA
        z.layers = layers
        p = PolygonWithHoles()
        p.outline = _polyline(rings[0])
        for hole in rings[1:]:
            p.add_hole(_polyline(hole))
        z.outline = p
        z.name = name
        zones.append(z)
    commit = _begin(board, 5.0)
    made = board.create_items(zones)
    board.push_commit(commit, f"Layout Workbench: add {name}")
    return [m.id.value for m in made]


def rename_area(board, area_id: str, name: str) -> None:
    z = board.get_items_by_id([_kiid(area_id)])[0]
    z.name = name
    commit = _begin(board, 5.0)
    board.update_items(z)
    board.push_commit(commit, f"Layout Workbench: {name}")


def remove_area(board, area: Area) -> None:
    ids = [_kiid(area.id)] + [_kiid(i) for i in area.drawn] + ([_kiid(area.group_id)] if area.group_id else [])
    commit = _begin(board, 5.0)
    board.remove_items_by_id(ids)
    board.push_commit(commit, f"Layout Workbench: remove {area.name}")


def select(board, area_id: str) -> None:
    items = board.get_items_by_id([_kiid(area_id)])
    board.clear_selection()
    board.add_to_selection(items)


_COPPER = {BoardLayer.Value(n) for n in BoardLayer.keys() if n.endswith("_Cu")}


# --- The rules of a line ------------------------------------------------------------------
# The panel writes the rules of a line area in two places:
# 1. The net class (Board Setup > Net Classes): track width w and clearance gap (plus diff pair
#    width and gap for diff/diff_cpw). KiCad takes them at once through the IPC API (SetNetClasses,
#    KiCad 10.0.8, 2026-12-10), and the next save writes them to the .kicad_pro.
# 2. A block in the .kicad_dru, between two marker lines. KiCad does not read the file again on
#    its own: the user must open Board Setup and click OK (KiCad 10.0.8, 2026-12-10).


def set_net_class(board, cls: str, width_mm: float, clearance_mm: float,
                  diff_gap_mm: float | None = None) -> str | None:
    """Set the track width and the clearance of a net class (plus diff pair width and gap when
    diff_gap_mm is set). Returns what changed, or None."""
    from kipy.proto.common.commands import project_commands_pb2 as pc
    from kipy.proto.common.types.base_types_pb2 import MapMergeMode
    from google.protobuf.empty_pb2 import Empty
    found = [nc for nc in board.get_project().get_net_classes() if nc.name == cls]
    if not found:
        raise ValueError(f"no net class {cls!r}: add it in the schematic, Schematic Setup > Net Classes")
    p = found[0]._proto
    bs = p.board
    want_w = round(width_mm * NM)
    want_c = round((min(diff_gap_mm, clearance_mm) if diff_gap_mm is not None else clearance_mm) * NM)
    old_w = bs.track_width.value_nm if bs.HasField("track_width") else None
    old_c = bs.clearance.value_nm if bs.HasField("clearance") else None
    if diff_gap_mm is None:
        if old_w == want_w and old_c == want_c:
            return None
        bs.track_width.value_nm = want_w
        bs.clearance.value_nm = want_c
    else:
        want_s = round(diff_gap_mm * NM)
        old_dw = bs.diff_pair_track_width.value_nm if bs.HasField("diff_pair_track_width") else None
        old_ds = bs.diff_pair_gap.value_nm if bs.HasField("diff_pair_gap") else None
        if old_w == want_w and old_c == want_c and old_dw == want_w and old_ds == want_s:
            return None
        bs.track_width.value_nm = want_w
        bs.clearance.value_nm = want_c
        bs.diff_pair_track_width.value_nm = want_w
        bs.diff_pair_gap.value_nm = want_s
    cmd = pc.SetNetClasses()
    cmd.net_classes.append(p)
    cmd.merge_mode = MapMergeMode.MMM_MERGE
    board._kicad.send(cmd, Empty)
    fmt = lambda v: "-" if v is None else f"{v / NM:g}"        # noqa: E731
    if diff_gap_mm is not None:
        return (f"net class {cls}: diff width {width_mm:g} mm, diff gap {diff_gap_mm:g} mm, "
                f"clearance {min(diff_gap_mm, clearance_mm):g} mm")
    return (f"net class {cls}: track width {fmt(old_w)} > {width_mm:g} mm, "
            f"clearance {fmt(old_c)} > {clearance_mm:g} mm")


def rules_file(board) -> str:
    import os.path
    project = board.get_project()
    return os.path.join(project.path, project.name + ".kicad_dru")


def apply_line_rules(board, area: Area) -> list:
    """Set the net class and the rule file of a line area. Returns the lines for the log.

    Two enabled line areas of one class with a different w or gap would overwrite each other's
    values at each redraw. The panel then writes nothing for that class and says so."""
    p = area.params
    names = [z.name for z in board.get_zones() if z.is_rule_area() and wb_areas.is_area_name(z.name)]
    clash = line_conflicts(names, board_defaults(board)).get(p["class"])
    if clash:
        vals = ", ".join(
            f"w={c[0]:g} gap={c[1]:g} s={c[2]:g}" if len(c) == 3 else f"w={c[0]:g} gap={c[1]:g}"
            for c in clash)
        return [f"warning: the line areas of {p['class']} ask for {vals}. The net class and "
                f"{os.path.basename(rules_file(board))} hold one value per class: the panel leaves both "
                f"as they are. Give every line area of {p['class']} the same w, gap and s."]
    out = []
    diff_s = p["s"] if p["type"] in ("diff", "diff_cpw") else None
    changed = set_net_class(board, p["class"], p["w"], p["gap"], diff_gap_mm=diff_s)
    if changed:
        out.append(changed)
    path = rules_file(board)
    if write_line_rules(path, p):
        out.append(f"{os.path.basename(path)}: rules of {p['class']} written. Open Board Setup and click OK, "
                   f"so that KiCad reads them.")
    return out
