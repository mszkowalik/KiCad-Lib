"""KiCad-only BOM exclusion (owner decision 2026-12-09).

Mounting holes, bare test pads and light pipes are off the KiCad BOM, but a
bought part behind the flag still counts in the platform's material."""
from types import SimpleNamespace

from app.services.generator import kicad_bom_excluded
from app.services.project_bom import bom_line_excluded


def test_mechanical_types_off_kicad_bom():
    for t in ("MOUNTING_HOLE", "TESTPOINT", "LIGHTPIPE"):
        assert kicad_bom_excluded("Mechanical_7S", {"comp_type": t})


def test_jlc_assembled_testpoint_stays_in():
    assert not kicad_bom_excluded("TestPoints", {"comp_type": "TESTPOINT", "LCSC Part": "C5199798"})


def test_ordinary_and_simulation_parts():
    assert not kicad_bom_excluded("Resistor", {"comp_type": "RESISTOR"})
    assert not kicad_bom_excluded("Resistor", {})
    assert kicad_bom_excluded("Simulation", {})


def _li(cid, dnp=False, xbom=False):
    return SimpleNamespace(component_id=cid, dnp=dnp, exclude_from_bom=xbom)


def test_bought_part_behind_flag_still_counts():
    assert not bom_line_excluded(_li(1, xbom=True), virtual=set(), kicad_only={1})


def test_flag_still_excludes_other_lines():
    assert bom_line_excluded(_li(2, xbom=True), virtual=set(), kicad_only={1})
    assert bom_line_excluded(_li(None, xbom=True), virtual=set(), kicad_only={1})
    assert bom_line_excluded(_li(1, dnp=True), virtual=set(), kicad_only={1})
    assert bom_line_excluded(_li(3), virtual={3}, kicad_only=set())
    assert not bom_line_excluded(_li(4), virtual=set(), kicad_only=set())
