---
status: "accepted"
date: 2026-12-09  # accepted 2026-12-09
decision-makers: Mateusz Kowalik
consulted: Claude
---

# A scrapped unit gives back the parts taken out of it, and a repaired unit comes back from scrap

## Context and Problem Statement

A device can fail at the bench after most of its steps are done. The fault is
usually the board. The good parts in it — the SIM card, the front panel, the
SMA connector, the light pipes — can go into a new device. The user asked on
2026-12-09 that a broken device can be set aside as scrap, that some of its
parts can be taken out and used in another device, and, as an option, that a
repaired device can come back from scrap.

Henry cannot do this today:

* `twins.scrap` marks the whole unit `scrapped`. Every part its steps drew
  stays on it as a loss, and the loss is spread over the good units of its
  origin batch ([0059](0059-every-unit-has-a-twin-and-programming-names-it.md) §11).
* A draw belongs to a step click and is charged to the batch. No operation
  puts a drawn part back into stock.
* `reopen` ([0074](0074-a-units-history-is-correctable-names-its-bench-runs-and-its-batchs-version-is-chosen.md))
  takes only a finished unit. A scrapped unit cannot become active again.

## Decision Drivers

* The stock must show the parts that are really on the shelf. A SIM card
  that went back into the box is stock, not a loss.
* A unit's price is its own parts plus its origin share (0059 §11). A part
  that left the unit is not in its price and not in the scrap loss.
* Every change is an event that a person makes and can undo
  ([0044](0044-a-correction-is-an-event-not-an-edit-to-the-past.md)).
* The new device must not need a special path. It takes its step as usual.
* An operator must not "recover" a part that cannot come out in one piece,
  such as glue, a foam pad or a label.

## Considered Options

Where the part goes:

* **Back to stock.** The part becomes stock again. The next device takes it
  with its normal step draw.
* **Straight into a named device.** The receiving device gets the step done
  with no draw, and the part moves from one twin to the other.

Which parts can come out:

* **A flag on the process input** (`salvageable`), set when the process is
  edited.
* **Any bought input** of a step the unit has done.

## Decision Outcome

Chosen options: "back to stock" and "a flag on the process input" (user,
2026-12-09).

1. **Scrap with salvage.** The scrap action on a batch takes an optional list
   of parts to give back. The form lists, for the chosen units, the inputs
   marked `salvageable` of the steps each unit has done since its latest
   reopen, with the quantity per unit. The operator ticks what was taken out.
   One scrap click can give back parts from many units. Salvage names
   devices: units scrapped from a stack give nothing back.
2. **A salvaged part goes back to stock at the price it was drawn at.** The
   scrap writes one salvage click per device and step (`step_kind`
   `salvage`, `step_key` `salvage:<step>`), linked to the twin. It holds one
   NEGATIVE draw per part: the same item and company as the draw the step
   made, `taken` below zero, the unit cost of that draw, charged to the batch
   that paid for it. The note names the device and the step click
   ("salvaged from <serial>, step click #N"). A prepared part (an internal
   component with lots, [0058](0058-a-process-is-versioned-stages-over-the-pool.md))
   is bound back, with a negative quantity, to the lot it was drawn from, so
   that lot holds it again. In the moving average
   ([0105](0105-a-draw-takes-the-moving-average.md)) a negative draw joins
   the basis at its own price, as a receipt does.
3. **The part leaves the unit's price and the scrap loss.** The unit's own
   parts (0059 §11) are its draws minus its returns. The scrap money that the
   batch shows and spreads over its good units is the scrapped unit's price
   after the returns. When the origin batch is already closed, the return
   reduces the loss the batch shows.
4. **The receiving device takes the step as usual.** It draws from stock, and
   the salvaged part is stock. Nothing names the receiving device, so the
   part can go to a device of any batch, now or later.
5. **The unit's history keeps the step and marks the part as taken out.** The
   step stays in the unit's history as done. A salvage counts like a reopen
   for that step: the step is not in the unit's history "since its latest
   reopen" any more, so a unit that comes back from scrap must take it again.
6. **Restore from scrap (optional use).** A new action turns a scrapped unit
   back to `active`, with a reason, on a batch that is not closed. Its scrap
   share leaves the spread. Steps whose parts were salvaged must be done
   again and draw again. Programming stays, because the board is the unit:
   the MAC and the serial belong to the board. A unit with a new board is a
   new unit, not a restored one.
7. **The board stays with the scrapped unit.** The board is not a salvageable
   input. A broken board stays in scrap with its unit.
8. **The flag lives on the process input.** `salvageable: true` on a step
   input in the process graph. Setting it is a process edit and makes a new
   process version. A unit on an older version offers only the inputs that its
   own version marks. Only a bought or prepared part can carry the flag.
9. **Undo.** Undoing the scrap click removes its returns too. When a salvaged
   part was already drawn again by another device, the undo is refused and
   the refusal names that draw, because stock would go below zero.
10. **Agent and API.** The scrap route and the agent's scrap tool take
    `salvage`: a list of `{device, input key, qty}`, with a dry run that
    shows the returns and the new scrap money. A restore route and tool
    follow the same shape as `reopen`.

### Consequences

* Good, because stock and the batch cost show the parts that are really on
  the shelf.
* Good, because the receiving device needs no new path and can be in any
  batch.
* Good, because the flag stops an operator from giving back glue or a label.
* Bad, because marking parts as salvageable needs a new process version.
* Bad, because a draw can now be negative. Every sum of `taken` nets the
  returns, which is what a batch's cost and a twin's own parts must read, but
  a new reader of `Draw` must not assume `taken > 0`.
* Bad, because Henry does not know which physical piece went where. Two
  salvaged SIM cards are the same stock item. When a SIM card must stay bound
  to an ICCID, the bench reads the ICCID of the new device when it programs
  it, as today.
* Neutral, because a binding outside Henry (an operator's activation of a SIM
  card, a customer's list of ICCIDs) does not change. Henry cannot see it.

### Confirmation

* Tests in `api/tests/costs/test_twins.py`: a scrap with salvage writes the
  returns at the draw price; the stock rises; the unit's price and the batch's
  scrap money fall by the returned value; a non-salvageable input is refused;
  a part salvaged twice from one unit is refused; undo removes the returns
  and is refused after the part was drawn again; a restored unit is active and
  waits on the salvaged steps.
* The process board shows the returned stock on the input of the step.

## Pros and Cons of the Options

### Back to stock

* Good, because the broken and the new device do not have to be at hand at
  the same time.
* Good, because the part can go to any batch and any later day.
* Bad, because the history does not say which new device got the part.

### Straight into a named device

* Good, because the history names both devices.
* Bad, because both devices must be at hand in one click, and the receiving
  device takes a step with no draw, which is a second path for every step.

### A flag on the process input

* Good, because the process owner decides once what can come out.
* Bad, because a change needs a process version.

### Any bought input

* Good, because no process change is needed.
* Bad, because an operator can give back a part that was destroyed, and the
  stock becomes false.

## More Information

* [0059](0059-every-unit-has-a-twin-and-programming-names-it.md) §11 — the
  unit's price and the scrap spread. This record changes what "its own parts"
  means: the draws minus the returns.
* [0074](0074-a-units-history-is-correctable-names-its-bench-runs-and-its-batchs-version-is-chosen.md)
  — reopen. Restore from scrap follows its shape.
* [0105](0105-a-draw-takes-the-moving-average.md) — the moving average that a
  return joins.
* Revisit when a part must be traced to one physical piece (for example a SIM
  card bound to a customer contract). Then the option "straight into a named
  device" comes back.
