"""Read the limits Gloss needs from a .kicad_dru file of custom DRC rules.

Gloss does not evaluate rule conditions. For each constraint it takes the
largest minimum of all rules, which is safe: a rule that only relaxes a limit
for some items does not lower it. Two conditions are read: "A.Net != B.Net"
and "A.Net == B.Net", so that hole_to_hole can differ for the same net.
The KiCad DRC stays the final check.
"""
from __future__ import annotations

import re
from typing import Dict

_UNIT = {"mm": 1_000_000, "mil": 25_400, "in": 25_400_000, "um": 1_000}


def _value(text: str) -> int:
    m = re.match(r"\s*(-?[0-9.]+)\s*(mm|mil|in|um)?", text)
    if not m:
        return 0
    return int(round(float(m.group(1)) * _UNIT[m.group(2) or "mm"]))


def _rules(text: str):
    """Yield the text of each top-level (rule ...) block."""
    depth, start = 0, None
    i = 0
    in_str = False
    while i < len(text):
        ch = text[i]
        if ch == '"':
            in_str = not in_str
        elif not in_str:
            if ch == "#" and depth == 0:
                j = text.find("\n", i)
                i = len(text) if j < 0 else j
                continue
            if ch == "(":
                if depth == 0:
                    start = i
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and start is not None:
                    block = text[start:i + 1]
                    if block.startswith("(rule"):
                        yield block
        i += 1


def parse_dru(text: str) -> Dict[str, int]:
    """Largest minimum per constraint. Keys: clearance, hole_to_hole_same,
    hole_to_hole_diff, hole_clearance, edge_clearance."""
    out: Dict[str, int] = {}
    for block in _rules(text):
        cond = " ".join(re.findall(r'\(condition\s+"([^"]*)"\)', block))
        for kind, body in re.findall(r"\(constraint\s+([a-z_]+)\s*((?:\([^()]*\)\s*)*)\)", block):
            m = re.search(r"\(min\s+([^)]+)\)", body)
            if not m:
                continue
            v = _value(m.group(1))
            keys = [kind]
            if kind == "hole_to_hole":
                if "A.Net != B.Net" in cond:
                    keys = ["hole_to_hole_diff"]
                elif "A.Net == B.Net" in cond:
                    keys = ["hole_to_hole_same"]
                else:
                    keys = ["hole_to_hole_diff", "hole_to_hole_same"]
            for k in keys:
                out[k] = max(out.get(k, 0), v)
    return out
