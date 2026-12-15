"""The Areas tab of the Layout Workbench panel.

The tab lists the Workbench areas of the open board, adds an area from the selection in the PCB
editor, and edits the parameters of an area. With "Live" on, it reads the areas every 0.6 s and
redraws an area after its outline, its name, a keep-mask area or the board defaults change.

All KiCad calls run on one worker thread with its own API client, so the panel never waits on
KiCad. A redraw takes about 3 s on the CE Dongle V3.4 board (2026-12-10): 1.3 s to load and
compute, 0.4 s to write, 1.3 s to refill the zones.
"""
from __future__ import annotations

import hashlib
import json
import queue
import threading
import time
import traceback

import wx
import wx.dataview as dv
import wx.lib.scrolledpanel as scrolled

import wb_areas
import wb_solve

POLL_MS = 600
STATE_W = 70            # the least width of the State column of the area list
ROUTE_SETTLE_S = 4.0    # redraw after the tracks near an area stay unchanged this long
SOLVE_DELAY_MS = 500    # solve the line this long after the last key press
# The kipy default is 2 s. KiCad answers GetItems for the groups of the CE Dongle V3.4 board in
# 0.02 s to 3.5 s, as busy as its main loop is (sandbox, 2026-12-12). A slow answer must not stop
# the poll: the worker thread waits, the panel does not.
KICAD_TIMEOUT_MS = 15000

# The fields of the area parameters, in the order of the panel: short key, label, unit, tool tip.
# The labels are short, so the panel fits a column as wide as the KiCad Properties panel.
EDGE_FIELDS = (
    ("net", "Net", "", "The net of the vias and the copper strip."),
    ("offset", "Via offset", "mm", "Distance from the board edge to the via centre."),
    ("pitch", "Via pitch", "mm", "Distance between two vias."),
    ("gap", "Min via gap", "mm", "A free stretch shorter than this gets no via."),
    ("ring", "Strip width", "mm", "Width of the copper strip on every copper layer."),
    ("mask", "Mask width", "mm", "Width of the solder mask opening over the strip."),
    ("courtyard", "Via to courtyard", "mm", "Distance from a via to a part courtyard."),
    ("edge", "Copper to edge", "mm", "Copper the strip needs inside the edge clearance."),
    ("silk", "Silkscreen", "", "keep: the mask opening stays away from the silkscreen. "
                                "ignore: the opening runs under it."),
    ("court_skip", "Vias in courtyard", "", "References of parts whose courtyard may hold "
                                             "vias, comma-separated, such as U5,D3. Parts whose "
                                             "reference starts with J or SW need no entry."),
)

POUR_FIELDS = (
    ("net", "Net", "", "The net of the zone."),
    ("layers", "Layers", "", "all, or copper layers comma-separated, such as F.Cu,B.Cu."),
    ("priority", "Priority", "", "The zone priority."),
    ("clearance", "Clearance", "mm", "The zone clearance."),
    ("width", "Min width", "mm", "The minimum width of the zone copper."),
)

# The keys follow the field solver of the platform, so its results copy across: see
# wb_areas.LINE_DEFAULTS.
# A row ("#", title, open) starts a section: a row under the area in the tree shows its fields.
LINE_FIELDS = (
    ("#", "Line", True),
    ("class", "Net class", "", "The net class of the line. The schematic assigns the nets to it."),
    ("type", "Type", "", "cpw: grounded coplanar waveguide, with a via fence. "
                         "microstrip: single-ended, no coplanar ground. "
                         "diff: edge-coupled differential pair, no fence. "
                         "diff_cpw: differential coplanar waveguide, with a via fence."),
    ("layer", "Layer", "", "The signal layer (solver: signal_layer)."),
    ("ref", "Reference", "", "The reference plane layer (solver: reference_layers)."),
    ("w", "Width", "mm", "The trace width (solver: w). The panel also sets it as the net class width."),
    ("s", "Pair gap", "mm", "Spacing between the two traces of a differential pair (solver: s). "
                            "Used by diff and diff_cpw."),
    ("gap", "Gap", "mm", "The coplanar gap to the ground (solver: gap). The panel sets it as the "
                         "net class clearance and as a rule in the .kicad_dru."),
    ("target", "Target Z0", "ohm", "The impedance the line must have. The panel solves the line on this "
                                   "computer and shows the difference below."),
    ("freq", "Frequency", "GHz", "The design frequency of the solve (solver: f_design)."),
    ("stackup", "Stackup", "", "board: the stackup of Board Setup > Physical Stackup. Or a stackup of "
                               "the platform solver library, with its material data."),
    ("#", "Route", False),
    ("copper", "Copper", "", "zones: the generator draws the line from thin guides. tracks: you route "
                             "the line as plain tracks of width w, and the generator draws the mask "
                             "opening, the cut-out and the via fence around them."),
    ("guide", "Guide up to", "mm", "A track of the class no wider than this is a guide. "
                                   "Route it where the line must go."),
    ("bends", "Bends", "", "45: mitred corners at 45 degrees. round: an arc on the centre line."),
    ("bend_r", "Bend radius", "mm", "The centre-line radius of a round bend. A short segment gets "
                                    "a smaller radius, so that the arcs fit."),
    ("#", "Neck", False),
    ("neck", "Neck-down", "", "on: at a pad narrower than Neck below, the line is as wide as the pad "
                              "up to the pad edge, then widens like a teardrop."),
    ("neck_pad", "Neck below", "mm", "A pad narrower than this across the line gets a neck. "
                                     "The line runs at full width over a wider pad."),
    ("neck_len", "Neck length", "mm", "The neck reaches at least this far from the pad edge, "
                                      "to the next bend of the guide."),
    ("#", "Solder mask", False),
    ("mask", "Solder mask", "", "open: no mask over the line and its gaps (solver: soldermask off)."),
    ("mask_exp", "Mask past gap", "mm", "The opening reaches this far past the gap (solver: mask_expansion)."),
    ("pad_keep", "Mask to pads", "mm", "Solder mask kept between the opening and every pad and neck."),
    ("#", "Cut-out", False),
    ("cut", "Cut-out", "", "The cut-out on the copper layers between the line and its reference. "
                           "coplanar: w + 2 gap. fence: to the via fence. width: Cut-out width."),
    ("cut_w", "Cut-out width", "mm", "The cut-out width for Cut-out = width (solver: cutout)."),
    ("#", "Via fence", False),
    ("fence", "Via fence", "", "on: a row of vias on each side of a cpw line (solver: via_fence)."),
    ("fence_dist", "Distance", "mm", "From the gap edge to the via pad edge (solver: fence_distance)."),
    ("pitch", "Via pitch", "mm", "Distance between two fence vias."),
    ("min_gap", "Min via gap", "mm", "A free stretch shorter than this gets no via."),
    ("via_d", "Via pad", "mm", "The fence via pad diameter (solver: via_pad)."),
    ("drill", "Via hole", "mm", "The fence via hole (solver: via_hole)."),
    ("net", "Ground net", "", "The net of the fence vias and of the coplanar ground."),
)

FIELDS = {"edge": EDGE_FIELDS, "pour": POUR_FIELDS, "line": LINE_FIELDS}

TOOLS = (
    ("edge", "Edge",
     "Edge stitching. Select board edge lines (Edge.Cuts) for a part of the edge, "
     "or nothing for the whole board."),
    ("keepmask", "Keep mask",
     "Select the parts whose courtyard keeps the solder mask over the strip."),
    ("pour", "Pour",
     "Copper pour: a GND zone on every copper layer along the board outline. "
     "Edit its parameters in the list."),
    ("line", "Line",
     "Controlled-impedance line for a whole net class. Select a guide track of the class, "
     "then click. Route thin guide tracks where the line must go."),
    ("linesel", "Line on selection",
     "Controlled-impedance line on the selected tracks only. Select guide tracks of one net "
     "class, then click. Another area can continue the line on the next tracks."),
)


def _set(ctrl, value: str) -> None:
    """Show value in a field: a text box, or a list of fixed values."""
    if isinstance(ctrl, wx.Choice):
        if not ctrl.SetStringSelection(value):
            ctrl.SetSelection(wx.NOT_FOUND)
    else:
        ctrl.ChangeValue(value)


def _get(ctrl) -> str:
    return ctrl.GetStringSelection() if isinstance(ctrl, wx.Choice) else ctrl.GetValue()


class Worker(threading.Thread):
    """Runs the KiCad jobs one after another, on its own API client."""

    def __init__(self):
        super().__init__(daemon=True)
        self.jobs: "queue.Queue" = queue.Queue()
        self.busy = False
        self.board = None

    def run(self) -> None:
        from kipy import KiCad
        kicad = None
        while True:
            fn, done = self.jobs.get()
            if fn is None:
                return
            self.busy = True
            try:
                if kicad is None:
                    kicad = KiCad(timeout_ms=KICAD_TIMEOUT_MS)
                    self.board = kicad.get_board()
                result = fn(self.board)
                err = None
            except Exception as e:          # report every failure in the panel
                result, err = None, e
                traceback.print_exc()
            self.busy = False
            if done is not None:
                wx.CallAfter(done, result, err)

    def submit(self, fn, done=None) -> None:
        self.busy = True
        self.jobs.put((fn, done))


class AreasPage(scrolled.ScrolledPanel):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.settings = settings
        self.worker = Worker()
        self.worker.start()
        self.areas = []
        self.drawn_sig: dict = {}       # area id -> signature at its last redraw
        self.pending: dict = {}         # area id -> signature seen once, waiting for a second look
        self.drawn_route: dict = {}     # area id -> tracks key at its last redraw
        self.route_seen: dict = {}      # area id -> (tracks key, time it was first seen)
        self.started = False
        self.fields: dict = {}
        self.live = wb_solve.Live()
        self.z_key = None               # the request of the newest solve
        self.z_timer = None
        self.z_seen = None              # (area id, name) of the last line area shown
        self.edited: set = set()        # (kind, key) of the fields changed and not applied yet
        self.edited_for = None          # (area id, name) the edits belong to
        self._build()
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._tick, self.timer)
        self.timer.Start(POLL_MS)

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        # One narrow column: the panel fits beside the KiCad canvas, as wide as its Properties panel.
        top = wx.BoxSizer(wx.VERTICAL)
        self.c_live = wx.CheckBox(self, label="Live redraw")
        self.c_live.SetValue(self.settings.get("areas_live", True))
        self.c_live.SetToolTip("Redraw an area when it changes, or when a part near it moves.")
        self.c_live.Bind(wx.EVT_CHECKBOX, lambda _e: self.settings.save(areas_live=self.c_live.GetValue()))
        self.c_route = wx.CheckBox(self, label=f"Also after routing ({ROUTE_SETTLE_S:.0f} s)")
        self.c_route.SetValue(self.settings.get("areas_follow_routing", True))
        self.c_route.SetToolTip(f"Redraw an area when the tracks and vias near it change, "
                                f"after {ROUTE_SETTLE_S:.0f} s without routing.")
        self.c_route.Bind(wx.EVT_CHECKBOX,
                          lambda _e: self.settings.save(areas_follow_routing=self.c_route.GetValue()))
        b_all = wx.Button(self, label="Redraw all", style=wx.BU_EXACTFIT)
        b_all.SetToolTip("Draw every area again, then fill every zone of the board.")
        b_all.Bind(wx.EVT_BUTTON, lambda _e: self.redraw_all())
        bar = wx.BoxSizer(wx.HORIZONTAL)
        checks = wx.BoxSizer(wx.VERTICAL)
        checks.Add(self.c_live, 0, wx.BOTTOM, 2)
        checks.Add(self.c_route, 0)
        bar.Add(checks, 1, wx.ALIGN_CENTER_VERTICAL)
        bar.Add(b_all, 0, wx.ALIGN_CENTER_VERTICAL)
        top.Add(bar, 0, wx.EXPAND | wx.ALL, 6)

        # Two rows of tools: one row is wider than the column. A wx.WrapSizer reports the width of
        # one row as its minimum, and the page then grew wider than the window (2026-12-12).
        label = wx.StaticText(self, label="Add:")
        rows = [wx.BoxSizer(wx.HORIZONTAL), wx.BoxSizer(wx.HORIZONTAL)]
        rows[0].Add(label, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        rows[1].AddSpacer(label.GetBestSize().width + 4)
        for kind, text, tip in TOOLS:
            b = wx.Button(self, label=text, style=wx.BU_EXACTFIT)
            b.SetToolTip(tip)
            b.Bind(wx.EVT_BUTTON, lambda _e, k=kind: self.add_area(k))
            rows[kind in ("line", "linesel")].Add(b, 0, wx.RIGHT, 3)
        add = wx.BoxSizer(wx.VERTICAL)
        add.Add(rows[0], 0, wx.BOTTOM, 3)
        add.Add(rows[1], 0)
        top.Add(add, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        # A tree: each keep mask area also shows under the edge areas it overlaps.
        self.list = dv.TreeListCtrl(self, style=dv.TL_SINGLE, size=(240, 200))
        self.list.AppendColumn("Area", width=150)
        self.list.AppendColumn("State", width=STATE_W)
        self.list.Bind(dv.EVT_TREELIST_SELECTION_CHANGED, lambda _e: self._show_props())
        self.list.Bind(wx.EVT_SIZE, self._list_size)
        self._items: list = []          # the tree items, in the order of the rows
        top.Add(self.list, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 6)

        self.props_box = wx.StaticBoxSizer(wx.VERTICAL, self, "Parameters")
        self.c_enabled = wx.CheckBox(self, label="Enabled")
        self.c_enabled.SetToolTip("Clear it to remove what the area drew and to stop drawing it. "
                                  "The area stays on the board with enabled=no in its name.")
        self.c_enabled.Bind(wx.EVT_CHECKBOX, lambda _e: self.set_enabled())
        self.props_box.Add(self.c_enabled, 0, wx.ALL, 4)
        self.grids = {}
        self.sections = {}              # {kind: [section titles]}: the rows under an area
        for kind, fields in FIELDS.items():
            self.fields[kind] = {}
            self.sections[kind] = []
            grid = None
            for row in fields:
                if row[0] == "#" or grid is None:
                    section = row[1] if row[0] == "#" else None
                    if section:
                        self.sections[kind].append(section)
                    grid = wx.FlexGridSizer(cols=3, vgap=3, hgap=4)
                    grid.AddGrowableCol(1)
                    self.props_box.Add(grid, 0, wx.EXPAND | wx.ALL, 2)
                    self.grids[(kind, section)] = grid
                    if row[0] == "#":
                        continue
                key, label, unit, tip = row
                text = wx.StaticText(self, label=label)
                text.SetToolTip(tip)
                grid.Add(text, 0, wx.ALIGN_CENTER_VERTICAL)
                choices = wb_areas.CHOICES.get(kind, {}).get(key)
                if kind == "line" and key == "stackup":
                    choices = [wb_solve.BOARD] + [i for i, _, _ in wb_solve.library_stackups()]
                if choices:
                    t = wx.Choice(self, choices=list(choices))
                else:
                    t = wx.TextCtrl(self, size=(70, -1))
                t.SetToolTip(tip)
                self.fields[kind][key] = t
                if kind == "line" and wb_areas.LINE_KEYS[key][0] in wb_solve.SOLVE_KEYS:
                    t.Bind(wx.EVT_CHOICE if isinstance(t, wx.Choice) else wx.EVT_TEXT,
                           lambda _e: self._solve_later())
                t.Bind(wx.EVT_CHOICE if isinstance(t, wx.Choice) else wx.EVT_TEXT,
                       lambda e, k=kind, key=key: self._edit(e, k, key))
                grid.Add(t, 0, wx.EXPAND)
                grid.Add(wx.StaticText(self, label=unit), 0, wx.ALIGN_CENTER_VERTICAL)
        # The live impedance, under the Line section.
        self.z_text = wx.StaticText(self, label="")
        line_grid = self.grids[("line", "Line")]
        at = next(i for i, c in enumerate(self.props_box.GetChildren()) if c.GetSizer() is line_grid)
        self.props_box.Insert(at + 1, self.z_text, 0, wx.EXPAND | wx.ALL, 4)
        self.b_stackup = wx.Button(self, label="Apply stackup to board", style=wx.BU_EXACTFIT)
        self.b_stackup.SetToolTip("Write the selected library stackup into Board Setup > Physical "
                                  "Stackup. The panel saves the board, writes the file and loads it again.")
        self.b_stackup.Bind(wx.EVT_BUTTON, lambda _e: self.write_stackup())
        self.props_box.Insert(at + 2, self.b_stackup, 0, wx.LEFT | wx.BOTTOM, 4)
        self.fields["line"]["stackup"].Bind(wx.EVT_CHOICE, self._stackup_changed)
        r = wx.BoxSizer(wx.HORIZONTAL)
        self.b_apply = wx.Button(self, label="Apply", style=wx.BU_EXACTFIT)
        self.b_show = wx.Button(self, label="Show", style=wx.BU_EXACTFIT)
        self.b_show.SetToolTip("Select the area in KiCad.")
        self.b_remove = wx.Button(self, label="Remove", style=wx.BU_EXACTFIT)
        for b, fn in ((self.b_apply, self.apply_props), (self.b_show, self.show_area),
                      (self.b_remove, self.remove_area)):
            b.Bind(wx.EVT_BUTTON, lambda _e, fn=fn: fn())
            r.Add(b, 0, wx.RIGHT, 3)
        self.props_box.Add(r, 0, wx.ALL, 2)
        top.Add(self.props_box, 0, wx.EXPAND | wx.ALL, 6)

        self.status = wx.StaticText(self, label="Reading the areas...", style=wx.ST_ELLIPSIZE_END)
        top.Add(self.status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 6)
        self.log = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP, size=(-1, 60))
        self.log.SetFont(wx.Font(wx.FontInfo(10).Family(wx.FONTFAMILY_TELETYPE)))
        top.Add(self.log, 1, wx.EXPAND | wx.ALL, 6)
        self.SetSizer(top)
        self.SetupScrolling(scroll_x=False)
        self._show_props()

    def _list_size(self, event=None) -> None:
        """The State column fits its longest text. The Area column takes the rest."""
        texts = [r[3] for r in getattr(self, "_rows", None) or []] + ["State"]
        state_w = max(STATE_W, max(self.list.GetTextExtent(s)[0] for s in texts) + 24)
        bar = wx.SystemSettings.GetMetric(wx.SYS_VSCROLL_X)     # room for a scroll bar
        w = self.list.GetClientSize().width - state_w - bar - 4
        if w > 40:
            self.list.SetColumnWidth(1, state_w)
            self.list.SetColumnWidth(0, w)
        if event is not None:
            event.Skip()

    def _say(self, text: str) -> None:
        self.status.SetLabel(text)
        self.log.AppendText(time.strftime("%H:%M:%S ") + text + "\n")

    # ------------------------------------------------------------------ polling
    def _tick(self, _event=None) -> None:
        if self.worker.busy:
            return
        if self.started and not self.c_live.GetValue():
            return
        import wb_kipy

        def job(board):
            areas = wb_kipy.read_areas(board)
            return areas, wb_kipy.orphan_groups(board, areas)
        self.worker.submit(job, self._polled)

    def _effective(self, areas) -> dict:
        """Area id -> the signature that decides a redraw: its own, the keep-mask areas'."""
        keep = sorted(a.signature for a in areas if a.kind == "keepmask")
        shared = hashlib.sha1("".join(keep).encode()).hexdigest()
        return {a.id: a.signature + (shared if a.kind == "edge" else "")
                for a in areas if a.kind in ("edge", "pour", "line")}

    def _polled(self, result, err) -> None:
        if err is not None:
            if "busy" in str(err).lower():
                return              # the designer is dragging something: look again later
            self.status.SetLabel(f"Cannot read the areas: {err}")
            return
        areas, orphans = result
        self._fill(areas)
        eff = self._effective(areas)
        todo = []
        if not self.started:
            # At the start, compute every area. The board may have changed while no panel ran,
            # so an area from an earlier session is checked and redrawn only if it differs.
            self.started = True
            todo = [a for a in areas if a.id in eff]
            self.status.SetLabel(f"{len(areas)} areas")
            if todo or orphans:
                self._redraw(todo, orphans, eff, check=True)
            return
        else:
            now = time.monotonic()
            for a in areas:
                if a.id not in eff:
                    continue
                if self.drawn_sig.get(a.id) != eff[a.id]:
                    if self.pending.get(a.id) == eff[a.id]:
                        todo.append(a)          # the same change twice: the edit is over
                    else:
                        self.pending[a.id] = eff[a.id]
                elif self.c_route.GetValue() and self.drawn_route.get(a.id, a.route) != a.route:
                    seen = self.route_seen.get(a.id)
                    if seen is None or seen[0] != a.route:
                        self.route_seen[a.id] = (a.route, now)      # the tracks changed again
                    elif now - seen[1] >= ROUTE_SETTLE_S:
                        todo.append(a)          # no routing near the area for a while
        if todo or orphans:
            self._redraw(todo, orphans, eff)

    def _redraw(self, areas, orphans, eff, check: bool = False, fill_all: bool = False) -> None:
        import wb_kipy
        names = ", ".join(a.name for a in areas) or "removed areas"
        self.status.SetLabel(f"{'Checking' if check else 'Drawing'} {names}...")

        def job(board):
            t0 = time.monotonic()
            lines = []
            for area_id, (group_id, members) in orphans.items():
                wb_kipy.erase(board, group_id, members, "the items of a deleted area")
                lines.append(f"removed {len(members)} items of a deleted area")
            if areas:
                drop = [i for a in areas for i in a.drawn + ([a.group_id] if a.group_id else [])]
                pcb = wb_kipy.load_geometry(board, drop)
                results = wb_kipy.compute(pcb, areas)
                zone_ids = []
                for a in areas:
                    if a.id not in results:
                        continue
                    if check and a.group_id and wb_kipy.up_to_date(board, a, results[a.id]):
                        lines.append(f"{a.name}: up to date")
                        continue
                    lines.append(wb_kipy.write(board, a, results[a.id], zone_ids=zone_ids))
                    if a.kind == "line":
                        lines += wb_kipy.apply_line_rules(board, a)
                if fill_all:
                    board.refill_zones(block=True)          # Redraw all: every zone of the board
                    lines.append("filled all zones")
                else:
                    try:
                        wb_kipy.fill_zones(board, zone_ids)     # only the new zones
                    except Exception as e:                      # the action is not a stable API
                        lines.append(f"Fill Zone failed ({e}), so KiCad fills all zones")
                        board.refill_zones(block=True)
            lines.append(f"done in {time.monotonic() - t0:.1f} s")
            return lines

        def done(lines, err):
            if err is not None:
                self._say(f"Drawing {names} failed: {err}")
                return
            for a in areas:
                self.drawn_sig[a.id] = eff.get(a.id)
                self.drawn_route[a.id] = a.route
                self.pending.pop(a.id, None)
                self.route_seen.pop(a.id, None)
            for line in lines:
                self._say(line)
        self.worker.submit(job, done)

    def redraw_all(self) -> None:
        self.drawn_sig.clear()
        self.pending.clear()
        self.route_seen.clear()
        import wb_kipy

        def job(board):
            areas = wb_kipy.read_areas(board)
            return areas, wb_kipy.orphan_groups(board, areas)

        def done(result, err):
            if err is not None:
                self._say(f"Cannot read the areas: {err}")
                return
            areas, orphans = result
            self._fill(areas)
            eff = self._effective(areas)
            self._redraw([a for a in areas if a.id in eff], orphans, eff, fill_all=True)
        self.worker.submit(job, done)

    # ------------------------------------------------------------------ list and properties
    def _fill(self, areas) -> None:
        """Show the areas as a tree. Rebuild it only when a row changed, so the selection stays.

        A row is (parent id, area id, name, state). A keep mask area that overlaps edge areas
        shows under each of them. One that overlaps none shows at the top, with a warning."""
        masks = {}
        for a in areas:
            for p in (a.parents if a.kind == "keepmask" else []):
                masks.setdefault(p, []).append(a)
        rows = []
        for a in areas:
            if a.kind == "keepmask" and a.parents:
                continue                        # shown under its edge areas
            rows.append((None, a.id, a.name, self._state(a, len(masks.get(a.id, [])))))
            for section in (self.sections.get(a.kind, []) if a.params else []):
                rows.append((a.id, f"{a.id}#{section}", section, ""))
            for m in masks.get(a.id, []):
                rows.append((a.id, m.id, m.name, self._state(m, 0)))
        item = self.list.GetSelection()
        keep = self.list.GetItemData(item) if item.IsOk() else None
        self.areas = areas
        old = getattr(self, "_rows", None) or []
        if rows == old:
            self._show_props()
            return
        self._rows = rows
        self._list_size()
        if [r[:2] for r in old] == [r[:2] for r in rows]:
            for item, (_p, _id, name, state) in zip(self._items, rows):     # change the text only
                self.list.SetItemText(item, 0, name)
                self.list.SetItemText(item, 1, state)
            self._show_props()
            return
        expanded = {r[1] for r, item in zip(old, self._items)       # the designer's choice stays
                    if r[0] is None and self.list.IsExpanded(item)}
        self.list.DeleteAllItems()
        root = self.list.GetRootItem()
        self._items, tops, pick = [], {}, None
        for parent, area_id, name, state in rows:
            item = self.list.AppendItem(tops[parent] if parent else root, name, data=area_id)
            self.list.SetItemText(item, 1, state)
            if parent is None:
                tops[area_id] = item
            self._items.append(item)
            if area_id == keep and pick is None:
                pick = (item, parent)
        for area_id, item in tops.items():
            if area_id in expanded:
                self.list.Expand(item)
        if pick:
            if pick[1]:
                self.list.Expand(tops[pick[1]])
            self.list.Select(pick[0])
        self._show_props()

    @staticmethod
    def _state(a, masks: int) -> str:
        if a.error:
            return "error"
        if a.params and not a.params.get("enabled", True):
            return "disabled" + (f", {len(a.drawn)} items left" if a.drawn else "")
        if a.kind == "keepmask":
            return "keeps the mask" if a.parents else "no edge area"
        if a.kind == "pour" and a.group_id:
            return f"{len(a.drawn)} zone" + ("" if len(a.drawn) == 1 else "s")
        state = f"{len(a.drawn)} items" if a.group_id else "not drawn"
        return state + (f", {masks} mask" + ("" if masks == 1 else "s") if masks else "")

    def _relayout(self) -> None:
        """The grids and the folding panes change the height: the panel scrolls to fit."""
        self.Layout()
        self.SetupScrolling(scroll_x=False, scrollToTop=False)

    def _selected(self):
        return self._selection()[0]

    def _selection(self):
        """(area, section title or None) of the selected row."""
        item = self.list.GetSelection()
        if not item.IsOk():
            return None, None
        area_id, _, section = self.list.GetItemData(item).partition("#")
        return next((a for a in self.areas if a.id == area_id), None), section or None

    def _show_props(self) -> None:
        a, section = self._selection()
        kind = a.kind if a is not None and a.kind in FIELDS and a.params else None
        shown = kind or "edge"          # an empty, greyed grid when nothing editable is selected
        if section is None and self.sections.get(shown):
            section = self.sections[shown][0]       # the area row shows its first section
        for (k, sec), grid in self.grids.items():
            self.props_box.Show(grid, k == shown and sec == section)
        self.props_box.Show(self.z_text, kind == "line" and section == "Line")
        self.props_box.Show(self.b_stackup, kind == "line" and section == "Line")
        self.b_stackup.Enable(False)
        # A field the designer changed keeps its value until Apply renames the area, or until
        # another area is selected. The poll calls this every 0.6 s, and a wx.Choice on macOS
        # takes no focus, so without this a choice went back before Apply (2026-12-12).
        if self.edited_for != ((a.id, a.name) if a is not None else None):
            self.edited_for = (a.id, a.name) if a is not None else None
            self.edited.clear()
        for k in self.fields:
            for key, t in self.fields[k].items():
                if k == kind and not t.HasFocus() and (k, key) not in self.edited:
                    full = wb_areas.KINDS[k][1][key][0]
                    _set(t, str(a.params[full]))
                elif k != kind:
                    _set(t, "")
                t.Enable(k == kind)
        self.c_enabled.Enable(kind is not None or (a is not None and a.kind == "keepmask" and a.params is not None))
        self.c_enabled.SetValue(bool(a is not None and a.params and a.params.get("enabled", True)))
        self._relayout()
        self.b_apply.Enable(kind is not None)
        self._stackup_changed()
        self.b_show.Enable(a is not None)
        self.b_remove.Enable(a is not None)
        if a is not None and a.error:
            self.status.SetLabel(f"{a.name}: {a.error}")
        # The poll calls this every 0.6 s: solve again only when the area changed. A change of
        # the board stackup shows at the next change of the area or of a field.
        if kind == "line" and self.z_seen != (a.id, a.name):
            self.z_seen = (a.id, a.name)
            self._solve_later()

    # ------------------------------------------------------------------ live impedance
    def _solve_later(self) -> None:
        """Solve the selected line area a moment after the last change."""
        if self.z_timer is not None and self.z_timer.IsRunning():
            self.z_timer.Restart(SOLVE_DELAY_MS)
        else:
            self.z_timer = wx.CallLater(SOLVE_DELAY_MS, self._solve_now)

    def _line_params(self, a) -> dict:
        """The parameters of the line area as the fields show them: the area, and what the
        designer types and has not applied yet."""
        p = dict(a.params)
        for key, t in self.fields["line"].items():
            full, conv = wb_areas.LINE_KEYS[key]
            text = _get(t).strip()
            if full in wb_solve.SOLVE_KEYS and text:
                try:
                    p[full] = conv(text)
                except ValueError:
                    raise wb_solve.SolveError(f"{key}={text!r} is not a number") from None
        return p

    def _show_z(self, text: str, tip: str = "") -> None:
        if self.z_text.GetLabel() != text:
            self.z_text.SetLabel(text)
            self._relayout()
        self.z_text.SetToolTip(tip)

    def _solve_now(self) -> None:
        a, _ = self._selection()
        if a is None or a.kind != "line" or not a.params:
            return
        why = wb_solve.missing()
        if why:
            self._show_z("Z0: cannot solve on this computer", why)
            return
        try:
            p = self._line_params(a)
        except wb_solve.SolveError as e:
            self._show_z(f"Z0: {e}")
            return
        import wb_kipy

        def done(result, err):
            if err is not None:
                self._show_z("Z0: cannot read the board stackup", str(err))
                return
            stack, finish = result
            try:
                req = wb_solve.request(p, stack, finish)
            except wb_solve.SolveError as e:
                self._show_z(f"Z0: {e}", str(e))
                return
            key = json.dumps(req, sort_keys=True)
            if key == self.z_key:
                return                  # solved, or solving now
            self.z_key = key
            old = self.z_text.GetLabel().split("\n")[0]
            self._show_z((old + "  (solving)") if old.startswith(("Z0 ", "Zdiff ")) else "Z0: solving")
            self.live.submit(req, lambda r, e: wx.CallAfter(self._solved, key, p, r, e))
        self.worker.submit(wb_kipy.read_stackup, done)

    def _solved(self, key, p, r, err) -> None:
        if key != self.z_key:
            return
        if err is not None:
            self.z_key = None           # try again at the next change
            self._show_z("Z0: the solver failed", err)
            return
        dev = 100 * (r["z0"] - p["target"]) / p["target"]
        stack = "board stackup" if p["stackup"] == wb_solve.BOARD else p["stackup"]
        if r.get("mode") == "diff":
            self._show_z(f"Zdiff {r['zdiff']:.2f} \u03a9, target {p['target']:g} \u03a9: {dev:+.1f} %\n"
                         f"Zodd {r['zodd']:.2f}, Zeven {r['zeven']:.2f} \u03a9, eps_eff {r['eps_eff']:.3f}, "
                         f"{stack}, {p['freq']:g} GHz",
                         "\n".join(r["notes"]))
        else:
            self._show_z(f"Z0 {r['z0']:.2f} \u03a9, target {p['target']:g} \u03a9: {dev:+.1f} %\n"
                         f"eps_eff {r['eps_eff']:.3f}, {stack}, {p['freq']:g} GHz",
                         "\n".join(r["notes"]))

    def _edit(self, event, kind: str, key: str) -> None:
        """The designer changed a field. ChangeValue and SetStringSelection send no event."""
        self.edited.add((kind, key))
        event.Skip()                # the solve binding runs too

    def _stackup_changed(self, event=None) -> None:
        a, _ = self._selection()
        sid = _get(self.fields["line"]["stackup"])
        self.b_stackup.Enable(a is not None and a.kind == "line" and sid not in ("", wb_solve.BOARD))
        if event is not None:
            event.Skip()            # the solve binding runs too

    def write_stackup(self) -> None:
        """Write the library stackup of the field into the board, then use the board stackup."""
        sid = _get(self.fields["line"]["stackup"])
        if sid in ("", wb_solve.BOARD):
            return
        if wx.MessageBox(f"Write the stackup {sid} into Board Setup > Physical Stackup?\n\n"
                         "The panel saves the board, writes the stackup into the board file and "
                         "loads the file again. The undo history of KiCad is lost. The copper "
                         "finish, the colours and the silkscreen layers of the board stay.",
                         "Layout Workbench", wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
            return
        import wb_kipy
        self._say(f"Writing the stackup {sid}...")

        def done(lines, err):
            if err is not None:
                self._say(f"Cannot write the stackup {sid}: {err}")
                return
            for line in lines:
                self._say(line)
            # The board now has the stackup: solve on it. Apply stores stackup=board in the area.
            _set(self.fields["line"]["stackup"], wb_solve.BOARD)
            self.edited.add(("line", "stackup"))
            self._stackup_changed()
            self.z_key = None
            self._solve_later()
        self.worker.submit(lambda board: wb_kipy.write_stackup(board, sid), done)

    def apply_props(self) -> None:
        a = self._selected()
        if a is None or a.kind not in FIELDS or not a.params:
            return
        keys = wb_areas.KINDS[a.kind][1]
        _, raw = wb_areas.parse_name(a.name)
        for key, t in self.fields[a.kind].items():
            text = _get(t).strip()
            if " " in text:
                self._say(f"{key}: no spaces in a value")
                return
            if text != str(a.params[keys[key][0]]) or key in raw:
                raw[key] = text
        name = wb_areas.make_name(a.kind, raw)
        try:
            wb_areas.parameters(name)
        except wb_areas.AreaError as e:
            self._say(str(e))
            return
        import wb_kipy
        self.worker.submit(lambda board: wb_kipy.rename_area(board, a.id, name),
                           lambda _r, err: self._say(f"Cannot rename: {err}" if err else f"set {name}"))

    def set_enabled(self) -> None:
        a = self._selected()
        if a is None or a.params is None:
            return
        name = wb_areas.set_enabled(a.name, self.c_enabled.GetValue())
        import wb_kipy
        self.worker.submit(lambda board: wb_kipy.rename_area(board, a.id, name),
                           lambda _r, err: self._say(f"Cannot rename: {err}" if err else f"set {name}"))

    def show_area(self) -> None:
        a = self._selected()
        if a is not None:
            import wb_kipy
            self.worker.submit(lambda board: wb_kipy.select(board, a.id), None)

    def remove_area(self) -> None:
        a = self._selected()
        if a is None:
            return
        if wx.MessageBox(f"Remove the area {a.name} and the {len(a.drawn)} items it drew?",
                         "Layout Workbench", wx.YES_NO | wx.ICON_QUESTION, self) != wx.YES:
            return
        import wb_kipy
        self.drawn_sig.pop(a.id, None)
        self.worker.submit(lambda board: wb_kipy.remove_area(board, a),
                           lambda _r, err: self._say(f"Cannot remove: {err}" if err else f"removed {a.name}"))

    def add_area(self, kind: str) -> None:
        import wb_kipy
        name = wb_areas.PREFIX + ("line" if kind == "linesel" else kind)

        def job(board):
            full = name
            if kind in ("line", "linesel"):
                full = wb_kipy.line_area_name(board, kind == "linesel")
            outlines = wb_kipy.outlines_from_selection(board, kind)
            return wb_kipy.create_areas(board, full, outlines)

        def done(ids, err):
            if err is not None:
                self._say(str(err))
            else:
                self._say(f"added {len(ids)} {name} area(s). Edit the outline in KiCad if needed.")
        self.worker.submit(job, done)

    def close(self) -> None:
        self.timer.Stop()
        self.live.close()
        self.worker.jobs.put((None, None))
