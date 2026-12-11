---
status: accepted
date: 2026-12-10
decision-makers: Mateusz Kowalik
---

# Layout Workbench areas keep their intent in the board file

## Context and Problem Statement

The Layout Workbench, the successor of Gloss, will draw layout details from areas that the designer draws: via
stitching along an edge, tented vias, vias at a ground pad, a via fence along a
CPWG track. The designer draws a rule area and names what the Workbench must draw in
it, the way a KiCad tuning pattern keeps its settings. The intent must stay
with the board between sessions, and the Workbench must find and replace only what it
drew itself. Where does the Workbench keep the parameters of an area, the defaults, and
the record of what each area drew?

## Decision Drivers

* The intent must survive a closed and opened board, and must travel with the
  `.kicad_pcb`. The plugin settings and the `.kicad_pro` do not travel with a
  copied board.
* A marker area must not change the KiCad DRC.
* The Workbench must never delete a via that the designer placed by hand.
* The Workbench redraws an area when its shape or name changes, so a redraw must be
  fast and must not need a refill of all zones.

## Considered Options

* Parameters in the name of the rule area, generated items in a KiCad group,
  defaults in a JSON text on `User.1`.
* All parameters in the plugin settings file, keyed by area UUID.
* Defaults in the project text variables.

## Decision Outcome

Chosen option: "parameters in the name, items in a group, defaults on
`User.1`", because every part of it stays in the `.kicad_pcb` and the KiCad 10
IPC API reads and writes each part (test of 2026-12-10, below).

1. **An area is a rule area with no keepout flag.** Its name starts with
   `wb:` and holds the generator and its parameters, for example
   `wb:edge pitch=1.0 net=GND`. A rule area without the prefix is
   not the Workbench's.
2. **What an area drew is a KiCad group** named `wb:<UUID of the area>`. A
   redraw deletes the members of that group only. The Workbench creates the group in a
   second commit, after the commit that adds its items.
3. **The defaults are one board text on `User.1`** whose value is a JSON
   object that starts with `{"wb"`. It holds the default pitch, the package
   table (for example 0402 takes one via, 0805 takes two) and the default via.
   The project owner chose `User.1` on 2026-12-10. The Workbench enables nothing: if
   the board has no `User.1`, the Workbench says so.
4. **The Workbench panel redraws an area after the area changes.** It reads
   the zones every 0.6 s. When two reads in a row show the same new outline,
   name, defaults or board outline, or the same new items within 2 mm of an
   edge area, it redraws the area. After a change of the tracks and vias
   near an area, it waits until they stay unchanged for 4 s. It fills only
   the zones it drew, with the KiCad action Fill Zone, because KiCad 10.0.8
   fills only all zones through the API, and a fill sent through the API
   gives KiCad no connections. When the panel starts, it computes every
   area and redraws only an area whose drawn items differ. While KiCad
   answers "busy", it waits. When the designer deletes an area, the panel
   deletes the group of that area and its members.

### Consequences

* Good, because copying an area in KiCad copies its intent.
* Good, because a hand-placed via is never in a Workbench group, so a redraw
  cannot delete it.
* Bad, because a redraw makes two Undo entries in KiCad: the items, then the
  group.
* Bad, because `User.1` also carries the designer's own drawings. On the CE
  Dongle V3.4 board it holds four circles. The Workbench reads only the text that
  starts with `{"wb"`.
* Bad, because the area changes in KiCad only when the designer releases the
  mouse, so the vias appear after the drag, not during it.
* Bad, because a redraw takes seconds on the CE Dongle V3.4 board: after a
  track change near the strip, the new strip was filled 9.3 s later, 4 s of
  it the wait for more routing (2026-12-10).
* Bad, because the panel fills its zones through a KiCad action, and KiCad
  does not guarantee the action names. If the action fails, the panel fills
  all zones.

### Confirmation

A test of each generator runs on a copy of a board in a sandbox KiCad: it
saves the board, reads the `.kicad_pcb`, and compares the KiCad DRC with and
without the areas.

## Pros and Cons of the Options

### Parameters in the name, items in a group, defaults on `User.1`

* Good, because all of it is in the `.kicad_pcb`.
* Bad, because the parameters are text. The panel must offer an editor, so the
  designer does not type the syntax.

### All parameters in the plugin settings file

* Good, because the name of the area stays free.
* Bad, because the intent is lost when the board moves to another computer.

### Defaults in the project text variables

* Good, because KiCad has an editor for them.
* Bad, because they are in the `.kicad_pro`, not in the board.

## More Information

Test of 2026-12-10, KiCad 10.0.8, kipy 0.8.0, a copy of the CE Dongle V3.4
board in a sandbox PCB editor:

* A rule area with every keepout flag off saves as `(keepout (tracks allowed)
  (vias allowed) (pads allowed) (copperpour allowed) (footprints allowed))`
  with its name. The KiCad DRC gave 21 violations and 3 unconnected items with
  the area and without it, of the same types.
* A group created in the same commit as its items is reported as created but
  is not on the board, and KiCad gives no error. A group created in a later
  commit saves as `(group "gloss:sep")`.
* The covering of each side of a via is set through the API and saves as
  `(covering (front no) (back yes))`.
* A text on a layer that the board does not enable is not created, and the API
  gives no error. On `User.1` the text saves and reads back.
* Reading all 111 zones took 16 ms. Deleting and creating 60 vias in one
  commit took 170 ms.
* While an interactive move runs in KiCad, the API answers "KiCad is busy". One
  client can hold one open commit only.

Not yet tested: when the API sees an area whose outline the designer drags,
and how the two commits of a redraw show in the KiCad Undo menu.
