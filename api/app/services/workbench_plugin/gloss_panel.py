"""The Gloss panel: options, Preview, Gloss and Undo.

The panel uses wxPython from KiCad's own Python. Tk 8.6.12, which KiCad 10.0.8
bundles, gets no mouse clicks on macOS 27: its buttons never fire.

Every call to KiCad and the engine runs in one worker thread, so the window
stays live during a long run. wx is not thread-safe: the worker only puts
results on a queue, and a timer in the wx loop reads the queue.
"""
from __future__ import annotations

import json
import queue
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

import wx
import wx.lib.scrolledpanel as scrolled

from gloss_drc import diff_reports, format_diff
from gloss_engine import MM, Engine, Options
from gloss_view import Snapshot, ViewFrame
from wb_panel import AreasPage
from gloss_kipy import KiCadBusy, KiCadGone, Record, Session, new_workdir, run_drc

TITLE = "Layout Workbench"


def activate_app() -> None:
    """Make this process the active macOS app, so its window comes in front of KiCad.

    A process that KiCad starts in the background stays inactive on macOS, and
    its window opens behind the PCB editor. Never fatal.
    """
    if sys.platform != "darwin":
        return
    try:
        import ctypes
        import ctypes.util
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.sel_registerName.restype = ctypes.c_void_p
        send = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
        get = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(send)
        act = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool)(send)
        app = get(objc.objc_getClass(b"NSApplication"), objc.sel_registerName(b"sharedApplication"))
        act(app, objc.sel_registerName(b"activateIgnoringOtherApps:"), True)
    except Exception:
        pass


class Settings:
    """Options and window position, kept between runs. Never fatal."""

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


def _vcentre(sizer) -> int:
    """Centre vertically in a row. A column sizer refuses the flag."""
    return wx.ALIGN_CENTER_VERTICAL if sizer.GetOrientation() == wx.HORIZONTAL else 0


def _radios(parent, sizer, choices, value, flag=wx.RIGHT, border=8) -> Dict[object, wx.RadioButton]:
    """One radio group: the first button starts the group."""
    out = {}
    for i, (val, text) in enumerate(choices):
        rb = wx.RadioButton(parent, label=text, style=wx.RB_GROUP if i == 0 else 0)
        rb.SetValue(val == value)
        sizer.Add(rb, 0, flag | _vcentre(sizer), border)
        out[val] = rb
    return out


def _chosen(group: Dict[object, wx.RadioButton], default):
    for val, rb in group.items():
        if rb.GetValue():
            return val
    return default


class Panel(wx.Frame):
    def __init__(self, session: Session, settings: Settings):
        self.settings = s = settings
        style = wx.DEFAULT_FRAME_STYLE | (wx.STAY_ON_TOP if s.get("on_top", False) else 0)
        super().__init__(None, title=f"{TITLE} - {session.board_name}", style=style)
        # The small font of the KiCad side panels: the window fits beside the canvas.
        self.SetFont(wx.SMALL_FONT)
        self.session = session
        self.records: List[Record] = []
        self.jobs: "queue.Queue" = queue.Queue()
        self.busy = False
        self.class_boxes: Dict[str, wx.CheckBox] = {}
        self.view: Optional[ViewFrame] = None
        self.snapshot: Optional[Snapshot] = None
        self.skipped = set(s.get("skip_classes", []))
        self.skip_default = "skip_classes" not in s.data

        self._build()
        frame = s.get("window", [])     # "frame" held the size of the wide layout before 1.0
        if len(frame) == 4 and all(isinstance(v, int) for v in frame):
            self.SetRect(wx.Rect(*frame))
            if wx.Display.GetFromWindow(self) == wx.NOT_FOUND:
                self.Centre()          # the saved place is on a screen that is gone
        else:
            self.Centre()
        self.Bind(wx.EVT_CLOSE, self.close)
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._poll, self.timer)
        self.timer.Start(100)
        self.run_job("Read the net classes", self._job_classes, self._fill_classes)

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        s = self.settings
        # Two tabs: the Workbench areas, then Gloss. The Gloss controls live on page p.
        # Keep on top sits in the top right corner, above the tabs.
        self.c_on_top = wx.CheckBox(self, label="Keep on top")
        self.c_on_top.SetValue(s.get("on_top", False))
        self.c_on_top.SetToolTip("Keep this window over KiCad and the other windows.")
        self.c_on_top.Bind(wx.EVT_CHECKBOX, self._on_top)
        self.book = wx.Notebook(self)
        self.areas_page = AreasPage(self.book, s)
        self.book.AddPage(self.areas_page, "Areas")
        p = scrolled.ScrolledPanel(self.book)
        self.book.AddPage(p, "Gloss")
        self.book.SetSelection(1 if s.get("tab", "areas") == "gloss" else 0)
        self.book.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, lambda e: (
            s.save(tab="gloss" if self.book.GetSelection() == 1 else "areas"), e.Skip()))
        self.panel = p
        top = wx.BoxSizer(wx.VERTICAL)

        def group(title: str) -> wx.StaticBoxSizer:
            box = wx.StaticBoxSizer(wx.VERTICAL, p, title)
            top.Add(box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
            return box

        def row(box) -> wx.BoxSizer:
            r = wx.BoxSizer(wx.HORIZONTAL)
            box.Add(r, 0, wx.EXPAND | wx.ALL, 3)
            return r

        def check(parent_sizer, text, value, flag=wx.ALL, border=3) -> wx.CheckBox:
            cb = wx.CheckBox(p, label=text)
            cb.SetValue(value)
            parent_sizer.Add(cb, 0, flag | _vcentre(parent_sizer), border)
            return cb

        def number(parent_sizer, value) -> wx.TextCtrl:
            t = wx.TextCtrl(p, value=str(value), size=(60, -1))
            parent_sizer.Add(t, 0, wx.LEFT | wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 4)
            parent_sizer.Add(wx.StaticText(p, label="mm"), 0, wx.ALIGN_CENTER_VERTICAL)
            return t

        box = group("Scope")
        self.r_scope = _radios(p, box, (("board", "Whole board"),
                                        ("selection", "Selected tracks and vias"),
                                        ("nets", "Nets of the selected items")),
                               s.get("scope", "board"), flag=wx.ALL, border=3)

        box = group("Operations")
        self.c_vias_out = check(box, "Move via holes off pads", s.get("vias_out_of_pads", True))
        r = row(box)
        r.Add(wx.StaticText(p, label="    hole to pad edge"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.t_via_gap = number(r, s.get("via_hole_margin_mm", 0.0))
        self.c_ends = check(box, "Pull track ends to the pad or via centre", s.get("fix_ends", True))
        self.c_straight = check(box, "Straighten tracks", s.get("straighten", True))
        r = row(box)
        r.AddSpacer(16)
        self.r_strength = _radios(p, r, ((0, "weak"), (1, "normal"), (2, "strong")),
                                  s.get("strength", 1))
        r = row(box)
        self.c_snap_vias = check(r, "Vias to grid", s.get("snap_vias", True), flag=wx.RIGHT, border=8)
        self.c_snap_tracks = check(r, "Tracks to grid", s.get("snap_tracks", True), flag=0, border=0)
        r = row(box)
        r.Add(wx.StaticText(p, label="    grid"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.t_grid = number(r, s.get("grid_mm", 0.1))

        box = group("Parallel tracks")
        r = row(box)
        self.r_bus = _radios(p, r, (("none", "Leave"), ("hug", "Pull together"),
                                    ("spread", "Spread out")), s.get("bus", "none"))
        r = row(box)
        r.Add(wx.StaticText(p, label="Group up to a copper gap of"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.t_bus_gap = number(r, s.get("bus_max_gap_mm", 0.6))

        self.class_sizer = group("Leave these net classes alone")
        self.class_wait = wx.StaticText(p, label="(reading the board...)")
        self.class_sizer.Add(self.class_wait, 0, wx.ALL, 3)

        box = wx.BoxSizer(wx.VERTICAL)
        top.Add(box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.c_refill = check(box, "Refill zones after a change", s.get("refill", True))
        self.c_drc = check(box, "Compare the DRC before and after (slow)", s.get("drc", False))
        self.c_view = check(box, "Show before and after in a window", s.get("show_view", True))

        r = wx.BoxSizer(wx.HORIZONTAL)
        top.Add(r, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.b_preview = wx.Button(p, label="Preview", style=wx.BU_EXACTFIT)
        self.b_apply = wx.Button(p, label="Gloss", style=wx.BU_EXACTFIT)
        self.b_undo = wx.Button(p, label="Undo", style=wx.BU_EXACTFIT)
        self.b_view = wx.Button(p, label="Before / after", style=wx.BU_EXACTFIT)
        for b, fn in ((self.b_preview, self.preview), (self.b_apply, self.apply), (self.b_undo, self.undo),
                      (self.b_view, self.open_view)):
            b.Bind(wx.EVT_BUTTON, lambda _e, fn=fn: fn())
            r.Add(b, 0, wx.RIGHT, 3)
        self.b_undo.Disable()
        self.b_view.Disable()
        self.status = wx.StaticText(p, label="", style=wx.ST_ELLIPSIZE_END)
        top.Add(self.status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)

        self.report = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP,
                                  size=(-1, 120))
        self.report.SetFont(wx.Font(wx.FontInfo(10).Family(wx.FONTFAMILY_TELETYPE)))
        top.Add(self.report, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        p.SetSizer(top)
        p.SetupScrolling(scroll_x=False)
        frame_sizer = wx.BoxSizer(wx.VERTICAL)
        frame_sizer.Add(self.c_on_top, 0, wx.ALIGN_RIGHT | wx.RIGHT | wx.TOP, 4)
        frame_sizer.Add(self.book, 1, wx.EXPAND)
        self.SetSizerAndFit(frame_sizer)
        # Both pages scroll, so Fit gives no height. Show the taller page whole if the screen
        # allows it, and let the window go lower than its content.
        pages = (self.areas_page, p)
        need = max(pg.GetSizer().GetMinSize().height for pg in pages)
        width = max([self.GetSize().width] + [pg.GetSizer().GetMinSize().width + 24 for pg in pages])
        screen = wx.Display(max(wx.Display.GetFromWindow(self), 0)).GetClientArea().height
        self.SetSize(wx.Size(width, min(need + self.c_on_top.GetSize().height + 60, screen - 40)))
        self.SetMinSize(wx.Size(width, 300))

    def _on_top(self, _event) -> None:
        on = self.c_on_top.GetValue()
        self.settings.save(on_top=on)
        style = self.GetWindowStyleFlag()
        self.SetWindowStyleFlag(style | wx.STAY_ON_TOP if on else style & ~wx.STAY_ON_TOP)

    def _fill_classes(self, classes: List[str]) -> None:
        self.class_wait.Destroy()
        for c in classes:
            on = (c != "Default") if self.skip_default else (c in self.skipped)
            cb = wx.CheckBox(self.panel, label=c)
            cb.SetValue(on)
            self.class_sizer.Add(cb, 0, wx.ALL, 3)
            self.class_boxes[c] = cb
        self.panel.Layout()
        self.panel.SetupScrolling(scroll_x=False, scrollToTop=False)

    # ------------------------------------------------------------------ jobs
    def run_job(self, what: str, fn: Callable[[], object], done: Optional[Callable] = None) -> None:
        if self.busy:
            return
        self.busy = True
        self._buttons()
        self.status.SetLabel(what + "...")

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

    def _poll(self, _event=None) -> None:
        try:
            while True:
                kind, value, done, secs = self.jobs.get_nowait()
                if kind == "msg":
                    self.status.SetLabel(value)
                    continue
                self.busy = False
                self.status.SetLabel(f"{secs:.1f} s" if kind == "ok" else "error")
                if kind == "ok" and done:
                    done(value)
                elif kind == "err":
                    self._say(value)
                self._buttons()
        except queue.Empty:
            pass

    def _progress(self, text: str) -> None:
        self.jobs.put(("msg", text, None, 0))

    def _buttons(self) -> None:
        self.b_preview.Enable(not self.busy)
        self.b_apply.Enable(not self.busy)
        self.b_undo.Enable(not self.busy and bool(self.records))
        self.b_view.Enable(self.snapshot is not None)

    def _say(self, text: str) -> None:
        self.report.SetValue(text)

    # ------------------------------------------------------------------ options
    @staticmethod
    def _mm(ctrl: wx.TextCtrl, name: str, lo: float, hi: float) -> int:
        try:
            v = float(ctrl.GetValue().replace(",", "."))
        except ValueError:
            raise ValueError(f"{name}: write a number in mm") from None
        if not lo <= v <= hi:
            raise ValueError(f"{name}: use a value from {lo} to {hi} mm")
        return int(round(v * MM))

    def options(self) -> Options:
        o = Options()
        o.fix_ends = self.c_ends.GetValue()
        o.vias_out_of_pads = self.c_vias_out.GetValue()
        o.via_hole_margin = self._mm(self.t_via_gap, "Hole to pad edge", 0.0, 1.0)
        o.straighten = self.c_straight.GetValue()
        o.strength = _chosen(self.r_strength, 1)
        o.snap_vias = self.c_snap_vias.GetValue()
        o.snap_tracks = self.c_snap_tracks.GetValue()
        o.grid = self._mm(self.t_grid, "Grid", 0.001, 1.0)
        o.bus = _chosen(self.r_bus, "none")
        o.bus_max_gap = self._mm(self.t_bus_gap, "Group gap", 0.05, 5.0)
        o.skip_classes = {c for c, cb in self.class_boxes.items() if cb.GetValue()}
        self.settings.save(
            scope=_chosen(self.r_scope, "board"), fix_ends=o.fix_ends,
            vias_out_of_pads=o.vias_out_of_pads, via_hole_margin_mm=o.via_hole_margin / MM,
            straighten=o.straighten, strength=o.strength, snap_vias=o.snap_vias,
            snap_tracks=o.snap_tracks, grid_mm=o.grid / MM, bus=o.bus,
            bus_max_gap_mm=o.bus_max_gap / MM, refill=self.c_refill.GetValue(),
            drc=self.c_drc.GetValue(), show_view=self.c_view.GetValue(),
            skip_classes=sorted(o.skip_classes))
        return o

    # ------------------------------------------------------------------ actions
    def _job_classes(self):
        model = self.session.read_model()
        return sorted(set(model.net_class.values()) or {"Default"})

    def _prepare(self, title: str):
        """Read the board and run the engine. Returns the engine changes."""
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
        engine = Engine(model, opts)
        ch = engine.run()
        ch.snapshot = Snapshot(engine, model, ch, title)
        return ch

    def _start(self, what: str, fn, done) -> None:
        try:
            self._opts = self.options()
        except ValueError as e:
            wx.MessageBox(str(e), TITLE, wx.OK | wx.ICON_ERROR, self)
            return
        self._scope = _chosen(self.r_scope, "board")
        self._refill = self.c_refill.GetValue()
        self._drc = self.c_drc.GetValue()
        self.run_job(what, fn, done)

    def preview(self) -> None:
        def job():
            ch = self._prepare("Preview, the board is unchanged")
            ids = list(ch.modified_segs) + list(ch.deleted_segs) + list(ch.modified_vias)
            self.session.select(ids)
            return ch

        def done(ch):
            head = ("Preview: nothing changes on the board. KiCad now selects the tracks and "
                    "vias that Gloss would change.\n\n")
            self._say(head + summary(ch))
            self._new_snapshot(ch)
        self._start("Preview", job, done)

    def apply(self) -> None:
        def job():
            ch = self._prepare("Gloss run")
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
            self._new_snapshot(ch)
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
            if bad and wx.MessageBox(
                    f"{len(bad)} tracks or vias changed after the Gloss run. Undo puts them "
                    "back to the state before Gloss. Undo anyway?",
                    TITLE, wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
                return
            refill = self.c_refill.GetValue()

            def job():
                self.session.undo(rec)
                if refill:
                    self._progress("Refilling zones...")
                    self.session.refill()

            def done(_):
                self.records.pop()
                self._say(f"Undone. {len(self.records)} Gloss runs are left to undo.")
                self._buttons()
            wx.CallAfter(self.run_job, "Undo", job, done)
        self.run_job("Check the board", check, checked)

    def _new_snapshot(self, ch) -> None:
        self.snapshot = ch.snapshot
        self._buttons()
        if self.c_view.GetValue() or (self.view and self.view.IsShown()):
            self.open_view()

    def open_view(self) -> None:
        if self.snapshot is None:
            return
        if self.view is None:
            self.view = ViewFrame(self.snapshot)
            self.view.Bind(wx.EVT_CLOSE, self._view_closed)
        else:
            self.view.load(self.snapshot)
        self.view.Show()
        activate_app()
        self.view.Raise()

    def _view_closed(self, _event=None) -> None:
        self.view.Destroy()
        self.view = None

    def show(self) -> None:
        """Bring the window in front of KiCad (first start and a second click)."""
        if self.IsIconized():
            self.Iconize(False)
        self.Show()
        activate_app()
        self.Raise()

    def close(self, _event=None) -> None:
        self.timer.Stop()
        self.areas_page.close()
        if self.view:
            self.view.Destroy()
            self.view = None
        r = self.GetRect()
        self.settings.save(window=[r.x, r.y, r.width, r.height])
        self.Destroy()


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
    """A message box for errors before the panel exists. Needs a wx.App."""
    try:
        activate_app()
        wx.MessageBox(message, title, wx.OK | wx.ICON_ERROR | wx.STAY_ON_TOP)
    except Exception:
        print(f"{title}: {message}", file=sys.stderr)
