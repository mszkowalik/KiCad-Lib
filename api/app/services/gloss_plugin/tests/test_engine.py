"""Tests for the Gloss engine on small boards built by hand.

    python3 -m unittest discover -s tests

The tests need no KiCad. Units are nanometres, MM = 1 000 000.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import gloss_geom as G  # noqa: E402
from gloss_drc import diff_reports  # noqa: E402
from gloss_engine import MM, Engine, Model, Options, Pad, Rules, Seg, Via  # noqa: E402
from gloss_rules import parse_dru  # noqa: E402

W = 200_000
ALL = frozenset({"F.Cu", "B.Cu"})


def rect(cx, cy, w, h):
    return [(cx - w // 2, cy - h // 2), (cx + w // 2, cy - h // 2),
            (cx + w // 2, cy + h // 2), (cx - w // 2, cy + h // 2)]


def pad(pid, net, x, y, w=600_000, h=600_000):
    return Pad(pid, net, (x, y), {"F.Cu": [rect(x, y, w, h)]}, 0, pid)


def board(segs=(), vias=(), pads=()):
    return Model(["F.Cu", "B.Cu"], {s.id: s for s in segs}, {v.id: v for v in vias}, list(pads),
                 [((0, 0), (50 * MM, 0)), ((50 * MM, 0), (50 * MM, 50 * MM)),
                  ((50 * MM, 50 * MM), (0, 50 * MM)), ((0, 50 * MM), (0, 0))],
                 [], Rules(default_clearance=200_000, edge_clearance=500_000),
                 {1: "A", 2: "B"}, {1: "Default", 2: "Default"})


def only(**kw):
    o = Options(fix_ends=False, vias_out_of_pads=False, snap_vias=False, snap_tracks=False,
                straighten=False)
    for k, v in kw.items():
        setattr(o, k, v)
    return o


def path(model, net=1, layer="F.Cu"):
    return sorted((s.a, s.b) for s in model.segs.values() if s.net == net and s.layer == layer)


class Geometry(unittest.TestCase):
    def test_octo_uses_45_degrees(self):
        pts = G.octo((0, 0), (3 * MM, 1 * MM), True)
        for a, b in zip(pts, pts[1:]):
            self.assertIsNotNone(G.kind_of(a, b))
        self.assertEqual(pts[0], (0, 0))
        self.assertEqual(pts[-1], (3 * MM, 1 * MM))

    def test_point_in_poly(self):
        sq = rect(0, 0, 2 * MM, 2 * MM)
        self.assertTrue(G.point_in_poly((0, 0), sq))
        self.assertFalse(G.point_in_poly((2 * MM, 0), sq))


class Straighten(unittest.TestCase):
    def test_a_jog_between_two_pads_goes(self):
        a, b = pad("P1", 1, 10 * MM, 10 * MM), pad("P2", 1, 20 * MM, 10 * MM)
        segs = [Seg("s1", "F.Cu", 1, W, (10 * MM, 10 * MM), (14 * MM, 10 * MM)),
                Seg("s2", "F.Cu", 1, W, (14 * MM, 10 * MM), (14_500_000, 10_500_000)),
                Seg("s3", "F.Cu", 1, W, (14_500_000, 10_500_000), (15_500_000, 10_500_000)),
                Seg("s4", "F.Cu", 1, W, (15_500_000, 10_500_000), (16 * MM, 10 * MM)),
                Seg("s5", "F.Cu", 1, W, (16 * MM, 10 * MM), (20 * MM, 10 * MM))]
        m = board(segs, pads=[a, b])
        Engine(m, only(straighten=True)).run()
        self.assertEqual(path(m), [((10 * MM, 10 * MM), (20 * MM, 10 * MM))])

    def test_a_jog_around_another_net_stays(self):
        a, b = pad("P1", 1, 10 * MM, 10 * MM), pad("P2", 1, 20 * MM, 10 * MM)
        block = pad("X", 2, 15 * MM, 10 * MM, 400_000, 400_000)
        segs = [Seg("s1", "F.Cu", 1, W, (10 * MM, 10 * MM), (14 * MM, 10 * MM)),
                Seg("s2", "F.Cu", 1, W, (14 * MM, 10 * MM), (14_800_000, 10_800_000)),
                Seg("s3", "F.Cu", 1, W, (14_800_000, 10_800_000), (15_200_000, 10_800_000)),
                Seg("s4", "F.Cu", 1, W, (15_200_000, 10_800_000), (16 * MM, 10 * MM)),
                Seg("s5", "F.Cu", 1, W, (16 * MM, 10 * MM), (20 * MM, 10 * MM))]
        m = board(segs, pads=[a, b, block])
        Engine(m, only(straighten=True)).run()
        for s in m.segs.values():
            gap = G.dist_seg_poly(s.a, s.b, block.polys["F.Cu"][0]) - s.width / 2
            self.assertGreaterEqual(gap, 200_000 - 1)


class Ends(unittest.TestCase):
    def test_an_end_inside_a_pad_moves_to_the_centre(self):
        a = pad("P1", 1, 10 * MM, 10 * MM)
        b = pad("P2", 1, 20 * MM, 10 * MM)
        segs = [Seg("s1", "F.Cu", 1, W, (10_200_000, 10 * MM), (20 * MM, 10 * MM))]
        m = board(segs, pads=[a, b])
        ch = Engine(m, only(fix_ends=True)).run()
        self.assertEqual(path(m), [((10 * MM, 10 * MM), (20 * MM, 10 * MM))])
        self.assertEqual(ch.counts["track ends moved to pad centre"], 1)


class Vias(unittest.TestCase):
    def test_a_via_in_a_pad_moves_out_and_keeps_its_connection(self):
        a = pad("P1", 1, 10 * MM, 10 * MM)
        v = Via("v1", 1, (10 * MM, 10 * MM), 450_000, 200_000, ALL)
        segs = [Seg("b1", "B.Cu", 1, W, (10 * MM, 10 * MM), (20 * MM, 10 * MM))]
        m = board(segs, [v], [a])
        ch = Engine(m, only(vias_out_of_pads=True)).run()
        self.assertEqual(ch.counts["vias moved out of pads"], 1)
        nv = m.vias["v1"]
        # the hole is off the pad, the ring still lies on it: no track needed
        self.assertGreaterEqual(G.dist_pt_poly(nv.pos, a.polys["F.Cu"][0]), nv.drill / 2 - 1)
        self.assertLess(G.dist_pt_poly(nv.pos, a.polys["F.Cu"][0]), nv.d / 2)
        ends = {s.a for s in m.segs.values()} | {s.b for s in m.segs.values()}
        self.assertIn(nv.pos, ends)            # the B.Cu track still ends on the via
        self.assertFalse(any(s.layer == "F.Cu" for s in m.segs.values()))

    def test_a_hole_margin_moves_the_via_further(self):
        a = pad("P1", 1, 10 * MM, 10 * MM)
        v = Via("v1", 1, (10 * MM, 10 * MM), 450_000, 200_000, ALL)
        m = board([], [v], [a])
        Engine(m, only(vias_out_of_pads=True, via_hole_margin=300_000)).run()
        nv = m.vias["v1"]
        self.assertGreaterEqual(G.dist_pt_poly(nv.pos, a.polys["F.Cu"][0]), 100_000 + 300_000 - 1)
        self.assertTrue(any(s.layer == "F.Cu" for s in m.segs.values()))   # pad to via

    def test_a_locked_via_stays(self):
        a = pad("P1", 1, 10 * MM, 10 * MM)
        v = Via("v1", 1, (10 * MM, 10 * MM), 450_000, 200_000, ALL, locked=True)
        m = board([], [v], [a])
        Engine(m, only(vias_out_of_pads=True)).run()
        self.assertEqual(m.vias["v1"].pos, (10 * MM, 10 * MM))


class Rules_(unittest.TestCase):
    def test_parse_dru_takes_the_largest_minimum(self):
        text = """(version 1)
(rule a (constraint clearance (min 0.2mm)))
(rule b (constraint clearance (min 0.15mm)) (condition "A.NetClass == 'X'"))
(rule c (constraint hole_to_hole (min 0.5mm)) (condition "A.Net != B.Net"))
"""
        lim = parse_dru(text)
        self.assertEqual(lim["clearance"], 200_000)
        self.assertEqual(lim["hole_to_hole_diff"], 500_000)


class Drc(unittest.TestCase):
    def test_a_mask_bridge_is_matched_by_its_opening(self):
        def rep(other):
            return {"violations": [{"type": "solder_mask_bridge", "items": [
                {"description": "Polygon on F.Mask", "pos": {"x": 1.0, "y": 2.0}},
                {"description": other, "pos": {"x": 3.0, "y": 4.0}}]}]}
        d = diff_reports(rep("Track [A] on F.Cu"), rep("Zone [GND] on F.Cu"))
        self.assertEqual(d["added"], [])
        self.assertEqual(d["removed"], [])


if __name__ == "__main__":
    unittest.main()
