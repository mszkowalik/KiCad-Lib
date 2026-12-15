#!/usr/bin/env python3
"""Redraw every Layout Workbench area of a board file.

Run it with the Python that ships with KiCad, because the geometry needs pcbnew:

  /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 -B \\
      tools/wb_file.py <board>.kicad_pcb [--drc]

The board must not be open in KiCad. For each area, the script removes the members of the group
`wb:<area uuid>`, computes the area again, and writes the new items and the group. For `wb:line`
areas, it reads the net classes from the `.kicad_pro` beside the board and updates the net class
and `.kicad_dru` rules (unless `--no-rules` is passed). --drc fills the zones and runs the KiCad
DRC, as scripts/edge_strip.py does: the headless pcbnew module crashes when it fills or saves a
new zone, so this script writes the file as text.
"""
import argparse
import fnmatch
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
import wb_line  # noqa: E402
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
    keep = extra.get("keepout")
    s = "\t(zone\n"
    if net and not keep:
        s += f'\t\t(net "{net}")\n'
    lay = " ".join(f'"{l}"' for l in layers)
    s += f'\t\t({"layer" if len(layers) == 1 else "layers"} {lay})\n\t\t(uuid "{uid}")\n'
    if name:
        s += f'\t\t(name "{name}")\n'
    s += "\t\t(hatch edge 0.5)\n"
    if priority and not keep:
        s += f"\t\t(priority {priority})\n"
    if keep:
        blocked = {"copper", "tracks"} if keep is True else set(keep)
        flag = lambda k: "not_allowed" if k in blocked else "allowed"        # noqa: E731
        s += "\t\t(connect_pads\n\t\t\t(clearance 0)\n\t\t)\n"
        s += "\t\t(min_thickness 0.25)\n"
        s += ("\t\t(keepout\n"
              f"\t\t\t(tracks {flag('tracks')})\n"
              f"\t\t\t(vias {flag('vias')})\n"
              f"\t\t\t(pads {flag('pads')})\n"
              f"\t\t\t(copperpour {flag('copper')})\n"
              f"\t\t\t(footprints {flag('footprints')})\n"
              "\t\t)\n")
        s += "\t\t(fill\n\t\t\t(thermal_gap 0.5)\n\t\t\t(thermal_bridge_width 0.5)\n\t\t)\n"
    else:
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


def track_text(uid, x0, y0, x1, y1, w, layer, net):
    return (f"\t(segment\n\t\t(start {f(x0)} {f(y0)})\n\t\t(end {f(x1)} {f(y1)})\n"
            f'\t\t(width {f(w)})\n\t\t(layer "{layer}")\n\t\t(net "{net}")\n\t\t(uuid "{uid}")\n\t)\n')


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
    if "\n\t(zone\n" in text:
        i = text.index("\n\t(zone\n") + 1
    elif "\n\t(embedded_fonts" in text:
        i = text.rindex("\n\t(embedded_fonts") + 1
    else:
        i = text.rindex(")")
    return text[:i] + chunk + text[i:]


def insert_at_end(text, chunk):
    if "\n\t(embedded_fonts" in text:
        i = text.rindex("\n\t(embedded_fonts") + 1
    else:
        i = text.rindex(")")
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


def apply_track_fixes(text, fixes):
    """Apply copper=tracks end fixes to segment blocks in text: (uuid, end_idx_or_None, x, y)."""
    if not fixes:
        return text
    drop = {u for u, idx, _, _ in fixes if idx is None}
    moves = {u: (idx, x, y) for u, idx, x, y in fixes if idx is not None}
    if drop:
        text = drop_blocks(text, "segment", lambda blk: block_uuid(blk) in drop)
    if not moves:
        return text
    out, pos = [], 0
    for a, b in top_blocks(text, "segment"):
        blk = text[a:b]
        u = block_uuid(blk)
        if u in moves:
            idx, x, y = moves[u]
            tag = "start" if idx == 0 else "end"
            blk = re.sub(r"\(" + tag + r" [^)]+\)", f"({tag} {f(x)} {f(y)})", blk, count=1)
            out.append(text[pos:a] + blk)
            pos = b
    out.append(text[pos:])
    return "".join(out)


def project_class_nets(pro_path, board_nets) -> dict:
    """Read {class_name: [net_name, ...]} from a .kicad_pro file for the nets on the board."""
    if not os.path.isfile(pro_path):
        return {}
    with open(pro_path, encoding="utf-8") as fh:
        data = json.load(fh)
    ns = data.get("net_settings") or {}
    out = {}
    board_set = set(board_nets)
    for net, classes in (ns.get("netclass_assignments") or {}).items():
        if net not in board_set:
            continue
        for c in classes:
            out.setdefault(c, set()).add(net)
    for pat in (ns.get("netclass_patterns") or []):
        c = pat.get("netclass")
        expr = pat.get("pattern")
        if not c or not expr:
            continue
        for net in board_set:
            if fnmatch.fnmatchcase(net, expr):
                out.setdefault(c, set()).add(net)
    return {c: sorted(v) for c, v in out.items()}


def update_project_net_class(pro_path, p: dict) -> bool:
    """Update a net class's width/clearance (and diff pair width/gap) in .kicad_pro."""
    if not os.path.isfile(pro_path):
        return False
    with open(pro_path, encoding="utf-8") as fh:
        data = json.load(fh)
    classes = (data.get("net_settings") or {}).get("classes") or []
    is_diff = p["type"] in ("diff", "diff_cpw")
    clr = min(p["s"], p["gap"]) if is_diff else p["gap"]
    changed = False
    for c in classes:
        if c.get("name") != p["class"]:
            continue
        if c.get("track_width") != p["w"]:
            c["track_width"] = p["w"]
            changed = True
        if c.get("clearance") != clr:
            c["clearance"] = clr
            changed = True
        if is_diff:
            if c.get("diff_pair_width") != p["w"]:
                c["diff_pair_width"] = p["w"]
                changed = True
            if c.get("diff_pair_gap") != p["s"]:
                c["diff_pair_gap"] = p["s"]
                changed = True
    if not changed:
        return False
    tmp = pro_path + ".wb-tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, pro_path)
    return True


def redraw(board_path, write_rules=True):
    with open(board_path, encoding="utf-8") as fh:
        text = fh.read()
    text, removed = remove_generated(text)
    stage = os.path.join(tempfile.mkdtemp(), "stage.kicad_pcb")
    with open(stage, "w", encoding="utf-8") as fh:
        fh.write(text)
    b = pcbnew.LoadBoard(stage)

    stem = os.path.splitext(board_path)[0]
    pro_path = stem + ".kicad_pro"
    dru_path = stem + ".kicad_dru"
    board_nets = [str(n) for n in b.GetNetsByName() if str(n)]
    class_nets = project_class_nets(pro_path, board_nets)

    user1 = [d.GetText() for d in b.GetDrawings()
             if d.GetClass() == "PCB_TEXT" and d.GetLayer() == pcbnew.User_1]
    defaults = wb_areas.board_defaults(user1)
    areas, keep_mask, report, all_names = [], [], [], []
    for z in b.Zones():
        name = z.GetZoneName()
        if not (z.GetIsRuleArea() and wb_areas.is_area_name(name)):
            continue
        all_names.append(name)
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
        else:
            areas.append((z.m_Uuid.AsString(), name, kind, p, z.Outline().CloneDropTriangulation()))

    line_areas = [(u, p, o) for u, _, k, p, o in areas if k == "line"]
    conflicts = wb_areas.line_conflicts(all_names, defaults)

    via_chunk, track_chunk, zone_chunk, group_chunk, fixes_all = [], [], [], [], []
    rules_done = set()
    for area_uuid, name, kind, p, outline in areas:
        tracks, notes = [], []
        if kind == "pour":
            vias, zones, n_free = wb_pour.compute_pour(b, p, outline)
            n_free = len(zones)
        elif kind == "line":
            nets = class_nets.get(p["class"], [])
            others = [o for u, lp, o in line_areas if u != area_uuid and lp["class"] == p["class"]]
            res = wb_line.compute_line(b, p, outline, nets, others)
            vias, zones, notes, tracks = res[:4]
            if len(res) > 4:
                fixes_all.extend(res[4])
            if write_rules and p["class"] not in rules_done:
                rules_done.add(p["class"])
                if p["class"] in conflicts:
                    notes.append(f"warning: conflicting line areas for {p['class']}, rules left unchanged")
                else:
                    if update_project_net_class(pro_path, p):
                        notes.append(f"updated net class {p['class']} in {os.path.basename(pro_path)}")
                    if wb_areas.write_line_rules(dru_path, p):
                        notes.append(f"wrote rules for {p['class']} in {os.path.basename(dru_path)}")
        else:
            vias, zones, n_free = wb_edge.compute_strip(b, p, outline, keep_mask)
        members = []
        for x, y in vias:
            u = str(uuid.uuid4())
            via_chunk.append(via_text(u, x, y, p["via_d"], p["via_drill"], p["net"]))
            members.append(u)
        for t in tracks:
            u = str(uuid.uuid4())
            track_chunk.append(track_text(u, *t))
            members.append(u)
        for z in zones:
            u = str(uuid.uuid4())
            zone_chunk.append(zone_text(u, *z))
            members.append(u)
        if members:
            group_chunk.append(group_text(wb_areas.group_name(area_uuid), members))
        if kind == "pour":
            report.append(f"{name}: {len(zones)} zone{'' if len(zones) == 1 else 's'}")
        elif kind == "line":
            msg = f"{name}: {len(vias)} vias, {len(zones)} zones"
            if notes:
                msg += " (" + "; ".join(notes) + ")"
            report.append(msg)
        else:
            report.append(f"{name}: {len(vias)} vias on {n_free} free stretches, {len(zones)} zones")

    if fixes_all:
        text = apply_track_fixes(text, fixes_all)
    if via_chunk or track_chunk:
        text = insert_before_zones(text, "".join(via_chunk) + "".join(track_chunk))
    if zone_chunk or group_chunk:
        text = insert_at_end(text, "".join(zone_chunk) + "".join(group_chunk))
    with open(board_path, "w", encoding="utf-8") as fh:
        fh.write(text)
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
    ap.add_argument("--no-rules", action="store_true", help="do not update .kicad_pro or .kicad_dru")
    a = ap.parse_args()
    board = os.path.abspath(a.board)
    lock = os.path.join(os.path.dirname(board), "~" + os.path.basename(board) + ".lck")
    if os.path.exists(lock):
        sys.exit(f"KiCad holds {lock}. Close the board in KiCad, then run again.")
    removed, report = redraw(board, write_rules=not a.no_rules)
    print(f"removed {removed} generated items")
    for line in report:
        print(line)
    if a.drc:
        counts, unconnected = drc(board)
        print(f"DRC: {sum(counts.values())} violations {counts}, {unconnected} unconnected")


if __name__ == "__main__":
    main()
