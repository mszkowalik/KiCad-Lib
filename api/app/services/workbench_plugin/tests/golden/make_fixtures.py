#!/usr/bin/env python3
"""Cut a fixture board for the generator regression tests out of a real board.

Run it with the Python that ships with KiCad, because it needs pcbnew:

  /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 -B \\
      tests/golden/make_fixtures.py <source>.kicad_pcb <fixture name> x0 y0 x1 y1

The script keeps the board outline, the stackup, the setup, the rule areas, and every footprint,
track, via, zone and drawing that touches the box (x0, y0)-(x1, y1), in mm. It removes all other
items, and the items that a Layout Workbench area drew (the members of the groups "wb:<uuid>").
It keeps the zone fills, because wb:line reads the fill of the reference layer. It writes
tests/golden/<fixture name>.kicad_pcb, with a copy of the source's .kicad_pro and .kicad_dru.

Run this script only to add a fixture. The tests read the board files in git, so a later KiCad
reads the same files that the expected results came from. After a run, add the cases to
cases.json, run tests/test_golden.py --update, and check every change in the expected results
before the commit.
"""
import os
import shutil
import sys

import wx

wx.Log.EnableLogging(False)
import pcbnew  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FM = pcbnew.FromMM


def cut(source, name, x0, y0, x1, y1):
    b = pcbnew.LoadBoard(source)
    box = pcbnew.BOX2I(pcbnew.VECTOR2I(FM(x0), FM(y0)), pcbnew.VECTOR2L(FM(x1 - x0), FM(y1 - y0)))

    generated = set()
    for g in b.Groups():
        if g.GetName().startswith("wb:"):
            generated |= {m.m_Uuid.AsString() for m in g.GetItems()}

    def outside(item):
        return not item.GetBoundingBox().Intersects(box)

    gone = list(b.Groups())
    gone += [t for t in b.GetTracks() if t.m_Uuid.AsString() in generated or outside(t)]
    gone += [fp for fp in b.GetFootprints() if outside(fp)]
    gone += [z for z in b.Zones() if z.m_Uuid.AsString() in generated
             or (not z.GetIsRuleArea() and outside(z))]
    gone += [d for d in b.GetDrawings() if d.GetLayer() != pcbnew.Edge_Cuts and outside(d)]
    for item in gone:
        b.Remove(item)
    out = os.path.join(HERE, name + ".kicad_pcb")
    pcbnew.SaveBoard(out, b)
    # The board setup lives in the project file: keep the source's, and its custom rules.
    stem = os.path.splitext(source)[0]
    for ext in (".kicad_pro", ".kicad_dru"):
        if os.path.isfile(stem + ext):
            shutil.copyfile(stem + ext, os.path.join(HERE, name + ext))
    prl = os.path.join(HERE, name + ".kicad_prl")
    if os.path.isfile(prl):
        os.remove(prl)
    print(f"wrote {out}: {len(b.GetFootprints())} footprints, {len(b.GetTracks())} tracks and vias, "
          f"{len(b.Zones())} zones")


if __name__ == "__main__":
    if len(sys.argv) != 7:
        sys.exit(__doc__)
    cut(sys.argv[1], sys.argv[2], *(float(v) for v in sys.argv[3:]))
