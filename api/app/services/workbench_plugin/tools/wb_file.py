#!/usr/bin/env python3
"""Redraw every Layout Workbench area of a board file.

Run it with the Python that ships with KiCad, because the geometry needs pcbnew:

  /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 -B \\
      tools/wb_file.py <board>.kicad_pcb [--drc]

The board must not be open in KiCad. For each area, the script removes the members of the group
`wb:<area uuid>`, computes the area again, and writes the new items and the group. --drc fills the
zones and runs the KiCad DRC, as scripts/edge_strip.py does: the headless pcbnew module crashes
when it fills or saves a new zone, so this script writes the file as text.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import wx  # noqa: E402

wx.Log.EnableLogging(False)
import pcbnew  # noqa: E402

import wb_areas  # noqa: E402
import wb_edge  # noqa: E402
import wb_pour  # noqa: E402

KICAD_CLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"


def f(v):
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def pts_text(ring, indent="\t\t\t\t"):
    rows, row = [], []
    for x, y in ring:
        row.append(f"(xy {f(x)} {f(y)})")
        if len(row) == 6:
            rows.append(indent + " ".join(row))
            row = []
    if row:
        rows.append(indent + " ".join(row))
    return "\n".join(rows)


def zone_text(uid, name, net, layers, priority, rings, extra=None):
    extra = extra or {}
    s = "\t(zone\n"
    if net:
        s += f'\t\t(net "{net}")\n'
    lay = " ".join(f'"{l}"' for l in layers)
    s += f'\t\t({"layer" if len(layers) == 1 else "layers"} {lay})\n\t\t(uuid "{uid}")\n'
    if name:
        s += f'\t\t(name "{name}")\n'
    s += "\t\t(hatch edge 0.5)\n"
    if priority:
        s += f"\t\t(priority {priority})\n"
    s += "\t\t(connect_pads yes\n" + \
         f'\t\t\t(clearance {f(extra.get("clearance", 0.2)) if net else "0"})\n\t\t)\n' + \
         f'\t\t(min_thickness {f(extra.get("min_thickness", 0.25))})\n'
    s += "\t\t(fill yes\n" + \
         "\t\t\t(thermal_gap 0.5)\n\t\t\t(thermal_bridge_width 0.5)\n\t\t\t(island_removal_mode 0)\n\t\t)\n"
    for ring in rings:
        s += "\t\t(polygon\n\t\t\t(pts\n" + pts_text(ring) + "\n\t\t\t)\n\t\t)\n"
    return s + "\t)\n"


def via_text(uid, x, y, d, drill, net):
    return (f"\t(via\n\t\t(at {f(x)} {f(y)})\n\t\t(size {f(d)})\n\t\t(drill {f(drill)})\n"
            f'\t\t(layers "F.Cu" "B.Cu")\n\t\t(free yes)\n\t\t(net "{net}")\n\t\t(uuid "{uid}")\n\t)\n')


def group_text(name, members):
    m = " ".join(f'"{u}"' for u in members)
    return f'\t(group "{name}"\n\t\t(uuid "{uuid.uuid4()}")\n\t\t(members {m})\n\t)\n'


def top_blocks(text, kind):
    for m in re.finditer(r"\t\(" + kind + r"( [^\n]*)?\n.*?\n\t\)\n", text, flags=re.S):
        yield m.start(), m.end()


def drop_blocks(text, kind, test):
    out, pos = [], 0
    for a, b in top_blocks(text, kind):
        if test(text[a:b]):
            out.append(text[pos:a])
            pos = b
    out.append(text[pos:])
    return "".join(out)


def block_uuid(block):
    m = re.search(r'\n\t\t\(uuid "([0-9a-f-]+)"\)', block)
    return m.group(1) if m else None


def insert_before_zones(text, chunk):
    i = text.index("\n\t(zone\n") + 1 if "\n\t(zone\n" in text else text.rindex("\n\t(embedded_fonts") + 1
    return text[:i] + chunk + text[i:]


def insert_at_end(text, chunk):
    i = text.rindex("\n\t(embedded_fonts") + 1
    return text[:i] + chunk + text[i:]


def remove_generated(text):
    """Remove every Workbench group and its members. Return the text and the count of items."""
    members = set()
    for a, b in top_blocks(text, "group"):
        blk = text[a:b]
        if re.match(r'\t\(group "' + re.escape(wb_areas.PREFIX), blk):
            members.update(re.findall(r'"([0-9a-f-]{36})"', blk.split("(members", 1)[-1]))
    text = drop_blocks(text, "group", lambda blk: blk.startswith('\t(group "' + wb_areas.PREFIX))
    for kind in ("via", "zone", "segment"):
        text = drop_blocks(text, kind, lambda blk: block_uuid(blk) in members)
    return text, len(members)


def redraw(board_path):
    text = open(board_path).read()
    text, removed = remove_generated(text)
    stage = os.path.join(tempfile.mkdtemp(), "stage.kicad_pcb")
    open(stage, "w").write(text)
    b = pcbnew.LoadBoard(stage)

    user1 = [d.GetText() for d in b.GetDrawings()
             if d.GetClass() == "PCB_TEXT" and d.GetLayer() == pcbnew.User_1]
    defaults = wb_areas.board_defaults(user1)
    areas, keep_mask, report = [], [], []
    for z in b.Zones():
        name = z.GetZoneName()
        if not (z.GetIsRuleArea() and wb_areas.is_area_name(name)):
            continue
        try:
            kind, p = wb_areas.parameters(name, defaults)
        except wb_areas.AreaError as e:
            report.append(f"skipped {z.m_Uuid.AsString()}: {e}")
            continue
        if not p["enabled"]:
            report.append(f"skipped {z.m_Uuid.AsString()}: {name!r} is disabled")
            continue
        if kind == "keepmask":
            keep_mask.append(z.Outline().CloneDropTriangulation())
        elif kind == "line":        # needs the net classes of the project: the panel draws it
            report.append(f"skipped {z.m_Uuid.AsString()}: the panel draws {name!r}, this tool does not")
        else:
            areas.append((z.m_Uuid.AsString(), name, kind, p, z.Outline().CloneDropTriangulation()))

    via_chunk, zone_chunk, group_chunk = [], [], []
    for area_uuid, name, kind, p, outline in areas:
        if kind == "pour":
            vias, zones, n_free = wb_pour.compute_pour(b, p, outline)
            n_free = len(zones)
        else:
            vias, zones, n_free = wb_edge.compute_strip(b, p, outline, keep_mask)
        members = []
        for x, y in vias:
            u = str(uuid.uuid4())
            via_chunk.append(via_text(u, x, y, p["via_d"], p["via_drill"], p["net"]))
            members.append(u)
        for z in zones:
            u = str(uuid.uuid4())
            zone_chunk.append(zone_text(u, *z))
            members.append(u)
        group_chunk.append(group_text(wb_areas.group_name(area_uuid), members))
        if kind == "pour":
            report.append(f"{name}: {len(zones)} zone{'' if len(zones) == 1 else 's'}")
        else:
            report.append(f"{name}: {len(vias)} vias on {n_free} free stretches, {len(zones)} zones")

    if via_chunk:
        text = insert_before_zones(text, "".join(via_chunk))
    text = insert_at_end(text, "".join(zone_chunk) + "".join(group_chunk))
    open(board_path, "w").write(text)
    return removed, report


def drc(path):
    out = os.path.join(tempfile.mkdtemp(), "drc.json")
    cmd = [KICAD_CLI, "pcb", "drc", "--format", "json", "--severity-all", "--refill-zones",
           "--save-board", "-o", out, path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(out):
        sys.exit(f"kicad-cli failed on {path}:\n{r.stdout}\n{r.stderr}")
    d = json.load(open(out))
    counts = {}
    for v in d["violations"]:
        counts[v["type"]] = counts.get(v["type"], 0) + 1
    return counts, len(d["unconnected_items"])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("board")
    ap.add_argument("--drc", action="store_true", help="fill the zones and run the KiCad DRC")
    a = ap.parse_args()
    board = os.path.abspath(a.board)
    lock = os.path.join(os.path.dirname(board), "~" + os.path.basename(board) + ".lck")
    if os.path.exists(lock):
        sys.exit(f"KiCad holds {lock}. Close the board in KiCad, then run again.")
    removed, report = redraw(board)
    print(f"removed {removed} generated items")
    for line in report:
        print(line)
    if a.drc:
        counts, unconnected = drc(board)
        print(f"DRC: {sum(counts.values())} violations {counts}, {unconnected} unconnected")


if __name__ == "__main__":
    main()
