"""Apply stackup to board (wb_stackup.py): a library stackup written into a .kicad_pcb.

KiCad 10.0.8 loaded each kind of block these tests make, and saved it back unchanged
(kicad-cli pcb upgrade, 2026-12-12): a replaced block, a block on a board with none, and a gap of
two sheets (addsublayer).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wb_stackup

LAYERS = """\t(layers
\t\t(0 "F.Cu" signal)
\t\t(4 "In1.Cu" signal)
\t\t(6 "In2.Cu" signal)
\t\t(2 "B.Cu" signal)
\t\t(9 "F.Adhes" user "F.Adhesive")
\t)
"""

STACKUP = """\t\t(stackup
\t\t\t(layer "F.SilkS"
\t\t\t\t(type "Top Silk Screen")
\t\t\t\t(color "White")
\t\t\t)
\t\t\t(layer "F.Mask"
\t\t\t\t(type "Top Solder Mask")
\t\t\t\t(color "Black")
\t\t\t\t(thickness 0.02)
\t\t\t)
\t\t\t(layer "F.Cu"
\t\t\t\t(type "copper")
\t\t\t\t(thickness 0.07)
\t\t\t)
\t\t\t(layer "dielectric 1"
\t\t\t\t(type "prepreg")
\t\t\t\t(thickness 0.3)
\t\t\t\t(material "7628")
\t\t\t\t(epsilon_r 4.4)
\t\t\t\t(loss_tangent 0.02)
\t\t\t)
\t\t\t(copper_finish "ENIG")
\t\t\t(dielectric_constraints yes)
\t\t\t(edge_plating yes)
\t\t)
"""


def board(stackup: str = STACKUP, layers: str = LAYERS) -> str:
    return ('(kicad_pcb\n\t(version 20260206)\n' + layers + '\t(setup\n' + stackup
            + '\t\t(pad_to_mask_clearance 0)\n\t)\n\t(gr_text "a (b) \\"c\\"" (at 0 0))\n)\n')


def stackup_of(text: str) -> str:
    i = text.index("(stackup")
    return text[i:wb_stackup._end(text, i)]


class Rewrite(unittest.TestCase):
    def test_a_board_stackup_takes_the_library_thicknesses_and_materials(self):
        out, report = wb_stackup.rewrite(board(), "JLC04161H-7628")
        st = stackup_of(out)
        flat = " ".join(st.split())
        self.assertIn('(layer "F.Cu" (type "copper") (thickness 0.035) )', flat)
        self.assertIn('(layer "In1.Cu" (type "copper") (thickness 0.0152) )', flat)
        self.assertIn('(layer "dielectric 1" (type "prepreg") (thickness 0.2104) '
                      '(material "Prepreg 7628 (FR-4)") (epsilon_r 4.4) (loss_tangent 0.015) )', flat)
        self.assertIn('(layer "dielectric 2" (type "core") (thickness 1.065)', flat)
        self.assertEqual(flat.count('(layer "dielectric'), 3)
        self.assertIn("4 copper layers, 1.5862 mm", report[0])

    def test_the_board_keeps_its_finish_colours_and_settings(self):
        st = " ".join(stackup_of(wb_stackup.rewrite(board(), "JLC04161H-7628")[0]).split())
        self.assertIn('(copper_finish "ENIG")', st)            # the library says HASL
        self.assertIn("(dielectric_constraints yes)", st)
        self.assertIn("(edge_plating yes)", st)
        self.assertIn('(layer "F.SilkS" (type "Top Silk Screen") (color "White") )', st)
        self.assertIn('(layer "F.Mask" (type "Top Solder Mask") (color "Black") (thickness 0.01) '
                      '(material "Solder mask") (epsilon_r 3.8) (loss_tangent 0.02) )', st)

    def test_the_rest_of_the_file_does_not_change(self):
        text = board()
        out, _ = wb_stackup.rewrite(text, "JLC04161H-3313")
        i = text.index("(stackup")
        j = out.index("(stackup")
        self.assertEqual(out[:j], text[:i])
        self.assertEqual(out[j + len(stackup_of(out)):], text[i + len(stackup_of(text)):])

    def test_a_board_with_no_stackup_gets_a_whole_block_and_the_library_finish(self):
        out, _ = wb_stackup.rewrite(board(stackup=""), "JLC04161H-7628")
        st = " ".join(stackup_of(out).split())
        self.assertTrue(out.split("(setup", 1)[1].lstrip().startswith("(stackup"))
        for name in ("F.SilkS", "F.Paste", "F.Mask", "B.Mask", "B.Paste", "B.SilkS"):
            self.assertIn(f'(layer "{name}"', st)
        self.assertIn('(copper_finish "HAL lead-free")', st)
        self.assertIn("(dielectric_constraints no)", st)

    def test_a_gap_of_several_sheets_is_one_dielectric_with_sub_layers(self):
        layers = LAYERS.replace('\t\t(2 "B.Cu" signal)\n',
                                '\t\t(8 "In3.Cu" signal)\n\t\t(10 "In4.Cu" signal)\n\t\t(2 "B.Cu" signal)\n')
        st = " ".join(stackup_of(wb_stackup.rewrite(board(layers=layers), "JLC06121H-3313A")[0]).split())
        self.assertEqual(st.count('(layer "dielectric'), 5)
        gap = st[st.index('(layer "dielectric 3"'):st.index('(layer "In3.Cu"')]
        self.assertEqual(gap.count("addsublayer"), 2)
        self.assertEqual(gap.count("(thickness"), 3)
        self.assertIn("(thickness 0.218)", gap)
        self.assertLess(st.index('"In2.Cu"'), st.index('"dielectric 3"'))

    def test_a_different_copper_count_is_refused(self):
        with self.assertRaisesRegex(wb_stackup.StackupError, "6 copper layers and the board has 4"):
            wb_stackup.rewrite(board(), "JLC06161H-7628")

    def test_an_unknown_stackup_is_refused(self):
        with self.assertRaisesRegex(wb_stackup.StackupError, "no stackup"):
            wb_stackup.rewrite(board(), "nope")

    def test_the_copper_layers_are_in_stackup_order(self):
        layers = LAYERS.replace('(6 "In2.Cu" signal)', '(6 "In2.Cu" signal)\n\t\t(30 "In10.Cu" signal)')
        self.assertEqual(wb_stackup.copper_layers(board(layers=layers)),
                         ["F.Cu", "In1.Cu", "In2.Cu", "In10.Cu", "B.Cu"])

    def test_expected_lists_copper_and_gap_thicknesses(self):
        exp = wb_stackup.expected("JLC04161H-7628")
        self.assertEqual([k for k, _ in exp], ["copper", "dielectric"] * 3 + ["copper"])
        self.assertAlmostEqual(sum(t for _, t in exp), 1.5862, places=6)

    def test_finish_names_are_kicad_names(self):
        self.assertEqual(wb_stackup.kicad_finish("HASL (lead-free)"), "HAL lead-free")
        self.assertEqual(wb_stackup.kicad_finish("ENIG (1U″ Au)"), "ENIG")
        self.assertEqual(wb_stackup.kicad_finish("none / OSP"), "OSP")


if __name__ == "__main__":
    unittest.main()
