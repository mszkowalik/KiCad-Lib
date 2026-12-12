---
status: accepted
date: 2026-12-12
decision-makers: Mateusz Kowalik
---

# A line area can hold part of a line, and two areas meet on the mitre line (amends 0120)

## Context and Problem Statement

A `wb:line` area of decision [0120](0120-a-line-area-draws-a-controlled-impedance-net-class.md)
runs along the whole board outline, so it draws every guide of its net class. The designer wants
the line on some segments only, for example a different width or no fence on one stretch, and
wants a second area to continue the line on the next segments. With 0120, an area took a guide
when one of its ends lay in the area. A guide that touches a selected one then belongs to both
areas, and two areas draw it twice. How does an area hold part of a line, and how do two areas
meet?

## Decision Drivers

* The copper of two areas must meet with no gap and no overlap. KiCad fills only one of two
  overlapping zones of one net and one priority, and its DRC reports `zones_intersect` for two
  such zones that only touch (KiCad 10.0.8, 2026-12-12).
* Each area is drawn alone: the panel redraws one area when it changes.
* A board drawn before this change must draw the same copper. The seven golden cases of 0120
  must not change.

## Considered Options

* The area takes a guide when the middle of the guide lies in it. Where a guide that the area
  did not take continues the line, the area cuts the line on the mitre line of that joint.
* The area takes a guide when both of its ends lie in it, and ends the line flat at the joint.
* A parameter in the area name that switches between the rule of 0120 and a new rule.

## Decision Outcome

Chosen option: "the middle of the guide, and a cut on the mitre line", because one guide then
belongs to one area only, and two areas that both see the whole line draw up to the same line
through the joint.

1. **An area takes a guide, or a track with `copper=tracks`, when the middle of its length lies
   in the area.** This replaces "a start or an end in the area" of 0120.
2. **A joint** is an end of a taken guide where exactly one straight guide of the same net
   continues, and the area did not take it. The area computes its line over that next guide too,
   then removes everything past the mitre line through the joint: the copper, the solder mask
   opening, the cut-out and the via fence. The next area does the same from its side. A guide end
   in a pad is a joint too, if a guide continues from the pad.
3. **A series part is a joint** when the area's line ends on one of its pads and not on the
   other. The cut runs across the middle between the two pads, and the series keepout ends there.
4. **No via of the fence lies within half of `min_gap` of a cut.** The two fences meet at least
   `min_gap` apart.
5. **Two line zones that meet get priorities 60 and 61.** Along each chain of guides, from the end
   with the smaller coordinates, the panel counts how often the guides change between areas. Each
   area counts the same chain, and two neighbours are one change apart.
6. **The area outline no longer cuts the mask opening and the fence.** The area only chooses the
   guides. A narrow area over a few guides would otherwise cut away the mask and the fence.
7. **"Line on selection"** in the panel makes an area from the selected tracks: a narrow outline
   over each track, with flat ends at the track ends. Its corners sit on a 0.001 mm grid, not the
   0.05 mm grid of the other areas.
8. **Two enabled line areas of one class with a different `w` or `gap`** make the panel write
   neither the net class nor the `.kicad_dru` block for that class. The panel says so in the log.
   0120 gave one value per class, and the second area silently overwrote the first.
9. **A guide that two areas of one class take** gives a note in the log of both areas.

### Consequences

* Good, because the seven golden cases of 0120 did not change: on a whole-board area every guide
  is taken, and no joint exists.
* Good, because six "Line on selection" areas over the four SC_50 nets of a copy of the CE Dongle
  V3.4 board gave the same KiCad DRC as one area over the whole class: no item added (2026-12-12).
* Bad, because an area that the designer drew over part of a line before this change can now take
  other guides: the guide whose middle, not end, lies in it.
* Bad, because the two zones at a joint are separate zones. The zone filler rounds their corners
  at the cut by 0.025 mm (half of `min_thickness`), which leaves a notch about 0.01 mm deep on each
  side of the line at the joint.
* Bad, because a joint needs one straight guide on each side. An arc, or a branch of three or
  more guides, gets the flat end of 0120 and no cut.
* Bad, because two cuts near each other on one meander can remove part of the other side of the
  meander: the cut region reaches about 3.7 mm across the next guide.

### Confirmation

`tests/test_golden.py` in `api/app/services/workbench_plugin`: the cases `line_sel_*` cut the
J11 feed of the fixture board in two at a 45-degree bend, with zones, round bends and tracks.
The test `Split` checks that two areas draw the copper of one area over the whole line, with no
copper, mask, cut-out or series keepout twice, two priorities, and fence vias at least `min_gap`
apart.

## Pros and Cons of the Options

### Both ends in the area, and a flat end at the joint

* Good, because it needs no cut.
* Bad, because a guide that crosses the edge of a hand-drawn area belongs to no area.
* Bad, because two flat ends at a bend leave a wedge open on the outside of the bend and overlap on
  the inside.

### A parameter that switches the rule

* Good, because an old area keeps the rule of 0120 exactly.
* Bad, because every line area then has two meanings, and the designer has to know which one a
  board uses.

## More Information

User-facing behaviour: `api/app/services/workbench_plugin/README.md`, section
"Controlled-impedance lines". This record amends items 1 ("inside the area") and the zone
priority of 0120. The rest of 0120 stays.
