---
status: "accepted"
date: 2026-12-09
decision-makers: Mateusz Kowalik
consulted: Claude
---

# Read the salvage flag from the version the batch is on now

## Context and Problem Statement

Decision [0115](0115-a-scrapped-unit-gives-back-the-parts-taken-out-of-it.md)
item 8 reads the `salvageable` flag of a step input from the process version
of the click that did the step. On 2026-12-09 the flags were added to
CE_Dongle_V3 in v18, and Batch 2 (10755) was moved to v18. Every unit of
Batch 2 did its steps on v16, which has no flags. A dry-run scrap of an active
unit therefore offered no part to give back. A fault shows at programming,
which is after the SIM, the enclosure and the light pipes are in. So the rule
made the flag useless for every unit that was already built.

Feedback #3 asks for minor process changes (parts, quantities, alternates,
procedures) that apply to open batches without a new version. A
`salvageable` flag is such a change.

## Decision Drivers

* A flag must reach the units that are already built, because those are the
  units that fail.
* Only a part that the click really drew can go back to stock.
* The rule must stay correct when feedback #3 brings minor changes.

## Considered Options

* Flag from the click's version (0115 item 8, unchanged)
* Flag from the batch's current version, part from the click's version
* Flag on the component, not on the process input

## Decision Outcome

Chosen option: "Flag from the batch's current version, part from the click's
version". This replaces item 8 of 0115. The other items of 0115 stay.

1. **The flag comes from the process version the batch is on now**
   (`ProductionRun.process_version_id`). Moving a batch to another version
   is a deliberate act, so the flags of that version cover the units the
   batch already has.
2. **The part must be an input of the step in the click's own version.**
   What the click drew for is what can come back. A flag on an input that
   the click's version did not have offers nothing.
3. **A step that the current version does not have** (a "legacy" step in
   feedback #3) reads the flag from the click's own version.
4. **When feedback #3 brings minor changes,** "the version the batch is on
   now" means that version with its minor changes. This rule does not change.

### Consequences

* Good, because a flag added later works for Batch 2 and every open batch
  that moves to the new version.
* Good, because a flag removed in the current version is removed for the old
  units too.
* Bad, because the offer for one unit can change when its batch moves to
  another version. The salvage click records what came back, so history does
  not change.
* Bad, because adding a flag still needs a new version and a batch move,
  until feedback #3 is done.

### Confirmation

`test_the_flag_comes_from_the_version_the_batch_is_on_now` in
`api/tests/costs/test_twins.py`. A unit built on a version with no flags
offers nothing, offers both parts after its batch moves to a version that
marks them, and offers nothing again after the batch moves back.

## Pros and Cons of the Options

### Flag from the click's version

* Good, because the offer for a unit never changes.
* Bad, because a flag works only for steps done after it was published. In
  production that means it works for no unit that is already built.

### Flag from the batch's current version, part from the click's version

* Good, because the flag is a property of the design, and the batch's current
  version is the design the batch follows now.
* Good, because it fits the minor changes of feedback #3.
* Bad, because the offer depends on the batch's version (see Consequences).

### Flag on the component

* Good, because one flag covers every process that uses the part.
* Bad, because whether a part comes out whole depends on how the step fits
  it (pressed or glued), not on the part.

## More Information

* [0115](0115-a-scrapped-unit-gives-back-the-parts-taken-out-of-it.md) — the
  salvage decision. This record replaces its item 8.
* [0074](0074-a-units-history-is-correctable-and-names-its-bench-runs.md)
  item 3 — a batch can move to another published version.
* Feedback #3 (Henry) — minor process changes without a new version.
