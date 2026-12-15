import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wb_areas as wa  # noqa: E402


class ParseName(unittest.TestCase):
    def test_edge_defaults(self):
        kind, p = wa.parameters("wb:edge")
        self.assertEqual(kind, "edge")
        self.assertEqual((p["net"], p["via_offset"], p["via_pitch"]), ("GND", 0.75, 1.0))

    def test_name_overrides_board_defaults(self):
        kind, p = wa.parameters("wb:edge pitch=1.5 gap=1.2", {"edge": {"via_pitch": 2.0, "via_offset": 0.8}})
        self.assertEqual((p["via_pitch"], p["via_min_gap"], p["via_offset"]), (1.5, 1.2, 0.8))

    def test_keepmask_takes_no_parameter(self):
        self.assertEqual(wa.parameters("wb:keepmask")[0], "keepmask")
        with self.assertRaises(wa.AreaError):
            wa.parameters("wb:keepmask pitch=1")

    def test_bad_names(self):
        for name in ("edge", "wb:", "wb:fence", "wb:edge pitch", "wb:edge pich=1", "wb:edge pitch=x",
                     "wb:edge pitch=0.8 gap=0.9", "wb:edge offset=0.1"):
            with self.subTest(name=name), self.assertRaises(wa.AreaError):
                wa.parameters(name)

    def test_make_name_round_trip(self):
        name = wa.make_name("edge", {"pitch": "1.2", "net": "GND"})
        self.assertEqual(wa.parse_name(name), ("edge", {"pitch": "1.2", "net": "GND"}))


class BoardDefaults(unittest.TestCase):
    def test_first_wb_text_wins(self):
        texts = ["Top Layer", '{"wb": {"edge": {"via_pitch": 1.2}}}', '{"wb": {"edge": {"via_pitch": 9}}}']
        self.assertEqual(wa.board_defaults(texts), {"edge": {"via_pitch": 1.2}})

    def test_broken_json_is_ignored(self):
        self.assertEqual(wa.board_defaults(['{"wb": {', '{"other": 1}']), {})


class Silk(unittest.TestCase):
    def test_keep_is_the_default(self):
        self.assertEqual(wa.parameters("wb:edge")[1]["silk"], "keep")

    def test_ignore(self):
        self.assertEqual(wa.parameters("wb:edge silk=ignore")[1]["silk"], "ignore")

    def test_other_value_is_an_error(self):
        with self.assertRaises(wa.AreaError):
            wa.parameters("wb:edge silk=no")


class CourtSkip(unittest.TestCase):
    def test_empty_is_the_default(self):
        self.assertEqual(wa.parameters("wb:edge")[1]["court_skip"], "")

    def test_references(self):
        self.assertEqual(wa.parameters("wb:edge court_skip=SW2,SW3")[1]["court_skip"], "SW2,SW3")

    def test_bad_reference_is_an_error(self):
        for bad in ("SW2,", ",SW2", "SW2,,J1", "2SW"):
            with self.assertRaises(wa.AreaError, msg=bad):
                wa.parameters(f"wb:edge court_skip={bad}")


class Pour(unittest.TestCase):
    def test_defaults(self):
        kind, p = wa.parameters("wb:pour")
        self.assertEqual(kind, "pour")
        self.assertEqual((p["net"], p["layers"], p["priority"], p["clearance"]), ("GND", "all", 0, 0.2))

    def test_name_sets_layers_and_priority(self):
        _, p = wa.parameters("wb:pour net=3V3 layers=In2.Cu priority=5 width=0.3")
        self.assertEqual((p["net"], p["layers"], p["priority"], p["min_thickness"]), ("3V3", "In2.Cu", 5, 0.3))

    def test_negative_priority_is_an_error(self):
        with self.assertRaises(wa.AreaError):
            wa.parameters("wb:pour priority=-1")

    def test_layers(self):
        cu = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
        self.assertEqual(wa.pour_layers("all", cu), cu)
        self.assertEqual(wa.pour_layers("F.Cu,B.Cu", cu), ["F.Cu", "B.Cu"])
        with self.assertRaises(wa.AreaError):
            wa.pour_layers("In3.Cu", cu)


class LineParameters(unittest.TestCase):
    def test_defaults(self):
        kind, p = wa.parameters("wb:line class=SC_50")
        self.assertEqual(kind, "line")
        self.assertEqual((p["class"], p["w"], p["gap"], p["copper"], p["bends"], p["enabled"]),
                         ("SC_50", 0.65, 0.2, "zones", "45", True))

    def test_a_line_needs_a_class(self):
        with self.assertRaises(wa.AreaError):
            wa.parameters("wb:line")

    def test_choices(self):
        _, p = wa.parameters("wb:line class=SC_50 copper=tracks bends=round bend_r=0.8")
        self.assertEqual((p["copper"], p["bends"], p["bend_r"]), ("tracks", "round", 0.8))
        for bad in ("copper=polygons", "bends=30", "neck=maybe", "type=stripline"):
            with self.assertRaises(wa.AreaError, msg=bad):
                wa.parameters("wb:line class=SC_50 " + bad)

    def test_a_radius_must_be_more_than_0(self):
        with self.assertRaises(wa.AreaError):
            wa.parameters("wb:line class=SC_50 bends=round bend_r=0")

    def test_a_guide_must_be_narrower_than_the_line_in_zones_mode(self):
        with self.assertRaises(wa.AreaError):
            wa.parameters("wb:line class=SC_50 w=0.3 guide=0.3")
        _, p = wa.parameters("wb:line class=SC_50 w=0.3 guide=0.3 copper=tracks")
        self.assertEqual(p["copper"], "tracks")

    def test_diff_types_and_pair_gap(self):
        for typ in ("diff", "diff_cpw"):
            _, p = wa.parameters(f"wb:line class=USB_90 type={typ} w=0.23 s=0.15 gap=0.3 copper=tracks")
            self.assertEqual((p["type"], p["w"], p["s"], p["gap"]), (typ, 0.23, 0.15, 0.3))
        _, p = wa.parameters("wb:line class=USB_90 type=diff_cpw")
        self.assertEqual(p["s"], 0.2)
        for bad in ("s=0", "s=-0.1", "s=abc"):
            with self.assertRaises(wa.AreaError, msg=bad):
                wa.parameters("wb:line class=USB_90 type=diff " + bad)

    def test_has_diff_pairs(self):
        self.assertTrue(wa.has_diff_pairs(["USB_D+", "USB_D-"]))
        self.assertTrue(wa.has_diff_pairs(["HS_IN_P", "HS_IN_N"]))
        self.assertTrue(wa.has_diff_pairs(["/ETH/TX_P", "/ETH/TX_N"]))
        self.assertFalse(wa.has_diff_pairs(["RF_IN", "RF_OUT"]))
        self.assertFalse(wa.has_diff_pairs(["USB_D+"]))

    def test_diff_rules_and_conflicts(self):
        _, p_diff = wa.parameters("wb:line class=USB_90 type=diff w=0.23 s=0.15 gap=0.3 copper=tracks")
        txt = wa.line_rules_text(p_diff)
        self.assertIn('(rule "wb:line USB_90 gap"', txt)
        self.assertIn("(min 0.3mm)", txt)
        self.assertIn('(rule "wb:line USB_90 pair"', txt)
        self.assertIn("(priority 10)", txt)
        self.assertIn("(min 0.15mm)", txt)
        _, p_se = wa.parameters("wb:line class=SC_50 type=cpw w=0.65 gap=0.2")
        self.assertNotIn("pair", wa.line_rules_text(p_se))
        names = [
            "wb:line class=USB_90 type=diff w=0.23 s=0.15 gap=0.3 copper=tracks",
            "wb:line class=USB_90 type=diff w=0.23 s=0.20 gap=0.3 copper=tracks",
        ]
        self.assertEqual(wa.line_conflicts(names), {"USB_90": [(0.23, 0.3, 0.15), (0.23, 0.3, 0.2)]})


class Enabled(unittest.TestCase):
    def test_enabled_by_default(self):
        for name in ("wb:edge", "wb:keepmask", "wb:pour", "wb:line class=SC_50"):
            self.assertTrue(wa.parameters(name)[1]["enabled"], name)

    def test_enabled_no(self):
        self.assertFalse(wa.parameters("wb:pour enabled=no")[1]["enabled"])
        self.assertTrue(wa.parameters("wb:pour enabled=yes")[1]["enabled"])

    def test_other_value_is_an_error(self):
        with self.assertRaises(wa.AreaError):
            wa.parameters("wb:pour enabled=off")

    def test_set_enabled_round_trip(self):
        name = "wb:line class=SC_50 bends=round"
        off = wa.set_enabled(name, False)
        self.assertEqual(off, "wb:line class=SC_50 bends=round enabled=no")
        self.assertFalse(wa.parameters(off)[1]["enabled"])
        self.assertEqual(wa.set_enabled(off, True), name)
        self.assertEqual(wa.set_enabled(off, False), off)


if __name__ == "__main__":
    unittest.main()
