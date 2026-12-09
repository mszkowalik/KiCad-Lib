"""Compare two KiCad DRC reports (kicad-cli pcb drc --format json).

    python3 tools/drc_diff.py BEFORE.json AFTER.json

Prints the violations and unconnected items that AFTER adds or removes.
Exit code 1 when AFTER adds anything.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from gloss_drc import diff_reports, format_diff  # noqa: E402


def main() -> int:
    with open(sys.argv[1]) as f:
        a = json.load(f)
    with open(sys.argv[2]) as f:
        b = json.load(f)
    d = diff_reports(a, b)
    print(format_diff(d))
    return 1 if d["added"] else 0


if __name__ == "__main__":
    sys.exit(main())
