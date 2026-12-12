#!/usr/bin/env python3
"""Regression tests of the area generators on real board geometry.

A generator must draw the same copper on the same board after a year or two, unless we change
its method on purpose. Each case in golden/cases.json runs one generator on one fixture board in
golden/ and compares the result with golden/expected/<case>.json.

Run it with the Python that ships with KiCad, because the generators need pcbnew:

  KP=/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3
  $KP -B tests/test_golden.py              # compare
  $KP -B tests/test_golden.py --update     # write the expected results again

The plain `python3 -m unittest discover -s tests` skips these tests, because it has no pcbnew.

A failure names the case, the zone group and the area that changed. If the change is on purpose,
run --update, look at every changed expected file with git diff, and commit them with the change
of the method. Never run --update to make a red test pass without that check.

What the test compares:
  * the vias, each within 1 um;
  * per zone group (name, net, layers): the count of zones, the priority and the settings exactly,
    and the copper: the area of the difference between the expected and the new union must stay
    under AREA_TOL;
  * the tracks, the track fixes and the notes of wb:line exactly, to 1 nm;
  * for wb:line, how much of each pad the line copper covers. Every pad of a line net that the
    line copper touches must lie under it over at least PAD_MIN, never only along an edge,
    whatever the expected file says. No zone is smaller than ZONE_MIN. Where a guide enters a pad, the copper must cross the pad
    edge as wide as the line or the pad, whichever is narrower: no notch at the pad edge.
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, "golden")
EXPECTED = os.path.join(GOLDEN, "expected")
sys.path.insert(0, os.path.dirname(HERE))

try:
    import wx
    wx.Log.EnableLogging(False)
    import pcbnew
except ImportError:  # pragma: no cover
    pcbnew = None

AREA_TOL = 1e-4     # mm2: a 10 um x 10 um square
PAD_MIN = 0.02      # mm2: the least overlap of the line copper and a pad it touches
ZONE_MIN = 0.01     # mm2: the least area of a zone that a generator draws
EDGE_TOL = 0.005    # mm: how much narrower than the line or the pad the copper may cross a pad edge
VIA_TOL = 0.001     # mm
UPDATE = "--update" in sys.argv


def r6(v):
    return round(float(v), 6)


def run_case(case):
    """Run one case. Returns the normalised result.

    board: the fixture file. name: the area name, with its parameters. area: the rule area whose
    outline the generator uses, or box: [x0, y0, x1, y1] in mm in its place, or guides: the first
    characters of the uuids of the selected tracks, for the outline that "Line on selection" makes
    of them. clip: a box that cuts the area outline. nets: the nets of the line class, for wb:line.
    others: the other line areas of the class, each as the guides it was made from."""
    import wb_areas
    import wb_edge
    import wb_line
    import wb_pour
    b = pcbnew.LoadBoard(os.path.join(GOLDEN, case["board"]))
    if "area" in case:
        zone = [z for z in b.Zones() if z.GetIsRuleArea() and z.GetZoneName() == case["area"]]
        if len(zone) != 1:
            raise AssertionError(f"{case['board']} has {len(zone)} rule areas named {case['area']!r}")
        outline = zone[0].Outline().CloneDropTriangulation()
    elif "guides" in case:
        outline = selection_outline(b, case["guides"])
    else:
        outline = box(case["box"])
    if "clip" in case:
        outline.BooleanIntersection(box(case["clip"]))
    user1 = [d.GetText() for d in b.GetDrawings()
             if d.GetClass() == "PCB_TEXT" and d.GetLayer() == pcbnew.User_1]
    kind, p = wb_areas.parameters(case["name"], wb_areas.board_defaults(user1))
    tracks, fixes, notes = [], [], []
    if kind == "line":
        others = [selection_outline(b, g) for g in case.get("others", [])]
        res = wb_line.compute_line(b, p, outline, case["nets"], others)
        vias, zones, notes, tracks = res[:4]
        fixes = res[4] if len(res) > 4 else []
    elif kind == "edge":
        keep = [z.Outline().CloneDropTriangulation() for z in b.Zones()
                if z.GetIsRuleArea() and z.GetZoneName().startswith(wb_areas.PREFIX + "keepmask")]
        vias, zones, _ = wb_edge.compute_strip(b, p, outline, keep)
    elif kind == "pour":
        vias, zones, _ = wb_pour.compute_pour(b, p, outline)
    else:
        raise AssertionError(f"no generator for {kind}")
    pads, entries = {}, {}
    line_cu = [z[4] for z in zones if z[0] == "LINE_CU"]
    if line_cu:
        cu = union(line_cu)
        near = cu.CloneDropTriangulation()
        near.Inflate(pcbnew.FromMM(0.001), pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS, pcbnew.FromMM(0.0005))
        layer = b.GetLayerID(p["layer"])
        for pad in b.GetPads():
            if pad.GetNetname() not in case["nets"] or not pad.IsOnLayer(layer):
                continue
            poly = pcbnew.SHAPE_POLY_SET()
            pad.TransformShapeToPolygon(poly, layer, 0, pcbnew.FromMM(0.001), pcbnew.ERROR_INSIDE)
            touch = poly.CloneDropTriangulation()
            touch.BooleanIntersection(near)
            if not touch.OutlineCount():
                continue
            name = f"{pad.GetParentFootprint().GetReference()}.{pad.GetNumber()}"
            for k, w in enumerate(entry_widths(b, p, pad, poly, cu, layer, outline)):
                entries[f"{name}#{k}"] = w
            poly.BooleanIntersection(cu)
            pads[name] = round(poly.Area() / 1e12, 4)
    groups = {}
    for z in zones:
        name, net, layers, prio, rings = z[:5]
        extra = z[5] if len(z) > 5 else {}
        key = f"{name}|{net or ''}|{','.join(layers)}"
        g = groups.setdefault(key, {"count": 0, "priority": [], "extra": [], "zones": []})
        g["count"] += 1
        g["priority"].append(prio)
        g["extra"].append(json.loads(json.dumps(extra, sort_keys=True)))
        g["zones"].append([[[r6(x), r6(y)] for x, y in ring] for ring in rings])
    for g in groups.values():
        g["priority"].sort()
        g["extra"].sort(key=lambda e: json.dumps(e, sort_keys=True))
    return {
        "vias": sorted([r6(v[0]), r6(v[1])] for v in vias),
        "zones": dict(sorted(groups.items())),
        "tracks": sorted([r6(c) if isinstance(c, float) else c for c in t] for t in tracks),
        "fixes": sorted(([str(f[0]), f[1], r6(f[2]), r6(f[3])] for f in fixes), key=str),
        "notes": list(notes),
        "pads": dict(sorted(pads.items())),
        "entries": dict(sorted(entries.items())),
    }


def entry_widths(b, p, pad, poly, cu, layer, area=None):
    """[(copper width, wanted width)] in mm where a guide track of the area leaves the pad: the
    copper measured across the guide, 2 um outside the pad outline and 2 um inside it. A guide that
    another area takes draws its copper there, not this area."""
    import math
    import wb_line
    FM = pcbnew.FromMM
    out = []
    w = FM(p["w"])
    for t in b.GetTracks():
        if t.GetClass() != "PCB_TRACK" or t.GetNetCode() != pad.GetNetCode() or t.GetLayer() != layer \
                or t.GetWidth() > FM(p["guide_max"]) or not wb_line.in_area(t, area):
            continue
        for a, c in ((t.GetStart(), t.GetEnd()), (t.GetEnd(), t.GetStart())):
            if not poly.Contains(a) or poly.Contains(c):
                continue
            dx, dy = c.x - a.x, c.y - a.y
            n = math.hypot(dx, dy)
            ux, uy = dx / n, dy / n
            lo, hi = 0.0, n                   # the exit point: bisect along the track
            for _ in range(40):
                m = (lo + hi) / 2
                if poly.Contains(pcbnew.VECTOR2I(int(a.x + ux * m), int(a.y + uy * m))):
                    lo = m
                else:
                    hi = m
            across = []
            for off in (FM(0.002), -FM(0.002)):
                x, y = a.x + ux * (lo + off), a.y + uy * (lo + off)
                band = pcbnew.SHAPE_POLY_SET()
                band.NewOutline()
                h, e = FM(2), FM(0.0005)
                for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                    band.Append(int(x - uy * h * sx + ux * e * sy), int(y + ux * h * sx + uy * e * sy))
                band.BooleanIntersection(cu)
                across.append(band.Area() / (2 * e) / 1e6)
            pw = 0.0                          # the pad width across the guide
            for k in range(poly.OutlineCount()):
                ch = poly.COutline(k)
                proj = [(ch.CPoint(i).x * -uy + ch.CPoint(i).y * ux) for i in range(ch.PointCount())]
                pw = max(pw, (max(proj) - min(proj)) / 1e6)
            out.append((round(min(across), 4), round(min(w / 1e6, pw), 4)))
    return sorted(out)


def selection_outline(b, prefixes):
    """The outline of a line area on the selected tracks, as the panel makes it."""
    import wb_line
    tracks = [t for t in b.GetTracks() if any(t.m_Uuid.AsString().startswith(p) for p in prefixes)]
    if len(tracks) != len(prefixes):
        raise AssertionError(f"{len(prefixes)} track uuids match {len(tracks)} tracks")
    return union(wb_line.selection_rings(tracks))


def box(mm4):
    x0, y0, x1, y1 = (pcbnew.FromMM(v) for v in mm4)
    s = pcbnew.SHAPE_POLY_SET()
    s.NewOutline()
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        s.Append(x, y)
    return s


def union(zone_list):
    s = pcbnew.SHAPE_POLY_SET()
    for rings in zone_list:
        p = pcbnew.SHAPE_POLY_SET()
        for i, ring in enumerate(rings):
            ch = pcbnew.SHAPE_LINE_CHAIN()
            for x, y in ring:
                ch.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
            ch.SetClosed(True)
            if i == 0:
                p.AddOutline(ch)
            else:
                p.AddHole(ch)
        s.BooleanAdd(p)
    return s


def xor_area(a, b):
    """mm2 of the area that only one of the two zone lists covers."""
    ua, ub = union(a), union(b)
    d1, d2 = ua.CloneDropTriangulation(), ub.CloneDropTriangulation()
    d1.BooleanSubtract(ub)
    d2.BooleanSubtract(ua)
    return (d1.Area() + d2.Area()) / 1e12


def centre(zone_list):
    u = union(zone_list)
    bb = u.BBox()
    return f"({bb.Centre().x / 1e6:.3f}, {bb.Centre().y / 1e6:.3f})"


def load_cases():
    with open(os.path.join(GOLDEN, "cases.json")) as f:
        return json.load(f)


@unittest.skipIf(pcbnew is None, "needs the Python that ships with KiCad (pcbnew)")
class Golden(unittest.TestCase):
    maxDiff = None

    def check(self, case):
        got = run_case(case)
        path = os.path.join(EXPECTED, case["case"] + ".json")
        if UPDATE or not os.path.isfile(path):
            os.makedirs(EXPECTED, exist_ok=True)
            with open(path, "w") as f:
                json.dump(got, f, indent=1, sort_keys=True)
                f.write("\n")
            if not UPDATE:
                self.fail(f"{path} was missing: wrote it. Check it and commit it.")
            return
        with open(path) as f:
            want = json.load(f)
        c = case["case"]
        self.assertEqual(len(got["vias"]), len(want["vias"]), f"{c}: via count")
        for g, w in zip(got["vias"], want["vias"]):
            self.assertTrue(abs(g[0] - w[0]) <= VIA_TOL and abs(g[1] - w[1]) <= VIA_TOL,
                            f"{c}: via at {w} moved to {g}")
        self.assertEqual(sorted(got["zones"]), sorted(want["zones"]), f"{c}: zone groups")
        for key, w in want["zones"].items():
            g = got["zones"][key]
            self.assertEqual(g["count"], w["count"], f"{c}: {key}: zone count")
            self.assertEqual(g["priority"], w["priority"], f"{c}: {key}: priorities")
            self.assertEqual(g["extra"], w["extra"], f"{c}: {key}: zone settings")
            for rings in g["zones"]:
                a = union([rings]).Area() / 1e12
                self.assertGreaterEqual(a, ZONE_MIN, f"{c}: {key}: a zone near {centre([rings])} has only "
                                                     f"{a:.6f} mm2: a sliver, not copper")
            d = xor_area(g["zones"], w["zones"])
            self.assertLess(d, AREA_TOL, f"{c}: {key}: the copper near {centre(w['zones'])} "
                                         f"changed by {d:.6f} mm2")
        for name, area in got["pads"].items():
            self.assertGreaterEqual(area, PAD_MIN, f"{c}: the line copper covers only {area} mm2 of "
                                                   f"pad {name}: it must reach into the pad")
        for name, (width, wanted) in got["entries"].items():
            self.assertGreaterEqual(width, wanted - EDGE_TOL, f"{c}: the line copper crosses the edge of pad "
                                                              f"{name} only {width} mm wide, not {wanted} mm")
        self.assertEqual(sorted(got["pads"]), sorted(want.get("pads", {})), f"{c}: pads under the line")
        for name, area in want.get("pads", {}).items():
            self.assertLess(abs(got["pads"][name] - area), AREA_TOL, f"{c}: the copper over pad {name}")
        self.assertEqual(got["tracks"], want["tracks"], f"{c}: tracks")
        self.assertEqual(got["fixes"], want["fixes"], f"{c}: track fixes")
        self.assertEqual(got["notes"], want["notes"], f"{c}: notes")


# Two "Line on selection" areas that split one line, and the case of one area over the whole line,
# or two areas on two nets that a series part joins.
SPLITS = (("line_zones_45", "line_sel_zones_a", "line_sel_zones_b"),
          ("line_zones_round", "line_sel_round_a", "line_sel_round_b"),
          ("line_tracks", "line_sel_tracks_a", "line_sel_tracks_b"),
          (None, "line_sel_zones_a", "line_sel_zones_ant_main"))      # two nets, joined by R46
SPLIT_NET = "Net-(J11-In)"
SPLIT_BOX = [141.5, 50, 160, 57.3]      # the line of SPLIT_NET, away from the other lines
SPLIT_TOL = 1e-3    # mm2: the two areas draw the copper of one area, up to the polygon steps of an arc


def _group(result, name, net=None):
    return [rings for key, g in result["zones"].items() for rings in g["zones"]
            if key.split("|")[0] == name and (net is None or key.split("|")[1] == net)]


@unittest.skipIf(pcbnew is None, "needs the Python that ships with KiCad (pcbnew)")
class Split(unittest.TestCase):
    """Where two areas meet on a line, they draw what one area over the whole line draws: no
    copper twice, no gap, no mask or cut-out twice, and the fences meet at the pitch."""

    def test_two_areas_draw_one_line(self):
        import math
        import wb_areas
        cases = {c["case"]: c for c in load_cases()}
        for whole, a, b in SPLITS:
            with self.subTest(whole or b):
                ra, rb = run_case(cases[a]), run_case(cases[b])
                w = run_case(cases[whole]) if whole else None
                for name in ("LINE_CU", "LINE_MASK", "LINE_CUT", "LINE_SERIES"):
                    net = SPLIT_NET if name == "LINE_CU" else None
                    za, zb = _group(ra, name, net), _group(rb, name, net)
                    if za and zb:
                        both = union(za)
                        both.BooleanIntersection(union(zb))
                        self.assertLess(both.Area() / 1e12, AREA_TOL, f"{a}+{b}: {name} drawn twice")
                    if name != "LINE_CU" or not za or w is None:
                        continue
                    clip = box(SPLIT_BOX)
                    one, two = union(_group(w, name, net)), union(za + zb)
                    one.BooleanIntersection(clip)
                    two.BooleanIntersection(clip)
                    d1, d2 = one.CloneDropTriangulation(), two.CloneDropTriangulation()
                    d1.BooleanSubtract(two)
                    d2.BooleanSubtract(one)
                    self.assertLess((d1.Area() + d2.Area()) / 1e12, SPLIT_TOL, f"{a}+{b}: the line copper "
                                    f"is not the copper of {whole}")
                pa = {k: g["priority"] for k, g in ra["zones"].items() if k.startswith("LINE_CU|")}
                pb = {k: g["priority"] for k, g in rb["zones"].items() if k.startswith("LINE_CU|")}
                for k in set(pa) & set(pb):
                    self.assertFalse(set(pa[k]) & set(pb[k]), f"{a}+{b}: {k}: two line zones that meet "
                                                              f"have one priority, {pa[k]} and {pb[k]}")
                gap = wb_areas.LINE_DEFAULTS["via_min_gap"]
                for p in ra["vias"]:
                    for q in rb["vias"]:
                        self.assertGreaterEqual(math.hypot(p[0] - q[0], p[1] - q[1]), gap - VIA_TOL,
                                                f"{a}+{b}: fence vias {p} and {q} too close")


def _add_cases():
    if pcbnew is None:
        return
    for case in load_cases():
        def test(self, case=case):
            self.check(case)
        setattr(Golden, "test_" + case["case"], test)


_add_cases()

if __name__ == "__main__":
    argv = [a for a in sys.argv if a != "--update"]
    unittest.main(argv=argv, verbosity=2)
