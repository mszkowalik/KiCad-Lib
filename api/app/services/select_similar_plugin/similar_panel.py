"""The Select Similar window: Altium's Find Similar Objects grid as a panel.

The panel uses wxPython from KiCad's own Python. Tk 8.6.12, which KiCad 10.0.8
bundles, gets no mouse clicks on macOS 27: its buttons never fire. The window
floats. An IPC plugin runs in its own process and cannot dock into KiCad
(decision 0096).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

import wx
import wx.grid

from similar_board import KiCadBusy, KiCadGone, Session, kiid_of
from similar_engine import (ANY, DIFFERENT, MODES, SAME, Criterion, Obj,
                            criteria_from_templates, find_matches, fmt, summarize)

TITLE = "Select Similar"
POLL_MS = 700           # selection poll while following KiCad
POLL_SLOW_MS = 2500     # ... while a large selection is up: each poll serializes it
BIG_SELECTION = 300
GONE_LIMIT = 5          # consecutive failed polls before the panel gives up

OPTIONS = {             # Altium's defaults, plus the two this panel adds
    "zoom_matching": True,
    "select_matching": True,
    "clear_existing": True,
    "follow_selection": True,
    "keep_on_top": True,
}
LABELS = (("zoom_matching", "Zoom Matching"), ("select_matching", "Select Matching"),
          ("clear_existing", "Clear Existing"),
          ("follow_selection", "Follow KiCad Selection"), ("keep_on_top", "Keep on Top"))
COLOURS = {SAME: wx.Colour(0x1a, 0x6f, 0xd6), DIFFERENT: wx.Colour(0xd1, 0x45, 0x2b)}
COL_ATTR, COL_VALUE, COL_MATCH = 0, 1, 2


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


class Panel(wx.Frame):
    def __init__(self, session: Session, settings: Settings):
        self.settings = settings
        on_top = settings.get("keep_on_top", True)
        style = wx.DEFAULT_FRAME_STYLE | (wx.STAY_ON_TOP if on_top else 0)
        super().__init__(None, title=TITLE, style=style)
        self.session = session
        self.objects: List[Obj] = []          # the last board read, for the live count
        self.templates: List[Obj] = []
        self.template_kinds: set = set()
        self.criteria: List[Criterion] = []
        self.rows: Dict[int, Criterion] = {}  # grid row -> criterion; group rows are absent
        self.seen_selection: frozenset = frozenset()
        self.applied_selection: frozenset = frozenset()
        self.failed_polls = 0
        self.discard_edit = False

        self._build()
        frame = settings.get("frame", [])
        if len(frame) == 4 and all(isinstance(v, int) for v in frame):
            self.SetRect(wx.Rect(*frame))
            if wx.Display.GetFromWindow(self) == wx.NOT_FOUND:
                self.Centre()          # the saved place is on a screen that is gone
        else:
            self.SetSize(wx.Size(470, 660))
            self.Centre()
        self.Bind(wx.EVT_CLOSE, self.close)
        self.poll_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self.poll, self.poll_timer)
        self.poll_timer.StartOnce(POLL_MS)

    # --- layout -----------------------------------------------------------------

    def _build(self) -> None:
        p = wx.Panel(self)
        outer = wx.BoxSizer(wx.VERTICAL)

        head = wx.BoxSizer(wx.HORIZONTAL)
        self.template_label = wx.StaticText(p, label="Select an object in KiCad",
                                            style=wx.ST_ELLIPSIZE_END)
        head.Add(self.template_label, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        b = wx.Button(p, label="Use Selection")
        b.Bind(wx.EVT_BUTTON, lambda _e: self.load_selection())
        head.Add(b, 0, wx.ALIGN_CENTER_VERTICAL)
        outer.Add(head, 0, wx.EXPAND | wx.ALL, 8)

        g = self.grid = wx.grid.Grid(p)
        g.CreateGrid(0, 3)
        g.SetRowLabelSize(0)
        g.SetColLabelValue(COL_ATTR, "Attribute")
        g.SetColLabelValue(COL_VALUE, "Value")
        g.SetColLabelValue(COL_MATCH, "Match")
        g.SetColSize(COL_ATTR, 170)
        g.SetColSize(COL_MATCH, 80)
        g.SetSelectionMode(wx.grid.Grid.SelectRows)
        g.EnableGridLines(False)
        g.EnableDragRowSize(False)
        g.DisableDragColMove()
        g.SetCellHighlightPenWidth(0)
        g.SetCellHighlightROPenWidth(0)
        g.SetDefaultCellAlignment(wx.ALIGN_LEFT, wx.ALIGN_CENTRE)
        font = g.GetDefaultCellFont()
        self.normal = font
        self.bold = font.Bold()
        self.italic = font.Italic()
        g.Bind(wx.grid.EVT_GRID_CELL_LEFT_CLICK, self._on_click)
        g.Bind(wx.grid.EVT_GRID_CELL_LEFT_DCLICK, self._on_double)
        g.Bind(wx.grid.EVT_GRID_CELL_RIGHT_CLICK, self._on_menu)
        g.Bind(wx.grid.EVT_GRID_CELL_CHANGING, self._on_changing)
        g.Bind(wx.grid.EVT_GRID_CELL_CHANGED, self._on_changed)
        g.Bind(wx.grid.EVT_GRID_EDITOR_HIDDEN, self._on_editor_hidden)
        g.Bind(wx.EVT_KEY_DOWN, self._on_key)
        g.Bind(wx.EVT_SIZE, self._fit_columns)
        outer.Add(g, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)

        opts = wx.FlexGridSizer(cols=2, vgap=2, hgap=12)
        self.checks: Dict[str, wx.CheckBox] = {}
        for key, text in LABELS:
            cb = wx.CheckBox(p, label=text)
            cb.SetValue(self.settings.get(key, OPTIONS[key]))
            opts.Add(cb)
            self.checks[key] = cb
        self.checks["keep_on_top"].Bind(wx.EVT_CHECKBOX, self._apply_topmost)
        outer.Add(opts, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)

        self.status = wx.StaticText(p, label="", style=wx.ST_ELLIPSIZE_END)
        self.status.SetForegroundColour(wx.Colour(0x80, 0x80, 0x80))
        outer.Add(self.status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 8)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        buttons.AddStretchSpacer()
        for text, fn in (("Apply", lambda: self.apply()), ("OK", lambda: self.apply(close=True)),
                         ("Cancel", lambda: self.close())):
            b = wx.Button(p, label=text)
            b.Bind(wx.EVT_BUTTON, lambda _e, fn=fn: fn())
            buttons.Add(b, 0, wx.LEFT, 4)
        outer.Add(buttons, 0, wx.EXPAND | wx.ALL, 8)

        p.SetSizer(outer)
        frame_sizer = wx.BoxSizer(wx.VERTICAL)
        frame_sizer.Add(p, 1, wx.EXPAND)
        self.SetSizer(frame_sizer)
        self.SetMinSize(wx.Size(360, 420))
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _fit_columns(self, event) -> None:
        """The Value column takes the width that the other two leave."""
        event.Skip()
        g = self.grid
        width = g.GetClientSize().width - g.GetColSize(COL_ATTR) - g.GetColSize(COL_MATCH)
        g.SetColSize(COL_VALUE, max(80, width))

    def _apply_topmost(self, _event=None) -> None:
        on_top = self.checks["keep_on_top"].GetValue()
        style = self.GetWindowStyleFlag()
        self.SetWindowStyleFlag(style | wx.STAY_ON_TOP if on_top else style & ~wx.STAY_ON_TOP)

    def option(self, key: str) -> bool:
        return self.checks[key].GetValue()

    # --- template -------------------------------------------------------------

    def show(self) -> None:
        """Bring the window in front of KiCad (first start and a second click)."""
        if self.IsIconized():
            self.Iconize(False)
        self.Show()
        activate_app()
        self.Raise()

    def load_selection(self, quiet: bool = False) -> None:
        """Take KiCad's current selection as the template."""
        try:
            messages = self.session.selection()
            if not self.objects:
                self.objects = self.session.read()
            templates = self.session.templates(messages)
        except KiCadBusy:
            if not quiet:
                self._status("KiCad is busy. Finish the current tool, then try again.")
            return
        except KiCadGone as e:
            self._status(f"Lost KiCad: {e}")
            return
        self.seen_selection = frozenset(filter(None, map(kiid_of, messages)))
        if not templates:
            if not quiet:
                self._status("Nothing selected. Select an object in KiCad.")
            return
        self.set_templates(templates)

    def set_templates(self, templates: List[Obj]) -> None:
        self._finish_edit(save=False)
        old = {c.key: c.mode for c in self.criteria}
        kinds = {o.kind for o in templates}
        self.templates = templates
        self.criteria = criteria_from_templates(templates)
        # Altium's dialog remembers the match options between invocations;
        # keep them while the template stays the same kind of object.
        if kinds == self.template_kinds:
            for c in self.criteria:
                c.mode = old.get(c.key, c.mode)
        self.template_kinds = kinds
        if len(templates) == 1:
            self.template_label.SetLabel(f"Template: {templates[0].describe()}")
        else:
            self.template_label.SetLabel(f"Template: {summarize(templates)}")
        self._fill_grid()
        self.update_preview()

    def _fill_grid(self) -> None:
        g = self.grid
        g.ClearSelection()
        if g.GetNumberRows():
            g.DeleteRows(0, g.GetNumberRows())
        self.rows.clear()
        lines: List[object] = []
        group = None
        for c in self.criteria:
            if c.attr.group != group:
                group = c.attr.group
                lines.append(group)
            lines.append(c)
        g.AppendRows(len(lines))
        for r, line in enumerate(lines):
            for col in (COL_ATTR, COL_VALUE, COL_MATCH):
                g.SetReadOnly(r, col)
            if isinstance(line, str):
                g.SetCellValue(r, COL_ATTR, line)
                g.SetCellFont(r, COL_ATTR, self.bold)
                g.SetCellSize(r, COL_ATTR, 1, 3)
            else:
                self.rows[r] = line
                g.SetCellValue(r, COL_ATTR, "    " + line.attr.label)
                g.SetCellAlignment(r, COL_MATCH, wx.ALIGN_CENTRE, wx.ALIGN_CENTRE)
                self._paint(r)

    def _paint(self, r: int) -> None:
        c = self.rows[r]
        g = self.grid
        g.SetCellValue(r, COL_VALUE, c.display_value())
        g.SetCellValue(r, COL_MATCH, c.mode)
        colour = COLOURS.get(c.mode, g.GetDefaultCellTextColour())
        for col in (COL_ATTR, COL_VALUE, COL_MATCH):
            g.SetCellTextColour(r, col, colour)
        g.SetCellFont(r, COL_VALUE, self.italic if c.pattern is not None else self.normal)
        g.RefreshBlock(r, COL_ATTR, r, COL_MATCH)

    # --- editing --------------------------------------------------------------

    def _selected_rows(self) -> List[int]:
        g = self.grid
        rows = set(g.GetSelectedRows())
        for top, bottom in zip(g.GetSelectionBlockTopLeft(), g.GetSelectionBlockBottomRight()):
            rows.update(range(top.GetRow(), bottom.GetRow() + 1))
        if not rows and g.GetGridCursorRow() >= 0:
            rows.add(g.GetGridCursorRow())
        return sorted(r for r in rows if r in self.rows)

    def _select(self, r: int) -> None:
        if r not in self._selected_rows():
            self.grid.SetGridCursor(r, COL_ATTR)
            self.grid.SelectRow(r)

    def _set_mode(self, rows: List[int], mode: str) -> None:
        for r in rows:
            self.rows[r].mode = mode
            self._paint(r)
        self.update_preview()

    def _reset_values(self) -> None:
        for r in self._selected_rows():
            self.rows[r].pattern = None
            self._paint(r)
        self.update_preview()

    def _all_any(self) -> None:
        self._set_mode(list(self.rows), ANY)

    def _on_click(self, event) -> None:
        self._finish_edit()
        r = event.GetRow()
        if r not in self.rows or event.GetCol() != COL_MATCH:
            event.Skip()
            return
        # A click on Match opens Altium's Any / Same / Different choice, for
        # every selected row when the click lands inside the selection.
        self._select(r)
        rows = self._selected_rows()
        menu = wx.Menu()
        for mode in MODES:
            item = menu.AppendRadioItem(wx.ID_ANY, mode)
            item.Check(mode == self.rows[r].mode)
            menu.Bind(wx.EVT_MENU, lambda _e, m=mode: self._set_mode(rows, m), item)
        rect = self.grid.CellToRect(r, COL_MATCH)
        x, y = self.grid.CalcScrolledPosition(rect.GetLeft(), rect.GetBottom())
        at = self.grid.GetGridWindow().ClientToScreen(wx.Point(x, y))
        self.PopupMenu(menu, self.ScreenToClient(at))
        menu.Destroy()

    def _on_double(self, event) -> None:
        r = event.GetRow()
        if r in self.rows and event.GetCol() in (COL_ATTR, COL_VALUE):
            self._edit_value(r)
        else:
            event.Skip()

    def _on_menu(self, event) -> None:
        r = event.GetRow()
        if r in self.rows:
            self._select(r)
        if not self._selected_rows():
            return
        menu = wx.Menu()
        for mode in MODES:
            item = menu.Append(wx.ID_ANY, mode)
            menu.Bind(wx.EVT_MENU,
                      lambda _e, m=mode: self._set_mode(self._selected_rows(), m), item)
        menu.AppendSeparator()
        for text, fn in (("Reset Value", self._reset_values), ("Set All to Any", self._all_any)):
            item = menu.Append(wx.ID_ANY, text)
            menu.Bind(wx.EVT_MENU, lambda _e, fn=fn: fn(), item)
        self.PopupMenu(menu)
        menu.Destroy()

    def _on_key(self, event) -> None:
        if self.grid.IsCellEditControlEnabled():
            event.Skip()
            return
        code = event.GetKeyCode()
        modes = {ord("S"): SAME, ord("A"): ANY, ord("D"): DIFFERENT}
        if code in modes and not event.HasAnyModifiers():
            self._set_mode(self._selected_rows(), modes[code])
        elif code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            rows = self._selected_rows()
            if rows:
                self._edit_value(rows[0])
        else:
            event.Skip()

    def _on_char_hook(self, event) -> None:
        """Escape cancels an open value edit, or else closes the panel."""
        if event.GetKeyCode() != wx.WXK_ESCAPE:
            event.Skip()
        elif self.grid.IsCellEditControlEnabled():
            self._finish_edit(save=False)
        else:
            self.close()

    def _edit_value(self, r: int) -> None:
        """Type a value or a pattern into the Value cell. * and ? are wildcards."""
        self._finish_edit()
        g = self.grid
        g.MakeCellVisible(r, COL_VALUE)
        g.SetGridCursor(r, COL_VALUE)
        g.SetReadOnly(r, COL_VALUE, False)
        g.EnableCellEditControl()

    def _on_changing(self, event) -> None:
        if self.discard_edit:
            event.Veto()
        else:
            event.Skip()

    def _on_changed(self, event) -> None:
        r = event.GetRow()
        c = self.rows.get(r)
        if c is None:
            return
        text = self.grid.GetCellValue(r, COL_VALUE)
        distinct = list(dict.fromkeys(c.template_values))
        unchanged = len(distinct) == 1 and text == fmt(c.attr.vtype, distinct[0])
        c.pattern = None if unchanged or text == "" else text
        # Typing a value means "find this". A row left at Any would ignore it.
        if c.pattern is not None and c.mode == ANY:
            c.mode = SAME
        wx.CallAfter(self._paint, r)
        self.update_preview()

    def _on_editor_hidden(self, event) -> None:
        event.Skip()
        r = event.GetRow()
        if 0 <= r < self.grid.GetNumberRows():
            self.grid.SetReadOnly(r, COL_VALUE)

    def _finish_edit(self, save: bool = True) -> None:
        """Close the value editor, keeping what was typed unless `save` is False."""
        g = self.grid
        if not g.IsCellEditControlEnabled():
            return
        self.discard_edit = not save
        try:
            g.DisableCellEditControl()
        finally:
            self.discard_edit = False

    # --- matching ---------------------------------------------------------------

    def update_preview(self) -> None:
        if self.criteria:
            self._status("Preview: " + summarize(find_matches(self.objects, self.criteria)))

    def apply(self, close: bool = False) -> None:
        self._finish_edit()
        if not self.criteria:
            self._status("No template. Select an object in KiCad first.")
            return
        select_matching = self.option("select_matching")
        try:
            self.objects = self.session.read()  # fresh: the board may have changed
            matches = find_matches(self.objects, self.criteria)
            self.session.apply([o.kiid for o in matches],
                               select_matching=select_matching,
                               zoom_matching=self.option("zoom_matching"),
                               clear_existing=self.option("clear_existing"))
            self.applied_selection = frozenset(
                filter(None, map(kiid_of, self.session.selection())))
        except KiCadBusy:
            self._status("KiCad is busy. Finish the current tool, then click Apply again.")
            return
        except KiCadGone as e:
            self._status(f"Lost KiCad: {e}")
            return
        self._status(("Selected: " if select_matching else "Found: ") + summarize(matches))
        if close:
            self.close()

    # --- following KiCad's selection -------------------------------------------

    def poll(self, _event=None) -> None:
        delay = POLL_MS
        if (self.option("follow_selection") and not self.grid.IsCellEditControlEnabled()
                and not self.IsIconized()):
            messages = None
            try:
                messages = self.session.selection()
                self.failed_polls = 0
            except KiCadBusy:
                pass
            except KiCadGone as e:
                self.failed_polls += 1
                if self.failed_polls >= GONE_LIMIT:
                    self._status(f"Lost KiCad: {e}")
                    wx.CallLater(1500, self.close)
                    return
            if messages is not None:
                ids = frozenset(filter(None, map(kiid_of, messages)))
                if len(ids) > BIG_SELECTION:
                    delay = POLL_SLOW_MS
                # A new selection the panel did not make itself becomes the
                # template. An empty one keeps the template, as Altium's does.
                if ids and ids != self.seen_selection and ids != self.applied_selection:
                    self._follow(messages)
                self.seen_selection = ids
        self.poll_timer.StartOnce(delay)

    def _follow(self, messages) -> None:
        try:
            if not self.objects:
                self.objects = self.session.read()
            templates = self.session.templates(messages)
        except (KiCadBusy, KiCadGone):
            return
        if templates:
            self.set_templates(templates)

    # --- misc -----------------------------------------------------------------

    def _status(self, text: str) -> None:
        self.status.SetLabel(text)

    def close(self, _event=None) -> None:
        if not self:            # a second close, after Destroy
            return
        self.poll_timer.Stop()
        r = self.GetRect()
        self.settings.save(frame=[r.x, r.y, r.width, r.height],
                           **{k: cb.GetValue() for k, cb in self.checks.items()})
        self.Destroy()


def report_error(title: str, message: str) -> None:
    """A message box for errors before the panel exists. Needs a wx.App."""
    try:
        activate_app()
        wx.MessageBox(message, title, wx.OK | wx.ICON_ERROR | wx.STAY_ON_TOP)
    except Exception:
        print(f"{title}: {message}", file=sys.stderr)
