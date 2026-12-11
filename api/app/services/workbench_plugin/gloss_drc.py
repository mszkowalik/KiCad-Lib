"""Compare two KiCad DRC reports (kicad-cli pcb drc --format json).

Items are matched by type and description, without positions and lengths,
because Gloss moves the items it reports on.
"""
from __future__ import annotations

import collections
import re
from typing import Dict, List, Tuple

_LEN = re.compile(r",? ?length [0-9.]+ ?mm")
_NET = re.compile(r"\[[^\]]*\]")


def keys(report: dict):
    out: "collections.Counter" = collections.Counter()
    where: Dict[tuple, List[Tuple]] = {}
    for group in ("violations", "unconnected_items", "schematic_parity"):
        for v in report.get(group, []):
            items = v.get("items", [])
            if v.get("type") == "solder_mask_bridge":
                # KiCad names one mask opening and the first copper item it finds
                # there. That item changes when Gloss moves copper, so the
                # opening alone identifies the finding.
                items = [i for i in items if "Mask" in i.get("description", "")][:1] or items
            desc = tuple(sorted(_LEN.sub("", i.get("description", "")) +
                                (" at %.3f, %.3f" % (i.get("pos", {}).get("x", 0),
                                                     i.get("pos", {}).get("y", 0))
                                 if v.get("type") == "solder_mask_bridge" else "")
                                for i in items))
            if group == "unconnected_items":
                # The two items KiCad names are the nearest ones, and they change
                # when Gloss moves copper. The net identifies the finding.
                desc = tuple(sorted(set(_NET.findall(" ".join(desc))))) or desc
            k = (group, v.get("type", ""), desc)
            out[k] += 1
            where.setdefault(k, [(i.get("pos", {}).get("x"), i.get("pos", {}).get("y"))
                                 for i in items])
    return out, where


def diff_reports(before: dict, after: dict) -> dict:
    a, wa = keys(before)
    b, wb = keys(after)
    return {"added": [(n, k, wb.get(k)) for k, n in sorted((b - a).items())],
            "removed": [(n, k, wa.get(k)) for k, n in sorted((a - b).items())],
            "total_before": sum(a.values()), "total_after": sum(b.values())}


def format_diff(d: dict) -> str:
    lines = [f"DRC: {d['total_before']} items before, {d['total_after']} after."]
    for title in ("added", "removed"):
        rows = d[title]
        lines.append(f"{title}: {sum(n for n, _, _ in rows)}")
        for n, k, w in rows:
            at = ", ".join(f"({x:.3f}, {y:.3f})" for x, y in (w or []) if x is not None)
            lines.append(f"  {n} x {k[1]}: {' | '.join(k[2])}  at {at}")
    if d["added"]:
        lines.append("Gloss added DRC items. Press Undo, or fix them by hand.")
    return "\n".join(lines)
