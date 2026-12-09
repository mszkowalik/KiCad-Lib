"""The Gloss panel: options, Preview, Gloss and Undo.

Every call to KiCad and the engine runs in one worker thread, so the window
stays live during a long run. Tk is not thread-safe: the worker only puts
results on a queue, and the Tk loop reads the queue.
"""
from __future__ import annotations

import json
import queue
import shutil
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Callable, Dict, List, Optional

from gloss_drc import diff_reports, format_diff
from gloss_engine import MM, Engine, Options
from gloss_kipy import KiCadBusy, KiCadGone, Record, Session, new_workdir, run_drc

TITLE = "Gloss"


class Settings:
    """Options and window geometry, kept between runs. Never fatal."""

    def __init__(self, path: Optional[Path]):
        self.path = path
        self.data: Dict[str, object] = {}
        if path:
            try:
                self.data = json.loads(path.read_text())
            except (OSError, ValueError):
                self.data = {}

    def get(self, key: str, default):
        value = self.data.get(key, default)
        if isinstance(default, float) and isinstance(value, int):
            value = float(value)
        return value if isinstance(value, type(default)) else default

    def save(self, **values) -> None:
        self.data.update(values)
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, indent=1))
        except OSError:
            pass


class Panel:
    def __init__(self, root: tk.Tk, session: Session, settings: Settings):
        self.root = root
        self.session = session
        self.settings = settings
        self.records: List[Record] = []
        self.jobs: "queue.Queue" = queue.Queue()
        self.busy = False
        self.classes: List[str] = []
        self.class_vars: Dict[str, tk.BooleanVar] = {}

        s = settings
        self.v_scope = tk.StringVar(value=s.get("scope", "board"))
        self.v_ends = tk.BooleanVar(value=s.get("fix_ends", True))
        self.v_vias_out = tk.BooleanVar(value=s.get("vias_out_of_pads", True))
        self.v_via_gap = tk.StringVar(value=str(s.get("via_hole_margin_mm", 0.0)))
        self.v_straight = tk.BooleanVar(value=s.get("straighten", True))
        self.v_strength = tk.IntVar(value=s.get("strength", 1))
        self.v_snap_vias = tk.BooleanVar(value=s.get("snap_vias", True))
        self.v_snap_tracks = tk.BooleanVar(value=s.get("snap_tracks", True))
        self.v_grid = tk.StringVar(value=str(s.get("grid_mm", 0.1)))
        self.v_bus = tk.StringVar(value=s.get("bus", "none"))
        self.v_bus_gap = tk.StringVar(value=str(s.get("bus_max_gap_mm", 0.6)))
        self.v_refill = tk.BooleanVar(value=s.get("refill", True))
        self.v_drc = tk.BooleanVar(value=s.get("drc", False))
        self.skipped = set(s.get("skip_classes", []))
        self.skip_default = "skip_classes" not in s.data

        self._build()
        root.title(f"{TITLE} - {session.board_name}")
        geo = s.get("geometry", "")
        if geo:
            root.geometry(geo)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self._poll)
        self.run_job("Read the net classes", self._job_classes, self._fill_classes)

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        r = self.root
        r.minsize(460, 560)
        pad = {"padx": 8, "pady": 3}
        f = ttk.Frame(r, padding=8)
        f.pack(fill="both", expand=True)

        box = ttk.LabelFrame(f, text="Scope", padding=6)
        box.pack(fill="x", **pad)
        for val, txt in (("board", "Whole board"), ("selection", "Selected tracks and vias"),
                         ("nets", "Nets of the selected items")):
            ttk.Radiobutton(box, text=txt, value=val, variable=self.v_scope).pack(anchor="w")

        box = ttk.LabelFrame(f, text="Operations", padding=6)
        box.pack(fill="x", **pad)
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Checkbutton(row, text="Move via holes off pads, hole to pad edge", variable=self.v_vias_out).pack(side="left")
        ttk.Entry(row, textvariable=self.v_via_gap, width=6).pack(side="left", padx=4)
        ttk.Label(row, text="mm").pack(side="left")
        ttk.Checkbutton(box, text="Pull track ends to the pad or via centre",
                        variable=self.v_ends).pack(anchor="w")
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Checkbutton(row, text="Straighten tracks", variable=self.v_straight).pack(side="left")
        for val, txt in ((0, "weak"), (1, "normal"), (2, "strong")):
            ttk.Radiobutton(row, text=txt, value=val, variable=self.v_strength).pack(side="left", padx=2)
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Checkbutton(row, text="Vias to grid", variable=self.v_snap_vias).pack(side="left")
        ttk.Checkbutton(row, text="Tracks to grid", variable=self.v_snap_tracks).pack(side="left", padx=6)
        ttk.Label(row, text="grid").pack(side="left")
        ttk.Entry(row, textvariable=self.v_grid, width=6).pack(side="left", padx=4)
        ttk.Label(row, text="mm").pack(side="left")

        box = ttk.LabelFrame(f, text="Parallel tracks", padding=6)
        box.pack(fill="x", **pad)
        row = ttk.Frame(box)
        row.pack(fill="x")
        for val, txt in (("none", "Leave"), ("hug", "Pull together"), ("spread", "Spread out")):
            ttk.Radiobutton(row, text=txt, value=val, variable=self.v_bus).pack(side="left", padx=2)
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Label(row, text="Tracks are a group up to a copper gap of").pack(side="left")
        ttk.Entry(row, textvariable=self.v_bus_gap, width=6).pack(side="left", padx=4)
        ttk.Label(row, text="mm").pack(side="left")

        self.class_box = ttk.LabelFrame(f, text="Leave these net classes alone", padding=6)
        self.class_box.pack(fill="x", **pad)
        ttk.Label(self.class_box, text="(reading the board...)").pack(anchor="w")

        box = ttk.Frame(f)
        box.pack(fill="x", **pad)
        ttk.Checkbutton(box, text="Refill zones after a change", variable=self.v_refill).pack(anchor="w")
        ttk.Checkbutton(box, text="Compare the KiCad DRC before and after (slow)",
                        variable=self.v_drc).pack(anchor="w")

        row = ttk.Frame(f)
        row.pack(fill="x", **pad)
        self.b_preview = ttk.Button(row, text="Preview", command=self.preview)
        self.b_preview.pack(side="left")
        self.b_apply = ttk.Button(row, text="Gloss", command=self.apply)
        self.b_apply.pack(side="left", padx=6)
        self.b_undo = ttk.Button(row, text="Undo", command=self.undo, state="disabled")
        self.b_undo.pack(side="left")
        self.status = ttk.Label(row, text="")
        self.status.pack(side="left", padx=8)

        txt = ttk.Frame(f)
        txt.pack(fill="both", expand=True, **pad)
        self.report = tk.Text(txt, height=14, wrap="word", font=("Menlo", 11))
        sb = ttk.Scrollbar(txt, command=self.report.yview)
        self.report.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.report.pack(side="left", fill="both", expand=True)

    def _fill_classes(self, classes: List[str]) -> None:
        for w in self.class_box.winfo_children():
            w.destroy()
        self.classes = classes
        self.class_vars = {}
        for c in classes:
            on = (c != "Default") if self.skip_default else (c in self.skipped)
            v = tk.BooleanVar(value=on)
            self.class_vars[c] = v
            ttk.Checkbutton(self.class_box, text=c, variable=v).pack(anchor="w")

    # ------------------------------------------------------------------ jobs
    def run_job(self, what: str, fn: Callable[[], object], done: Optional[Callable] = None) -> None:
        if self.busy:
            return
        self.busy = True
        self._buttons()
        self.status.configure(text=what + "...")

        def work():
            t0 = time.time()
            try:
                self.jobs.put(("ok", fn(), done, time.time() - t0))
            except ValueError as e:
                self.jobs.put(("err", str(e), None, 0))
            except KiCadBusy:
                self.jobs.put(("err", "KiCad is busy. Close the open dialog or tool, then try again.",
                               None, 0))
            except KiCadGone as e:
                self.jobs.put(("err", f"Gloss cannot reach the PCB editor.\n{e}", None, 0))
            except Exception as e:      # report, never kill the panel
                import traceback
                self.jobs.put(("err", f"{type(e).__name__}: {e}\n{traceback.format_exc()}", None, 0))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self) -> None:
        try:
            while True:
                kind, value, done, secs = self.jobs.get_nowait()
                if kind == "msg":
                    self.status.configure(text=value)
                    continue
                self.busy = False
                self.status.configure(text=f"{secs:.1f} s" if kind == "ok" else "error")
                if kind == "ok" and done:
                    done(value)
                elif kind == "err":
                    self._say(value)
                self._buttons()
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _progress(self, text: str) -> None:
        self.jobs.put(("msg", text, None, 0))

    def _buttons(self) -> None:
        st = "disabled" if self.busy else "normal"
        self.b_preview.configure(state=st)
        self.b_apply.configure(state=st)
        self.b_undo.configure(state="disabled" if self.busy or not self.records else "normal")

    def _say(self, text: str) -> None:
        self.report.delete("1.0", "end")
        self.report.insert("end", text)

    # ------------------------------------------------------------------ options
    def _mm(self, var: tk.StringVar, name: str, lo: float, hi: float) -> int:
        try:
            v = float(var.get().replace(",", "."))
        except ValueError:
            raise ValueError(f"{name}: write a number in mm") from None
        if not lo <= v <= hi:
            raise ValueError(f"{name}: use a value from {lo} to {hi} mm")
        return int(round(v * MM))

    def options(self) -> Options:
        o = Options()
        o.fix_ends = self.v_ends.get()
        o.vias_out_of_pads = self.v_vias_out.get()
        o.via_hole_margin = self._mm(self.v_via_gap, "Hole to pad edge", 0.0, 1.0)
        o.straighten = self.v_straight.get()
        o.strength = self.v_strength.get()
        o.snap_vias = self.v_snap_vias.get()
        o.snap_tracks = self.v_snap_tracks.get()
        o.grid = self._mm(self.v_grid, "Grid", 0.001, 1.0)
        o.bus = self.v_bus.get()
        o.bus_max_gap = self._mm(self.v_bus_gap, "Group gap", 0.05, 5.0)
        o.skip_classes = {c for c, v in self.class_vars.items() if v.get()}
        self.settings.save(
            scope=self.v_scope.get(), fix_ends=o.fix_ends, vias_out_of_pads=o.vias_out_of_pads,
            via_hole_margin_mm=o.via_hole_margin / MM, straighten=o.straighten, strength=o.strength,
            snap_vias=o.snap_vias, snap_tracks=o.snap_tracks, grid_mm=o.grid / MM, bus=o.bus,
            bus_max_gap_mm=o.bus_max_gap / MM, refill=self.v_refill.get(), drc=self.v_drc.get(),
            skip_classes=sorted(o.skip_classes))
        return o

    # ------------------------------------------------------------------ actions
    def _job_classes(self):
        model = self.session.read_model()
        return sorted(set(model.net_class.values()) or {"Default"})

    def _prepare(self):
        """Read the board and run the engine. Returns (engine changes, options)."""
        opts = self._opts
        self._progress("Reading the board...")
        model = self.session.read_model()
        scope = self._scope
        if scope != "board":
            ids, nets = self.session.selection()
            if scope == "selection":
                if not ids:
                    raise ValueError("Select tracks or vias first, or choose another scope.")
                opts.scope = ids
            else:
                if not nets:
                    raise ValueError("Select an item with a net first, or choose another scope.")
                opts.scope = {s.id for s in model.segs.values() if s.net in nets} | \
                             {v.id for v in model.vias.values() if v.net in nets}
        self._progress("Glossing...")
        return Engine(model, opts).run()

    def _start(self, what: str, fn, done) -> None:
        try:
            self._opts = self.options()
        except ValueError as e:
            messagebox.showerror(TITLE, str(e), parent=self.root)
            return
        self._scope = self.v_scope.get()
        self._refill = self.v_refill.get()
        self._drc = self.v_drc.get()
        self.run_job(what, fn, done)

    def preview(self) -> None:
        def job():
            ch = self._prepare()
            ids = list(ch.modified_segs) + list(ch.deleted_segs) + list(ch.modified_vias)
            self.session.select(ids)
            return ch

        def done(ch):
            head = ("Preview: nothing changes on the board. KiCad now selects the tracks and "
                    "vias that Gloss would change.\n\n")
            self._say(head + summary(ch))
        self._start("Preview", job, done)

    def apply(self) -> None:
        def job():
            ch = self._prepare()
            if ch.empty():
                return ch, None, None
            before = self.session.snapshot() if self._drc else None
            self._progress("Writing to the board...")
            rec = self.session.apply(ch)
            if self._refill:
                self._progress("Refilling zones...")
                self.session.refill()
            drc = None
            if self._drc:
                self._progress("Running the DRC...")
                after = self.session.snapshot()
                cli = self.session.kicad_cli()
                path = self.session.board_path()
                wd = new_workdir()
                r0 = run_drc(cli, before, path, wd, "before")
                r1 = run_drc(cli, after, path, wd, "after")
                drc = diff_reports(r0, r1)
                shutil.rmtree(wd, ignore_errors=True)
            return ch, rec, drc

        def done(res):
            ch, rec, drc = res
            if rec is None:
                self._say("Gloss found nothing to change.\n\n" + summary(ch))
                return
            self.records.append(rec)
            text = summary(ch)
            if drc is not None:
                text = format_diff(drc) + "\n\n" + text
            self._say(text)
            self._buttons()
        self._start("Gloss", job, done)

    def undo(self) -> None:
        if not self.records:
            return
        rec = self.records[-1]

        def check():
            return self.session.changed_since(rec)

        def checked(bad):
            if bad and not messagebox.askyesno(
                    TITLE, f"{len(bad)} tracks or vias changed after the Gloss run. Undo puts "
                           "them back to the state before Gloss. Undo anyway?", parent=self.root):
                return
            refill = self.v_refill.get()

            def job():
                self.session.undo(rec)
                if refill:
                    self._progress("Refilling zones...")
                    self.session.refill()

            def done(_):
                self.records.pop()
                self._say(f"Undone. {len(self.records)} Gloss runs are left to undo.")
                self._buttons()
            self.root.after(10, lambda: self.run_job("Undo", job, done))
        self.run_job("Check the board", check, checked)

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def close(self) -> None:
        self.settings.save(geometry=self.root.geometry())
        self.root.destroy()


def summary(ch) -> str:
    lines = [f"{k}: {v}" for k, v in sorted(ch.counts.items())]
    lines.append(f"tracks: {len(ch.modified_segs)} changed, {len(ch.created_segs)} added, "
                 f"{len(ch.deleted_segs)} removed. vias: {len(ch.modified_vias)} moved.")
    if ch.log:
        lines.append("")
        lines.append("Left as they are:")
        lines += ["  " + s for s in ch.log[:200]]
        if len(ch.log) > 200:
            lines.append(f"  ... and {len(ch.log) - 200} more")
    return "\n".join(lines)


def report_error(title: str, message: str) -> None:
    """A message box for errors before the panel exists."""
    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        messagebox.showerror(title, message, parent=root)
        root.destroy()
    except tk.TclError:
        print(f"{title}: {message}", file=sys.stderr)
