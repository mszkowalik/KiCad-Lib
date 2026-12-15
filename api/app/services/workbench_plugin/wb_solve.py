"""The impedance of a line area, from the field solver of the platform, on this computer.

The plugin runs the solver package of the platform, `fieldsolver` (decision 0122 of KiCad Lib).
It reads no platform API. In the repository the package is `api/app/services/fieldsolver`, beside
this folder. In the PCM package it is `plugins/fieldsolver`, next to this file.

A solve runs in a child process: a new process for each request. The panel stays free, and a
newer request stops an older solve. The child reads one JSON request on stdin and writes one JSON
result on stdout.

This module has no KiCad import and no solver import at the top, so the tests run with any Python.
"""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent

# The parameters of a line area that change the impedance.
SOLVE_KEYS = ("type", "layer", "ref", "w", "s", "gap", "mask", "mask_exp", "cut", "cut_w", "fence",
              "fence_dist", "via_d", "via_drill", "target", "freq", "stackup")

BOARD = "board"     # stackup=board: the stackup of the open board, from Board Setup

# The surface finish of KiCad, by its name in Board Setup, to a finish preset of the solver
# library (fieldsolver/data/stackups.json, "finish_presets"). A finish that is not here gets no
# finish layer, and the result says so.
FINISH = (("enig", "ENIG (1U″ Au)"), ("enepig", "ENIG (1U″ Au)"),
          ("hal", "HASL (lead-free)"), ("hasl", "HASL (lead-free)"),
          ("tin", "Immersion tin"), ("osp", "none / OSP"), ("none", "none / OSP"))


class SolveError(Exception):
    pass


def solver_root():
    """The folder that holds the package fieldsolver, or None."""
    for d in (HERE, HERE.parent):
        if (d / "fieldsolver" / "analysis.py").is_file():
            return d
    return None


def missing() -> str:
    """Why this computer cannot solve, or "" when it can. Imports nothing."""
    if solver_root() is None:
        return "the field solver package is missing from the plugin"
    import importlib.util
    gone = [m for m in ("numpy", "scipy", "shapely", "triangle") if importlib.util.find_spec(m) is None]
    if gone:
        return ("the Python packages " + ", ".join(gone) + " are missing. KiCad installs them from "
                "requirements.txt, except on a computer for which they have no wheel")
    return ""


def library_stackups() -> list:
    """[(id, name, number of copper layers)] of the solver library, read from its JSON file."""
    root = solver_root()
    if root is None:
        return []
    try:
        raw = json.loads((root / "fieldsolver" / "data" / "stackups.json").read_text())
    except (OSError, ValueError):
        return []
    return [(s["id"], s.get("name", s["id"]), sum(1 for l in s["layers"] if l["type"] == "copper"))
            for s in raw.get("stackups", [])]


# --------------------------------------------------------------------------- the request
def copper_names(stack: list) -> list:
    """The KiCad names of the copper layers of a board stackup, from the top."""
    return [l["layer"] for l in stack if l["kind"] == "copper"]


def board_stackup(stack: list, finish: str) -> dict:
    """The stackup of the solver for a board stackup, from the top down.

    stack is wb_kipy.read_stackup: a list of {"kind": "copper", "layer", "t"},
    {"kind": "dielectric", "sub": [{"t", "dk", "tand", "material"}]} and
    {"kind": "mask", "layer", "t", "dk", "tand"}, in mm, as KiCad lists them. The solver names the
    copper L1 to Ln from the top. A dielectric of several sheets gives one solver layer per sheet.
    """
    layers, cu, mask = [], 0, {}
    for l in stack:
        if l["kind"] == "copper":
            cu += 1
            layers.append({"type": "copper", "name": f"L{cu}", "thickness_mm": l["t"]})
        elif l["kind"] == "dielectric":
            for s in l["sub"]:
                if s["t"] <= 0:
                    continue
                if s["dk"] <= 0:
                    raise SolveError(f"a dielectric of the board stackup has no epsilon_r: "
                                     "set it in Board Setup > Physical Stackup")
                layers.append({"type": "dielectric", "dk": s["dk"], "tand": max(s["tand"], 0.0),
                               "thickness_mm": s["t"], "label": s.get("material") or "dielectric"})
        elif l["kind"] == "mask":
            mask[l["layer"][0]] = l             # "F" or "B"
    if cu < 2:
        raise SolveError("the board stackup has fewer than two copper layers")
    out = {"id": "board", "name": "board stackup", "manufacturer": "board", "layers": layers,
           "finish": finish_of(finish)}
    m = mask.get("F")
    if m and m["dk"] > 0:
        out["mask_dk"], out["mask_tand"] = m["dk"], max(m["tand"], 0.0)
    out["_bottom_mask"] = mask.get("B")
    return out


def finish_of(name: str) -> dict:
    presets = {}
    root = solver_root()
    if root is not None:
        try:
            raw = json.loads((root / "fieldsolver" / "data" / "stackups.json").read_text())
            presets = {f["type"]: f for f in raw.get("finish_presets", [])}
        except (OSError, ValueError):
            pass
    low = (name or "").lower()
    for key, preset in FINISH:
        if key in low and preset in presets:
            return {"type": presets[preset]["type"], "thickness_um": presets[preset]["thickness_um"]}
    return {"type": name or "none", "thickness_um": 0}


def library_stackup(sid: str) -> dict:
    """A stackup of the solver library as a custom stackup, so that it can be mirrored."""
    root = solver_root()
    raw = json.loads((root / "fieldsolver" / "data" / "stackups.json").read_text()) if root else {}
    for s in raw.get("stackups", []):
        if s["id"] == sid:
            d = json.loads(json.dumps(s))
            bottom = {}
            for key in ("soldermask", "finish"):
                v = d.get(key)
                if isinstance(v, dict) and ("top" in v or "bottom" in v):
                    d[key], bottom[key] = v.get("top"), v.get("bottom")
                else:
                    bottom[key] = v
            d["_bottom"] = bottom
            d["mask_geom"] = raw.get("soldermask_geometry")
            return d
    raise SolveError(f"stackup={sid}: no such stackup in the solver library. "
                     f"Use board, or one of: {', '.join(i for i, _, _ in library_stackups())}")


def request(p: dict, stack: list, finish: str) -> dict:
    """The request for one solve: the parameters of a line area (wb_areas.parameters) and the
    board stackup (wb_kipy.read_stackup). Raise SolveError when they do not make a line."""
    names = copper_names(stack)
    for key in ("layer", "ref"):
        if p[key] not in names:
            raise SolveError(f"{key}={p[key]}: not a copper layer of the board ({', '.join(names)})")
    if p["layer"] == p["ref"]:
        raise SolveError("the line layer and its reference are the same layer")
    if p["stackup"] == BOARD:
        st = board_stackup(stack, finish)
    else:
        st = library_stackup(p["stackup"])
        n = sum(1 for l in st["layers"] if l["type"] == "copper")
        if n != len(names):
            raise SolveError(f"stackup={p['stackup']} has {n} copper layers, the board {len(names)}")
    si, ri = names.index(p["layer"]), names.index(p["ref"])
    notes = []
    if p["cut"] == "none" and abs(ri - si) > 1:
        # Nothing is cut out between the line and its reference, so the nearest copper layer
        # on the way is the reference.
        ri = si + 1 if ri > si else si - 1
        notes.append(f"cut=none: {names[ri]} lies between the line and {p['ref']} and is not cut "
                     f"out, so the solver uses {names[ri]} as the reference")
    n = len(names)
    if si == n - 1:
        # The solver builds a line on the top layer or on an inner layer: turn the board over.
        st = _mirror_any(st)
        si, ri = n - 1 - si, n - 1 - ri
        notes.append("the line is on the bottom layer: solved with the board upside down")
    st.pop("_bottom_mask", None)
    st.pop("_bottom", None)
    coplanar = p["type"] in ("cpw", "diff_cpw")
    diff = p["type"] in ("diff", "diff_cpw")
    cut = {"coplanar": "coplanar", "fence": "fence", "width": "width", "none": "remove"}[p["cut"]]
    params = {
        "template": p["type"],
        "custom_stackup": st,
        "signal_layer": f"L{si + 1}",
        "reference_layers": [f"L{ri + 1}"],
        "w": p["w"],
        "s": p["s"] if diff else 0.2,
        "gap": p["gap"] if coplanar else 0.3,
        "soldermask": p["mask"] == "closed",
        "mask_expansion": p["mask_exp"],
        "via_fence": coplanar and p["fence"] == "on",
        "fence_distance": p["fence_dist"],
        "via_pad": p["via_d"],
        "via_hole": p["via_drill"],
        "cutout_mode": cut,
        "cutout": p["cut_w"],
    }
    return {"params": params, "f_hz": p["freq"] * 1e9, "notes": notes}


def _mirror_any(st: dict) -> dict:
    """The stackup upside down, so that the bottom layer is on top: the solver builds a line on
    the top layer and on inner layers only."""
    if "_bottom" in st:                 # a library stackup
        layers = list(reversed([dict(l) for l in st["layers"]]))
        cu = 0
        for l in layers:
            if l["type"] == "copper":
                cu += 1
                l["name"] = f"L{cu}"
        return dict(st, layers=layers, soldermask=st["_bottom"].get("soldermask"),
                    finish=st["_bottom"].get("finish") or {"type": "none / OSP", "thickness_um": 0})
    layers = list(reversed([dict(l) for l in st["layers"]]))
    cu = 0
    for l in layers:
        if l["type"] == "copper":
            cu += 1
            l["name"] = f"L{cu}"
    out = dict(st, layers=layers)
    out.pop("mask_dk", None)
    out.pop("mask_tand", None)
    b = st.get("_bottom_mask")
    if b and b["dk"] > 0:
        out["mask_dk"], out["mask_tand"] = b["dk"], max(b["tand"], 0.0)
    return out


# --------------------------------------------------------------------------- the child process
def solve(req: dict) -> dict:
    """Run one request. Import the solver here: only the child process loads it."""
    root = solver_root()
    if root is None:
        raise SolveError(missing())
    if str(root) not in sys.path:
        sys.path.append(str(root))      # after the plugin folders: never shadow a module
    import warnings
    warnings.filterwarnings("ignore", category=RuntimeWarning)  # numpy 2.0 on Apple Accelerate
    from fieldsolver.analysis import SolveOptions, solve as fs_solve
    from fieldsolver.templates import Params, build
    p = Params(**req["params"])
    r = fs_solve(build(p), SolveOptions(f_design=req["f_hz"], f_sweep=[], return_field=False))
    s = r["summary"]
    notes = req.get("notes", []) + list(r["notes"])
    if "Zdiff" in s:
        return {"mode": "diff", "z0": float(s["Zdiff"]), "zdiff": float(s["Zdiff"]),
                "zodd": float(s["Zodd"]), "zeven": float(s["Zeven"]), "zcomm": float(s["Zcomm"]),
                "eps_eff": float(s["eps_eff_odd"]), "eps_eff_even": float(s["eps_eff_even"]),
                "delay_ps_per_mm": float(s["delay_odd_ps_per_mm"]),
                "loss_db_m": float(s["alpha_odd_db_m"]), "coupling_k": float(s["coupling_k"]),
                "nodes": r["mesh"]["nodes"], "notes": notes}
    return {"mode": "single", "z0": float(s["Z0"]), "eps_eff": float(s["eps_eff"]),
            "delay_ps_per_mm": float(s["delay_ps_per_mm"]), "loss_db_m": float(s["alpha_db_m"]),
            "nodes": r["mesh"]["nodes"], "notes": notes}


def main() -> int:
    try:
        out = {"ok": True, "result": solve(json.loads(sys.stdin.read()))}
    except Exception as e:              # the panel shows every failure
        out = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    sys.stdout.write(json.dumps(out))
    return 0


class Live:
    """Solves in a child process. A newer request stops the solve of an older one."""

    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.gen = 0

    def submit(self, req: dict, done) -> None:
        """Start a solve. done(result, error) runs on the thread of the child: wrap it with
        wx.CallAfter. Only the newest request calls done."""
        with self.lock:
            self.gen += 1
            gen = self.gen
            self._stop()
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            self.proc = subprocess.Popen([sys.executable, "-B", str(HERE / "wb_solve.py")],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, cwd=str(HERE), env=env)
            proc = self.proc

        def run():
            try:
                out, _ = proc.communicate(json.dumps(req).encode())
                res = json.loads(out.decode() or "{}")
            except (OSError, ValueError) as e:
                res = {"ok": False, "error": str(e)}
            with self.lock:
                if gen != self.gen:
                    return                  # a newer request runs
                self.proc = None
            if res.get("ok"):
                done(res["result"], None)
            else:
                done(None, res.get("error") or "the solver stopped")

        threading.Thread(target=run, daemon=True).start()

    def _stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
        self.proc = None

    def close(self) -> None:
        with self.lock:
            self.gen += 1
            self._stop()


if __name__ == "__main__":
    sys.exit(main())
