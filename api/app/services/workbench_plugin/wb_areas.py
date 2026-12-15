"""Layout Workbench areas: the name of a rule area holds the generator and its parameters.

A Workbench area is a rule area with no keepout flag whose name starts with PREFIX, for example
`wb:edge pitch=1.0 offset=0.75 net=GND`. Decision 0118 of KiCad Lib gives the storage rules.

This module has no KiCad import, so the tests run with any Python.
"""
import json
import re

PREFIX = "wb:"
SETTINGS_KEY = "wb"         # the board text on User.1 starts with {"wb"

# The defaults of the edge strip are the values of scripts/edge_strip.json on the CE Dongle V3.4
# board, branch hw-v3.4, 2026-12-09.
REFERENCE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")

# The parameters that take one of a fixed set of values, by generator. The panel shows a list.
CHOICES = {
    "edge": {"silk": ("keep", "ignore")},
    "line": {"type": ("cpw", "microstrip", "diff", "diff_cpw"), "mask": ("open", "closed"),
             "cut": ("coplanar", "fence", "width", "none"), "fence": ("on", "off"),
             "neck": ("on", "off"), "bends": ("45", "round"),
             "copper": ("zones", "tracks")},
}

EDGE_DEFAULTS = {
    "net": "GND",
    "via_d": 0.45,
    "via_drill": 0.2,
    "via_offset": 0.75,
    "via_to_courtyard": 0.5,
    "via_pitch": 1.0,
    "via_min_gap": 0.9,
    "ring_w": 1.5,
    "mask_w": 1.3,
    "edge_clearance": 0.5,
    "min_thickness": 0.25,
    "mask_min_width": 0.2,
    "priority": 40,
    "break_pitch": 10.0,
    "break_len": 1.0,
    "break_overlap": 0.2,
    "break_margin": 1.5,
    # The courtyard of a part whose reference starts with one of these does not stop a via:
    # a connector or a button often reaches over the board edge (edge_strip.py).
    "connector_prefixes": ["J", "SW"],
    # keep: the mask opening stays 0.2 mm away from the silkscreen, as in edge_strip.py.
    # ignore: the mask opening runs under the silkscreen. The KiCad DRC then reports
    # silk_over_copper there: 8 on the CE Dongle V3.4 board (2026-12-10).
    "silk": "keep",
    # The references of other parts whose courtyard may hold strip vias, comma-separated,
    # such as U5,D3. Parts in connector_prefixes need no entry. The vias still keep their distance
    # from the pads and holes of the part, and the mask opening still keeps out of its courtyard.
    "court_skip": "",
}

# The short names a designer types in the area name, and the parameter each one sets.
EDGE_KEYS = {
    "net": ("net", str),
    "offset": ("via_offset", float),
    "pitch": ("via_pitch", float),
    "gap": ("via_min_gap", float),
    "ring": ("ring_w", float),
    "mask": ("mask_w", float),
    "courtyard": ("via_to_courtyard", float),
    "edge": ("edge_clearance", float),
    "silk": ("silk", str),
    "court_skip": ("court_skip", str),
}

# A copper pour along the board outline. The clearance and the minimum width are the values of the
# EDGE_GND zones. "all" means every enabled copper layer of the board. Pads join the pour solid
# (board design rules, section 6, rule 8). A pad that needs thermal spokes sets them on the pad.
POUR_DEFAULTS = {
    "net": "GND",
    "layers": "all",
    "priority": 0,
    "clearance": 0.2,
    "min_thickness": 0.25,
    "margin": 0.5,          # the pour outline runs this far outside the board edge
}

POUR_KEYS = {
    "net": ("net", str),
    "layers": ("layers", str),
    "priority": ("priority", int),
    "clearance": ("clearance", float),
    "width": ("min_thickness", float),
}

# A controlled-impedance line for every track of one net class inside the area. The designer
# routes a thin guide track, and the generator draws the line copper, the neck-down at a narrow
# pad, the solder mask opening, the cut-out on the copper layers between the line and its
# reference, and the via fence. The parameter names follow the field solver of the platform
# (api/app/services/fieldsolver/templates.py, class Params), so its results copy across.
# The values are those of the SC_50 feeds on the CE Dongle V3.4 board: decision 0053 and
# pcb-stackup-and-design-rules.md section 4 of that repository. fence_dist is 0.1 mm: the V3.4
# fence vias sit 0.52 mm from the track edge to the via centre (measured on the board,
# 2026-12-10). The field solver default is 0.5 mm. The project owner asked for a closer and
# denser fence, so the pitch is 0.8 mm, against about 0.95 mm on V3.4.
LINE_DEFAULTS = {
    "class": "",            # the net class: the schematic assigns the nets to it
    "type": "cpw",          # cpw, microstrip, diff (edge-coupled pair), diff_cpw (coplanar pair)
    "layer": "F.Cu",        # the signal layer, the solver's signal_layer
    "ref": "In2.Cu",        # the reference layer, the solver's reference_layers
    "w": 0.65,              # the track width, mm
    "s": 0.2,               # differential pair spacing (edge-to-edge), mm (diff, diff_cpw)
    "gap": 0.2,             # the coplanar gap, mm: also the clearance of the net class
    "guide_max": 0.25,      # a track of the class no wider than this is a guide, mm. The DRC
                            # floor of a board can forbid a narrower track: 0.2 mm on the V3.4
    "mask": "open",         # open: no solder mask over the line, the solver's soldermask=False
    "mask_exp": 0.05,       # the opening reaches this far past the coplanar gap, mm
    "pad_keep": 0.3,        # solder mask kept between the opening and every pad, mm
    "cut": "coplanar",      # the cut-out on the layers between: coplanar = w + 2 gap wide
    "cut_w": 1.05,          # the cut-out width for cut=width, mm
    "fence": "on",          # a row of vias on each side of the line
    "fence_dist": 0.1,      # from the edge of the coplanar gap to the via pad edge, mm
    "via_pitch": 0.8,
    "via_min_gap": 0.7,
    "via_d": 0.45,
    "via_drill": 0.2,
    "net": "GND",           # the net of the fence vias and of the coplanar ground
    "copper": "zones",      # zones: the generator draws the line copper from thin guides.
                            # tracks: the designer routes the line as plain tracks of width w
    "bends": "45",          # 45: mitred corners. round: an arc of radius bend_r on the centre line
    "bend_r": 1.0,          # the centre-line radius of a round bend, mm. A short segment gets less
    "neck": "on",           # narrow the line to a pad narrower than neck_pad
    "neck_pad": 0.4,        # a pad narrower than this across the line gets a neck, mm
    "neck_len": 0.8,        # the neck reaches at least this far from the pad edge, to a bend
                            # of the guide, mm. V3.4: 0.83 mm to U1.1, a 0.2 mm pad
    "z0": 0.0,              # before 1.3.0: the impedance typed from the platform, ohm. Not used
    # The live impedance (wb_solve.py, decision 0122). A change of these redraws nothing.
    "target": 50.0,         # the impedance the line must have, ohm
    "freq": 2.4,            # the design frequency, GHz: the default of the platform solver
    "stackup": "board",     # board: Board Setup > Physical Stackup. Or a stackup id of the solver
                            # library, such as JLC04161H-7628
}

LINE_KEYS = {
    "class": ("class", str),
    "type": ("type", str),
    "layer": ("layer", str),
    "ref": ("ref", str),
    "w": ("w", float),
    "s": ("s", float),
    "gap": ("gap", float),
    "guide": ("guide_max", float),
    "mask": ("mask", str),
    "mask_exp": ("mask_exp", float),
    "pad_keep": ("pad_keep", float),
    "cut": ("cut", str),
    "cut_w": ("cut_w", float),
    "fence": ("fence", str),
    "fence_dist": ("fence_dist", float),
    "pitch": ("via_pitch", float),
    "min_gap": ("via_min_gap", float),
    "via_d": ("via_d", float),
    "drill": ("via_drill", float),
    "net": ("net", str),
    "neck": ("neck", str),
    "copper": ("copper", str),
    "bends": ("bends", str),
    "bend_r": ("bend_r", float),
    "neck_pad": ("neck_pad", float),
    "neck_len": ("neck_len", float),
    "z0": ("z0", float),
    "target": ("target", float),
    "freq": ("freq", float),
    "stackup": ("stackup", str),
}

# The keys of a line area that only the live impedance reads (wb_solve.py). A change of one of
# them redraws nothing.
SOLVER_ONLY = ("z0", "target", "freq", "stackup")
STACKUP_ID = re.compile(r"^[A-Za-z0-9_.-]+$")


def geometry_name(name: str) -> str:
    """The area name without the keys that only the solver reads: the part that decides a redraw."""
    if not name.startswith(PREFIX + "line"):
        return name
    words = name.split()
    return " ".join(w for w in words if w.split("=", 1)[0] not in SOLVER_ONLY)

KINDS = {"edge": (EDGE_DEFAULTS, EDGE_KEYS), "keepmask": ({}, {}), "pour": (POUR_DEFAULTS, POUR_KEYS),
         "line": (LINE_DEFAULTS, LINE_KEYS)}


def pour_layers(value: str, enabled: list) -> list:
    """The copper layers of a pour: "all", or names joined by commas, for example F.Cu,B.Cu."""
    if value.strip().lower() == "all":
        return list(enabled)
    names = [n.strip() for n in value.split(",") if n.strip()]
    bad = [n for n in names if n not in enabled]
    if bad or not names:
        raise AreaError(f"layers={value!r}: the board has no copper layer {', '.join(bad) or '(none)'}; "
                        f"it has {', '.join(enabled)}")
    return names


class AreaError(ValueError):
    pass


def is_area_name(name: str) -> bool:
    return name.startswith(PREFIX)


def parse_name(name: str):
    """Return (kind, {short key: text value}) from an area name. Raise AreaError on a bad name."""
    if not is_area_name(name):
        raise AreaError(f"not a Workbench area: {name!r}")
    words = name[len(PREFIX):].split()
    if not words:
        raise AreaError(f"no generator in {name!r}")
    kind, raw = words[0], {}
    if kind not in KINDS:
        raise AreaError(f"unknown generator {kind!r} in {name!r}")
    keys = KINDS[kind][1]
    for w in words[1:]:
        if "=" not in w:
            raise AreaError(f"{w!r} in {name!r} is not key=value")
        k, v = w.split("=", 1)
        if k not in keys and k != "enabled":
            raise AreaError(f"unknown parameter {k!r} for {kind}; known: {', '.join(sorted(keys))}")
        raw[k] = v
    return kind, raw


def set_enabled(name: str, on: bool) -> str:
    """The area name with enabled=no added, or removed."""
    kind, raw = parse_name(name)
    raw.pop("enabled", None)
    if not on:
        raw["enabled"] = "no"
    return make_name(kind, raw)


def make_name(kind: str, raw: dict) -> str:
    return " ".join([PREFIX + kind] + [f"{k}={v}" for k, v in raw.items()])


def board_defaults(texts) -> dict:
    """Read the defaults from the board texts: the first that parses as {"wb": {...}} wins."""
    for t in texts:
        t = t.strip()
        if not t.startswith('{"' + SETTINGS_KEY + '"'):
            continue
        try:
            d = json.loads(t)[SETTINGS_KEY]
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(d, dict):
            return d
    return {}


def parameters(name: str, defaults: dict = None) -> tuple:
    """Return (kind, parameters) for an area: built-in values, then board defaults, then the name."""
    kind, raw = parse_name(name)
    base, keys = KINDS[kind]
    p = dict(base)
    p.update((defaults or {}).get(kind, {}))
    enabled = raw.pop("enabled", "yes")
    if enabled not in ("yes", "no"):
        raise AreaError(f"enabled={enabled!r}: use yes or no")
    p["enabled"] = enabled == "yes"
    for k, v in raw.items():
        full, conv = keys[k]
        try:
            p[full] = conv(v)
        except ValueError:
            raise AreaError(f"{k}={v!r} in {name!r} is not a {conv.__name__}") from None
    if kind == "edge":
        if p["via_min_gap"] > p["via_pitch"]:
            raise AreaError(f"gap {p['via_min_gap']} mm is larger than pitch {p['via_pitch']} mm")
        if p["via_offset"] < p["via_d"] / 2:
            raise AreaError(f"offset {p['via_offset']} mm puts the via over the board edge")
        for key, allowed in CHOICES["edge"].items():
            if p[key] not in allowed:
                raise AreaError(f"{key}={p[key]!r}: use {' or '.join(allowed)}")
        bad = [r for r in p["court_skip"].split(",") if not REFERENCE.match(r)] if p["court_skip"] else []
        if bad:
            raise AreaError(f"court_skip={p['court_skip']!r}: {', '.join(map(repr, bad))} is not a reference; "
                            "write references such as SW2,SW3")
    if kind == "line":
        if not p["class"] or " " in p["class"]:
            raise AreaError("class= names the net class of the line, such as class=SC_50")
        for key, allowed in CHOICES["line"].items():
            if p[key] not in allowed:
                raise AreaError(f"{key}={p[key]!r}: use {', '.join(allowed)}")
        for key in ("w", "s", "via_d", "via_drill", "via_pitch", "bend_r"):
            if p[key] <= 0:
                raise AreaError(f"{key} must be more than 0")
        for key in ("gap", "mask_exp", "pad_keep", "fence_dist", "neck_len", "neck_pad", "guide_max"):
            if p[key] < 0:
                raise AreaError(f"{key} must be 0 or more")
        if p["copper"] == "zones" and p["guide_max"] >= p["w"]:
            raise AreaError(f"guide={p['guide_max']} mm is not narrower than w={p['w']} mm")
        if p["via_min_gap"] > p["via_pitch"]:
            raise AreaError(f"min_gap {p['via_min_gap']} mm is larger than pitch {p['via_pitch']} mm")
        if p["target"] <= 0:
            raise AreaError("target must be more than 0 ohm")
        if not 0.001 <= p["freq"] <= 100:
            raise AreaError(f"freq={p['freq']}: give the design frequency in GHz, from 0.001 to 100")
        if not STACKUP_ID.match(p["stackup"]):
            raise AreaError(f"stackup={p['stackup']!r}: use board, or a stackup id such as JLC04161H-7628")
    if kind == "pour":
        if p["priority"] < 0:
            raise AreaError(f"priority {p['priority']} is below 0")
        if p["clearance"] < 0 or p["min_thickness"] <= 0:
            raise AreaError("clearance must be 0 or more, and width more than 0")
    return kind, p


def group_name(area_uuid: str) -> str:
    return f"{PREFIX}{area_uuid}"


def has_diff_pairs(net_names) -> bool:
    """True when net_names holds at least one KiCad differential pair (+ / -, _P / _N, _DP / _DN)."""
    s = set(net_names)
    for n in s:
        for pos, neg in (("+", "-"), ("_P", "_N"), ("_p", "_n"), ("_DP", "_DN"), ("_dp", "_dn")):
            if n.endswith(pos) and (n[:-len(pos)] + neg) in s:
                return True
    return False


def line_conflicts(names, defaults=None) -> dict:
    """{net class: [(w, gap), ...] or [(w, gap, s), ...]} for each class whose enabled line areas
    ask for more than one width, gap or pair spacing. The net class and the rule file hold one
    value per class, so neither is written for such a class."""
    seen = {}
    for n in names:
        try:
            kind, p = parameters(n, defaults)
        except AreaError:
            continue
        if kind == "line" and p["enabled"]:
            key = (p["w"], p["gap"], p["s"]) if p["type"] in ("diff", "diff_cpw") else (p["w"], p["gap"])
            seen.setdefault(p["class"], set()).add(key)
    return {c: sorted(v) for c, v in seen.items() if len(v) > 1}


RULES_BEGIN = "# wb:line {cls} begin: the Layout Workbench writes this block. Do not edit it."
RULES_END = "# wb:line {cls} end"


def line_rules_text(p: dict) -> str:
    """The .kicad_dru block of a line area. Differential pairs add a higher-priority intra-class
    rule at spacing s so KiCad allows the pair at s while keeping pours at gap."""
    cls, mm_ = p["class"], lambda v: f"{v:g}mm"                 # noqa: E731
    out = [RULES_BEGIN.format(cls=cls),
           f'(rule "wb:line {cls} gap"',
           f'    (condition "A.NetClass == \'{cls}\' || B.NetClass == \'{cls}\'")',
           f'    (constraint clearance (min {mm_(p["gap"])})))']
    if p.get("type", "cpw") in ("diff", "diff_cpw"):
        out += [f'(rule "wb:line {cls} pair"',
                f'    (condition "A.NetClass == \'{cls}\' && B.NetClass == \'{cls}\'")',
                '    (priority 10)',
                f'    (constraint clearance (min {mm_(p["s"])})))']
    out.append(RULES_END.format(cls=cls))
    return "\n".join(out) + "\n"


def write_line_rules(path: str, p: dict) -> bool:
    """Put the block of a line area into the rule file. Returns True if the file changed."""
    import os
    block = line_rules_text(p)
    begin, end = RULES_BEGIN.format(cls=p["class"]), RULES_END.format(cls=p["class"])
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        text = "(version 1)\n"
    if begin in text and end in text:
        i = text.index(begin)
        j = text.index(end, i) + len(end)
        if j < len(text) and text[j] == "\n":
            j += 1
        new = text[:i] + block + text[j:]
    else:
        new = text.rstrip("\n") + "\n\n" + block
    if new == text:
        return False
    tmp = path + ".wb-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(new)
    os.replace(tmp, path)
    return True
