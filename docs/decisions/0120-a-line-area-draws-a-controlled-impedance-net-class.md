---
status: accepted
date: 2026-12-11
decision-makers: Mateusz Kowalik
---

# A line area draws a controlled-impedance net class, and owns a block of its rules

## Context and Problem Statement

The CE Dongle V3.4 board routes its WiFi and LTE antenna feeds as 50 Ω grounded coplanar lines.
A designer drew each feed by hand: a 0.65 mm track, a gap to the ground pour, a solder mask
opening, a cut-out on the layer below, a via fence, and a neck down to the 0.2 mm antenna pad of
the ESP32-C6. One change of the route meant a redraw of all of it. How does the Layout Workbench
(decisions [0118](0118-gloss-areas-keep-their-intent-in-the-board-file.md) and
[0119](0119-the-platform-serves-the-layout-workbench-in-place-of-gloss.md)) draw such a line,
and what does it change outside the board?

## Decision Drivers

* The line geometry comes from the field solver of the platform. The plugin has no access to the
  platform API, so the designer types the values.
* KiCad must keep the gap when it fills the pours. The zone filler reads the clearance of the net
  class and the DRC rules, not a value in a Workbench area.
* The designer must still be able to tune the length of a line with the KiCad router.
* A board opened a year later must draw the same copper, unless the method changed on purpose.

## Considered Options

* A `wb:line` area per net class. It draws the line copper as zones from thin guide tracks, or
  lets the designer route plain tracks. It sets the net class and owns a marked block of the
  `.kicad_dru`.
* A `wb:line` area per selected track, with no change to the net class or the rules.
* No generator: KiCad tracks and KiCad teardrops, with the rest drawn by hand.

## Decision Outcome

Chosen option: "a `wb:line` area per net class", because the net class is where KiCad reads the
width and the clearance, and the schematic already assigns the antenna nets to it.

* `wb:line class=<class>` applies to every net of the class inside the area.
* `copper=zones` (default): the designer routes a guide no wider than `guide` (0.25 mm). The
  generator draws one zone of width `w` per chain of guides, priority 60. Bends are mitred
  (`bends=45`) or arcs (`bends=round`, `bend_r`). The copper always reaches into each end pad, as
  wide as the line or the pad. A pad narrower than `neck_pad` gets a neck that widens like a
  teardrop.
* `copper=tracks`: the designer routes plain tracks of width `w`. The generator draws only the
  mask opening, the cut-out, the series keepouts and the via fence. It moves a track end that
  runs past its pad back into the pad, and removes a stub shorter than 0.02 mm.
* At each redraw the panel sets the track width and the clearance of the net class to `w` and
  `gap`. It writes the block between `# wb:line <class> begin` and `# wb:line <class> end` into the
  `.kicad_dru` of the project. It never changes a line outside that block.
* Every area kind takes `enabled=no`. The panel then removes what the area drew and draws
  nothing.

### Consequences

* Good, because one area redraws both antenna feeds after a change of the route.
* Good, because `copper=tracks` keeps the KiCad length tuning and the shove router.
* Bad, because the panel changes the project file and the rule file, not only the board. A
  designer who edits the net class by hand loses the change at the next redraw.
* Bad, because KiCad 10.0.8 reads a changed rule file only after **OK** in **Board Setup**.
* Bad, because `tools/wb_file.py` cannot draw a line area: the net classes come from the open
  project.

### Confirmation

`tests/test_golden.py` in `api/app/services/workbench_plugin` runs each generator on fixture
boards cut from the CE Dongle V3.4 board and compares the result with the recorded one. It also
checks that the line copper crosses every pad edge as wide as the line or the pad. Every new
option or geometry adds a case (the rule is in the plugin's `CLAUDE.md`).

## Pros and Cons of the Options

### A `wb:line` area per net class

* Good, because the zone filler and the DRC keep the gap from the net class and the rule block.
* Bad, because it changes files outside the board.

### A `wb:line` area per selected track

* Good, because it changes nothing outside the board.
* Bad, because the pours keep the clearance of whatever net class the nets are in. A solver
  gap other than that clearance leaves the pours at the wrong distance from the line.

### KiCad tracks and teardrops only

* Good, because it needs no code.
* Bad, because the mask opening, the cut-out and the fence stay drawn by hand, and a change of the
  route means a redraw of all of them.

## More Information

User-facing behaviour: `api/app/services/workbench_plugin/README.md`, section
"Controlled-impedance lines". Revisit this decision if the plugin gets access to the field solver,
or if KiCad gets a rule area that keeps the clearance of a net class by itself.
