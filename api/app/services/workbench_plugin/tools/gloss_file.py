"""Run Gloss on a board file, without the PCB editor.

Run it with the Python that ships with KiCad, because it needs pcbnew:

    $KICAD_PY tools/gloss_file.py IN.kicad_pcb OUT.kicad_pcb [--opt key=value ...] [--scope NET ...]

The board file must not be open in KiCad. OUT gets the result with zones refilled.
Copy the .kicad_pro and .kicad_dru next to OUT before you run the KiCad DRC on it.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

import pcbnew  # noqa: E402

from gloss_engine import (Engine, Keepout, Model, Options, Pad, Rules, Seg,  # noqa: E402
                          Via)
from gloss_rules import parse_dru  # noqa: E402

KEEP = []   # SWIG: removed items must stay referenced, or Python frees them


def _pt(v):
    return (int(v.x), int(v.y))


def _outlines(sps):
    out = []
    for i in range(sps.OutlineCount()):
        ol = sps.Outline(i)
        out.append([_pt(ol.CPoint(j)) for j in range(ol.PointCount())])
    return out


def read_model(b) -> Model:
    cu = list(b.GetEnabledLayers().CuStack())
    names = {L: b.GetLayerName(L) for L in cu}
    order = [names[L] for L in cu]
    segs, vias = {}, {}
    for t in b.GetTracks():
        cls = t.GetClass()
        tid = t.m_Uuid.AsString()
        if cls == "PCB_TRACK":
            segs[tid] = Seg(tid, names[t.GetLayer()], t.GetNetCode(), t.GetWidth(),
                            _pt(t.GetStart()), _pt(t.GetEnd()), t.IsLocked())
        elif cls == "PCB_ARC":
            segs[tid] = Seg(tid, names[t.GetLayer()], t.GetNetCode(), t.GetWidth(),
                            _pt(t.GetStart()), _pt(t.GetEnd()), True, frozen=True)
        elif cls == "PCB_VIA":
            top, bot = t.TopLayer(), t.BottomLayer()
            i0, i1 = cu.index(top), cu.index(bot)
            span = frozenset(names[L] for L in cu[min(i0, i1):max(i0, i1) + 1])
            vias[tid] = Via(tid, t.GetNetCode(), _pt(t.GetPosition()), t.GetWidth(top),
                            t.GetDrillValue(), span, t.IsLocked())
    pads = []
    for fp in b.GetFootprints():
        for p in fp.Pads():
            polys = {}
            for L in cu:
                if p.IsOnLayer(L) and p.FlashLayer(L):
                    sps = p.GetEffectivePolygon(L, pcbnew.ERROR_INSIDE)
                    polys[names[L]] = _outlines(sps)
            drill = p.GetDrillSize().x if p.HasHole() else 0
            pads.append(Pad(p.m_Uuid.AsString(), p.GetNetCode(), _pt(p.GetPosition()), polys,
                            drill, f"{fp.GetReference()}.{p.GetNumber()}"))
    edges = []
    sps = pcbnew.SHAPE_POLY_SET()
    b.GetBoardPolygonOutlines(sps, True)
    for i in range(sps.OutlineCount()):
        for chain in [sps.Outline(i)] + [sps.Hole(i, h) for h in range(sps.HoleCount(i))]:
            n = chain.PointCount()
            for j in range(n):
                edges.append((_pt(chain.CPoint(j)), _pt(chain.CPoint((j + 1) % n))))
    keepouts = []
    for z in b.Zones():
        if not z.GetIsRuleArea():
            continue
        layers = frozenset(names[L] for L in cu if z.IsOnLayer(L))
        for poly in _outlines(z.Outline()):
            keepouts.append(Keepout(layers, poly, z.GetDoNotAllowTracks(), z.GetDoNotAllowVias()))
    bds = b.GetDesignSettings()
    rules = Rules(default_clearance=bds.m_MinClearance or 200_000,
                  edge_clearance=bds.m_CopperEdgeClearance,
                  hole_to_hole_same=bds.m_HoleToHoleMin, hole_to_hole_diff=bds.m_HoleToHoleMin,
                  hole_clearance=bds.m_HoleClearance,
                  mask_gap=max(100_000, bds.m_SolderMaskMinWidth + max(0, bds.m_SolderMaskExpansion)))
    net_names, net_class = {}, {}
    ns = bds.m_NetSettings
    for code, net in b.GetNetsByNetcode().items():
        net_names[code] = net.GetNetname()
        nc = ns.GetEffectiveNetClass(net.GetNetname())
        if nc is not None and nc.HasClearance():
            rules.clearance[code] = nc.GetClearance()
        if nc is not None and nc.HasTrackWidth():
            rules.track_width[code] = nc.GetTrackWidth()
        if nc is not None:
            net_class[code] = nc.GetName()
    rules.default_clearance = max(rules.default_clearance, max(rules.clearance.values() or [0]))
    masks = []
    mask_cu = {pcbnew.F_Mask: names.get(pcbnew.F_Cu), pcbnew.B_Mask: names.get(pcbnew.B_Cu)}
    shapes = list(b.GetDrawings())
    for fp in b.GetFootprints():
        shapes += list(fp.GraphicalItems())
    for sh in shapes:
        if sh.GetClass() != "PCB_SHAPE":
            continue
        for ml, cl in mask_cu.items():
            if sh.IsOnLayer(ml) and cl:
                sps = pcbnew.SHAPE_POLY_SET()
                sh.TransformShapeToPolygon(sps, ml, 0, 5000, pcbnew.ERROR_INSIDE)
                for poly in _outlines(sps):
                    masks.append((cl, poly))
    for z in b.Zones():
        if z.GetIsRuleArea():
            continue
        for ml, cl in mask_cu.items():
            if z.IsOnLayer(ml) and cl:
                for poly in _outlines(z.Outline()):
                    masks.append((cl, poly))
    model = Model(order, segs, vias, pads, edges, keepouts, rules, net_names, net_class, masks)
    dru = os.path.splitext(b.GetFileName())[0] + ".kicad_dru"
    if os.path.exists(dru):
        model.apply_dru(parse_dru(open(dru).read()))
    return model


def apply(b, model: Model, ch) -> None:
    by_id = {t.m_Uuid.AsString(): t for t in b.GetTracks()}
    layer_id = {b.GetLayerName(L): L for L in b.GetEnabledLayers().CuStack()}
    for sid, s in ch.modified_segs.items():
        t = by_id[sid]
        t.SetStart(pcbnew.VECTOR2I(*s.a))
        t.SetEnd(pcbnew.VECTOR2I(*s.b))
    for vid, v in ch.modified_vias.items():
        by_id[vid].SetPosition(pcbnew.VECTOR2I(*v.pos))
    for s in ch.created_segs.values():
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(pcbnew.VECTOR2I(*s.a))
        t.SetEnd(pcbnew.VECTOR2I(*s.b))
        t.SetWidth(s.width)
        t.SetLayer(layer_id[s.layer])
        t.SetNetCode(s.net)
        t.thisown = 0
        b.Add(t)
    for sid in ch.deleted_segs:
        t = by_id[sid]
        KEEP.append(t)
        b.Remove(t)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("inp")
    ap.add_argument("out")
    ap.add_argument("--opt", action="append", default=[], help="Options field=value")
    ap.add_argument("--net", action="append", default=[], help="limit to these nets")
    ap.add_argument("--no-fill", action="store_true")
    ap.add_argument("--skip-class", action="append", default=[], help="net class to leave alone")
    a = ap.parse_args()
    b = pcbnew.LoadBoard(a.inp)
    model = read_model(b)
    opts = Options()
    opts.skip_classes = set(a.skip_class)
    for kv in a.opt:
        k, v = kv.split("=", 1)
        cur = getattr(opts, k)
        setattr(opts, k, type(cur)(json.loads(v)) if not isinstance(cur, str) else v)
    if a.net:
        names = set(a.net)
        codes = {c for c, n in model.net_names.items() if n in names}
        opts.scope = {s.id for s in model.segs.values() if s.net in codes} | \
                     {v.id for v in model.vias.values() if v.net in codes}
    ch = Engine(model, opts).run()
    for k, v in sorted(ch.counts.items()):
        print(f"{k}: {v}")
    print(f"segments: {len(ch.modified_segs)} modified, {len(ch.created_segs)} created, "
          f"{len(ch.deleted_segs)} deleted. vias: {len(ch.modified_vias)} moved")
    for line in ch.log:
        print("  " + line)
    apply(b, model, ch)
    if not a.no_fill:
        pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    pcbnew.SaveBoard(a.out, b)
    return 0


if __name__ == "__main__":
    sys.exit(main())
