"""Tests for the geometry helpers of wb:line on shapes built by hand.

They need pcbnew: run them with the Python that ships with KiCad, or with the plugin's Python
environment, which sees it. Without pcbnew they skip. Units are nanometres, MM = 1 000 000.
"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import wb_line as L
    import pcbnew
except ImportError:  # pragma: no cover
    L = None

MM = 1_000_000


def V(x, y):
    return pcbnew.VECTOR2I(int(x * MM), int(y * MM))


def area(poly):
    return poly.Area() / MM ** 2


def board_with_pad(w, h, deg=0, shape="roundrect", at=(0.0, 0.0)):
    b = pcbnew.BOARD()
    b.SetCopperLayerCount(4)
    fp = pcbnew.FOOTPRINT(b)
    b.Add(fp)
    p = pcbnew.PAD(fp)
    p.SetNumber("1")
    p.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    p.SetShape(pcbnew.F_Cu, pcbnew.PAD_SHAPE_ROUNDRECT if shape == "roundrect" else pcbnew.PAD_SHAPE_RECTANGLE)
    p.SetSize(pcbnew.F_Cu, V(w, h))
    if shape == "roundrect":
        p.SetRoundRectRadiusRatio(pcbnew.F_Cu, 0.25)
    ls = pcbnew.LSET()
    ls.AddLayer(pcbnew.F_Cu)
    p.SetLayerSet(ls)
    fp.Add(p)
    p.SetPosition(V(*at))
    p.SetOrientationDegrees(deg)
    return b, p


def cross_width(poly, x, y, ux, uy):
    """mm of copper on a line across the direction (ux, uy) through (x, y) in mm."""
    band = pcbnew.SHAPE_POLY_SET()
    band.NewOutline()
    h, e = 5.0, 0.0005
    for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        band.Append(int((x - uy * h * sx + ux * e * sy) * MM), int((y + ux * h * sx + uy * e * sy) * MM))
    band.BooleanIntersection(poly)
    return area(band) / (2 * e)


@unittest.skipIf(L is None, "needs pcbnew")
class Chains(unittest.TestCase):
    def test_a_path_is_one_chain(self):
        segs = [(V(0, 0), V(1, 0)), (V(2, 1), V(1, 0)), (V(2, 1), V(2, 3))]
        chains = L._chains(segs)
        self.assertEqual(len(chains), 1)
        ends = {(c.x, c.y) for c in (chains[0][0], chains[0][-1])}
        self.assertEqual(ends, {(0, 0), (2 * MM, 3 * MM)})
        self.assertEqual(len(chains[0]), 4)

    def test_a_junction_splits_the_chains(self):
        segs = [(V(0, 0), V(1, 0)), (V(1, 0), V(2, 0)), (V(1, 0), V(1, 1))]
        self.assertEqual(sorted(len(c) for c in L._chains(segs)), [2, 2, 2])


@unittest.skipIf(L is None, "needs pcbnew")
class Round(unittest.TestCase):
    def test_a_right_angle_becomes_an_arc(self):
        pts = [V(0, 0), V(5, 0), V(5, 5)]
        out = L._round(pts, 1 * MM)
        self.assertEqual((out[0], out[-1]), (pts[0], pts[-1]))
        # The arc centre of radius 1 mm sits at (4, 1). Every arc point lies 1 mm from it.
        for p in out[1:-1]:
            self.assertAlmostEqual(math.hypot(p.x / MM - 4, p.y / MM - 1), 1.0, places=3)

    def test_a_straight_vertex_stays(self):
        pts = [V(0, 0), V(1, 1), V(2, 2)]
        self.assertEqual(L._round(pts, 1 * MM), pts)

    def test_a_short_segment_gets_a_smaller_radius(self):
        pts = [V(0, 0), V(0.4, 0), V(0.4, 5)]
        out = L._round(pts, 1 * MM)
        # The arc starts no further back than half the 0.4 mm segment.
        self.assertGreaterEqual(out[1].x, int(0.2 * MM) - 1)


@unittest.skipIf(L is None, "needs pcbnew")
class Strip(unittest.TestCase):
    W = int(0.65 * MM)

    def test_straight(self):
        s = L._strip([V(0, 0), V(3, 0)], self.W)
        self.assertAlmostEqual(area(s), 3 * 0.65, places=4)

    def test_a_mitred_right_angle(self):
        s = L._strip([V(0, 0), V(2, 0), V(2, 2)], self.W)
        self.assertEqual(s.OutlineCount(), 1)
        self.assertAlmostEqual(area(s), 2 * 2 * 0.65, places=3)

    def test_a_straight_vertex_leaves_no_sliver(self):
        s = L._strip([V(0, 0), V(1, 1), V(2, 2)], self.W)
        self.assertEqual(s.OutlineCount(), 1)
        self.assertAlmostEqual(area(s), 2 * math.sqrt(2) * 0.65, places=3)

    def test_round_bends_stay_one_outline(self):
        s = L._strip([V(0, 0), V(3, 0), V(3, 3), V(6, 6)], self.W, 1 * MM)
        self.assertEqual(s.OutlineCount(), 1)
        self.assertEqual(s.HoleCount(0), 0)


@unittest.skipIf(L is None, "needs pcbnew")
class Taper(unittest.TestCase):
    def test_widths_and_area(self):
        t = L._taper([V(0, 0), V(0, 1)], int(0.2 * MM), int(0.65 * MM))
        self.assertEqual(t.OutlineCount(), 1)
        self.assertAlmostEqual(cross_width(t, 0, 0.001, 0, 1), 0.2, delta=0.003)
        self.assertAlmostEqual(cross_width(t, 0, 0.999, 0, 1), 0.65, delta=0.003)
        # The smoothstep curve has a mean of 1/2: the area is the mean width times the length.
        self.assertAlmostEqual(area(t), (0.2 + 0.65) / 2, delta=0.002)

    def test_the_sides_have_no_kink_at_the_ends(self):
        t = L._taper([V(0, 0), V(0, 1)], int(0.2 * MM), int(0.65 * MM))
        self.assertAlmostEqual(cross_width(t, 0, 0.03, 0, 1), 0.2, delta=0.005)
        self.assertAlmostEqual(cross_width(t, 0, 0.97, 0, 1), 0.65, delta=0.005)

    def test_a_bend_stays_one_outline(self):
        pts = L._round([V(0, 0), V(0, -0.5), V(0.22, -0.72)], 1 * MM)
        t = L._taper(pts, int(0.2 * MM), int(0.65 * MM))
        self.assertEqual(t.OutlineCount(), 1)
        self.assertEqual(t.HoleCount(0), 0)


@unittest.skipIf(L is None, "needs pcbnew")
class Pads(unittest.TestCase):
    def test_width_across(self):
        _, pad = board_with_pad(0.2, 0.85)
        poly = L._pad_poly(pad, pcbnew.F_Cu)
        self.assertAlmostEqual(L._width_across(poly, 1, 0) / MM, 0.2, delta=0.002)
        self.assertAlmostEqual(L._width_across(poly, 0, 1) / MM, 0.85, delta=0.002)

    def test_pad_box_has_square_corners(self):
        _, pad = board_with_pad(0.54, 0.64)
        box = L._pad_box(pad, pcbnew.F_Cu)
        corner = V(0.27 - 0.001, 0.32 - 0.001)
        self.assertFalse(L._pad_poly(pad, pcbnew.F_Cu).Contains(corner))
        self.assertTrue(box.Contains(corner))

    def test_to_pad_centre(self):
        b, pad = board_with_pad(0.2, 0.85)
        pad_at = lambda v, code: pad if L._pad_poly(pad, pcbnew.F_Cu).Contains(v) else None  # noqa: E731
        out = L._to_pad_centre([V(0.05, -2), V(0.05, -0.3)], 0, pad_at)
        self.assertEqual((out[-1].x, out[-1].y), (int(0.05 * MM), 0))
        self.assertEqual(out[0], V(0.05, -2))

    def test_flat_end_of_a_strip_wider_than_the_pad_is_the_pad_edge(self):
        _, pad = board_with_pad(0.54, 0.64)
        poly = L._pad_poly(pad, pcbnew.F_Cu)
        q = [V(0, 0), V(2, 0)]
        qc = L._cum(q)
        ex = L._exit(q, qc, poly)
        self.assertEqual(L._flat_end(q, qc, poly, int(0.65 * MM), ex), ex)
        d = L._flat_end(q, qc, poly, int(0.3 * MM), ex)
        self.assertTrue(0 < d <= ex)

    def test_end_in_pad(self):
        b, pad = board_with_pad(0.54, 0.64)
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(V(-2, 0))
        t.SetEnd(V(0.27, 0))                   # on the far edge: the round end pokes out
        t.SetWidth(int(0.3 * MM))
        t.SetLayer(pcbnew.F_Cu)
        e = L._end_in_pad(t, 1, pad, pcbnew.F_Cu)
        self.assertIsNotNone(e)
        self.assertLessEqual(e.x / MM, 0.27 - 0.15 + 0.006)
        t.SetWidth(int(0.65 * MM))             # the round end, 0.325 mm, still ends in the pad
        e = L._end_in_pad(t, 1, pad, pcbnew.F_Cu)
        self.assertLessEqual(e.x / MM + 0.325, 0.27 + 0.006)

    def test_no_end_fits_a_pad_much_narrower_than_the_track(self):
        b, pad = board_with_pad(0.85, 0.2)
        t = pcbnew.PCB_TRACK(b)
        t.SetStart(V(-2, 0))
        t.SetEnd(V(0, 0))
        t.SetWidth(int(0.65 * MM))
        t.SetLayer(pcbnew.F_Cu)
        self.assertIsNone(L._end_in_pad(t, 1, pad, pcbnew.F_Cu))


def track(b, a, c, width=0.1):
    t = pcbnew.PCB_TRACK(b)
    t.SetStart(V(*a))
    t.SetEnd(V(*c))
    t.SetWidth(int(width * MM))
    t.SetLayer(pcbnew.F_Cu)
    b.Add(t)
    return t


def box(x0, y0, x1, y1):
    return L._quad([(x0 * MM, y0 * MM), (x1 * MM, y0 * MM), (x1 * MM, y1 * MM), (x0 * MM, y1 * MM)])


@unittest.skipIf(L is None, "needs pcbnew")
class InArea(unittest.TestCase):
    def test_the_middle_decides(self):
        b = pcbnew.BOARD()
        t = track(b, (0, 0), (10, 0))
        self.assertTrue(L.in_area(t, box(-1, -1, 6, 1)))     # the middle (5, 0) is in
        self.assertFalse(L.in_area(t, box(-1, -1, 4, 1)))    # one end is in, the middle is not
        self.assertTrue(L.in_area(t, None))

    def test_two_areas_that_meet_on_a_track_never_both_take_it(self):
        b = pcbnew.BOARD()
        t = track(b, (0, 0), (10, 0))
        left, right = box(-1, -1, 3.7, 1), box(3.7, -1, 11, 1)
        self.assertEqual([L.in_area(t, left), L.in_area(t, right)], [False, True])


@unittest.skipIf(L is None, "needs pcbnew")
class OpenEnds(unittest.TestCase):
    def ends(self, segs, taken):
        return L._open_ends([(str(i), 1, V(*a), V(*c), True, i in taken) for i, (a, c) in enumerate(segs)])

    def test_a_track_between_two_others_has_two_joints(self):
        out = self.ends([((0, 0), (1, 0)), ((1, 0), (2, 1)), ((2, 1), (3, 1))], {1})
        self.assertEqual(len(out), 2)
        far = {(v[1].x, v[1].y) for v in out.values()}
        self.assertEqual(far, {(0, 0), (3 * MM, 1 * MM)})

    def test_a_branch_is_no_joint(self):
        out = self.ends([((0, 0), (1, 0)), ((1, 0), (2, 0)), ((1, 0), (1, 1))], {0})
        self.assertEqual(out, {})

    def test_a_taken_neighbour_is_no_joint(self):
        self.assertEqual(self.ends([((0, 0), (1, 0)), ((1, 0), (2, 0))], {0, 1}), {})

    def test_an_arc_is_no_joint(self):
        segs = [((0, 0), (1, 0)), ((1, 0), (2, 0))]
        out = L._open_ends([("0", 1, V(0, 0), V(1, 0), True, True), ("1", 1, V(1, 0), V(2, 0), False, False)])
        self.assertEqual(out, {})
        self.assertEqual(len(self.ends(segs, {0})), 1)


@unittest.skipIf(L is None, "needs pcbnew")
class Beyond(unittest.TestCase):
    def test_a_straight_joint_cuts_square(self):
        past = L._beyond(V(0, 0), V(5, 0), V(10, 0), 2 * MM)
        self.assertTrue(past.Contains(V(5.01, 0.9)))
        self.assertFalse(past.Contains(V(4.99, 0.9)))
        self.assertTrue(past.Contains(V(11.9, 0)))           # past the far end by the reach

    def test_a_bend_cuts_on_the_mitre_line(self):
        # A 90-degree bend at (5, 0): the mitre line runs through (5, 0) and (4, 1).
        past = L._beyond(V(0, 0), V(5, 0), V(5, 5), 2 * MM)
        self.assertTrue(past.Contains(V(4.6, 0.5)))          # beyond the mitre line
        self.assertFalse(past.Contains(V(4.4, 0.5)))
        self.assertFalse(past.Contains(V(4.9, -0.2)))

    def test_back_moves_the_cut_towards_the_area(self):
        past = L._beyond(V(0, 0), V(5, 0), V(10, 0), 2 * MM, back=0.4 * MM)
        self.assertTrue(past.Contains(V(4.7, 0)))
        self.assertFalse(past.Contains(V(4.5, 0)))

    def test_a_u_turn_has_no_cut(self):
        self.assertIsNone(L._beyond(V(0, 0), V(5, 0), V(0, 0), 2 * MM))


@unittest.skipIf(L is None, "needs pcbnew")
class SelectionArea(unittest.TestCase):
    def test_it_holds_the_selection_and_not_its_neighbours(self):
        b = pcbnew.BOARD()
        before = track(b, (0, 0), (0.15, 0))                  # a short neighbour
        mine = [track(b, (0.15, 0), (5, 0)), track(b, (5, 0), (8, 3))]
        after = track(b, (8, 3), (8, 3.2))
        poly = L.selection_area(mine)
        for t in mine:
            self.assertTrue(L.in_area(t, poly))
        for t in (before, after):
            self.assertFalse(L.in_area(t, poly))

    def test_the_rings_stay_on_the_guide(self):
        b = pcbnew.BOARD()
        mine = [track(b, (0.1234, 0.5678), (5.4321, 2.2222))]
        polys = L.selection_rings(mine)
        self.assertEqual(len(polys), 1)
        p = L._quad([(x * MM, y * MM) for x, y in polys[0][0]])
        self.assertTrue(L.in_area(mine[0], p))
        self.assertTrue(p.Contains(V(0.13, 0.57)) and p.Contains(V(5.42, 2.22)))


@unittest.skipIf(L is None, "needs pcbnew")
class DiffPairAndOfflineFile(unittest.TestCase):
    DEMO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "wb_line_demo.kicad_pcb")

    def _area(self, board, needle):
        for z in board.Zones():
            if z.GetIsRuleArea() and needle in z.GetZoneName():
                return z.GetZoneName(), z.Outline().CloneDropTriangulation()
        self.fail(f"area {needle!r} not found")

    def test_diff_cpw_vias_stay_outside_the_pair_and_mask_bridges_s(self):
        import wb_areas as wa
        b = pcbnew.LoadBoard(self.DEMO)
        name, area = self._area(b, "class=HS_90")
        _, p = wa.parameters(name)
        vias, zones, notes, _tracks, _fixes = L.compute_line(
            b, p, area, ["HS_IN_P", "HS_IN_N", "HS_OUT_P", "HS_OUT_N"]
        )
        self.assertGreater(len(vias), 80)
        # Straight section y4 = 113.0 (x in 109..120): P at 112.7, N at 113.3 -> no via may sit between P and N
        for x, y in vias:
            if 109.0 <= x <= 120.0:
                self.assertFalse(112.5 <= y <= 113.5, f"via landed between P/N at ({x:.2f}, {y:.2f})")
            if 125.0 <= x <= 155.0:
                self.assertFalse(114.5 <= y <= 115.5, f"via landed between P/N at ({x:.2f}, {y:.2f})")
        # Mask opening spans across the 0.2 mm inner gap s (y = 113.0 at x = 115.0)
        masks = [z for z in zones if z[0] == "LINE_MASK"]
        self.assertGreaterEqual(len(masks), 2)
        covered = any(
            L._quad([(x * MM, y * MM) for x, y in ring]).Contains(V(115.0, 113.0))
            for z in masks for ring in z[4]
        )
        self.assertTrue(covered, "LINE_MASK must bridge the diff-pair spacing s")
        # 8-pin U4 (around x=107) must NOT receive a LINE_SERIES keepout, while 4-pin D1 (x=136) does
        series_xs = [sum(pt[0] for pt in z[4][0]) / len(z[4][0]) for z in zones if z[0] == "LINE_SERIES"]
        self.assertFalse(any(105.0 <= cx <= 110.0 for cx in series_xs), f"8-pin IC U4 got series keepout: {series_xs}")
        self.assertTrue(any(134.0 <= cx <= 138.0 for cx in series_xs), f"4-pin ESD D1 missing series keepout: {series_xs}")

    def test_cut_fence_is_wider_than_cut_coplanar_on_diff_cpw(self):
        import wb_areas as wa
        b = pcbnew.LoadBoard(self.DEMO)
        n_cop, a_cop = self._area(b, "class=HS_90")
        n_fen, a_fen = self._area(b, "class=RF_DIFF")
        _, z_cop, *_ = L.compute_line(b, wa.parameters(n_cop)[1], a_cop, ["HS_IN_P", "HS_IN_N", "HS_OUT_P", "HS_OUT_N"])
        _, z_fen, *_ = L.compute_line(b, wa.parameters(n_fen)[1], a_fen, ["RF_DIFF_P", "RF_DIFF_N"])
        ys_cop = [pt[1] for z in z_cop if z[0] == "LINE_CUT" for ring in z[4] for pt in ring if pt[0] >= 135]
        ys_fen = [pt[1] for z in z_fen if z[0] == "LINE_CUT" for ring in z[4] for pt in ring if pt[0] >= 135]
        w_cop = max(ys_cop) - min(ys_cop)
        w_fen = max(ys_fen) - min(ys_fen)
        self.assertGreater(w_fen, w_cop + 0.15)

    def test_wb_file_redraws_all_five_lines_and_is_idempotent(self):
        import shutil
        import tempfile
        tools_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import wb_file
        with tempfile.TemporaryDirectory() as d:
            for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
                shutil.copyfile(os.path.splitext(self.DEMO)[0] + ext, os.path.join(d, "demo" + ext))
            pcb = os.path.join(d, "demo.kicad_pcb")
            dru = os.path.join(d, "demo.kicad_dru")
            removed1, rep1 = wb_file.redraw(pcb)
            self.assertEqual(removed1, 0)
            self.assertEqual(len(rep1), 5)
            with open(dru, encoding="utf-8") as fh:
                dru_text = fh.read()
            self.assertIn('(rule "wb:line USB_90 pair"', dru_text)
            self.assertIn("(priority 10)", dru_text)
            self.assertIn('(rule "wb:line HS_90 pair"', dru_text)
            self.assertIn('(rule "wb:line RF_DIFF pair"', dru_text)
            removed2, rep2 = wb_file.redraw(pcb)
            self.assertGreater(removed2, 400)
            self.assertEqual(len(rep2), 5)


if __name__ == "__main__":
    unittest.main()
