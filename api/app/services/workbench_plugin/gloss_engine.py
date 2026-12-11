"""Gloss engine: clean up routed tracks without changing the topology.

The engine works on a plain model of the board (Model). An adapter fills the
model from KiCad (the IPC API in gloss_kipy.py, or pcbnew SWIG in
tools/gloss_file.py) and writes the changes back. Units are nanometres.

A change is accepted only when it keeps the clearance to every item of another
net, or when it does not make an existing shortfall worse ("no worse" rule).
The final check is the KiCad DRC, which the adapters can run.
"""
from __future__ import annotations

import copy
import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

import gloss_geom as G
from gloss_geom import Pt

MM = 1_000_000


# --------------------------------------------------------------------------- model

@dataclass
class Seg:
    id: str
    layer: str
    net: int
    width: int
    a: Pt
    b: Pt
    locked: bool = False
    frozen: bool = False        # an arc or another item Gloss must not move


@dataclass
class Via:
    id: str
    net: int
    pos: Pt
    d: int
    drill: int
    layers: FrozenSet[str]
    locked: bool = False


@dataclass
class Pad:
    id: str
    net: int
    pos: Pt
    polys: Dict[str, List[List[Pt]]]    # copper layer -> outer contours
    drill: int = 0                      # hole diameter, 0 for SMD
    name: str = ""

    def area(self) -> float:
        best = 0.0
        for polys in self.polys.values():
            for p in polys:
                a = 0.0
                for i in range(len(p)):
                    x1, y1 = p[i]
                    x2, y2 = p[(i + 1) % len(p)]
                    a += x1 * y2 - x2 * y1
                best = max(best, abs(a) / 2)
        return best


@dataclass
class Keepout:
    layers: FrozenSet[str]
    poly: List[Pt]
    no_tracks: bool
    no_vias: bool


@dataclass
class Rules:
    default_clearance: int = 200_000
    clearance: Dict[int, int] = field(default_factory=dict)     # net -> netclass clearance
    track_width: Dict[int, int] = field(default_factory=dict)   # net -> netclass track width
    edge_clearance: int = 500_000
    hole_to_hole_same: int = 250_000
    hole_to_hole_diff: int = 250_000
    hole_clearance: int = 250_000        # pad hole to copper of another net
    mask_gap: int = 150_000              # copper to a mask opening: min web plus expansion

    def clr(self, n1: int, n2: int) -> int:
        return max(self.clearance.get(n1, self.default_clearance),
                   self.clearance.get(n2, self.default_clearance))


@dataclass
class Model:
    layers: List[str]
    segs: Dict[str, Seg]
    vias: Dict[str, Via]
    pads: List[Pad]
    edges: List[Tuple[Pt, Pt]]
    keepouts: List[Keepout]
    rules: Rules
    net_names: Dict[int, str] = field(default_factory=dict)
    net_class: Dict[int, str] = field(default_factory=dict)
    masks: List[Tuple[str, List[Pt]]] = field(default_factory=list)   # copper layer, mask opening

    def apply_dru(self, limits: Dict[str, int]) -> None:
        r = self.rules
        r.default_clearance = max(r.default_clearance, limits.get("clearance", 0))
        r.edge_clearance = max(r.edge_clearance, limits.get("edge_clearance", 0))
        r.hole_to_hole_same = max(r.hole_to_hole_same, limits.get("hole_to_hole_same", 0))
        r.hole_to_hole_diff = max(r.hole_to_hole_diff, limits.get("hole_to_hole_diff", 0))
        r.hole_clearance = max(r.hole_clearance, limits.get("hole_clearance", 0))
        for n in list(r.clearance):
            r.clearance[n] = max(r.clearance[n], limits.get("clearance", 0))


@dataclass
class Options:
    scope: Optional[Set[str]] = None      # ids of segments and vias; None: whole board
    skip_classes: Set[str] = field(default_factory=set)   # net classes Gloss leaves alone
    fix_ends: bool = True                 # track ends to the pad or via centre
    vias_out_of_pads: bool = True
    via_hole_margin: int = 0              # hole edge to the edge of a pad of its own net.
                                          # The via ring may lie on that pad.
    via_search: int = 1_000_000           # how far a via may move
    thermal_pad_area: int = 2 * MM * MM   # vias in a pad at least this large stay (thermal vias)
    grid: int = 100_000
    snap_vias: bool = True
    snap_tracks: bool = True
    straighten: bool = True
    strength: int = 1                     # 0 weak, 1 normal, 2 strong
    bus: str = "none"                     # none, hug, spread
    bus_max_gap: int = 600_000            # copper gap up to which parallel tracks form a group
    bus_min_overlap: int = 500_000
    bus_max_shift: int = 2 * MM


@dataclass
class Changes:
    modified_segs: Dict[str, Seg] = field(default_factory=dict)
    created_segs: Dict[str, Seg] = field(default_factory=dict)
    deleted_segs: Set[str] = field(default_factory=set)
    modified_vias: Dict[str, Via] = field(default_factory=dict)
    log: List[str] = field(default_factory=list)
    counts: Dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def empty(self) -> bool:
        return not (self.modified_segs or self.created_segs or self.deleted_segs
                    or self.modified_vias)


# --------------------------------------------------------------------------- index

class Index:
    CELL = 500_000

    def __init__(self):
        self.cells: Dict[Tuple[int, int], Set[tuple]] = defaultdict(set)
        self.where: Dict[tuple, List[Tuple[int, int]]] = {}

    def _cells(self, bb):
        c = self.CELL
        for i in range(int(bb[0] // c), int(bb[2] // c) + 1):
            for j in range(int(bb[1] // c), int(bb[3] // c) + 1):
                yield (i, j)

    def add(self, key, bb):
        cells = list(self._cells(bb))
        for cell in cells:
            self.cells[cell].add(key)
        self.where[key] = cells

    def remove(self, key):
        for cell in self.where.pop(key, ()):
            self.cells[cell].discard(key)

    def query(self, bb) -> Set[tuple]:
        out: Set[tuple] = set()
        for cell in self._cells(bb):
            s = self.cells.get(cell)
            if s:
                out |= s
        return out


def _grow(bb, r):
    return (bb[0] - r, bb[1] - r, bb[2] + r, bb[3] + r)


def _rpt(p: Pt) -> Pt:
    return (int(round(p[0])), int(round(p[1])))


def _mm(p: Pt) -> str:
    return f"({p[0] / MM:.3f}, {p[1] / MM:.3f})"


# --------------------------------------------------------------------------- chains

@dataclass
class End:
    kind: str                 # pad, via, tee, free, width
    ref: object = None        # Pad or Via id


@dataclass
class Chain:
    layer: str
    net: int
    width: int
    pts: List[Pt]
    ids: List[str]
    start: End
    end: End
    frozen: bool


class Engine:
    def __init__(self, model: Model, opts: Options):
        self.m = model
        self.o = opts
        self.orig_segs = {k: copy.copy(v) for k, v in model.segs.items()}
        self.orig_vias = {k: copy.copy(v) for k, v in model.vias.items()}
        self.ch = Changes()
        self._new = 0
        r = model.rules
        self.maxclr = max([r.default_clearance, r.edge_clearance, r.hole_to_hole_same,
                           r.hole_to_hole_diff, r.hole_clearance] + list(r.clearance.values()))
        self.skip_nets = {n for n, c in model.net_class.items() if c in opts.skip_classes}
        self.idx = Index()
        for s in model.segs.values():
            self._idx_seg(s)
        for v in model.vias.values():
            self._idx_via(v)
        for i, p in enumerate(model.pads):
            pts = [q for polys in p.polys.values() for poly in polys for q in poly] or [p.pos]
            bb = G.bbox_pts(pts)
            if p.drill:
                bb = _grow((p.pos[0], p.pos[1], p.pos[0], p.pos[1]), p.drill / 2)
                bb = (min(bb[0], G.bbox_pts(pts)[0]), min(bb[1], G.bbox_pts(pts)[1]),
                      max(bb[2], G.bbox_pts(pts)[2]), max(bb[3], G.bbox_pts(pts)[3]))
            self.idx.add(("p", i), bb)
        for i, (a, b) in enumerate(model.edges):
            self.idx.add(("e", i), G.bbox_pts([a, b]))
        for i, k in enumerate(model.keepouts):
            self.idx.add(("k", i), G.bbox_pts(k.poly))
        for i, (_, poly) in enumerate(model.masks):
            self.idx.add(("m", i), G.bbox_pts(poly))

    # ----------------------------------------------------------- index upkeep
    def _idx_seg(self, s: Seg):
        self.idx.remove(("s", s.id))
        self.idx.add(("s", s.id), _grow(G.bbox_pts([s.a, s.b]), s.width / 2))

    def _idx_via(self, v: Via):
        self.idx.remove(("v", v.id))
        self.idx.add(("v", v.id), _grow((v.pos[0], v.pos[1], v.pos[0], v.pos[1]), v.d / 2))

    def _in_scope_seg(self, sid: str) -> bool:
        return self.o.scope is None or sid in self.o.scope

    def _in_scope_via(self, vid: str) -> bool:
        v = self.m.vias.get(vid)
        if v is not None and v.net in self.skip_nets:
            return False
        return self.o.scope is None or vid in self.o.scope

    # ----------------------------------------------------------- clearance
    def _gap_track(self, key, layer, a, b, w, net) -> Optional[Tuple[float, float]]:
        """(gap, required) between a track and one indexed item, or None if not relevant."""
        kind, ref = key
        m = self.m
        if kind == "s":
            s = m.segs.get(ref)
            if s is None or s.layer != layer or (s.net == net and net != 0):
                return None
            return (G.dist_seg_seg(a, b, s.a, s.b) - (w + s.width) / 2, m.rules.clr(net, s.net))
        if kind == "v":
            v = m.vias.get(ref)
            if v is None or layer not in v.layers or (v.net == net and net != 0):
                return None
            return (G.dist_pt_seg(v.pos, a, b) - w / 2 - v.d / 2, m.rules.clr(net, v.net))
        if kind == "p":
            p = m.pads[ref]
            if p.net == net and net != 0:
                return None
            polys = p.polys.get(layer)
            if polys:
                g = min(G.dist_seg_poly(a, b, poly) for poly in polys) - w / 2
                req = m.rules.clr(net, p.net)
                if p.drill:
                    hg = G.dist_pt_seg(p.pos, a, b) - w / 2 - p.drill / 2
                    if hg - m.rules.hole_clearance < g - req:
                        return (hg, m.rules.hole_clearance)
                return (g, req)
            if p.drill:
                return (G.dist_pt_seg(p.pos, a, b) - w / 2 - p.drill / 2, m.rules.hole_clearance)
            return None
        if kind == "e":
            e = m.edges[ref]
            return (G.dist_seg_seg(a, b, e[0], e[1]) - w / 2, m.rules.edge_clearance)
        if kind == "k":
            k = m.keepouts[ref]
            if not k.no_tracks or layer not in k.layers:
                return None
            return (G.dist_seg_poly(a, b, k.poly) - w / 2, 1.0)
        if kind == "m":
            ml, poly = m.masks[ref]
            if ml != layer:
                return None
            return (G.dist_seg_poly(a, b, poly) - w / 2, m.rules.mask_gap)
        return None

    def _track_conflicts(self, layer, a, b, w, net) -> Dict[tuple, float]:
        out = {}
        bb = _grow(G.bbox_pts([a, b]), w / 2 + self.maxclr + 1)
        for key in self.idx.query(bb):
            r = self._gap_track(key, layer, a, b, w, net)
            if r and r[0] < r[1] - 1:
                out[key] = r[0]
        return out

    def _path_ok(self, layer, w, net, new_pts, old_pts) -> bool:
        """New path of one chain: clear, or no worse than the old path, item by item."""
        old = set()
        for i in range(len(old_pts) - 1):
            old.add((old_pts[i], old_pts[i + 1]))
            old.add((old_pts[i + 1], old_pts[i]))
        conflicts: Dict[tuple, float] = {}
        for i in range(len(new_pts) - 1):
            a, b = new_pts[i], new_pts[i + 1]
            if (a, b) in old or a == b:
                continue
            for k, g in self._track_conflicts(layer, a, b, w, net).items():
                conflicts[k] = min(g, conflicts.get(k, math.inf))
        for k, g in conflicts.items():
            before = math.inf
            for i in range(len(old_pts) - 1):
                r = self._gap_track(k, layer, old_pts[i], old_pts[i + 1], w, net)
                if r:
                    before = min(before, r[0])
            if g < before - 1:
                return False
        return True

    def _via_conflicts(self, pos, v: Via, strict_pads: bool) -> Dict[tuple, float]:
        """Items a via at pos would violate. Pads of any net count when strict_pads."""
        m = self.m
        out = {}
        r = v.d / 2
        bb = _grow((pos[0], pos[1], pos[0], pos[1]), r + self.maxclr + 1)
        for key in self.idx.query(bb):
            kind, ref = key
            if kind == "s":
                s = m.segs.get(ref)
                if s is None or s.layer not in v.layers or s.net == v.net:
                    continue
                g = G.dist_pt_seg(pos, s.a, s.b) - r - s.width / 2
                req = m.rules.clr(v.net, s.net)
            elif kind == "v":
                o = m.vias.get(ref)
                if o is None or o.id == v.id:
                    continue
                hole = G.dist(pos, o.pos) - v.drill / 2 - o.drill / 2
                h2h = m.rules.hole_to_hole_same if o.net == v.net else m.rules.hole_to_hole_diff
                if hole < h2h - 1:
                    out[key] = hole
                    continue
                if o.net == v.net or not (o.layers & v.layers):
                    continue
                g = G.dist(pos, o.pos) - r - o.d / 2
                req = m.rules.clr(v.net, o.net)
            elif kind == "p":
                p = m.pads[ref]
                if p.drill:
                    hole = G.dist(pos, p.pos) - v.drill / 2 - p.drill / 2
                    h2h = m.rules.hole_to_hole_same if p.net == v.net else m.rules.hole_to_hole_diff
                    if hole < h2h - 1:
                        out[key] = hole
                        continue
                g, req = math.inf, 0.0
                for layer, polys in p.polys.items():
                    if layer not in v.layers:
                        continue
                    gl = min(G.dist_pt_poly(pos, poly) for poly in polys) - r
                    g = min(g, gl)
                if g == math.inf:
                    continue
                if p.net == v.net and p.net != 0:
                    if not strict_pads:
                        continue
                    g = g + r - v.drill / 2     # only the hole must stay off the pad
                    req = self.o.via_hole_margin
                else:
                    req = m.rules.clr(v.net, p.net)
            elif kind == "e":
                e = m.edges[ref]
                g = G.dist_pt_seg(pos, e[0], e[1]) - r
                req = m.rules.edge_clearance
            elif kind == "k":
                k = m.keepouts[ref]
                if not k.no_vias or not (k.layers & v.layers):
                    continue
                g = G.dist_pt_poly(pos, k.poly) - r
                req = 1.0
            elif kind == "m":
                ml, poly = m.masks[ref]
                if ml not in v.layers:
                    continue
                g = G.dist_pt_poly(pos, poly) - r
                req = m.rules.mask_gap
            else:
                continue
            if g < req - 1:
                out[key] = g
        return out

    # ----------------------------------------------------------- topology
    def _pad_at(self, layer, p, net) -> Optional[int]:
        for key in self.idx.query((p[0], p[1], p[0], p[1])):
            if key[0] != "p":
                continue
            pad = self.m.pads[key[1]]
            if pad.net != net or net == 0:
                continue
            for poly in pad.polys.get(layer, ()):
                if G.point_in_poly(p, poly):
                    return key[1]
        return None

    def _via_at(self, layer, p, net) -> Optional[str]:
        for key in self.idx.query((p[0], p[1], p[0], p[1])):
            if key[0] != "v":
                continue
            v = self.m.vias.get(key[1])
            if v and v.net == net and layer in v.layers and G.dist(v.pos, p) < v.d / 2:
                return v.id
        return None

    def chains(self) -> List[Chain]:
        m = self.m
        ends: Dict[Tuple[str, Pt], List[Tuple[str, int]]] = defaultdict(list)
        for s in m.segs.values():
            ends[(s.layer, s.a)].append((s.id, 0))
            ends[(s.layer, s.b)].append((s.id, 1))
        frozen: Set[str] = set()
        node_end: Dict[Tuple[str, Pt], End] = {}
        for (layer, p), inc in ends.items():
            s0 = m.segs[inc[0][0]]
            net = s0.net
            v = self._via_at(layer, p, net)
            if v:
                node_end[(layer, p)] = End("via", v)
                continue
            pad = self._pad_at(layer, p, net)
            if pad is not None:
                node_end[(layer, p)] = End("pad", pad)
                continue
            if len(inc) == 2:
                s1 = m.segs[inc[1][0]]
                if s0.width != s1.width:
                    node_end[(layer, p)] = End("width")
                continue
            if len(inc) == 1:
                # an end on the body of another track of the net: a tee
                host = None
                for key in self.idx.query((p[0], p[1], p[0], p[1])):
                    if key[0] != "s" or key[1] == s0.id:
                        continue
                    h = m.segs.get(key[1])
                    if h and h.layer == layer and h.net == net and \
                            G.dist_pt_seg(p, h.a, h.b) < 2 and p != h.a and p != h.b:
                        host = h
                        break
                if host is not None:
                    frozen.add(host.id)
                    node_end[(layer, p)] = End("tee")
                else:
                    node_end[(layer, p)] = End("free")
            else:
                node_end[(layer, p)] = End("tee")

        out: List[Chain] = []
        seen: Set[str] = set()

        def walk(start_node, sid) -> Optional[Chain]:
            layer = start_node[0]
            pts = [start_node[1]]
            ids = []
            node = start_node
            cur = sid
            while True:
                s = m.segs[cur]
                ids.append(cur)
                seen.add(cur)
                nxt = s.b if s.a == node[1] else s.a
                pts.append(nxt)
                node = (layer, nxt)
                if node in node_end:
                    break
                inc = [x for x in ends[node] if x[0] != cur]
                if not inc or inc[0][0] in seen:
                    return None
                cur = inc[0][0]
            s0 = m.segs[ids[0]]
            fz = s0.net in self.skip_nets or \
                any(m.segs[i].locked or m.segs[i].frozen or i in frozen for i in ids)
            return Chain(layer, s0.net, s0.width, pts, ids, node_end[start_node],
                         node_end[node], fz)

        for node, inc in ends.items():
            if node not in node_end:
                continue
            for sid, _ in inc:
                if sid in seen:
                    continue
                c = walk(node, sid)
                if c:
                    out.append(c)
        return out

    def _chain_in_scope(self, c: Chain) -> bool:
        return self.o.scope is None or any(i in self.o.scope for i in c.ids)

    # ----------------------------------------------------------- chain edits
    @staticmethod
    def clean(pts: List[Pt]) -> List[Pt]:
        out = [pts[0]]
        for p in pts[1:]:
            if p != out[-1]:
                out.append(p)
        changed = True
        while changed and len(out) > 2:
            changed = False
            for i in range(1, len(out) - 1):
                a, b, c = out[i - 1], out[i], out[i + 1]
                cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
                dot = (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1])
                la, lb = G.dist(a, b), G.dist(b, c)
                if abs(cross) <= 2 * max(la, lb) and dot > 0:
                    del out[i]
                    changed = True
                    break
        return out

    @staticmethod
    def angles_ok(pts: Sequence[Pt]) -> bool:
        """No acute corner: each turn is 90 degrees or less."""
        for i in range(1, len(pts) - 1):
            a, b, c = pts[i - 1], pts[i], pts[i + 1]
            u = (b[0] - a[0], b[1] - a[1])
            v = (c[0] - b[0], c[1] - b[1])
            if u == (0, 0) or v == (0, 0):
                continue
            if u[0] * v[0] + u[1] * v[1] < -1e-6 * math.hypot(*u) * math.hypot(*v):
                return False
        return True

    @staticmethod
    def dirs_ok(old: Sequence[Pt], new: Sequence[Pt]) -> bool:
        if len(old) != len(new):
            return True
        for i in range(len(old) - 1):
            u = G.sub(old[i + 1], old[i])
            v = G.sub(new[i + 1], new[i])
            if u[0] * v[0] + u[1] * v[1] < 0:
                return False
        return True

    def apply_chain(self, c: Chain, new_pts: List[Pt], extra_net=None):
        new_pts = self.clean([_rpt(p) for p in new_pts])
        ids = list(c.ids)
        n = len(new_pts) - 1
        out_ids = []
        for i in range(n):
            a, b = new_pts[i], new_pts[i + 1]
            if i < len(ids):
                s = self.m.segs[ids[i]]
                s.a, s.b = a, b
                self._idx_seg(s)
                out_ids.append(ids[i])
            else:
                self._new += 1
                sid = f"new:{self._new}"
                s = Seg(sid, c.layer, c.net, c.width, a, b)
                self.m.segs[sid] = s
                self._idx_seg(s)
                out_ids.append(sid)
        for sid in ids[n:]:
            self.idx.remove(("s", sid))
            del self.m.segs[sid]
        c.pts = new_pts
        c.ids = out_ids

    def add_track(self, layer, net, width, pts: List[Pt]):
        pts = self.clean([_rpt(p) for p in pts])
        for i in range(len(pts) - 1):
            self._new += 1
            sid = f"new:{self._new}"
            s = Seg(sid, layer, net, width, pts[i], pts[i + 1])
            self.m.segs[sid] = s
            self._idx_seg(s)

    def reanchor(self, c: Chain, at_end: bool, p: Pt, inside=None) -> List[List[Pt]]:
        """Candidate paths of chain c with one end moved to p, best first."""
        pts = list(c.pts) if at_end else list(reversed(c.pts))
        out: List[List[Pt]] = []
        n = len(pts) - 1
        if n >= 2:
            k_last = G.kind_of(pts[-2], pts[-1])
            k_prev = G.kind_of(pts[-3], pts[-2])
            if k_last is not None and k_prev is not None and k_last != k_prev:
                v = G.intersect(k_prev, G.offset(k_prev, pts[-2]), k_last, G.offset(k_last, p))
                if v:
                    cand = pts[:-2] + [v, p]
                    if self.dirs_ok(pts, cand):
                        out.append(cand)
        for back in (1, 2):
            if n - back < 0:
                continue
            base = pts[:n - back + 1]
            for sf in (True, False):
                cand = base[:-1] + G.octo(base[-1], p, sf)
                if cand not in out:
                    out.append(cand)
        res = []
        for cand in out:
            cand = self.clean([_rpt(q) for q in cand])
            if inside is not None and any(inside(q) for q in cand[1:-1]):
                continue        # a corner inside the pad or via: the end would not be clean
            if not at_end:
                cand = list(reversed(cand))
            if self.angles_ok(cand):
                res.append(cand)
        return res

    def _region(self, e: End, layer: str):
        if e.kind == "via":
            v = self.m.vias[e.ref]
            return lambda q, v=v: G.dist(q, v.pos) < v.d / 2
        pad = self.m.pads[e.ref]
        polys = pad.polys.get(layer, ())
        return lambda q, polys=polys: any(G.point_in_poly(q, poly) for poly in polys)

    def _in_mask(self, v: Via) -> bool:
        for key in self.idx.query(_grow((v.pos[0], v.pos[1], v.pos[0], v.pos[1]), v.d / 2)):
            if key[0] == "m":
                ml, poly = self.m.masks[key[1]]
                if ml in v.layers and G.dist_pt_poly(v.pos, poly) < v.d / 2:
                    return True
        return False

    # ----------------------------------------------------------- operations
    def run(self) -> Changes:
        o = self.o
        if o.fix_ends:
            self.op_fix_ends()
        if o.vias_out_of_pads:
            self.op_vias_out_of_pads()
        if o.snap_vias and o.grid:
            self.op_snap_vias()
        if o.fix_ends:
            self.op_fix_ends()
        if o.straighten:
            self.op_straighten()
        if o.bus in ("hug", "spread"):
            self.op_bus(o.bus)
        if o.snap_tracks and o.grid:
            self.op_snap_lines()
        if o.straighten or o.bus != "none" or o.snap_tracks:
            self.op_straighten(quiet=True)
        self._diff()
        return self.ch

    def _diff(self):
        ch = self.ch
        for sid, s0 in self.orig_segs.items():
            s = self.m.segs.get(sid)
            if s is None:
                ch.deleted_segs.add(sid)
            elif (s.a, s.b) != (s0.a, s0.b):
                ch.modified_segs[sid] = s
        for sid, s in self.m.segs.items():
            if sid not in self.orig_segs:
                ch.created_segs[sid] = s
        for vid, v0 in self.orig_vias.items():
            v = self.m.vias[vid]
            if v.pos != v0.pos:
                ch.modified_vias[vid] = v

    # vias ------------------------------------------------------------------
    def _pads_under(self, v: Via, pos: Pt) -> List[int]:
        """Pads of the via's net that its hole touches, and pads of another net
        that its ring touches."""
        out = []
        reach = max(v.d / 2, v.drill / 2 + self.o.via_hole_margin)
        for key in self.idx.query(_grow((pos[0], pos[1], pos[0], pos[1]), reach)):
            if key[0] != "p":
                continue
            p = self.m.pads[key[1]]
            lim = v.drill / 2 + self.o.via_hole_margin if p.net == v.net else v.d / 2
            for layer, polys in p.polys.items():
                if layer in v.layers and any(G.dist_pt_poly(pos, poly) < lim - 1 for poly in polys):
                    out.append(key[1])
                    break
        return out

    def _attached(self, v: Via, chains: List[Chain]) -> List[Tuple[Chain, bool]]:
        out = []
        for c in chains:
            if c.end.kind == "via" and c.end.ref == v.id:
                out.append((c, True))
            if c.start.kind == "via" and c.start.ref == v.id:
                out.append((c, False))
        return out

    def try_move_via(self, v: Via, p: Pt, chains: List[Chain], connect: Sequence[int]) -> bool:
        p = _rpt(p)
        conf = self._via_conflicts(p, v, strict_pads=True)
        if conf:
            before = self._via_conflicts(v.pos, v, strict_pads=False)
            for k, g in conf.items():
                if k[0] == "p" and self.m.pads[k[1]].net == v.net:
                    return False
                if g < before.get(k, math.inf) - 1:
                    return False
        plans = []
        att = self._attached(v, chains)
        both = {id(c) for c, _ in att if sum(1 for d, _ in att if d is c) > 1}
        for c, at_end in att:
            if id(c) in both:
                if not all(G.dist(q, v.pos) < v.d / 2 for q in c.pts):
                    return False            # a loop through the via
                if at_end:
                    plans.append((c, [p, p]))   # a stub inside the via goes
                continue
            if c.frozen:
                return False
            ok = None
            for cand in self.reanchor(c, at_end, p,
                                      inside=lambda q: G.dist(q, p) < v.d / 2):
                if self._path_ok(c.layer, c.width, c.net, cand, c.pts):
                    ok = cand
                    break
            if ok is None:
                return False
            plans.append((c, ok))
        links = []
        for pi in connect:
            pad = self.m.pads[pi]
            for layer, polys in pad.polys.items():
                if layer not in v.layers:
                    continue
                if any(G.dist_pt_poly(p, poly) < v.d / 2 - 1 for poly in polys):
                    continue            # the ring still lies on the pad: they connect
                if any(c.layer == layer and (c.start.ref == pi or c.end.ref == pi)
                       for c, _ in self._attached(v, chains)):
                    continue
                w = self.m.rules.track_width.get(v.net) or min(
                    [s.width for s in self.m.segs.values() if s.net == v.net] or [200_000])
                done = False
                for sf in (True, False):
                    path = [_rpt(q) for q in G.octo(pad.pos, p, sf)]
                    if self._path_ok(layer, w, v.net, path, []):
                        links.append((layer, w, path))
                        done = True
                        break
                if not done:
                    return False
        v.pos = p
        self._idx_via(v)
        for c, cand in plans:
            self.apply_chain(c, cand)
        for layer, w, path in links:
            self.add_track(layer, v.net, w, path)
        return True

    def _grid_candidates(self, p: Pt, radius: float, grid: int) -> List[Pt]:
        out = []
        n = int(radius // grid) + 1
        gx, gy = G.snap(p[0], grid), G.snap(p[1], grid)
        for i in range(-n, n + 1):
            for j in range(-n, n + 1):
                q = (gx + i * grid, gy + j * grid)
                if G.dist(q, p) <= radius:
                    out.append(q)
        out.sort(key=lambda q: G.dist(q, p))
        return out

    def op_vias_out_of_pads(self):
        chains = self.chains()
        for v in list(self.m.vias.values()):
            if v.locked or not self._in_scope_via(v.id) or self._in_mask(v):
                continue
            under = self._pads_under(v, v.pos)
            if not under:
                continue
            if any(self.m.pads[i].net == v.net and self.m.pads[i].area() >= self.o.thermal_pad_area
                   for i in under):
                continue            # a thermal via in a large pad stays
            same = [i for i in under if self.m.pads[i].net == v.net]
            grid = self.o.grid if self.o.snap_vias and self.o.grid else 50_000
            moved = False
            for q in self._grid_candidates(v.pos, self.o.via_search, grid):
                if self.try_move_via(v, q, chains, same):
                    moved = True
                    break
            names = ", ".join(self.m.pads[i].name for i in under)
            if moved:
                self.ch.counts["vias moved out of pads"] += 1
                self.ch.log.append(f"via {_mm(self.orig_vias[v.id].pos)} moved out of {names} to {_mm(v.pos)}")
                chains = self.chains()
            else:
                self.ch.counts["vias left in pads"] += 1
                self.ch.log.append(f"via {_mm(v.pos)} in {names}: no free place within "
                                   f"{self.o.via_search / MM:.2f} mm")

    def op_snap_vias(self):
        g = self.o.grid
        chains = self.chains()
        for v in list(self.m.vias.values()):
            if v.locked or not self._in_scope_via(v.id) or self._in_mask(v):
                continue
            if G.on_grid(v.pos[0], g) and G.on_grid(v.pos[1], g):
                continue
            if self._pads_under(v, v.pos):
                continue
            for q in self._grid_candidates(v.pos, g * 0.75, g):
                if self.try_move_via(v, q, chains, []):
                    self.ch.counts["vias on grid"] += 1
                    chains = self.chains()
                    break

    # track ends ------------------------------------------------------------
    def _degree(self) -> Dict[Tuple[str, Pt], int]:
        deg: Dict[Tuple[str, Pt], int] = defaultdict(int)
        for s in self.m.segs.values():
            deg[(s.layer, s.a)] += 1
            deg[(s.layer, s.b)] += 1
        return deg

    def _target(self, e: End) -> Pt:
        return self.m.pads[e.ref].pos if e.kind == "pad" else self.m.vias[e.ref].pos

    def _to_centre(self, c: Chain, at_end: bool) -> bool:
        e = c.end if at_end else c.start
        target = self._target(e)
        for cand in self.reanchor(c, at_end, target, inside=self._region(e, c.layer)):
            if self._path_ok(c.layer, c.width, c.net, cand, c.pts):
                self.apply_chain(c, cand)
                self.ch.counts["track ends moved to %s centre" % e.kind] += 1
                return True
        return False

    def op_fix_ends(self):
        failed: Dict[Tuple[str, Pt], Tuple[int, Pt]] = {}
        for _ in range(4):
            changed = False
            deg = self._degree()
            stubs, others = [], []
            for c in self.chains():
                if c.frozen or not self._chain_in_scope(c):
                    continue
                if c.start.kind == c.end.kind and c.start.kind in ("pad", "via") and \
                        c.start.ref == c.end.ref and \
                        all(self._region(c.start, c.layer)(q) for q in c.pts):
                    stubs.append(c)
                else:
                    others.append(c)
            for c in others:
                for at_end in (False, True):
                    e = c.end if at_end else c.start
                    if e.kind not in ("pad", "via"):
                        continue
                    p = c.pts[-1] if at_end else c.pts[0]
                    target = self._target(e)
                    if G.dist(p, target) <= 1 or deg[(c.layer, p)] > 1:
                        continue        # centred, or joined to a stub that the next step handles
                    if self._to_centre(c, at_end):
                        failed.pop((c.layer, p), None)
                        changed = True
                        break
                    failed[(c.layer, p)] = (c.net, target)
            for st in stubs:
                target = self._target(st.start)
                joined = [q for q in (st.pts[0], st.pts[-1])
                          if G.dist(q, target) > 1 and deg[(st.layer, q)] > 1]
                plans = []
                for q in joined:
                    for c in others:
                        if c.layer != st.layer:
                            continue
                        if c.pts[-1] == q:
                            plans.append((c, True))
                        elif c.pts[0] == q:
                            plans.append((c, False))
                if joined and not plans:
                    continue
                if all(self._to_centre(c, at_end) for c, at_end in plans):
                    self.apply_chain(st, [st.pts[0], st.pts[0]])
                    self.ch.counts["track stubs inside %ss removed" % st.start.kind] += 1
                    changed = True
            if not changed:
                break
        for (layer, p), (net, target) in failed.items():
            self.ch.counts["track ends left off centre"] += 1
            self.ch.log.append(f"track end {_mm(p)} on {self._net(net)}, {layer}: "
                               f"no clear path to the centre {_mm(target)}")

    def _net(self, n: int) -> str:
        return self.m.net_names.get(n, str(n))

    # straighten ------------------------------------------------------------
    def op_straighten(self, quiet: bool = False):
        span = {0: 3, 1: 6, 2: 10_000}[self.o.strength]
        for c in self.chains():
            if c.frozen or not self._chain_in_scope(c) or len(c.pts) < 3:
                continue
            pts = self.clean(list(c.pts))
            removed = 0
            changed = True
            while changed:
                changed = False
                n = len(pts)
                for i in range(n - 2):
                    for j in range(min(n - 1, i + span), i + 1, -1):
                        sub = pts[i:j + 1]
                        lsub = G.path_len(sub)
                        for sf in (True, False):
                            cand = G.octo(pts[i], pts[j], sf)
                            if len(cand) >= len(sub) or G.path_len(cand) > lsub + 1:
                                continue
                            new = self.clean(pts[:i] + cand + pts[j + 1:])
                            if not self.angles_ok(new):
                                continue
                            if self._path_ok(c.layer, c.width, c.net, new, pts):
                                removed += len(pts) - len(new)
                                pts = new
                                changed = True
                                break
                        if changed:
                            break
                    if changed:
                        break
            if pts != c.pts:
                self.apply_chain(c, pts)
                if removed:
                    self.ch.counts["corners removed"] += removed

    # line moves -------------------------------------------------------------
    def move_line(self, pts: List[Pt], i: int, newc: float) -> Optional[List[Pt]]:
        """Move segment i of pts along its normal to offset newc. Neighbours keep their angle."""
        n = len(pts) - 1
        if i < 1 or i > n - 2:
            return None
        k = G.kind_of(pts[i], pts[i + 1])
        kp = G.kind_of(pts[i - 1], pts[i])
        kn = G.kind_of(pts[i + 1], pts[i + 2])
        if k is None or kp is None or kn is None or kp == k or kn == k:
            return None
        v1 = G.intersect(kp, G.offset(kp, pts[i]), k, newc)
        v2 = G.intersect(k, newc, kn, G.offset(kn, pts[i + 1]))
        if v1 is None or v2 is None:
            return None
        new = pts[:i] + [_rpt(v1), _rpt(v2)] + pts[i + 2:]
        if not self.dirs_ok(pts, new):
            return None
        return new

    def op_snap_lines(self):
        g = self.o.grid
        for c in self.chains():
            if c.frozen or not self._chain_in_scope(c) or len(c.pts) < 4:
                continue
            pts = list(c.pts)
            moved = 0
            for i in range(1, len(pts) - 2):
                if i > len(pts) - 3:
                    break
                k = G.kind_of(pts[i], pts[i + 1])
                if k is None:
                    continue
                cur = G.offset(k, pts[i])
                if G.on_grid(cur, g):
                    continue
                lo, hi = math.floor(cur / g) * g, math.ceil(cur / g) * g
                for t in sorted((lo, hi), key=lambda x: abs(x - cur)):
                    new = self.move_line(pts, i, t)
                    if new is None:
                        continue
                    new2 = self.clean(new)
                    if not self.angles_ok(new2):
                        continue
                    if self._path_ok(c.layer, c.width, c.net, new, pts):
                        pts = new
                        moved += 1
                        break
            if moved:
                self.apply_chain(c, pts)
                self.ch.counts["track lines on grid"] += moved

    # buses ------------------------------------------------------------------
    def op_bus(self, mode: str):
        o = self.o
        chains = [c for c in self.chains() if not c.frozen and self._chain_in_scope(c)]
        members = []   # (chain index, seg index, kind, c, t0, t1)
        for ci, c in enumerate(chains):
            for i in range(1, len(c.pts) - 2):
                k = G.kind_of(c.pts[i], c.pts[i + 1])
                if k is None:
                    continue
                if G.dist(c.pts[i], c.pts[i + 1]) < o.bus_min_overlap:
                    continue
                u = G.unit(k)
                t = sorted([c.pts[i][0] * u[0] + c.pts[i][1] * u[1],
                            c.pts[i + 1][0] * u[0] + c.pts[i + 1][1] * u[1]])
                members.append([ci, i, k, G.offset(k, c.pts[i]), t[0], t[1]])
        groups = self._bus_groups(chains, members)
        for grp in groups:
            grp.sort(key=lambda m: m[3])
            if mode == "hug":
                n = self._bus_hug(chains, grp)
                key = "bus tracks pulled together"
            else:
                n = self._bus_spread(chains, grp)
                key = "bus tracks spread"
            if n:
                self.ch.counts[key] += n

    def _bus_groups(self, chains, members):
        o = self.o
        by = defaultdict(list)
        for idx, m in enumerate(members):
            by[(chains[m[0]].layer, m[2])].append(idx)
        parent = list(range(len(members)))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for (layer, k), idxs in by.items():
            idxs.sort(key=lambda i: members[i][3])
            sc = G.normal_scale(k)
            for a_i, a in enumerate(idxs):
                ma = members[a]
                ca = chains[ma[0]]
                for b in idxs[a_i + 1:]:
                    mb = members[b]
                    cb = chains[mb[0]]
                    perp = (mb[3] - ma[3]) * sc
                    pitch = (ca.width + cb.width) / 2 + self.m.rules.clr(ca.net, cb.net)
                    if perp > pitch + o.bus_max_gap:
                        break
                    if ma[0] == mb[0]:
                        continue
                    ov = min(ma[5], mb[5]) - max(ma[4], mb[4])
                    if ov < o.bus_min_overlap:
                        continue
                    parent[find(a)] = find(b)
        comp = defaultdict(list)
        for i in range(len(members)):
            comp[find(i)].append(members[i])
        return [g for g in comp.values() if len(g) > 1]

    def _try_offset(self, chains, m, newc) -> bool:
        c = chains[m[0]]
        new = self.move_line(c.pts, m[1], newc)
        if new is None:
            return False
        if not self.angles_ok(self.clean(new)):
            return False
        if not self._path_ok(c.layer, c.width, c.net, new, c.pts):
            return False
        # keep the chain object and the indices valid: no clean here
        ids = list(c.ids)
        for i in range(len(new) - 1):
            s = self.m.segs[ids[i]]
            s.a, s.b = _rpt(new[i]), _rpt(new[i + 1])
            self._idx_seg(s)
        c.pts = [_rpt(p) for p in new]
        m[3] = newc
        return True

    def _move_towards(self, chains, m, target) -> bool:
        """Move a member to target, or as near as the clearance allows."""
        cur = m[3]
        if abs(target - cur) < 1:
            return False
        if self._try_offset(chains, m, target):
            return True
        lo, hi = cur, target       # lo is feasible
        for _ in range(10):
            mid = (lo + hi) / 2
            if self.o.grid:
                mid = G.snap(mid, self.o.grid / 2)
            if abs(mid - lo) < 1 or abs(mid - hi) < 1:
                break
            if self._try_offset(chains, m, mid):
                lo = mid
            else:
                hi = mid
        return abs(lo - cur) >= 1

    def _pitch(self, chains, m1, m2) -> float:
        c1, c2 = chains[m1[0]], chains[m2[0]]
        return ((c1.width + c2.width) / 2 + self.m.rules.clr(c1.net, c2.net)) / G.normal_scale(m1[2])

    def _round_out(self, v: float, direction: int) -> float:
        g = self.o.grid
        if not g:
            return v
        return math.ceil(v / g) * g if direction > 0 else math.floor(v / g) * g

    def _bus_hug(self, chains, grp) -> int:
        mid = len(grp) // 2
        moved = 0
        for i in range(mid + 1, len(grp)):
            target = self._round_out(grp[i - 1][3] + self._pitch(chains, grp[i - 1], grp[i]), 1)
            if target < grp[i][3] and self._move_towards(chains, grp[i], target):
                moved += 1
        for i in range(mid - 1, -1, -1):
            target = self._round_out(grp[i + 1][3] - self._pitch(chains, grp[i], grp[i + 1]), -1)
            if target > grp[i][3] and self._move_towards(chains, grp[i], target):
                moved += 1
        return moved

    def _limit(self, chains, m, direction) -> float:
        """Farthest feasible offset of member m in one direction, without moving it."""
        cur = m[3]
        step = self.o.bus_max_shift / G.normal_scale(m[2])
        lo, hi = cur, cur + direction * step
        c = chains[m[0]]
        for _ in range(12):
            mid = (lo + hi) / 2
            new = self.move_line(c.pts, m[1], mid)
            ok = new is not None and self.angles_ok(self.clean(new)) and \
                self._path_ok(c.layer, c.width, c.net, new, c.pts)
            if ok:
                lo = mid
            else:
                hi = mid
        return lo

    def _bus_spread(self, chains, grp) -> int:
        n = len(grp)
        lo = self._limit(chains, grp[0], -1)
        hi = self._limit(chains, grp[-1], +1)
        if hi - lo < 1:
            return 0
        sc = G.normal_scale(grp[0][2])
        widths = [chains[m[0]].width / sc for m in grp]
        # equal copper gaps, the outer gaps included: lo and hi already hold the clearance
        c0 = self.m.rules.clr(chains[grp[0][0]].net, 0) / sc
        c1 = self.m.rules.clr(chains[grp[-1][0]].net, 0) / sc
        span = (hi + widths[-1] / 2 + c1) - (lo - widths[0] / 2 - c0)
        gap = (span - sum(widths)) / (n + 1)
        min_gap = min(self._pitch(chains, grp[i], grp[i + 1]) - (widths[i] + widths[i + 1]) / 2
                      for i in range(n - 1))
        if gap < min_gap:
            return 0
        targets = []
        pos = lo - widths[0] / 2 - c0
        for i in range(n):
            pos += gap
            targets.append(pos + widths[i] / 2)
            pos += widths[i]
        if self.o.grid:
            targets = [G.snap(t, self.o.grid) for t in targets]
        moved = set()
        # outer members first, so that each move has room. A second pass takes
        # the members that the first pass blocked.
        for _ in range(2):
            for i in sorted(range(n), key=lambda i: min(i, n - 1 - i)):
                if self._move_towards(chains, grp[i], targets[i]):
                    moved.add(i)
        return len(moved)
