"""The live impedance of a line area (wb_solve.py, decision 0122).

The request tests need no solver package. The solve tests need numpy, scipy, shapely and
triangle, as KiCad installs them from requirements.txt, and skip without them. Run them with the
plugin's Python environment.
"""
import importlib.util
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import wb_areas
import wb_solve

# The stackup of the CE Dongle V3.4 board, as wb_kipy.read_stackup gives it from KiCad 10.0.8
# (sandbox copy of the board, 2026-12-12).
CE_STACK = [
    {"kind": "mask", "layer": "F.Mask", "t": 0.01, "dk": 3.3, "tand": 0.0},
    {"kind": "copper", "layer": "F.Cu", "t": 0.035},
    {"kind": "dielectric", "sub": [{"t": 0.2104, "dk": 4.4, "tand": 0.02, "material": "7628"}]},
    {"kind": "copper", "layer": "In1.Cu", "t": 0.0152},
    {"kind": "dielectric", "sub": [{"t": 1.065, "dk": 4.6, "tand": 0.02, "material": "FR4"}]},
    {"kind": "copper", "layer": "In2.Cu", "t": 0.0152},
    {"kind": "dielectric", "sub": [{"t": 0.2104, "dk": 4.4, "tand": 0.02, "material": "7628"}]},
    {"kind": "copper", "layer": "B.Cu", "t": 0.035},
    {"kind": "mask", "layer": "B.Mask", "t": 0.01, "dk": 3.3, "tand": 0.0},
]


def params(name):
    return wb_areas.parameters(name)[1]


class Request(unittest.TestCase):
    def test_the_defaults_solve_the_drawn_line_on_the_board_stackup(self):
        req = wb_solve.request(params("wb:line class=SC_50"), CE_STACK, "ENIG")
        p = req["params"]
        self.assertEqual((p["template"], p["signal_layer"], p["reference_layers"]), ("cpw", "L1", ["L3"]))
        self.assertEqual((p["w"], p["gap"], p["soldermask"], p["via_fence"]), (0.65, 0.2, False, True))
        self.assertEqual((p["fence_distance"], p["via_pad"], p["via_hole"]), (0.1, 0.45, 0.2))
        self.assertEqual(p["cutout_mode"], "coplanar")     # what the generator draws: w + 2 gap
        self.assertEqual(req["f_hz"], 2.4e9)
        st = p["custom_stackup"]
        self.assertEqual([l.get("name") for l in st["layers"] if l["type"] == "copper"],
                         ["L1", "L2", "L3", "L4"])
        self.assertEqual([l["dk"] for l in st["layers"] if l["type"] == "dielectric"], [4.4, 4.6, 4.4])
        self.assertEqual(st["mask_dk"], 3.3)
        self.assertNotIn("_bottom_mask", st)                 # the request is plain JSON

    def test_a_bottom_line_is_solved_upside_down(self):
        req = wb_solve.request(params("wb:line class=SC_50 layer=B.Cu ref=In1.Cu"), CE_STACK, "ENIG")
        p = req["params"]
        self.assertEqual((p["signal_layer"], p["reference_layers"]), ("L1", ["L3"]))
        self.assertTrue(req["notes"])

    def test_cut_none_makes_the_layer_between_the_reference(self):
        req = wb_solve.request(params("wb:line class=SC_50 cut=none"), CE_STACK, "ENIG")
        self.assertEqual(req["params"]["reference_layers"], ["L2"])
        self.assertIn("In1.Cu", req["notes"][0])

    def test_a_library_stackup_must_have_the_copper_count_of_the_board(self):
        if not wb_solve.library_stackups():
            self.skipTest("no solver package beside the plugin")
        req = wb_solve.request(params("wb:line class=SC_50 stackup=JLC04161H-7628"), CE_STACK, "ENIG")
        self.assertEqual(req["params"]["custom_stackup"]["id"], "JLC04161H-7628")
        with self.assertRaises(wb_solve.SolveError):
            wb_solve.request(params("wb:line class=SC_50 stackup=jlc_2l_1p6"), CE_STACK, "ENIG")

    def test_a_layer_the_board_does_not_have_is_an_error(self):
        with self.assertRaises(wb_solve.SolveError):
            wb_solve.request(params("wb:line class=SC_50 ref=In3.Cu"), CE_STACK, "ENIG")

    def test_the_finish_follows_the_solver_presets(self):
        if not wb_solve.library_stackups():
            self.skipTest("no solver package beside the plugin")
        self.assertEqual(wb_solve.finish_of("ENIG")["thickness_um"], 4.53)
        self.assertEqual(wb_solve.finish_of("HAL lead-free")["thickness_um"], 10)
        self.assertEqual(wb_solve.finish_of("User defined")["thickness_um"], 0)

    def test_diff_and_diff_cpw_requests(self):
        req = wb_solve.request(
            params("wb:line class=USB_90 type=diff w=0.23 s=0.15 gap=0.3 ref=In1.Cu mask=closed cut=none fence=off copper=tracks"),
            CE_STACK, "ENIG",
        )
        p = req["params"]
        self.assertEqual((p["template"], p["w"], p["s"], p["soldermask"], p["via_fence"]), ("diff", 0.23, 0.15, True, False))
        self.assertEqual((p["signal_layer"], p["reference_layers"], p["cutout_mode"]), ("L1", ["L2"], "remove"))

        req2 = wb_solve.request(
            params("wb:line class=HS_90 type=diff_cpw w=0.4 s=0.2 gap=0.25 ref=In2.Cu mask=open cut=coplanar fence=on copper=tracks"),
            CE_STACK, "ENIG",
        )
        p2 = req2["params"]
        self.assertEqual((p2["template"], p2["w"], p2["s"], p2["gap"], p2["soldermask"], p2["via_fence"]),
                         ("diff_cpw", 0.4, 0.2, 0.25, False, True))
        self.assertEqual((p2["signal_layer"], p2["reference_layers"], p2["cutout_mode"]), ("L1", ["L3"], "coplanar"))


class SolverKeys(unittest.TestCase):
    def test_a_solver_key_does_not_change_the_geometry_name(self):
        a = "wb:line class=SC_50 w=0.6"
        self.assertEqual(wb_areas.geometry_name(a + " target=75 freq=5 stackup=JLC04161H-7628 z0=50.9"), a)
        self.assertEqual(wb_areas.geometry_name("wb:edge gap=0.9"), "wb:edge gap=0.9")

    def test_the_solver_keys_are_checked(self):
        for bad in ("target=0", "freq=0", "stackup=a/b"):
            with self.assertRaises(wb_areas.AreaError):
                params("wb:line class=SC_50 " + bad)


HAVE_SOLVER = not wb_solve.missing()


@unittest.skipUnless(HAVE_SOLVER, "the solver packages are not installed")
class Solve(unittest.TestCase):
    def run_live(self, name, stack=CE_STACK):
        req = wb_solve.request(params(name), stack, "ENIG")
        done, out = threading.Event(), {}
        wb_solve.Live().submit(req, lambda r, e: (out.update(r=r, e=e), done.set()))
        self.assertTrue(done.wait(120))
        self.assertIsNone(out["e"])
        return out["r"]

    def test_the_library_stackup_gives_the_platform_result(self):
        # The platform solver gave Z0 50.934 ohm for these values (fieldsolver_solve, 2026-12-12):
        # JLC04161H-7628, cpw, L1 over L3, w 0.65, gap 0.2, mask off, fence 0.1 mm, cut-out to the
        # fence, 2.45 GHz.
        r = self.run_live("wb:line class=SC_50 stackup=JLC04161H-7628 cut=fence freq=2.45")
        self.assertEqual(r["mode"], "single")
        self.assertAlmostEqual(r["z0"], 50.934, places=2)
        self.assertAlmostEqual(r["eps_eff"], 2.636, places=2)

    def test_diff_and_diff_cpw_solve_results(self):
        r_diff = self.run_live(
            "wb:line class=USB_90 type=diff w=0.23 s=0.15 gap=0.3 ref=In1.Cu mask=closed cut=none fence=off "
            "copper=tracks freq=0.48 stackup=JLC04161H-7628"
        )
        self.assertEqual(r_diff["mode"], "diff")
        self.assertAlmostEqual(r_diff["zdiff"], 90.315, places=1)
        self.assertAlmostEqual(r_diff["zdiff"], 2 * r_diff["zodd"], places=2)
        self.assertGreater(r_diff["zeven"], r_diff["zodd"])

        r_cpw = self.run_live(
            "wb:line class=HS_90 type=diff_cpw w=0.4 s=0.2 gap=0.25 ref=In2.Cu mask=open cut=coplanar fence=on "
            "copper=tracks freq=2.4 stackup=JLC04161H-7628"
        )
        self.assertEqual(r_cpw["mode"], "diff")
        self.assertAlmostEqual(r_cpw["zdiff"], 90.837, places=1)
        self.assertAlmostEqual(r_cpw["zdiff"], 2 * r_cpw["zodd"], places=2)

    def test_a_newer_request_stops_the_older_one(self):
        live = wb_solve.Live()
        calls = []
        done = threading.Event()
        old = wb_solve.request(params("wb:line class=SC_50"), CE_STACK, "ENIG")
        new = wb_solve.request(params("wb:line class=SC_50 w=0.5"), CE_STACK, "ENIG")
        live.submit(old, lambda r, e: calls.append("old"))
        live.submit(new, lambda r, e: (calls.append("new"), done.set()))
        self.assertTrue(done.wait(120))
        self.assertEqual(calls, ["new"])


if __name__ == "__main__":
    unittest.main()
