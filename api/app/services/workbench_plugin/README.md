# Layout Workbench for KiCad

The Layout Workbench holds layout tools for the KiCad 10 PCB editor. Its first
tool is Gloss. The area generators, which draw layout details inside a rule
area, are in development: see "Workbench areas" below.

Gloss cleans up routed tracks in the KiCad 10 PCB editor. It works like
"Gloss Selected" in Altium Designer. Gloss keeps the topology: every track
keeps its net, its layer, its width and its pads and vias.

## What Gloss does

| Operation | Result |
|---|---|
| Move via holes off pads | A via whose hole touches a pad of its own net moves to the nearest free place, at most 1 mm away. The via ring may stay on the pad. "Hole to pad edge" sets a minimum distance from the hole edge to the pad edge (default 0 mm). Vias in a pad of 2 mm² or more stay, because they are thermal vias. |
| Pull track ends to the centre | A track that ends inside a pad or a via, but not at its centre, is extended to the centre. A track that lies fully inside its own pad or via is removed. |
| Straighten tracks | Gloss replaces each bend sequence with the shortest 45-degree path that keeps the clearances. "weak", "normal" and "strong" set how many corners one shortcut can remove (3, 6 or all). |
| Vias and tracks to grid | Gloss moves vias and straight track runs onto the grid (default 0.1 mm), if the clearances allow it. |
| Parallel tracks | "Pull together" packs parallel tracks to the minimum pitch around their middle track. "Spread out" divides the free space between the neighbours equally. Tracks are one group when their copper gap is at most the group gap (default 0.6 mm). |

Gloss accepts a change only when it keeps the clearance to every item of
another net, or when it does not make an existing shortfall worse. The limits
come from the project file (`.kicad_pro`), the net classes and the custom
rules (`.kicad_dru`).

Gloss does not move:

* locked tracks and locked vias,
* arcs,
* tracks and vias of the net classes in "Leave these net classes alone"
  (by default, every class except Default),
* vias in a solder mask opening.

## Install

1. In KiCad, open the Plugin and Content Manager and click **Refresh**.
2. On the **Plugins** tab, install **Layout Workbench** from the 7Sigma
   repository. If the KiCad API is off, KiCad offers to switch it on. The
   Workbench needs it. If **Gloss** is installed, uninstall it first: the
   Layout Workbench replaces it.
3. Start the PCB editor again. KiCad builds a Python environment for the
   plugin from `requirements.txt`. It downloads `kicad-python` from PyPI, and
   the packages of the live impedance where they have a wheel (see "Live
   impedance").
4. Click the Layout Workbench button on the toolbar.

Later versions arrive as ordinary updates in the Plugin and Content Manager.

## Use

1. Choose the scope: the whole board, the selected tracks and vias, or all
   tracks and vias of the nets of the selection.
2. Set the operations.
3. Click **Preview**. Gloss changes nothing. KiCad selects the tracks and
   vias that Gloss would change, and the panel lists the counts.
4. Click **Gloss**. Gloss writes all changes as one commit and refills the
   zones.
5. To go back, click **Undo**. Each click reverts one Gloss run, newest
   first. Undo warns you when a track or via changed after the run.

"Compare the KiCad DRC before and after" runs `kicad-cli pcb drc` on the
board before and after the run, and lists the findings that Gloss adds or
removes. On a board with 941 pads, this took 5.5 s more (measured 2026-12-09).

The panel lists the places that Gloss left as they are, with the reason.

## Before and after

After **Preview** and after **Gloss**, a window shows the board before the
run on the left and after the run on the right. **Before / after** in the
panel opens it again. To stop the window from opening by itself, clear "Show
before and after in a window".

* The two halves pan and zoom together. The mouse, the wheel and the
  touchpad work as set in Preferences > Mouse and Touchpad of your KiCad 10.0.
  The window reads them from `kicad_common.json`.
* Changed tracks and vias have an outline: orange before, blue after. The
  rest of the board is dimmed. Clear "Dim what did not change" to see it all.
* The list on the left holds the changed places, each 3 mm or smaller, and
  then the places that Gloss left as they are. Click a line to go there.
  Use **Next** and **Previous**, or the keys N and P. F or Home fits the board.
* The window draws tracks, vias, pads and the board edge. It does not draw
  zones or text.

## Run without the PCB editor

`tools/gloss_file.py` runs Gloss on a board file with the Python that ships
with KiCad. The board must not be open in KiCad. The tools are in this folder
of the platform repository, not in the installed plugin.

```bash
/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 \
  tools/gloss_file.py IN.kicad_pcb OUT.kicad_pcb --skip-class SC_50 --opt bus=spread
```

`tools/drc_diff.py BEFORE.json AFTER.json` compares two DRC reports.

## Workbench areas

A Workbench area is a rule area with no keepout flag. Its name starts with
`wb:` and holds the generator and its parameters. The board file keeps them
([decision 0118](../../../../docs/decisions/0118-gloss-areas-keep-their-intent-in-the-board-file.md)).

| Name | What it draws |
|---|---|
| `wb:edge` | The ground strip along the board edge inside the area: a via row, the copper strip on every copper layer, and the solder mask opening over it. Parameters: `net`, `offset`, `pitch`, `gap`, `ring`, `mask`, `courtyard`, `edge` (mm), and `silk`: `keep` (the mask opening stays 0.2 mm away from the silkscreen, as in `scripts/edge_strip.py`) or `ignore` (the opening runs under the silkscreen). With `ignore`, the vias and the copper do not change, and the KiCad DRC reports `silk_over_copper` for the silkscreen over the opening: 8 on the CE Dongle V3.4 board (2026-12-10). `court_skip`: the references of parts whose courtyard may hold strip vias, such as `court_skip=U5,D3`. The courtyard of a part whose reference starts with `J` or `SW` never stops a via (board default `connector_prefixes`), so these parts need no entry. The vias still keep their distance from the pads and holes of the part and from every track, and the mask opening still keeps out of its courtyard. Name only a part that has no metal over the strip. |
| `wb:keepmask` | Nothing. The solder mask stays closed over the strip inside this area. |
| `wb:pour` | A copper zone along the board outline, 0.5 mm outside the edge, inside the area. Parameters: `net` (GND), `layers` (`all`, or names such as `F.Cu,B.Cu`), `priority` (0), `clearance` (0.2 mm), `width`, the minimum width (0.25 mm). Pads join the zone solid. |
| `wb:line` | A controlled-impedance line for every net of one net class inside the area: the line copper, the solder mask opening, the cut-out on the layers between the line and its reference, and a via fence. See [Controlled-impedance lines](#controlled-impedance-lines). |

Every area takes `enabled=no`. The panel then removes what the area drew and
draws nothing, so the designer can lay out that part of the board in KiCad.
The **Enabled** check box in the panel writes and removes this parameter.

For example, `wb:edge pitch=1.0 offset=0.75 net=GND`. A board text on
`User.1` that starts with `{"wb"` holds the board defaults, for example
`{"wb": {"edge": {"via_pitch": 1.0}}}`. A value in the area name wins over the
board default.

`wb:edge` uses the method of the team script `scripts/edge_strip.py`. On a copy
of the CE Dongle V3.4 board it placed the same 252 vias as that script, and
the KiCad DRC did not change (2026-12-10).

### Draw areas in the PCB editor

1. Open the panel and click the **Areas** tab.
2. Select board edge lines (Edge.Cuts) in the PCB editor for a part of the
   edge, or select nothing for the whole board outline. Then click **Add: Edge**.
   The new area is a band along the edge, from 2.5 mm outside
   the edge to 1 mm past the strip inside. It also follows the cut-outs. Its
   corners sit on a 0.05 mm grid, and it leaves the exact band by no more than
   0.3 mm. On the CE Dongle V3.4 board the band has 31 outline points and 22
   hole points, with segments of 1.1 mm to 7.8 mm on the curves. The exact band
   has 205 and 128 points (2026-12-10).
3. Select the parts whose courtyard keeps the solder mask, for example metal
   connectors. Then click **Add: Keep mask**.
4. Click **Add: Pour** for a GND zone on every copper layer along the board
   outline. The new area runs 1 mm outside the outline. Drag its corners in
   KiCad to keep the pour off a part of the board. Set the net, the layers and
   the priority in the parameters.
5. Edit an area in KiCad: drag its corners, copy it, or delete it.

With **Live redraw** on, the panel reads the areas every 0.6 s. When an area, a keep
mask area, the board outline (Edge.Cuts) or the board defaults change, the
panel redraws the area. It also redraws an edge area when a part, a zone, a
drawing or a text within 2 mm of the area changes, moves in or moves out. A
change of a zone fill does not count. A read of the CE Dongle V3.4 board took
about 60 ms (2026-12-10).

When the panel starts, it computes every area and compares the result with
what the area drew. It redraws only an area that differs, for example after a
track moved while no panel ran. An area that matches stays as it is, with no
new step in the KiCad undo list.

When a track or a via within 2 mm of an edge area changes, the panel waits
until the tracks near the area stay unchanged for 4 s, then redraws it. Three
router clicks near the edge, 1 s apart, gave one redraw (2026-12-10). Clear
**Also after routing** to redraw only after a click on **Redraw all**.

A parameter with a fixed set of values, such as **Silkscreen**, is a list in the
panel. The other parameters are text fields. Hold the pointer over a parameter
name to read what it sets.

The window is one column, about 320 pt wide, in the small font of the KiCad side
panels. Both tabs scroll when the window is lower than its content. **Keep on
top**, in the top right corner, keeps the window over KiCad and the other
windows. The window keeps its place, its size and this setting.

After a redraw, the panel selects the zones it drew, runs the KiCad action
**Fill Zone** on them, and gives the designer's selection back. KiCad 10.0.8
fills only all zones through the API, which blocks the PCB editor for about
1 s on this board. A zone fill that comes through the API gives KiCad no
connections: after such a redraw the CE Dongle V3.4 board showed 283 unrouted
items, after **Fill Zone** on the strip zones 5 (2026-12-10). The action
returned after 0.23 s. If the action fails, the panel fills all zones. After
a track change near the strip, the panel redrew the strip and filled its zones
9.3 s after the change, 4 s of it the wait for more routing (2026-12-10).
When the designer deletes an area, the panel deletes what the
area drew. **Redraw all** draws every area again, then fills every zone of the
board, as **Edit > Fill All Zones** does.

The panel writes its messages and errors to `kicad-workbench-<user>.log` in the
temporary folder of the user (`$TMPDIR` on macOS). Each start empties the file.
KiCad 10.0.8 starts the panel with pipes it does not read, and a closed panel
hung in a write to such a pipe (2026-12-10).

The area list is a tree. A keep mask area shows under each edge area it
overlaps, and the edge row counts them, for example "333 items, 4 masks". The
edge rows start closed. A keep mask area that overlaps no edge area shows at
the top with the state "no edge area": it changes nothing. The board file does
not change: the tree is only a view in the panel.

Select an area in the list to see its parameters. **Apply** writes the changed
parameters into the area name, and the panel then redraws the area. **Show in
KiCad** selects the area in the PCB editor. **Remove** deletes the area and
what it drew.

Each redraw is two KiCad Undo entries: the items, then their group.

### Controlled-impedance lines

A `wb:line` area applies to a whole net class, for example `wb:line class=SC_50`
or `wb:line class=USB_90 type=diff_cpw w=0.4 s=0.2 gap=0.25`.
The schematic assigns the nets to the class. The parameter names follow the field
solver of the platform: `w`, `s` (differential pair spacing), `gap`, `layer`,
`ref`, `type` (`cpw`, `microstrip`, `diff`, `diff_cpw`), the mask, the cut-out
and the fence. The panel solves the impedance of the line on your computer: see
"Live impedance" below.

For differential types (`diff`, `diff_cpw`):

* **Add: Line** detects differential-pair nets (`+`/`-` or `_P`/`_N` pairs) in
  the selected net class and starts the area as `type=diff_cpw` with
  `copper=tracks`, `target=90`, and the class's differential width and gap.
* The solder mask opening, the intermediate layer cut-out and the outer via
  fence bridge the pair spacing `s`, so the mask and cut-out span both traces
  continuously and fence vias sit only on the outside of the pair (never
  between P and N).
* The `.kicad_dru` block writes both the class-to-other clearance (`gap`) and a
  higher-priority (`priority 10`) pair clearance (`s`) between nets of the
  class, and updates the net class's differential pair width and gap.
* Large ICs and connectors (> 6 pads) are skipped by series-part keepouts so
  coupled pair pins do not place a keepout across the component body; 2-pin
  resistors/capacitors, 4-pin common-mode chokes and 6-pin ESD arrays keep
  their keepout.

1. Route a thin guide track for each connection of the class: a track no wider
   than `guide` (0.25 mm). End it in the pads. The board rules must allow the
   guide width: on the CE Dongle V3.4 board the DRC floor is 0.2 mm.
2. Select one guide and click **Add: Line**. The panel takes the net class of the
   selection and adds an area along the whole board outline. To draw only some
   segments, select their guides or tracks and click **Add: Line on selection**
   (see "Part of a line" below).
3. Set the parameters. The panel groups them into Line, Route, Neck, Solder mask,
   Cut-out and Via fence: these are rows under the area in the list.

At each redraw the panel also sets the track width and the clearance of the net
class to `w` and `gap`, and writes a block between the lines
`# wb:line SC_50 begin` and `# wb:line SC_50 end` into the `.kicad_dru` of the
project. It never changes a line outside that block. KiCad 10.0.8 reads a
changed rule file only after **OK** in **Board Setup**.

`copper` sets who draws the line copper:

| `copper` | The line copper | What the generator draws |
|---|---|---|
| `zones` (default) | One zone of width `w` per chain of guides, priority 60 or 61, above every pour. `bends=45` mitres a bend, `bends=round` makes it an arc of radius `bend_r` on the centre line. | All of it. |
| `tracks` | Plain tracks of width `w` that the designer routes. KiCad can tune the length and shove the line with its router. | The mask opening, the cut-out, the series keepouts and the fence. It moves a track end that runs past the far edge of its pad back into the pad, and removes a stub shorter than 0.02 mm. |

At a pad, the zone ends flat where the whole width still lies in the pad. Its
copper always reaches into the pad, from the pad centre to the pad edge, as wide
as the line or the pad, whichever is narrower. A pad narrower than `neck_pad`
(0.4 mm) across the line gets a neck: the copper is as wide as the pad up to the
pad edge, then widens like a teardrop, along a smoothstep curve, to `w` at the
first bend of the guide at least `neck_len` (0.8 mm) from the pad. On the CE
Dongle V3.4 board this is the 0.2 mm pad U1.1, the antenna pin of the ESP32-C6.

A part with two or more pads on the line nets, such as a series resistor, gets a
keepout between its pads, so that no pour and no via goes there.

#### Live impedance

When you select a line area, the panel solves the line with the field solver of
the platform, on your computer, with no connection to Henry. It shows the result
under the Line section:

```
Z0 49.70 Ω, target 50 Ω: -0.6 %
eps_eff 2.695, board stackup, 2.4 GHz
```

For `type=diff` and `type=diff_cpw`, it shows `Zdiff` against `target` and
`Zodd`, `Zeven` and `eps_eff` below it.

The panel solves again 0.5 s after you change a value. A value that you type
counts before you click **Apply**, so you can try a width first. A solve takes 2
to 4 s. The tool tip of the result lists the solver notes: the cut-out, the
fence, the mask opening and the finish.

| Parameter | Default | What it does |
|---|---|---|
| `target` | 50 | The impedance that the line must have, in Ω. |
| `freq` | 2.4 | The design frequency, in GHz. |
| `stackup` | `board` | `board`: the stackup of **Board Setup > Physical Stackup**, with its epsilon_r and loss tangent at every frequency. A stackup id of the solver library, such as `JLC04161H-7628`: the stackup that the fab publishes, with its frequency-dependent material data. The library is the stackups of Henry, shipped in the plugin: the panel downloads nothing. |

**Apply stackup to board** (under the result) writes the selected library
stackup into Board Setup > Physical Stackup. KiCad 10 has no API call that writes
a stackup, so the panel asks first, saves the board, writes the stackup into the
`.kicad_pcb` file, and loads the file again. The undo history of KiCad is lost.
The board keeps its copper finish, colours and silkscreen. Each dielectric sheet
gets the material, epsilon_r and loss tangent of the library at 1 GHz. A copy of
the file before the change goes to the temporary folder, and the log names it. A
stackup with another number of copper layers is refused. After the write, the
field shows `board`: click **Apply** to keep it in the area.

These three parameters redraw nothing. The solve models what the generator
draws: `cut=coplanar` cuts w + 2 gap out of the layers between, `cut=fence`
cuts to the fence, and with `cut=none` the nearest copper layer on the way is the
reference. A line on the bottom layer is solved with the board upside down.

KiCad installs the solver packages (numpy, scipy, shapely and triangle, about
45 MB) with the plugin, on macOS with Apple silicon, Windows x64 and Linux
x86_64. On another computer the panel says that it cannot solve, and the rest of
the Workbench works. The `z0` parameter of Workbench 1.2.0 and older is read
and not used.

#### Part of a line

An area takes a guide, or a track with `copper=tracks`, when the middle of the
guide lies in the area. The area outline only chooses the guides: the mask
opening and the fence can reach past it.

**Add: Line on selection** makes an area from the selected tracks: a narrow
outline over each track, with flat ends at the track ends, on a 0.001 mm grid.
If every selected track is wider than `guide`, the area gets `copper=tracks`.
Use it to give some segments other parameters, for example no fence, and draw
the next segments with a second area of the same class.

Where a taken guide ends and exactly one straight guide of the same net, not
taken by the area, continues it, the area cuts its line on the mitre line of
that joint: the copper, the mask opening, the cut-out and the fence. No fence
via lies within half of `min_gap` of the cut. The second area does the same from
its side, so the two lines meet with no gap and no overlap. At a series part
between two areas, the cut runs across the middle between its pads, and each
area draws half of the keepout.

KiCad fills only one of two zones of one net and one priority that touch, and
its DRC reports them. Two zones that meet at a joint therefore get priority 60
and 61. An arc, or a branch of three or more guides, is no joint: the line ends
flat there.

The panel writes a note in the log when two line areas of one class take the
same guide. When two enabled line areas of one class have a different `w` or
`gap`, the panel writes neither the net class nor the `.kicad_dru` block of
that class, and says so in the log.

### Draw areas in a closed board file

`tools/wb_file.py` draws every area of a board file that is closed in KiCad:

```bash
/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 \
  tools/wb_file.py BOARD.kicad_pcb --drc
```

It removes what each area drew before, from the group `wb:<area UUID>`, and
draws it again (`wb:edge`, `wb:pour`, and `wb:line`). It never removes an item
outside such a group. For `wb:line` areas, it reads net-class assignments and
patterns from the `.kicad_pro` beside the board and updates the net class and
`.kicad_dru` block (pass `--no-rules` to leave them unchanged).

## Limits

* KiCad 10.0.8 has no DRC check for a track that ends inside a pad but not at
  its centre. `track_not_centered_on_via` covers vias only.
* The DRC comparison matches a solder mask bridge by its mask opening, and an
  unconnected item by its net. KiCad names a different second item for these
  findings when copper moves.
* KiCad 10.0.8 drops a zone with no layer from the IPC API and reports no
  error. The panel puts a new area on every enabled copper layer.
* The panel watches the Edge.Cuts shapes of the board, not Edge.Cuts inside a
  footprint. After such a change, click **Redraw all**.
* A keep mask area keeps the outline it had when the designer made it. After
  a part with a keep mask area moves, move the area too.
* An edge area runs along the outline it had when the designer made it. A new
  cut-out outside the area gets no strip. Add an area for it.
* A zone of a net other than the strip net blocks the edge strip on its
  layers, as in `scripts/edge_strip.py`. A board-wide `wb:pour` of another net
  leaves that layer with no strip.
* KiCad fills only one of two zones of the same net and the same priority that
  overlap, and leaves the other empty with no error (KiCad 10.0.8,
  2026-12-10). The panel warns about such a zone beside a `wb:pour`. On the CE
  Dongle V3.4 board the zone "main GND" is one.
* The undo history of the panel ends when the panel closes. KiCad's own undo
  history stays.

## Files

| File | Content |
|---|---|
| `gloss_engine.py` | The engine. It works on a plain model in nanometres. |
| `gloss_geom.py` | 45-degree geometry and distances. |
| `gloss_rules.py` | The parser for the minimum values in a `.kicad_dru`. |
| `gloss_kipy.py` | Reads the open board through the KiCad IPC API, writes and undoes a run. |
| `gloss_panel.py`, `workbench.py` | The panel and the toolbar script. |
| `gloss_view.py` | The before and after window. |
| `gloss_drc.py` | The DRC report comparison. |
| `wb_areas.py` | Reads the Workbench area names and the board defaults. |
| `wb_edge.py` | The edge strip generator. |
| `wb_pour.py` | The copper pour generator. |
| `wb_outline.py` | Simplifies an area or zone outline. It has no KiCad import. |
| `wb_kipy.py` | Reads and draws the Workbench areas of the open board through the KiCad IPC API. |
| `wb_panel.py` | The Areas tab of the panel. |
| `tools/gloss_file.py` | The same engine on a board file, through `pcbnew`. |
| `tools/wb_file.py` | Draws every Workbench area (`wb:edge`, `wb:pour`, `wb:line`) of a board file. |
| `tools/make_icons.py` | Draws the toolbar icons and the package icon. |
| `tests/` | `python3 -m unittest discover -s tests`, from this folder. |
| `wb_line.py` | The `wb:line` generator. |
| `wb_stackup.py` | Apply stackup to board: a library stackup as the `(stackup ...)` block of the board file. |
| `wb_solve.py` | The live impedance of a line area: builds the solver request and runs the solver in a child process. |
| `../fieldsolver/` | The field solver of the platform. The PCM package carries it as `plugins/fieldsolver`. |
| `tests/test_wb_stackup.py` | The written stackup block: thicknesses, sub-layers, what the board keeps. |
| `tests/test_wb_solve.py` | The solver request. With the solver packages installed, also the solve against the platform's result. |
| `tests/test_wb_line.py` | The geometry helpers of `wb:line` on shapes built by hand. They need `pcbnew`. |
| `tests/test_golden.py` | The regression tests of the generators on real board geometry, `tests/golden/`. They need `pcbnew`: run them with the Python that ships with KiCad. Without `pcbnew` they skip. |
| `tests/golden/make_fixtures.py` | Cuts a fixture board for these tests out of a real board. |
