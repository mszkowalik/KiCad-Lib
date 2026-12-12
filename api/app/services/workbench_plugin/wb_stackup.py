"""Write a stackup of the solver library into the board file: Board Setup > Physical Stackup.

KiCad 10.0 has no API call that writes the stackup: the IPC API reads it (GetBoardStackup) and
has no handler for UpdateBoardStackup, in 10.0 and on master (2026-12-12). So the panel saves the
board, this module replaces the (stackup ...) block of the .kicad_pcb file, and the panel tells
KiCad to load the file again (RevertDocument).

The library is fieldsolver/data/stackups.json, the stackups of the platform, shipped in the
plugin. Nothing is read from the platform.

What the block gets from the library stackup:
- the thickness of each copper layer, F.Cu, In1.Cu ... B.Cu in order from the top;
- one KiCad dielectric for each gap between two copper layers. A gap of several sheets gets one
  sub-layer for each sheet (addsublayer), as KiCad writes it;
- for each sheet: thickness, material name, epsilon_r and loss_tangent. The epsilon_r and
  loss_tangent are the datasheet point of the material nearest to 1 GHz. A .kicad_pcb holds one
  value with no frequency, and the platform compares a board with its stackup at that point
  (services/field_state.py), so the two agree;
- the thickness, material, epsilon_r and loss_tangent of the solder mask.

What the block keeps from the board: the silkscreen and paste layers, the colours, the copper
finish, dielectric_constraints, edge_connector and edge_plating. The finish is an option of the
order, not of the stackup code: the library finish of a JLCPCB stackup is an assumption. A board
with no finish gets the library finish.

This module has no KiCad import, so the tests run with any Python.
"""
import json
import math
import re

import wb_solve

REF_HZ = 1e9

COPPER_RE = re.compile(r'^(F\.Cu|B\.Cu|In\d+\.Cu)$')

# The finish of the library, by a word in its name, to the finish names of KiCad
# (pcbnew/board_stackup_manager/stackup_predefined_prms.cpp).
KICAD_FINISH = (("enepig", "ENEPIG"), ("enig", "ENIG"), ("lead-free", "HAL lead-free"),
                ("hasl", "HAL SnPb"), ("tin", "Immersion tin"), ("osp", "OSP"), ("none", "None"))


class StackupError(Exception):
    pass


# --------------------------------------------------------------------------- S-expression text
def _end(text: str, i: int) -> int:
    """The index after the list that opens at text[i] == "(". Strings may hold parentheses."""
    depth, n, in_str = 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise StackupError("the board file has an open parenthesis")


def _children(text: str, start: int, end: int) -> list:
    """[(start, end, tag)] of the direct child lists of the list text[start:end]."""
    out, i = [], start + 1
    while i < end - 1:
        c = text[i]
        if c == '"':
            i += 1
            while text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "(":
            e = _end(text, i)
            m = re.match(r"\(\s*([^\s()\"]+)", text[i:e])
            out.append((i, e, m.group(1) if m else ""))
            i = e
            continue
        i += 1
    return out


def _child(text: str, start: int, end: int, tag: str):
    return next(((s, e) for s, e, t in _children(text, start, end) if t == tag), None)


def _layer_name(item: str) -> str:
    m = re.match(r'\(\s*layer\s+"([^"]*)"', item)
    return m.group(1) if m else ""


def _keep(item: str, tag: str) -> str:
    """The (tag ...) child of a layer entry, or ""."""
    for s, e, t in _children(item, 0, len(item)):
        if t == tag:
            return item[s:e]
    return ""


# --------------------------------------------------------------------------- the library
def _library() -> tuple:
    root = wb_solve.solver_root()
    if root is None:
        raise StackupError("the field solver package is missing from the plugin")
    data = root / "fieldsolver" / "data"
    stacks = json.loads((data / "stackups.json").read_text())
    mats = json.loads((data / "materials.json").read_text())
    return stacks, {m["id"]: m for m in mats["materials"]}


def _point(mat: dict) -> dict:
    """The datasheet point of a material nearest to REF_HZ (fieldsolver.materials.reference_point)."""
    return min(mat["points"], key=lambda p: abs(math.log(p["f_hz"]) - math.log(REF_HZ)))


def _num(v: float) -> str:
    s = f"{v:.6f}".rstrip("0").rstrip(".")
    return s or "0"


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def kicad_finish(name: str) -> str:
    low = (name or "").lower()
    return next((k for word, k in KICAD_FINISH if word in low), "")


def plan(sid: str) -> dict:
    """The KiCad view of a library stackup: copper thicknesses, the gaps with their sheets, the
    two masks and the finish."""
    stacks, mats = _library()
    st = next((s for s in stacks.get("stackups", []) if s["id"] == sid), None)
    if st is None:
        raise StackupError(f"no stackup {sid} in the solver library")
    copper, gaps, pending = [], [], []
    for l in st["layers"]:
        if l["type"] == "copper":
            copper.append(l["thickness_mm"])
            if len(copper) > 1:
                gaps.append(pending)
            pending = []
            continue
        mat = mats.get(l.get("material", ""))
        if mat is None:
            raise StackupError(f"{sid}: the material {l.get('material')} is not in the library")
        p = _point(mat)
        label = (l.get("label") or "").lower()
        pending.append({"t": l["thickness_mm"], "material": mat["name"], "dk": p["dk"],
                        "tand": p["tand"], "core": "core" in label or "core" in mat["id"]})
    faces = st.get("faces") or {}
    masks = {}
    for side, face in (("F", "top"), ("B", "bottom")):
        mid = (faces.get(face) or {}).get("soldermask") or st.get("soldermask") or ""
        mat = mats.get(mid)
        masks[side] = None if mat is None else {
            "t": st.get("mask_thickness_mm") or 0.01, "material": mat["name"],
            "dk": _point(mat)["dk"], "tand": _point(mat)["tand"]}
    fin = (st.get("finish") or {}).get("type", "")
    return {"id": sid, "name": st.get("name", sid), "copper": copper, "gaps": gaps,
            "masks": masks, "finish": kicad_finish(fin)}


# --------------------------------------------------------------------------- the block
def copper_layers(text: str) -> list:
    """The copper layers of the board, F.Cu first and B.Cu last, from its (layers ...) list."""
    root = text.find("(")
    span = _child(text, root, _end(text, root), "layers")
    if span is None:
        raise StackupError("the board file has no (layers ...) list")
    names = re.findall(r'\(\s*\d+\s+"([^"]+)"', text[span[0]:span[1]])
    cu = [n for n in names if COPPER_RE.match(n)]
    inner = sorted((n for n in cu if n.startswith("In")), key=lambda n: int(n[2:-3]))
    return (["F.Cu"] if "F.Cu" in cu else []) + inner + (["B.Cu"] if "B.Cu" in cu else [])


def _entry(lines: list, ind: str) -> str:
    """A (layer ...) entry: the first line, then the children one level deeper."""
    head, *rest = lines
    return "\n".join([ind + head] + [ind + "\t" + r for r in rest] + [ind + ")"])


def _sheet_lines(s: dict) -> list:
    return [f"(thickness {_num(s['t'])})", f"(material {_q(s['material'])})",
            f"(epsilon_r {_num(s['dk'])})", f"(loss_tangent {_num(s['tand'])})"]


def block(p: dict, names: list, old: str, ind: str) -> str:
    """The new (stackup ...) block. old is the old block, or "" when the board has none."""
    if len(names) != len(p["copper"]):
        raise StackupError(f"{p['id']} has {len(p['copper'])} copper layers and the board has "
                           f"{len(names)}. Change the layer count in Board Setup first")
    olds, tail = {}, []
    if old:
        for s, e, t in _children(old, 0, len(old)):
            item = old[s:e]
            if t == "layer":
                olds[_layer_name(item)] = item
            else:
                tail.append((t, item))
    i2 = ind + "\t"

    def kept(name: str, kind: str) -> str:
        if name in olds:
            return i2 + olds[name]      # the old block sat at the same depth: its lines fit
        return _entry([f"(layer {_q(name)}", f"(type {_q(kind)})"], i2)

    def mask(side: str, kind: str) -> str:
        name = f"{side}.Mask"
        m = p["masks"][side]
        lines = [f"(layer {_q(name)}", f"(type {_q(kind)})"]
        color = _keep(olds.get(name, ""), "color")
        if color:
            lines.append(" ".join(color.split()))
        if m is None:
            thick = _keep(olds.get(name, ""), "thickness")
            lines += [" ".join(thick.split())] if thick else ["(thickness 0.01)"]
        else:
            lines += _sheet_lines(m)
        return _entry(lines, i2)

    out = [ind + "(stackup", kept("F.SilkS", "Top Silk Screen"), kept("F.Paste", "Top Solder Paste"),
           mask("F", "Top Solder Mask")]
    for n, name in enumerate(names):
        out.append(_entry([f"(layer {_q(name)}", '(type "copper")',
                           f"(thickness {_num(p['copper'][n])})"], i2))
        if n < len(p["gaps"]):
            sheets = p["gaps"][n]
            kind = "core" if sheets and all(s["core"] for s in sheets) else "prepreg"
            lines = [f'(layer "dielectric {n + 1}"', f"(type {_q(kind)})"]
            for k, s in enumerate(sheets):
                if k:
                    lines.append("addsublayer")
                lines += _sheet_lines(s)
            out.append(_entry(lines, i2))
    out += [mask("B", "Bottom Solder Mask"), kept("B.Paste", "Bottom Solder Paste"),
            kept("B.SilkS", "Bottom Silk Screen")]
    tags = [t for t, _ in tail]
    if "copper_finish" not in tags and p["finish"]:
        tail.insert(0, ("copper_finish", f"(copper_finish {_q(p['finish'])})"))
    if "dielectric_constraints" not in tags:
        tail.append(("dielectric_constraints", "(dielectric_constraints no)"))
    out += [i2 + item for _, item in tail]
    out.append(ind + ")")
    return "\n".join(out)


def rewrite(text: str, sid: str) -> tuple:
    """(new board file text, report lines): the board file with the library stackup sid."""
    p = plan(sid)
    names = copper_layers(text)
    root = text.find("(")
    setup = _child(text, root, _end(text, root), "setup")
    if setup is None:
        raise StackupError("the board file has no (setup ...) section")
    span = _child(text, setup[0], setup[1], "stackup")
    if span is not None:
        line = text.rfind("\n", 0, span[0]) + 1
        ind = text[line:span[0]]
        new = block(p, names, text[span[0]:span[1]], ind)
        out = text[:line] + new + text[span[1]:]
    else:
        line = text.rfind("\n", 0, setup[0]) + 1
        ind = text[line:setup[0]] + "\t"
        at = setup[0] + len("(setup")
        out = text[:at] + "\n" + block(p, names, "", ind) + text[at:]
    report = [f"stackup {sid}: {len(names)} copper layers, "
              f"{sum(p['copper']) + sum(s['t'] for g in p['gaps'] for s in g):.4f} mm "
              f"of copper and dielectric"]
    for n, g in enumerate(p["gaps"]):
        report.append(f"dielectric {n + 1}: " + " + ".join(
            f"{s['t']:g} mm {s['material']} Dk {s['dk']:g}" for s in g))
    return out, report


def expected(sid: str) -> list:
    """[(kind, thickness mm)] of the copper and dielectric layers, to check what KiCad loaded."""
    p = plan(sid)
    out = []
    for n, t in enumerate(p["copper"]):
        out.append(("copper", t))
        if n < len(p["gaps"]):
            out.append(("dielectric", sum(s["t"] for s in p["gaps"][n])))
    return out
