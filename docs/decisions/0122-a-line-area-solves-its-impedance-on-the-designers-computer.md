---
status: accepted
date: 2026-12-12
decision-makers: Mateusz Kowalik
---

# A line area solves its impedance on the designer's computer, with the solver package of the platform (amends 0120)

## Context and Problem Statement

Decision [0120](0120-a-line-area-draws-a-controlled-impedance-net-class.md) let the designer type
the impedance of a `wb:line` area (`z0`), because "the plugin has no access to the platform API".
The designer then changes `w` or `gap` in the panel and does not know the new impedance until a
solve on the platform. The project owner asked for a live impedance in the panel, computed on the
designer's computer without Henry, and allowed the code of Henry (2026-12-12). How does the panel
get the impedance?

## Decision Drivers

* The result must be the result of the platform for the same values, so that a line drawn in KiCad
  and a profile solved in Henry agree.
* No platform API and no token: the panel works offline.
* KiCad 10.0.8 on macOS runs plugins on its own Python 3.9. KiCad installs `requirements.txt` with
  `--only-binary :all:`, and one failed package stops the whole plugin: KiCad never marks it ready,
  and the toolbar button does nothing.
* The panel must stay free while a solve runs. A solve of the CE Dongle V3.4 SC_50 line takes 2 to
  4 s (2026-12-12).

## Considered Options

* Run the platform solver package `services/fieldsolver` in the plugin. The PCM zip carries it as
  `plugins/fieldsolver`. KiCad installs numpy, scipy, shapely and triangle from `requirements.txt`.
* Closed-form formulas (Hammerstad-Jensen microstrip, conformal-mapping CPWG) in the plugin.
* Call the solver of the platform over its API.

## Decision Outcome

Chosen option: "run the platform solver package in the plugin", because it gives the platform's
numbers to 0.001 Ω with one copy of the method.

1. `wb_solve.py` builds the solver parameters from the line area and the stackup. It runs each
   solve in a new child process. A newer request stops the older solve.
2. The panel solves the selected line area 0.5 s after the last change: of the area, or of a field
   that the designer types and has not applied. It shows Z0, the difference to `target`, and the
   effective permittivity. The solver notes are the tool tip.
3. Three new parameters: `target` (ohm, default 50), `freq` (GHz, default 2.4, the default of the
   platform solver) and `stackup`. These and the old `z0` redraw nothing: the redraw signature
   leaves them out.
4. `stackup=board` is the default (owner decision 2026-12-12: "use the stackup of the project").
   It reads Board Setup > Physical Stackup through the IPC API: the thicknesses, epsilon_r and
   loss tangent of KiCad, at every frequency. `stackup=<id>` uses a stackup of the solver library,
   such as `JLC04161H-7628`, with its frequency-dependent material data. The library is
   `fieldsolver/data/stackups.json`, shipped in the plugin and never downloaded. On 2026-12-12 it
   holds all seven stackups that Henry lists. A stackup that an administrator adds in Henry is in
   Postgres, and the plugin does not have it.
5. The solve models what the generator draws: `cut=coplanar` is a cut-out of w + 2 gap, `cut=fence`
   reaches the fence. `cut=none` makes the nearest copper layer on the way the reference. A line on
   the bottom layer is solved with the board upside down.
6. `requirements.txt` installs the four solver packages only on macOS arm64, Windows x64 and Linux
   x86_64, where triangle 20250106 has a wheel. Elsewhere the panel says that it cannot solve, and
   the rest of the Workbench installs and works.
7. `services/pcm.py` zips `fieldsolver/*.py` and `fieldsolver/data/*.json` into the Workbench
   package. `api/tests/pcm` checks that the solver parses as Python 3.9.
8. **Apply stackup to board** writes the selected library stackup into Board Setup > Physical
   Stackup (owner request 2026-12-12). The IPC API of KiCad cannot write a stackup: it has
   `GetBoardStackup`, and no handler for `UpdateBoardStackup`, in 10.0 and on master
   (2026-12-12). So the panel asks for a confirmation, saves the board, replaces the
   `(stackup ...)` block of the `.kicad_pcb` file (`wb_stackup.py`), and tells KiCad to load the
   file again (`RevertDocument`). It then reads the stackup back and compares the copper and gap
   thicknesses with the library. A copy of the file before the change goes to the temporary
   folder. The block gets the copper thicknesses, one dielectric per gap with one sub-layer per
   sheet, and the material, epsilon_r and loss tangent of each sheet at the datasheet point
   nearest 1 GHz, which is the point at which Henry compares a board with its stackup. The board
   keeps its copper finish, its colours, its silkscreen and paste layers and its other stackup
   settings. A stackup with another copper count is refused.

### Consequences

* Good, because the panel shows the platform's number for a library stackup: Z0 50.934 Ω for the
  SC_50 values on `JLC04161H-7628` at 2.45 GHz, in the panel and on the platform.
* Good, because a change of `w` shows its impedance before the designer applies it.
* Bad, because the solver package must stay free of platform imports and must parse as Python 3.9.
  A change to the solver reaches every KiCad at the next Workbench version.
* Bad, because KiCad downloads about 45 MB of wheels once, and the plugin environment grows by
  about 117 MB (macOS arm64, Python 3.9, 2026-12-12).
* Bad, because triangle is free for personal and research use only, not for commercial
  distribution (`fieldsolver/CLAUDE.md`). The plugin does not carry triangle: pip installs it from
  PyPI on each computer. This is the same use as on the platform. It must be replaced before any
  commercial release of the Workbench.
* Bad, because `stackup=board` and a library stackup give different numbers for the same board:
  49.70 Ω and 50.93 Ω on the CE Dongle V3.4 SC_50 line (board stackup with `cut=coplanar`, library
  stackup with `cut=fence`). The panel shows which stackup it used. After **Apply stackup to
  board** with `JLC04161H-7628`, the board stackup gives 51.32 Ω against 50.93 Ω for the same
  values (`cut=fence`, 2.45 GHz): the board keeps ENIG where the library assumes HASL, and a
  `.kicad_pcb` holds one epsilon_r with no frequency.
* Bad, because **Apply stackup to board** saves the board and loads it again, so the undo history
  of KiCad is lost. The confirmation says so. A future KiCad with `UpdateBoardStackup` can replace
  the file edit.

### Confirmation

`tests/test_wb_solve.py` in `api/app/services/workbench_plugin` checks the request for the CE
Dongle V3.4 stackup, and, with the solver packages installed, that the library stackup gives the
platform's 50.934 Ω. `tests/test_wb_stackup.py` checks the written block. KiCad 10.0.8 loaded each
kind of block and saved it back unchanged (`kicad-cli pcb upgrade`), and the button wrote and
reloaded the stackup of a sandbox copy of the CE Dongle V3.4 board (2026-12-12). `api/tests/pcm/test_workbench_package.py` checks the zip and the Python 3.9
syntax.

## Pros and Cons of the Options

### The platform solver package in the plugin

* Good, because one method gives one number in Henry and in KiCad.
* Bad, because of the four binary packages and the triangle licence.

### Closed-form formulas

* Good, because they need no package and answer in a millisecond.
* Bad, because they do not model the via fence, the cut-out on the layer between or the solder
  mask opening, so they disagree with the platform on exactly the lines the Workbench draws.

### The platform API

* Good, because the plugin stays small.
* Bad, because the panel then needs a token and a connection, which the owner did not want.

### Writing the stackup: other options

* The IPC API: not possible in KiCad 10.0, see item 8.
* The designer types the library values into Board Setup by hand: the panel shows them. Rejected,
  because a gap of three sheets (`JLC06121H-3313A`) needs sub-layers, and a typing error gives a
  wrong impedance with no warning.

## More Information

User-facing behaviour: `api/app/services/workbench_plugin/README.md`, section
"Controlled-impedance lines". This record replaces the decision driver of 0120 "The plugin has no
access to the platform API, so the designer types the values" for the impedance only: the designer
still types `w` and `gap`. On 2026-12-12 the owner accepted the `triangle` licence for internal
plugin installs and the three-platform wheel limit.
