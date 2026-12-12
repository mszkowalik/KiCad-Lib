# Web Simulator (`web/src/sim`)

Browser circuit simulator, schematic renderer (`draw/`), sketch editor (`edit/`), and field solver
UI (`field/`). Deep rules live in
[docs/reference/web-simulator.md](../../../docs/reference/web-simulator.md). Backend rules:
[docs/reference/spice-runs.md](../../../docs/reference/spice-runs.md),
[docs/reference/simulation-models.md](../../../docs/reference/simulation-models.md),
[docs/reference/simulator-audits.md](../../../docs/reference/simulator-audits.md), and
[api/app/services/fieldsolver/AGENTS.md](../../../api/app/services/fieldsolver/AGENTS.md).

## Core simulator invariants (`sim/`)

- **Single mm coordinate space:** `SchematicView`, `<canvas class="sim-charge">` (imperative draw
  from `clock`, never React re-renders), and `<svg class="sim-pick">` all share raw `.kicad_sch`
  millimetres with zero transforms.
- **Voltage scale & colours:** fixed Falstad scale (`--sim-pos` / `--sim-neg`, default ±10 V, never
  autorange) via `color-mix(in oklab, ...)`. `--sim-hot` / `--sim-cold` are for the field solver.
  Net/value pills opt out of `.pill` uppercase (`text-transform: none`) so `µV` never becomes `ΜV`.
- **Unit-aware inputs:** every server-unit parameter uses `components/SiInput.tsx` (watch the
  SPICE `M` vs `MEG` mapping in [web/AGENTS.md](../../AGENTS.md)).
- **Overlay wire matching:** match editor wires to file wires **by endpoint position**, never list
  index (editor stores runs, `.kicad_sch` stores 2-point segments).
- **Probing & live scope (`Plots.tsx`, `currents.ts`, `live.ts`):**
  - Clicking a wire/pin/part plots both voltage and reconstructed current (`iw`, `ip`, `i`) in
    separate unit panes. Live wire/pin probes send linear `terms: [{vec, coeff}]` to
    `render/sim_worker.py` (preserving null branch vectors via real `hasCurrent`) so currents run at
    full column rate.
  - `LiveSession.send` queues commands until WebSocket open + start frame. `setScopes` carries
    surviving traces' columns by vec name (do not wipe other traces on remove); newly added scopes
    seed from worker `HISTORY_COLS` via `backlog`.
  - uPlot traps: report cursor scrub only when pointer is over that chart; guard `setScale` with
    `applied` + float tolerance (`sameRange`); disable zoom while live.
  - Verdict runs (`.control` blocks) have 0 plots + log (render verdicts, not an error). AC runs
    decode complex pairs to magnitude (`decodeSimPayload`).

## Schematic renderer (`sim/draw/`)

- **`SchematicView` is the sole schematic renderer** (project tab, simulator, editor). Viewport
  resets on `resetKey` only, never on content changes.
- **30 Hz live re-render traps:** inspector text inputs must stay **uncontrolled** (reclaim outside
  value only when unfocused), and never call `.focus()` in a ref callback.
- **Theme:** colours come from `/api/sim/theme` (`Skyline-7S.json`, mirrored in `render/themes/`).
- **Drawing quirks:** field angle = own angle + symbol angle; do not re-flip 180° label
  justification; body lettering renders after fills.

## Sketch editor (`sim/edit/`)

- **Always-editable live sketch:** no Edit mode toggle; click selects (+ plots wire/pin), drag
  moves, double-click opens `PartPopup` (read-only on KiCad project sheets, never writes project
  files). KiCad shortcuts (`w`, `r`, `m`, `l`, `t`, Delete, Esc, Ctrl+Z). Junctions are derived
  (`autoJunctions`), never placed manually.
- **Live reload (`edit/netlist.ts`):** browser netlists sketches in <1 ms; `session.reload`
  debounces 120 ms on the same worker with `IC=%IC_<ref>%` + `rshunt=1e12` so C/L state survives
  rewiring. Node names stay lowercase, claiming labels/power first then descending pin count once
  per build so severed floating pins never reclaim a label and short nets. Labels and pins attach
  mid-segment (`attach()`). Frame v2 carries its own overlay count.

## Field solver UI (`sim/field/`)

- **Cross-section canvas (`draw.ts`):** reads theme CSS variables via `getComputedStyle` per paint
  (SVG chart uses `var(...)`).
- **Job lifecycle (`useSolverJob.ts`):** polls, streams design-frequency result early, cancels on
  button or unmount.
- **Mapping & gating:** `"single"` in UI maps to `"microstrip"` in solver (`cellParams`). Stackup
  and rule-set edits gate on `useAuth().isAdmin`.
