"""The KiCad half of Gloss: read the open board through the IPC API into a
`Model`, write the engine's changes back as one commit, and undo that commit.

Facts this module depends on (kicad-python 0.8.0, KiCad 10.0.8):
- `Board.get_pad_shapes_as_polygons` drops the pads that have no shape on a
  layer, so its list does not line up with the pads asked for. `_pad_polys`
  sends the command itself and maps the answer by pad id.
- The API has no call for the design rules. They come from the project file
  (`<board>.kicad_pro`) and the custom rules (`<board>.kicad_dru`) next to it.
  The net class of each net comes from the API, because its patterns are
  KiCad's to resolve.
- KiCad 10 leaves `Net.code` at 0 in the API and names a net by its name.
  `Session._code` numbers the nets for the engine.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from kipy.board import Board
from kipy.board_types import ArcTrack, Track, Via as KVia, to_concrete_board_shape
from kipy.geometry import Vector2
from kipy.proto.board import board_commands_pb2, board_types_pb2
from kipy.util.board_layer import CANONICAL_LAYER_NAMES

from gloss_engine import Changes, Keepout, Model, Pad, Rules, Seg, Via
from gloss_rules import parse_dru

BL = board_types_pb2.BoardLayer
MM = 1_000_000


class KiCadBusy(Exception):
    """KiCad is in a modal dialog or an interactive tool."""


class KiCadGone(Exception):
    """No PCB editor to talk to: KiCad closed, restarted, or no board open."""


# --------------------------------------------------------------------------- geometry

def _p(v) -> Tuple[int, int]:
    """A kipy Vector2 or a proto Vector2 as a point."""
    if hasattr(v, "x_nm"):
        return (int(v.x_nm), int(v.y_nm))
    return (int(v.x), int(v.y))


def _circle(c, r, n=32):
    return [(int(c[0] + r * math.cos(2 * math.pi * i / n)),
             int(c[1] + r * math.sin(2 * math.pi * i / n))) for i in range(n)]


def _arc_pts(a, m, b, step_deg=10.0):
    """Points on the arc through a, m, b, from a to b."""
    ax, ay = a
    bx, by = b
    mx, my = m
    d = 2 * (ax * (my - by) + mx * (by - ay) + bx * (ay - my))
    if abs(d) < 1e-9:
        return [a, b]
    ux = ((ax * ax + ay * ay) * (my - by) + (mx * mx + my * my) * (by - ay) +
          (bx * bx + by * by) * (ay - my)) / d
    uy = ((ax * ax + ay * ay) * (bx - mx) + (mx * mx + my * my) * (ax - bx) +
          (bx * bx + by * by) * (mx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    t0 = math.atan2(ay - uy, ax - ux)
    tm = math.atan2(my - uy, mx - ux)
    t1 = math.atan2(by - uy, bx - ux)

    def ccw(s, e):
        return (e - s) % (2 * math.pi)
    if ccw(t0, tm) <= ccw(t0, t1):
        sweep = ccw(t0, t1)
    else:
        sweep = -ccw(t1, t0)
    n = max(2, int(abs(math.degrees(sweep)) / step_deg) + 1)
    return [(int(ux + r * math.cos(t0 + sweep * i / n)), int(uy + r * math.sin(t0 + sweep * i / n)))
            for i in range(n + 1)]


def _polyline(pl) -> List[Tuple[int, int]]:
    """Points of a proto PolyLine, arcs flattened."""
    pts: List[Tuple[int, int]] = []
    for node in pl.nodes:
        if node.HasField("arc"):
            a = node.arc
            pts.extend(_arc_pts(_p(a.start), _p(a.mid), _p(a.end))[:-1])
        else:
            pts.append(_p(node.point))
    return pts


def _polyset(ps) -> List[List[Tuple[int, int]]]:
    """Outer contours of a proto PolySet."""
    return [_polyline(poly.outline) for poly in ps.polygons]


def _capsule(a, b, w) -> List[Tuple[int, int]]:
    """A track-like stroke as a polygon, the round ends as squares (a little large)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy)
    h = w / 2
    if n == 0:
        return [(a[0] - h, a[1] - h), (a[0] + h, a[1] - h), (a[0] + h, a[1] + h), (a[0] - h, a[1] + h)]
    ux, uy = dx / n * h, dy / n * h
    return [(int(a[0] - ux - uy), int(a[1] - uy + ux)), (int(b[0] + ux - uy), int(b[1] + uy + ux)),
            (int(b[0] + ux + uy), int(b[1] + uy - ux)), (int(a[0] - ux + uy), int(a[1] - uy - ux))]


def _shape_lines(sh) -> List[Tuple[Tuple[int, int], Tuple[int, int]]]:
    """The outline of a graphic shape as straight lines (for Edge.Cuts)."""
    g = sh._proto.shape
    kind = g.WhichOneof("geometry")
    if kind == "segment":
        return [(_p(g.segment.start), _p(g.segment.end))]
    pts: List[Tuple[int, int]] = []
    closed = True
    if kind == "arc":
        pts = _arc_pts(_p(g.arc.start), _p(g.arc.mid), _p(g.arc.end))
        closed = False
    elif kind == "circle":
        c, rp = _p(g.circle.center), _p(g.circle.radius_point)
        pts = _circle(c, math.hypot(rp[0] - c[0], rp[1] - c[1]), 64)
    elif kind == "rectangle":
        (x0, y0), (x1, y1) = _p(g.rectangle.top_left), _p(g.rectangle.bottom_right)
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    elif kind == "polygon":
        out = []
        for c in _polyset(g.polygon):
            out += [(c[i], c[(i + 1) % len(c)]) for i in range(len(c))]
        return out
    elif kind == "bezier":
        bz = g.bezier
        pts = [_p(bz.start), _p(bz.control1), _p(bz.control2), _p(bz.end)]
        closed = False
    if not pts:
        return []
    n = len(pts) if closed else len(pts) - 1
    return [(pts[i], pts[(i + 1) % len(pts)]) for i in range(n)]


def _shape_polys(sh) -> List[List[Tuple[int, int]]]:
    """The area of a graphic shape as polygons (for mask openings)."""
    g = sh._proto.shape
    w = g.attributes.stroke.width.value_nm if g.HasField("attributes") else 0
    kind = g.WhichOneof("geometry")
    if kind == "polygon":
        return _polyset(g.polygon)
    if kind == "rectangle":
        (x0, y0), (x1, y1) = _p(g.rectangle.top_left), _p(g.rectangle.bottom_right)
        h = w // 2
        return [[(min(x0, x1) - h, min(y0, y1) - h), (max(x0, x1) + h, min(y0, y1) - h),
                 (max(x0, x1) + h, max(y0, y1) + h), (min(x0, x1) - h, max(y0, y1) + h)]]
    if kind == "circle":
        c, rp = _p(g.circle.center), _p(g.circle.radius_point)
        return [_circle(c, math.hypot(rp[0] - c[0], rp[1] - c[1]) + w / 2)]
    return [_capsule(a, b, max(w, 1)) for a, b in _shape_lines(sh)]


# --------------------------------------------------------------------------- undo record

@dataclass
class Record:
    """What one Gloss run changed, so that Undo can put it back."""
    message: str
    before: Dict[str, object] = field(default_factory=dict)    # id -> item as it was
    after: Dict[str, Tuple] = field(default_factory=dict)      # id -> key of the item as written
    deleted: List[object] = field(default_factory=list)        # items removed, as they were
    created: Dict[str, Tuple] = field(default_factory=dict)    # id -> key of the new item


def _key(item) -> Tuple:
    if isinstance(item, KVia):
        return ("via", _p(item.position))
    return ("track", _p(item.start), _p(item.end), int(item.width), int(item.layer))


# --------------------------------------------------------------------------- session

class Session:
    """The open board, and the calls Gloss makes to it."""

    def __init__(self, kicad):
        self.kicad = kicad
        self.board: Optional[Board] = None
        self._call(self._attach)
        self.items: Dict[str, object] = {}
        self.nets: Dict[int, object] = {}
        self.codes: Dict[str, int] = {}

    def _code(self, net) -> int:
        """A net number for the engine. The API leaves Net.code at 0 and names
        a net by its name, so Gloss numbers the nets itself. No net is 0."""
        name = net.name if net is not None else ""
        if not name:
            return 0
        if name not in self.codes:
            self.codes[name] = len(self.codes) + 1
            self.nets[self.codes[name]] = net
        return self.codes[name]

    def _attach(self) -> None:
        self.board = self.kicad.get_board()

    @property
    def board_name(self) -> str:
        return self.board.name if self.board else "?"

    def _call(self, fn):
        from kipy.errors import ApiError, ConnectionError as KipyConnectionError
        from kipy.proto.common import ApiStatusCode
        for attempt in (1, 2):
            try:
                return fn()
            except KipyConnectionError as e:
                raise KiCadGone(str(e)) from None
            except ApiError as e:
                if e.code == ApiStatusCode.AS_BUSY:
                    raise KiCadBusy(str(e)) from None
                if e.code == ApiStatusCode.AS_TOKEN_MISMATCH or attempt == 2:
                    raise KiCadGone(str(e)) from None
                # Another board was opened in the PCB editor. Attach and retry.
                try:
                    self._attach()
                except (ApiError, KipyConnectionError) as e2:
                    raise KiCadGone(str(e2)) from None

    # files ------------------------------------------------------------------
    def board_path(self) -> Optional[str]:
        """The .kicad_pcb file of the open board, or None when it has no file."""
        prj = self.board.get_project()
        for d in (prj.path, os.path.dirname(prj.path)):
            if d:
                p = os.path.join(d, self.board.name)
                if os.path.isfile(p):
                    return p
        return None

    # read -------------------------------------------------------------------
    def read_model(self) -> Model:
        return self._call(self._read_model)

    def _read_model(self) -> Model:
        b = self.board
        cu = [L for L in b.get_enabled_layers() if _is_copper(L)]
        cu.sort(key=_copper_order)
        names = {L: CANONICAL_LAYER_NAMES.get(L, str(L)) for L in cu}
        order = [names[L] for L in cu]
        self.items = {}
        segs: Dict[str, Seg] = {}
        vias: Dict[str, Via] = {}
        for t in b.get_tracks():
            tid = t.id.value
            self.items[tid] = t
            if t.layer not in names:
                continue
            frozen = isinstance(t, ArcTrack)
            segs[tid] = Seg(tid, names[t.layer], self._code(t.net), t.width, _p(t.start), _p(t.end),
                            t.locked or frozen, frozen=frozen)
        for v in b.get_vias():
            vid = v.id.value
            self.items[vid] = v
            dr = v.padstack.drill
            i0 = cu.index(dr.start_layer) if dr.start_layer in cu else 0
            i1 = cu.index(dr.end_layer) if dr.end_layer in cu else len(cu) - 1
            span = frozenset(names[L] for L in cu[min(i0, i1):max(i0, i1) + 1])
            vias[vid] = Via(vid, self._code(v.net), _p(v.position), v.diameter, v.drill_diameter, span,
                            v.locked)
        refs = {}
        for fp in b.get_footprints():
            ref = fp.reference_field.text.value
            for p in fp.definition.pads:
                refs[p.id.value] = f"{ref}.{p.number}"
        kpads = list(b.get_pads())
        pads = [Pad(p.id.value, self._code(p.net), _p(p.position), {},
                    int(p.padstack.drill.diameter.x) if p.pad_type == board_types_pb2.PT_PTH or
                    p.pad_type == board_types_pb2.PT_NPTH else 0,
                    refs.get(p.id.value, p.number)) for p in kpads]
        by_id = {p.id: p for p in pads}
        present = b.check_padstack_presence_on_layers(kpads, cu) if kpads else {}
        for L in cu:
            on = [p for p in kpads if present.get(p, {}).get(L)]
            for pid, polys in self._pad_polys(on, L).items():
                by_id[pid].polys[names[L]] = polys
        edges = []
        shapes = list(b.get_shapes())
        for fp in b.get_footprints():
            shapes += [to_concrete_board_shape(s) for s in fp.definition.shapes]
        for sh in shapes:
            if sh.layer == BL.BL_Edge_Cuts:
                edges += _shape_lines(sh)
        keepouts, masks = [], []
        mask_cu = {BL.BL_F_Mask: names.get(BL.BL_F_Cu), BL.BL_B_Mask: names.get(BL.BL_B_Cu)}
        for z in b.get_zones():
            zp = z.proto
            if z.is_rule_area():
                ra = zp.rule_area_settings
                layers = frozenset(names[L] for L in zp.layers if L in names)
                for poly in _polyset(zp.outline):
                    keepouts.append(Keepout(layers, poly, ra.keepout_tracks, ra.keepout_vias))
                continue
            for ml, cl in mask_cu.items():
                if ml in zp.layers and cl:
                    masks += [(cl, poly) for poly in _polyset(zp.outline)]
        for sh in shapes:
            cl = mask_cu.get(sh.layer)
            if cl:
                masks += [(cl, poly) for poly in _shape_polys(sh)]
        rules, extra = self._rules()
        net_names: Dict[int, str] = {}
        net_class: Dict[int, str] = {}
        knets = [n for n in b.get_nets() if n.name]
        classes = b.get_netclass_for_nets(knets) if knets else {}
        for n in knets:
            code = self._code(n)
            net_names[code] = n.name
            nc = classes.get(n.name)
            if nc is None:
                continue
            net_class[code] = nc.name
            if nc.clearance is not None:
                rules.clearance[code] = nc.clearance
            if nc.track_width is not None:
                rules.track_width[code] = nc.track_width
        rules.default_clearance = max(rules.default_clearance,
                                      max(rules.clearance.values() or [0]))
        model = Model(order, segs, vias, pads, edges, keepouts, rules, net_names, net_class, masks)
        if extra:
            model.apply_dru(extra)
        return model

    def _pad_polys(self, kpads, layer) -> Dict[str, List[List[Tuple[int, int]]]]:
        if not kpads:
            return {}
        cmd = board_commands_pb2.GetPadShapeAsPolygon()
        cmd.board.CopyFrom(self.board._doc)
        cmd.layer = layer
        cmd.pads.extend([p.id for p in kpads])
        resp = self.board._kicad.send(cmd, board_commands_pb2.PadShapeAsPolygonResponse)
        out: Dict[str, List[List[Tuple[int, int]]]] = {}
        for pid, poly in zip(resp.pads, resp.polygons):
            out.setdefault(pid.value, []).append(_polyline(poly.outline))
        return out

    def _rules(self) -> Tuple[Rules, Dict[str, int]]:
        """Board rules from the project file, and the custom rules from the .kicad_dru."""
        rules = Rules()
        path = self.board_path()
        extra: Dict[str, int] = {}
        if not path:
            return rules, extra
        base = os.path.splitext(path)[0]
        try:
            with open(base + ".kicad_pro") as f:
                r = json.load(f)["board"]["design_settings"]["rules"]
        except (OSError, ValueError, KeyError):
            r = {}

        def nm(key, default):
            v = r.get(key)
            return int(round(v * MM)) if isinstance(v, (int, float)) else default
        rules.default_clearance = nm("min_clearance", rules.default_clearance)
        rules.edge_clearance = nm("min_copper_edge_clearance", rules.edge_clearance)
        rules.hole_to_hole_same = rules.hole_to_hole_diff = nm("min_hole_to_hole",
                                                               rules.hole_to_hole_same)
        rules.hole_clearance = nm("min_hole_clearance", rules.hole_clearance)
        rules.mask_gap = max(100_000, nm("solder_mask_min_width", 0))
        try:
            with open(base + ".kicad_dru") as f:
                extra = parse_dru(f.read())
        except OSError:
            pass
        return rules, extra

    # selection --------------------------------------------------------------
    def selection(self) -> Tuple[Set[str], Set[int]]:
        """Ids of the selected tracks and vias, and the nets of every selected item."""
        def run():
            ids, nets = set(), set()
            for it in self.board.get_selection():
                if isinstance(it, (Track, ArcTrack, KVia)):
                    ids.add(it.id.value)
                net = getattr(it, "net", None)
                if net is not None and net.name:
                    nets.add(self._code(net))
                if hasattr(it, "definition"):           # a footprint: the nets of its pads
                    for p in it.definition.pads:
                        if p.net.name:
                            nets.add(self._code(p.net))
            return ids, nets
        return self._call(run)

    def select(self, ids: Sequence[str]) -> None:
        def run():
            items = [self.items[i] for i in ids if i in self.items]
            self.board.clear_selection()
            if items:
                self.board.add_to_selection(items)
        self._call(run)

    # write ------------------------------------------------------------------
    def apply(self, ch: Changes, message: str = "Gloss") -> Record:
        return self._call(lambda: self._apply(ch, message))

    def _apply(self, ch: Changes, message: str) -> Record:
        b = self.board
        rec = Record(message)
        upd = []
        for sid, s in ch.modified_segs.items():
            t = self.items[sid]
            rec.before[sid] = Track(proto=t.proto)
            t.start = Vector2.from_xy(*s.a)
            t.end = Vector2.from_xy(*s.b)
            upd.append(t)
        for vid, v in ch.modified_vias.items():
            kv = self.items[vid]
            rec.before[vid] = KVia(proto=kv.proto)
            kv.position = Vector2.from_xy(*v.pos)
            upd.append(kv)
        new = []
        for s in ch.created_segs.values():
            t = Track()
            t.start = Vector2.from_xy(*s.a)
            t.end = Vector2.from_xy(*s.b)
            t.width = s.width
            t.layer = _layer_id(s.layer)
            t.net = self.nets[s.net]
            new.append(t)
        gone = [self.items[sid] for sid in ch.deleted_segs]
        commit = b.begin_commit()
        try:
            if upd:
                for it in b.update_items(upd):
                    rec.after[it.id.value] = _key(it)
            if new:
                for it in b.create_items(new):
                    rec.created[it.id.value] = _key(it)
            if gone:
                rec.deleted = [Track(proto=t.proto) for t in gone]
                b.remove_items(gone)
        except Exception:
            b.drop_commit(commit)
            raise
        b.push_commit(commit, message)
        return rec

    def changed_since(self, rec: Record) -> List[str]:
        """Ids of items that someone changed after the Gloss run."""
        def run():
            ids = list(rec.after) + list(rec.created)
            now = {it.id.value: it for it in self.board.get_items_by_id(
                [self.items[i].id if i in self.items else _kiid(i) for i in ids])} if ids else {}
            bad = []
            for i, key in list(rec.after.items()) + list(rec.created.items()):
                it = now.get(i)
                if it is None or _key(it) != key:
                    bad.append(i)
            return bad
        return self._call(run)

    def undo(self, rec: Record) -> None:
        def run():
            b = self.board
            ids = list(rec.before) + list(rec.created)
            now = {it.id.value: it for it in b.get_items_by_id([_kiid(i) for i in ids])} \
                if ids else {}
            commit = b.begin_commit()
            try:
                back = [it for i, it in rec.before.items() if i in now]
                if back:
                    b.update_items(back)
                drop = [now[i] for i in rec.created if i in now]
                if drop:
                    b.remove_items(drop)
                if rec.deleted:
                    b.create_items(rec.deleted)
            except Exception:
                b.drop_commit(commit)
                raise
            b.push_commit(commit, "Undo " + rec.message)
        self._call(run)

    def refill(self) -> None:
        self._call(lambda: self.board.refill_zones(block=True, max_poll_seconds=120))

    # DRC --------------------------------------------------------------------
    def snapshot(self) -> str:
        return self._call(self.board.get_as_string)

    def kicad_cli(self) -> str:
        try:
            return self._call(lambda: self.kicad.get_kicad_binary_path("kicad-cli"))
        except Exception:
            return shutil.which("kicad-cli") or "kicad-cli"


def run_drc(cli: str, board_text: str, board_path: Optional[str], workdir: str, tag: str) -> dict:
    """Run the KiCad DRC on a board snapshot. Returns the JSON report."""
    name = os.path.splitext(os.path.basename(board_path or "board.kicad_pcb"))[0]
    d = os.path.join(workdir, tag)
    os.makedirs(d, exist_ok=True)
    pcb = os.path.join(d, name + ".kicad_pcb")
    with open(pcb, "w") as f:
        f.write(board_text)
    if board_path:
        for ext in (".kicad_pro", ".kicad_dru"):
            src = os.path.splitext(board_path)[0] + ext
            if os.path.isfile(src):
                shutil.copy(src, os.path.join(d, name + ext))
    out = os.path.join(d, "drc.json")
    subprocess.run([cli, "pcb", "drc", "--severity-all", "--refill-zones", "--format", "json",
                    "-o", out, pcb], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=600)
    with open(out) as f:
        return json.load(f)


def new_workdir() -> str:
    return tempfile.mkdtemp(prefix="gloss-drc-")


# --------------------------------------------------------------------------- layers

def _is_copper(L) -> bool:
    n = CANONICAL_LAYER_NAMES.get(L, "")
    return n.endswith(".Cu")


def _copper_order(L) -> int:
    n = CANONICAL_LAYER_NAMES.get(L, "")
    if n == "F.Cu":
        return 0
    if n == "B.Cu":
        return 1000
    try:
        return int(n[2:-3])
    except ValueError:
        return 999


def _layer_id(name: str):
    for k, v in CANONICAL_LAYER_NAMES.items():
        if v == name:
            return k
    raise KeyError(name)


def _kiid(value: str):
    from kipy.proto.common.types import base_types_pb2
    k = base_types_pb2.KIID()
    k.value = value
    return k
