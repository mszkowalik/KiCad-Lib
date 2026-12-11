"""The before and after view: two board views side by side, with one shared pan and zoom.

The view draws the tracks, vias, pads and board edge that Gloss read. It does
not draw zones or text. Gloss changes nothing that the view leaves out.

Pan and zoom work as in the user's KiCad 10.0: the view reads the mouse
and touchpad settings from kicad_common.json. Keys, in both halves:
  F or Home        fit the board
  N, P             next or previous change
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import wx

from gloss_engine import MM

Pt = Tuple[float, float]
BBox = Tuple[float, float, float, float]

BACKGROUND = wx.Colour(20, 20, 24)
EDGE = wx.Colour(208, 210, 205)
VIA = (190, 190, 190)
HOLE = wx.Colour(10, 10, 10)
CURSOR = wx.Colour(255, 255, 255, 160)
MARK_BEFORE = wx.Colour(255, 150, 0)      # changed items in the left view
MARK_AFTER = wx.Colour(0, 220, 255)       # changed items in the right view
MARK_FOCUS = wx.Colour(255, 255, 255, 90)
LAYER_COLOURS = {
    "F.Cu": (200, 52, 52),
    "In1.Cu": (194, 194, 0),
    "In2.Cu": (194, 0, 194),
    "In3.Cu": (0, 194, 194),
    "In4.Cu": (127, 200, 127),
    "B.Cu": (77, 127, 196),
}
SPARE_COLOURS = [(230, 130, 60), (140, 110, 230), (90, 200, 90), (200, 160, 120)]
DIM_ALPHA = 55
FULL_ALPHA = 235
COORD = re.compile(r"\((-?\d+\.\d+), (-?\d+\.\d+)\)")


class Snapshot:
    """The board before and after one Gloss run, as the engine saw it."""

    def __init__(self, engine, model, ch, title: str):
        self.title = title
        self.layers: List[str] = list(model.layers)
        self.pads = list(model.pads)
        self.edges = list(model.edges)
        self.net_names: Dict[int, str] = dict(model.net_names)
        self.before_segs = dict(engine.orig_segs)
        self.before_vias = dict(engine.orig_vias)
        self.after_segs = dict(model.segs)
        self.after_vias = dict(model.vias)
        self.changed_before: Set[str] = set(ch.modified_segs) | set(ch.deleted_segs)
        self.changed_after: Set[str] = set(ch.modified_segs) | set(ch.created_segs)
        self.moved_vias: Set[str] = set(ch.modified_vias)
        self.log: List[str] = list(ch.log)
        self.places = self._places()

    def bbox(self) -> Optional[BBox]:
        pts = [p for e in self.edges for p in e]
        if not pts:
            pts = [p for s in self.after_segs.values() for p in (s.a, s.b)]
            pts += [p.pos for p in self.pads]
        if not pts:
            return None
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return min(xs), min(ys), max(xs), max(ys)

    def _places(self) -> List[Tuple[str, BBox]]:
        """Group the changes into places: items less than 0.5 mm apart join a
        place, and a place grows to 3 mm at most. Then add the places that
        Gloss left as they are, from its log."""
        items = []   # (bbox, kind, net, id)
        for sid in self.changed_before:
            s = self.before_segs[sid]
            items.append((_seg_box(s), "t", s.net, sid))
        for sid in self.changed_after:
            s = self.after_segs[sid]
            items.append((_seg_box(s), "t", s.net, sid))
        for vid in self.moved_vias:
            for v in (self.before_vias[vid], self.after_vias[vid]):
                r = v.d / 2
                items.append(((v.pos[0] - r, v.pos[1] - r, v.pos[0] + r, v.pos[1] + r), "v", v.net, vid))
        gap = 0.5 * MM
        most = 3.0 * MM
        clusters: List[dict] = []
        for box, kind, net, item in sorted(items, key=lambda i: (i[0][1], i[0][0])):
            for c in clusters:
                b = c["box"]
                if box[0] <= b[2] + gap and box[2] >= b[0] - gap and \
                        box[1] <= b[3] + gap and box[3] >= b[1] - gap:
                    grown = (min(b[0], box[0]), min(b[1], box[1]), max(b[2], box[2]), max(b[3], box[3]))
                    if grown[2] - grown[0] > most or grown[3] - grown[1] > most:
                        continue
                    c["box"] = grown
                    break
            else:
                c = {"box": box, "t": set(), "v": set(), "nets": set()}
                clusters.append(c)
            c[kind].add(item)
            c["nets"].add(net)
        clusters.sort(key=lambda c: (round(c["box"][1] / MM), c["box"][0]))
        out = []
        for i, c in enumerate(clusters, 1):
            b = c["box"]
            nets = sorted(self.net_names.get(n, "?") for n in c["nets"])
            what = []
            if c["t"]:
                what.append(f"{len(c['t'])} track parts")
            if c["v"]:
                what.append(f"{len(c['v'])} vias")
            label = (f"{i}. ({(b[0] + b[2]) / 2 / MM:.2f}, {(b[1] + b[3]) / 2 / MM:.2f}) "
                     f"{', '.join(what)}: {', '.join(nets[:2])}{' ...' if len(nets) > 2 else ''}")
            out.append((label, b))
        for line in self.log:
            m = COORD.search(line)
            if m:
                x, y = float(m.group(1)) * MM, float(m.group(2)) * MM
                out.append(("left: " + line, (x, y, x, y)))
        return out


def _seg_box(s) -> BBox:
    r = s.width / 2
    return (min(s.a[0], s.b[0]) - r, min(s.a[1], s.b[1]) - r,
            max(s.a[0], s.b[0]) + r, max(s.a[1], s.b[1]) + r)


def _seg_dist(p: Pt, a: Pt, b: Pt) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


class ViewState:
    """The pan and zoom that both halves share."""

    def __init__(self):
        self.scale = 1e-5          # pixels per nm
        self.cx = 0.0              # board point at the centre of a half, nm
        self.cy = 0.0
        self.cursor: Optional[Pt] = None
        self.focus: Optional[BBox] = None


# KiCad's MOUSE_DRAG_ACTION values (include/mouse_drag_action.h, KiCad 10.0)
DRAG_ZOOM = 1
DRAG_PAN = 2
WXK_SHIFT, WXK_ALT, WXK_CONTROL = 306, 307, 308   # the wx key codes KiCad stores


class InputSettings:
    """The user's KiCad mouse and touchpad settings, from kicad_common.json.

    KiCad 10.0 reads them in WX_VIEW_CONTROLS::LoadSettings
    (common/view/wx_view_controls.cpp). The defaults below apply when the
    file is missing."""

    def __init__(self):
        self.center_on_zoom = True
        self.horizontal_pan = False
        self.zoom_speed = 5
        self.zoom_speed_auto = True
        self.zoom_acceleration = False
        self.scroll_modifier_zoom = 0
        self.scroll_modifier_pan_h = WXK_CONTROL
        self.scroll_modifier_pan_v = WXK_SHIFT
        self.reverse_scroll_zoom = False
        self.reverse_scroll_pan_h = False
        self.motion_pan_modifier = 0
        self.mouse_left = -1
        self.mouse_middle = DRAG_PAN
        self.mouse_right = DRAG_PAN
        try:
            data = json.loads(_kicad_common().read_text()).get("input", {})
        except (OSError, ValueError, AttributeError):
            data = {}
        for key, value in data.items():
            if hasattr(self, key) and isinstance(value, type(getattr(self, key))):
                setattr(self, key, value)

    def zoom_scale(self, rotation: int) -> float:
        """KIGFX::CONSTANT_ZOOM_CONTROLLER::GetScaleForRotation
        (common/view/zoom_controller.cpp). KiCad's accelerating controller is
        for Windows and Linux only, and this view does not copy it."""
        if self.zoom_speed_auto:
            k = {"darwin": 0.01}.get(sys.platform, 0.002 if sys.platform.startswith("linux") else 0.005)
        else:
            k = 0.001 * self.zoom_speed
        rotation = max(-100, min(100, rotation))
        d = rotation * k
        return 1 + d if rotation > 0 else 1 / (1 - d)


def _kicad_common() -> Path:
    base = os.environ.get("KICAD_CONFIG_HOME")
    if base:
        root = Path(base)
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Preferences" / "kicad"
    elif sys.platform.startswith("win"):
        root = Path(os.environ.get("APPDATA", str(Path.home()))) / "kicad"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "kicad"
    return root / "10.0" / "kicad_common.json"


class BoardCanvas(wx.Panel):
    """One half of the view. Pan and zoom follow KiCad 10.0's
    WX_VIEW_CONTROLS (common/view/wx_view_controls.cpp) with the user's
    own settings."""

    def __init__(self, parent, frame: "ViewFrame", after: bool):
        super().__init__(parent, style=wx.WANTS_CHARS | wx.FULL_REPAINT_ON_RESIZE)
        self.frame = frame
        self.after = after
        self.drag: Optional[wx.Point] = None
        self.drag_mode = 0           # DRAG_PAN or DRAG_ZOOM while a button is down
        self.zoom_start: Optional[Pt] = None
        self.meta_start: Optional[wx.Point] = None
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.Bind(wx.EVT_PAINT, self.on_paint)
        self.Bind(wx.EVT_MOUSEWHEEL, self.on_wheel)
        for down, up, which in ((wx.EVT_LEFT_DOWN, wx.EVT_LEFT_UP, "left"),
                                (wx.EVT_MIDDLE_DOWN, wx.EVT_MIDDLE_UP, "middle"),
                                (wx.EVT_RIGHT_DOWN, wx.EVT_RIGHT_UP, "right")):
            self.Bind(down, lambda e, w=which: self.on_down(e, w))
            self.Bind(up, self.on_up)
        self.Bind(wx.EVT_MOTION, self.on_motion)
        self.Bind(wx.EVT_LEAVE_WINDOW, self.on_leave)
        self.Bind(wx.EVT_MOUSE_CAPTURE_LOST, self._lost)
        self.Bind(wx.EVT_CHAR_HOOK, frame.on_key)
        if hasattr(wx, "EVT_MAGNIFY"):
            self.Bind(wx.EVT_MAGNIFY, self.on_magnify)

    # ------------------------------------------------------------ transform
    def to_board(self, x: float, y: float) -> Pt:
        v = self.frame.state
        w, h = self.GetClientSize()
        return (v.cx + (x - w / 2) / v.scale, v.cy + (y - h / 2) / v.scale)

    def visible(self) -> BBox:
        w, h = self.GetClientSize()
        a = self.to_board(0, 0)
        b = self.to_board(w, h)
        return a[0], a[1], b[0], b[1]

    # ------------------------------------------------------------ input
    def zoom_at(self, x: float, y: float, factor: float) -> None:
        """Scale about the board point under screen point (x, y)."""
        v = self.frame.state
        before = self.to_board(x, y)
        v.scale = min(max(v.scale * factor, 1e-7), 5e-3)
        after = self.to_board(x, y)
        v.cx += before[0] - after[0]
        v.cy += before[1] - after[1]
        self.frame.redraw()

    def on_wheel(self, e: wx.MouseEvent) -> None:
        s = self.frame.input
        v = self.frame.state
        w, h = self.GetClientSize()
        rot = e.GetWheelRotation()
        pan_speed = 0.001
        if e.GetWheelAxis() == wx.MOUSE_WHEEL_HORIZONTAL:
            if s.horizontal_pan:
                v.cx += w / v.scale * rot * pan_speed
                self.frame.redraw()
            return
        mods = [k for k, down in ((WXK_SHIFT, e.ShiftDown()), (WXK_CONTROL, e.ControlDown()),
                                  (WXK_ALT, e.AltDown())) if down]
        if len(mods) > 1:
            return
        mod = mods[0] if mods else 0
        if mod == s.scroll_modifier_zoom:
            factor = s.zoom_scale(rot * (-1 if s.reverse_scroll_zoom else 1))
            if s.center_on_zoom:
                # KiCad centres the view on the pointer, moves the pointer to
                # the centre, then zooms about the centre.
                v.cx, v.cy = self.to_board(e.GetX(), e.GetY())
                self.WarpPointer(w // 2, h // 2)
                self.zoom_at(w / 2, h / 2, factor)
            else:
                self.zoom_at(e.GetX(), e.GetY(), factor)
            return
        if mod == s.scroll_modifier_pan_h:
            dx = w / v.scale * rot * pan_speed
            v.cx += dx if s.reverse_scroll_pan_h else -dx
        else:
            v.cy -= h / v.scale * rot * pan_speed
        self.frame.redraw()

    def on_magnify(self, e) -> None:
        self.zoom_at(e.GetX(), e.GetY(), 1.0 + e.GetMagnification())

    def on_down(self, e: wx.MouseEvent, which: str) -> None:
        self.SetFocus()
        s = self.frame.input
        mode = {"left": s.mouse_left, "middle": s.mouse_middle, "right": s.mouse_right}[which]
        if mode not in (DRAG_PAN, DRAG_ZOOM):
            return
        self.drag_mode = mode
        self.drag = e.GetPosition()
        self.zoom_start = (e.GetX(), e.GetY())
        if not self.HasCapture():
            self.CaptureMouse()

    def on_up(self, _e) -> None:
        self.drag = None
        self.drag_mode = 0
        if self.HasCapture():
            self.ReleaseMouse()

    def _lost(self, _e) -> None:
        self.drag = None
        self.drag_mode = 0

    def on_motion(self, e: wx.MouseEvent) -> None:
        v = self.frame.state
        s = self.frame.input
        p = e.GetPosition()
        if s.motion_pan_modifier and wx.GetKeyState(s.motion_pan_modifier):
            if self.meta_start is not None:
                v.cx -= (p.x - self.meta_start.x) / v.scale
                v.cy -= (p.y - self.meta_start.y) / v.scale
            self.meta_start = p
        else:
            self.meta_start = None
        if self.drag is not None and e.Dragging():
            if self.drag_mode == DRAG_PAN:
                v.cx -= (p.x - self.drag.x) / v.scale
                v.cy -= (p.y - self.drag.y) / v.scale
            elif self.drag_mode == DRAG_ZOOM and self.zoom_start:
                factor = math.exp((self.drag.y - p.y) * s.zoom_speed * 0.001)
                self.zoom_at(self.zoom_start[0], self.zoom_start[1], factor)
            self.drag = p
        v.cursor = self.to_board(e.GetX(), e.GetY())
        self.frame.hover(v.cursor, self.after)
        self.frame.redraw()

    def on_leave(self, _e) -> None:
        self.frame.state.cursor = None
        self.frame.redraw()

    # ------------------------------------------------------------ drawing
    def on_paint(self, _e) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(BACKGROUND))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return
        snap = self.frame.snap
        v = self.frame.state
        w, h = self.GetClientSize()
        px = 1.0 / v.scale                      # one pixel in nm
        vb = self.visible()
        vb = (vb[0] - MM, vb[1] - MM, vb[2] + MM, vb[3] + MM)

        def seen(box: BBox) -> bool:
            return box[0] <= vb[2] and box[2] >= vb[0] and box[1] <= vb[3] and box[3] >= vb[1]

        gc.PushState()
        gc.Translate(w / 2, h / 2)
        gc.Scale(v.scale, v.scale)
        gc.Translate(-v.cx, -v.cy)

        segs = snap.after_segs if self.after else snap.before_segs
        vias = snap.after_vias if self.after else snap.before_vias
        changed = snap.changed_after if self.after else snap.changed_before
        mark = MARK_AFTER if self.after else MARK_BEFORE
        dim = self.frame.dim.GetValue()
        shown = [L for L in reversed(snap.layers) if self.frame.layer_on(L)]

        for layer in shown:
            rgb = self.frame.colour(layer)
            # pads
            path = gc.CreatePath()
            any_pad = False
            for pad in snap.pads:
                for poly in pad.polys.get(layer, []):
                    if not poly:
                        continue
                    xs = [p[0] for p in poly]
                    ys = [p[1] for p in poly]
                    if not seen((min(xs), min(ys), max(xs), max(ys))):
                        continue
                    path.MoveToPoint(*poly[0])
                    for p in poly[1:]:
                        path.AddLineToPoint(*p)
                    path.CloseSubpath()
                    any_pad = True
            if any_pad:
                gc.SetPen(wx.NullGraphicsPen)
                gc.SetBrush(gc.CreateBrush(wx.Brush(wx.Colour(*rgb, DIM_ALPHA if dim else 150))))
                gc.FillPath(path)
            # tracks: dim first, then the changed ones on top
            plain, hot = [], []
            for sid, s in segs.items():
                if s.layer != layer or not seen(_seg_box(s)):
                    continue
                (hot if sid in changed else plain).append(s)
            alpha = DIM_ALPHA if dim else FULL_ALPHA
            for s in plain:
                self._line(gc, s, wx.Colour(*rgb, alpha), s.width)
            for s in hot:
                self._line(gc, s, mark, s.width + 4 * px)
            for s in hot:
                self._line(gc, s, wx.Colour(*rgb, FULL_ALPHA), s.width)

        # vias
        gc.SetPen(wx.NullGraphicsPen)
        for vid, via in vias.items():
            r = via.d / 2
            x, y = via.pos
            if not seen((x - r, y - r, x + r, y + r)):
                continue
            hot = vid in snap.moved_vias
            if hot:
                gc.SetBrush(gc.CreateBrush(wx.Brush(mark)))
                rr = r + 2 * px
                gc.DrawEllipse(x - rr, y - rr, 2 * rr, 2 * rr)
            a = FULL_ALPHA if hot or not dim else DIM_ALPHA + 40
            gc.SetBrush(gc.CreateBrush(wx.Brush(wx.Colour(*VIA, a))))
            gc.DrawEllipse(x - r, y - r, 2 * r, 2 * r)
            d = via.drill / 2
            gc.SetBrush(gc.CreateBrush(wx.Brush(HOLE)))
            gc.DrawEllipse(x - d, y - d, 2 * d, 2 * d)
        # pad holes
        gc.SetBrush(gc.CreateBrush(wx.Brush(HOLE)))
        for pad in snap.pads:
            if pad.drill:
                d = pad.drill / 2
                x, y = pad.pos
                if seen((x - d, y - d, x + d, y + d)):
                    gc.DrawEllipse(x - d, y - d, 2 * d, 2 * d)
        # board edge
        gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(EDGE).Width(1.2 * px)))
        for a, b in snap.edges:
            if seen((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))):
                gc.StrokeLine(a[0], a[1], b[0], b[1])
        # the place picked in the list
        if v.focus:
            f = v.focus
            m = 6 * px
            gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(MARK_FOCUS).Width(1.5 * px)
                                   .Style(wx.PENSTYLE_SHORT_DASH)))
            gc.SetBrush(wx.NullGraphicsBrush)
            gc.DrawRectangle(f[0] - m, f[1] - m, f[2] - f[0] + 2 * m, f[3] - f[1] + 2 * m)
        gc.PopState()

        # the pointer, at the same board point in both halves
        if v.cursor:
            sx = (v.cursor[0] - v.cx) * v.scale + w / 2
            sy = (v.cursor[1] - v.cy) * v.scale + h / 2
            gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(CURSOR).Width(1)))
            gc.StrokeLine(sx - 12, sy, sx + 12, sy)
            gc.StrokeLine(sx, sy - 12, sx, sy + 12)
        # the name of the half
        gc.SetFont(gc.CreateFont(wx.Font(wx.FontInfo(13).Bold()), mark))
        gc.DrawText("After" if self.after else "Before", 10, 8)

    @staticmethod
    def _line(gc, s, colour: wx.Colour, width: float) -> None:
        gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(colour).Width(width).Cap(wx.CAP_ROUND)))
        gc.StrokeLine(s.a[0], s.a[1], s.b[0], s.b[1])


class ViewFrame(wx.Frame):
    """The window. One per panel: a new run replaces its content."""

    def __init__(self, snap: Snapshot):
        super().__init__(None, title="Gloss: before and after", size=(1280, 800))
        self.state = ViewState()
        self.input = InputSettings()
        self.snap = snap
        self.layer_boxes: Dict[str, wx.CheckBox] = {}

        root = wx.Panel(self)
        top = wx.BoxSizer(wx.VERTICAL)

        bar = wx.BoxSizer(wx.HORIZONTAL)
        self.layer_bar = bar
        self.dim = wx.CheckBox(root, label="Dim what did not change")
        self.dim.SetValue(True)
        self.dim.Bind(wx.EVT_CHECKBOX, lambda _e: self.redraw())
        b_fit = wx.Button(root, label="Fit board")
        b_fit.Bind(wx.EVT_BUTTON, lambda _e: self.fit())
        b_prev = wx.Button(root, label="< Previous")
        b_prev.Bind(wx.EVT_BUTTON, lambda _e: self.step(-1))
        b_next = wx.Button(root, label="Next >")
        b_next.Bind(wx.EVT_BUTTON, lambda _e: self.step(1))
        self.layer_panel = wx.BoxSizer(wx.HORIZONTAL)
        bar.Add(self.layer_panel, 0, wx.ALIGN_CENTER_VERTICAL)
        bar.Add(self.dim, 0, wx.LEFT | wx.ALIGN_CENTER_VERTICAL, 16)
        bar.AddStretchSpacer()
        for b in (b_prev, b_next, b_fit):
            bar.Add(b, 0, wx.LEFT, 6)
        top.Add(bar, 0, wx.EXPAND | wx.ALL, 6)

        body = wx.SplitterWindow(root, style=wx.SP_LIVE_UPDATE | wx.SP_3DSASH)
        self.places = wx.ListBox(body, style=wx.LB_SINGLE | wx.LB_HSCROLL)
        self.places.Bind(wx.EVT_LISTBOX, self.on_place)
        views = wx.Panel(body)
        vs = wx.BoxSizer(wx.HORIZONTAL)
        self.left = BoardCanvas(views, self, after=False)
        self.right = BoardCanvas(views, self, after=True)
        vs.Add(self.left, 1, wx.EXPAND)
        vs.Add(wx.StaticLine(views, style=wx.LI_VERTICAL), 0, wx.EXPAND)
        vs.Add(self.right, 1, wx.EXPAND)
        views.SetSizer(vs)
        body.SplitVertically(self.places, views, 300)
        body.SetMinimumPaneSize(120)
        top.Add(body, 1, wx.EXPAND)

        self.status = wx.StaticText(root, label="")
        top.Add(self.status, 0, wx.EXPAND | wx.ALL, 6)
        root.SetSizer(top)
        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)

        self.load(snap)
        self.Centre()

    # ------------------------------------------------------------ content
    def load(self, snap: Snapshot) -> None:
        self.snap = snap
        self.SetTitle(f"Gloss: before and after - {snap.title}")
        self.layer_panel.Clear(delete_windows=True)
        old = {L: cb.GetValue() for L, cb in self.layer_boxes.items()}
        self.layer_boxes = {}
        parent = self.dim.GetParent()
        for L in snap.layers:
            cb = wx.CheckBox(parent, label=L)
            cb.SetValue(old.get(L, True))
            cb.SetForegroundColour(wx.Colour(*self.colour(L)))
            cb.Bind(wx.EVT_CHECKBOX, lambda _e: self.redraw())
            self.layer_panel.Add(cb, 0, wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, 10)
            self.layer_boxes[L] = cb
        self.places.Set([label for label, _box in snap.places] or ["Gloss changed nothing."])
        n = sum(1 for label, _b in snap.places if not label.startswith("left: "))
        self.status.SetLabel(f"{n} places changed. Pick one in the list, or use N and P.")
        self.Layout()
        self.state.focus = None
        wx.CallAfter(self.fit)

    def colour(self, layer: str) -> Tuple[int, int, int]:
        if layer in LAYER_COLOURS:
            return LAYER_COLOURS[layer]
        i = self.snap.layers.index(layer) if layer in self.snap.layers else 0
        return SPARE_COLOURS[i % len(SPARE_COLOURS)]

    def layer_on(self, layer: str) -> bool:
        cb = self.layer_boxes.get(layer)
        return cb is None or cb.GetValue()

    # ------------------------------------------------------------ navigation
    def zoom_to(self, box: BBox, min_size: float = 3 * MM, margin: float = 1.0 * MM) -> None:
        w, h = self.left.GetClientSize()
        if w < 10 or h < 10:
            return
        bw = max(box[2] - box[0] + 2 * margin, min_size)
        bh = max(box[3] - box[1] + 2 * margin, min_size)
        v = self.state
        v.scale = min(w / bw, h / bh)
        v.cx = (box[0] + box[2]) / 2
        v.cy = (box[1] + box[3]) / 2
        self.redraw()

    def fit(self) -> None:
        box = self.snap.bbox()
        if box:
            self.zoom_to(box, margin=2 * MM)

    def on_place(self, _e=None) -> None:
        i = self.places.GetSelection()
        if 0 <= i < len(self.snap.places):
            label, box = self.snap.places[i]
            self.state.focus = box
            self.zoom_to(box)
            self.status.SetLabel(label)

    def step(self, d: int) -> None:
        n = len(self.snap.places)
        if not n:
            return
        i = self.places.GetSelection()
        i = (0 if d > 0 else n - 1) if i == wx.NOT_FOUND else (i + d) % n
        self.places.SetSelection(i)
        self.on_place()

    def on_key(self, e: wx.KeyEvent) -> None:
        k = e.GetKeyCode()
        if self.FindFocus() is self.places and k in (wx.WXK_UP, wx.WXK_DOWN):
            e.Skip()
            return
        if k in (ord("F"), ord("f"), wx.WXK_HOME):
            self.fit()
        elif k in (ord("N"), ord("n")):
            self.step(1)
        elif k in (ord("P"), ord("p")):
            self.step(-1)
        else:
            e.Skip()

    def hover(self, p: Pt, after: bool) -> None:
        """Name the track or via under the pointer in the status line."""
        snap = self.snap
        segs = snap.after_segs if after else snap.before_segs
        vias = snap.after_vias if after else snap.before_vias
        slack = 3 / self.state.scale
        text = ""
        for v in vias.values():
            if math.hypot(p[0] - v.pos[0], p[1] - v.pos[1]) <= v.d / 2 + slack:
                text = f"via {snap.net_names.get(v.net, '?')}, {v.d / MM:.2f}/{v.drill / MM:.2f} mm"
                break
        if not text:
            best = None
            for s in segs.values():
                if not self.layer_on(s.layer):
                    continue
                d = _seg_dist(p, s.a, s.b) - s.width / 2
                if d <= slack and (best is None or d < best[0]):
                    best = (d, s)
            if best:
                s = best[1]
                text = f"track {snap.net_names.get(s.net, '?')}, {s.layer}, {s.width / MM:.3f} mm"
        self.status.SetLabel(f"({p[0] / MM:.3f}, {p[1] / MM:.3f}) mm   {text}")

    def redraw(self) -> None:
        self.left.Refresh(False)
        self.right.Refresh(False)
