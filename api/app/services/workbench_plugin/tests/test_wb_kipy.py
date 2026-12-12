import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import wb_kipy as wk  # needs kipy: run with the plugin's Python environment
except ImportError:
    wk = None


@unittest.skipIf(wk is None, "kipy is not installed")
class SimplifyRing(unittest.TestCase):
    def rounded_rect(self, w, h, r, step_deg=2):
        pts = []
        for cx, cy, a0 in ((w - r, r, -90), (w - r, h - r, 0), (r, h - r, 90), (r, r, 180)):
            for k in range(0, 91, step_deg):
                a = math.radians(a0 + k)
                pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
        return pts

    def test_an_arc_takes_few_points_on_the_grid(self):
        ring = self.rounded_rect(57.1, 110.7, 5.0)
        out = wk.simplify_ring(ring)
        self.assertLess(len(out), 30)
        for x, y in out:
            self.assertAlmostEqual(x / 0.05, round(x / 0.05), places=6)
            self.assertAlmostEqual(y / 0.05, round(y / 0.05), places=6)

    def test_the_outline_stays_near_the_input(self):
        ring = self.rounded_rect(57.1, 110.7, 5.0)
        out = wk.simplify_ring(ring)
        for x, y in ring:     # every input point is near a segment of the output
            d = min(self._dist((x, y), out[i], out[(i + 1) % len(out)]) for i in range(len(out)))
            self.assertLess(d, wk.SIMPLIFY_MM + 0.05)

    def test_segments_on_an_arc_are_1_to_5_mm(self):
        out = wk.simplify_ring(self.rounded_rect(57.1, 110.7, 5.0))
        seg = [math.dist(out[i], out[(i + 1) % len(out)]) for i in range(len(out))]
        short = [s for s in seg if s < 40]
        self.assertGreaterEqual(min(short), 1.0)
        self.assertLessEqual(max(short), 5.0)

    @staticmethod
    def _dist(p, a, b):
        (x, y), (x1, y1), (x2, y2) = p, a, b
        dx, dy = x2 - x1, y2 - y1
        t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        return math.dist(p, (x1 + t * dx, y1 + t * dy))


@unittest.skipIf(wk is None, "kipy is not installed")
class Near(unittest.TestCase):
    MM = 1_000_000
    # A band 3 mm wide inside a 50 mm square: the outline and one hole, in nm.
    RINGS = [[(0, 0), (50 * MM, 0), (50 * MM, 50 * MM), (0, 50 * MM)],
             [(3 * MM, 3 * MM), (47 * MM, 3 * MM), (47 * MM, 47 * MM), (3 * MM, 47 * MM)]]

    def box(self, x, y, w=1, h=1):
        m = self.MM
        return (x * m, y * m, (x + w) * m, (y + h) * m)

    def test_a_part_on_the_band_is_near(self):
        self.assertTrue(wk._rect_near(self.box(1, 20), self.RINGS, 0))

    def test_a_part_in_the_middle_is_not_near(self):
        self.assertFalse(wk._rect_near(self.box(25, 25), self.RINGS, 5 * self.MM))

    def test_the_reach_counts(self):
        self.assertFalse(wk._rect_near(self.box(10, 25), self.RINGS, 5 * self.MM))
        self.assertTrue(wk._rect_near(self.box(7.5, 25), self.RINGS, 5 * self.MM))

    def test_a_part_outside_the_board_reach(self):
        self.assertTrue(wk._rect_near(self.box(52, 25), self.RINGS, 5 * self.MM))
        self.assertFalse(wk._rect_near(self.box(60, 25), self.RINGS, 5 * self.MM))


@unittest.skipIf(wk is None, "kipy is not installed")
class DropItems(unittest.TestCase):
    TEXT = (
        '(kicad_pcb\n'
        '\t(via\n\t\t(at 1 1)\n\t\t(net "GND")\n\t\t(uuid "aaaa-1")\n\t)\n'
        '\t(via\n\t\t(at 2 2)\n\t\t(net "GND")\n\t\t(uuid "bbbb-2")\n\t)\n'
        '\t(zone\n\t\t(net "GND")\n\t\t(uuid "cccc-3")\n\t)\n'
        ')\n')

    def test_only_the_named_items_go(self):
        out = wk.drop_items(self.TEXT, {"aaaa-1", "cccc-3"})
        self.assertNotIn("aaaa-1", out)
        self.assertNotIn("cccc-3", out)
        self.assertIn("bbbb-2", out)
        self.assertTrue(out.startswith("(kicad_pcb\n") and out.endswith(")\n"))

    def test_no_ids_keeps_the_text(self):
        self.assertEqual(wk.drop_items(self.TEXT, set()), self.TEXT)



@unittest.skipIf(wk is None, "kipy is not installed")
class RingsOverlap(unittest.TestCase):
    FRAME = [[(0, 0), (50, 0), (50, 100), (0, 100)], [(5, 5), (45, 5), (45, 95), (5, 95)]]

    def sq(self, x, y, s=2):
        return [[(x, y), (x + s, y), (x + s, y + s), (x, y + s)]]

    def test_a_mask_across_the_strip_overlaps(self):
        self.assertTrue(wk.rings_overlap(self.sq(4, 40), self.FRAME))

    def test_a_mask_inside_the_strip_overlaps(self):
        self.assertTrue(wk.rings_overlap(self.sq(1, 40), self.FRAME))

    def test_a_mask_in_the_hole_does_not(self):
        self.assertFalse(wk.rings_overlap(self.sq(20, 40), self.FRAME))

    def test_a_mask_off_the_board_does_not(self):
        self.assertFalse(wk.rings_overlap(self.sq(60, 40), self.FRAME))

    def test_a_mask_round_the_whole_area_overlaps(self):
        self.assertTrue(wk.rings_overlap(self.sq(-10, -10, 200), self.FRAME))


@unittest.skipIf(wk is None, "kipy is not installed")
class LineRules(unittest.TestCase):
    P = {"class": "SC_50", "gap": 0.2}

    def test_block(self):
        text = wk.line_rules_text(self.P)
        self.assertIn(wk.RULES_BEGIN.format(cls="SC_50"), text)
        self.assertIn(wk.RULES_END.format(cls="SC_50"), text)
        self.assertIn("(constraint clearance (min 0.2mm))", text)
        self.assertIn("A.NetClass == 'SC_50' || B.NetClass == 'SC_50'", text)

    def test_write_adds_then_replaces_the_block(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "b.kicad_dru")
            with open(path, "w") as f:
                f.write('(version 1)\n(rule "mine"\n    (constraint track_width (min 0.1mm)))\n')
            self.assertTrue(wk.write_line_rules(path, self.P))
            self.assertFalse(wk.write_line_rules(path, self.P))       # no change, no write
            self.assertTrue(wk.write_line_rules(path, dict(self.P, gap=0.25)))
            with open(path) as f:
                text = f.read()
            self.assertEqual(text.count(wk.RULES_BEGIN.format(cls="SC_50")), 1)
            self.assertIn("(min 0.25mm)", text)
            self.assertNotIn("(min 0.2mm)", text)
            self.assertIn('(rule "mine"', text)                       # the designer's rules stay

    def test_a_missing_file_gets_a_version_line(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "b.kicad_dru")
            self.assertTrue(wk.write_line_rules(path, self.P))
            with open(path) as f:
                self.assertTrue(f.read().startswith("(version 1)"))


@unittest.skipIf(wk is None, "kipy is not installed")
class LineConflicts(unittest.TestCase):
    def test_one_value_per_class(self):
        names = ["wb:line class=SC_50", "wb:line class=SC_50 bends=round", "wb:line class=SC_90 w=0.3"]
        self.assertEqual(wk.line_conflicts(names), {})

    def test_two_widths_of_one_class(self):
        names = ["wb:line class=SC_50", "wb:line class=SC_50 w=0.5", "wb:edge"]
        self.assertEqual(wk.line_conflicts(names), {"SC_50": [(0.5, 0.2), (0.65, 0.2)]})

    def test_a_disabled_area_does_not_count(self):
        names = ["wb:line class=SC_50", "wb:line class=SC_50 gap=0.3 enabled=no", "wb:line class="]
        self.assertEqual(wk.line_conflicts(names), {})

    def test_the_board_defaults_count(self):
        names = ["wb:line class=SC_50", "wb:line class=SC_50 w=0.5"]
        self.assertEqual(wk.line_conflicts(names, {"line": {"w": 0.5}}), {})


if __name__ == "__main__":
    unittest.main()
