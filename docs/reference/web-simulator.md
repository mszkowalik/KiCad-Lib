# Web simulator deep rules (`web/src/sim`)

Detailed browser-side simulator, schematic renderer, sketch editor and field-solver UI notes
referenced from [web/src/sim/AGENTS.md](../../web/src/sim/AGENTS.md). Backend rules live in
[spice-runs.md](spice-runs.md), [simulation-models.md](simulation-models.md), and
[simulator-audits.md](simulator-audits.md).

## Overlay & probe current reconstruction (`sim/`, `sim/currents.ts`)

- **Shared mm coordinate space:** `SchematicView`, `<canvas class="sim-charge">`, and
  `<svg class="sim-pick">` all use raw `.kicad_sch` millimetres with zero transforms. Charge dots
  render imperatively on canvas from a `clock` prop (never React re-renders).
- **Colours:** wire voltage uses Falstad's fixed-scale convention (`--sim-pos`/`--sim-neg`, default
  ±10 V, never autorange) via `color-mix(in oklab, ...)`. `--sim-hot`/`--sim-cold` belong to the
  field solver. Net/value pills opt out of uppercase (`text-transform: none`) so `µV` does not
  become `ΜV`.
- **Wire & pin currents:** reconstructed from branch currents (`iw(<wire>)`, `ip(<ref>.<pin>)`,
  `i(<part>)`). Multi-leg pins (e.g. op-amp output) solve by KCL when only one terminal on the net
  is unknown; otherwise plot voltage only.
- **Linear terms in live mode:** `probeTerms` computes linear coefficients `{vec, coeff}` once per
  device using the run's real `hasCurrent` predicate (preserving nulls — never substitute 0 for a
  missing branch vector) and sends `terms` to `sim_worker.py` so current probes close columns at
  the same rate as voltages. Depend on `liveState.vectors`, never `liveState`.
- **Overlay matching:** match editor wires to file wires **by endpoint position**, never list index
  (editor stores runs, `.kicad_sch` stores 2-point segments). Unmatched segments go untinted rather
  than dropping the whole overlay.
- **Charge-dot speed slider:** logarithmic (1x centre, 0 = frozen for screenshots), display-only —
  distinct from live simulation `speed` (sim seconds / wall second) on the run bar.

## Live session & uPlot scope (`sim/Plots.tsx`, `sim/panes.ts`, `sim/live.ts`)

- **Queue before open:** `LiveSession.send` queues commands until WebSocket open + start frame.
  `render/sim_worker.py::set_scopes` resolves wrapped (`v(/in)`), bare (`/in`) and raw ngspice
  current names (`@r2[i]`, `v1#branch`). `render/server.py` forwards start-frame fields explicitly.
- **Wall-clock column pacing & history seeding:** worker closes every crossed column edge per
  solver point (keeping wall pace) and keeps a rolling one-window min/max buffer (`HISTORY_COLS`,
  reset on `history_span` change). Newly opened scopes request `backlog` once (terms scopes seed
  by interval arithmetic). `setScopes` carries surviving traces' columns by vec name instead of
  clearing all traces; pad empty live grids with NaN so charts are not destroyed/rebuilt.
- **uPlot traps:** separate panes by unit by default; report cursor scrub only when pointer is over
  that chart; guard `setScale` with `applied` + `sameRange` float tolerance to prevent feedback
  loops; disable zoom while live; `Taller` widens the scope card `max-height` too.
- **Live auto-scale:** `voltageRange` and `currentPeak` only grow monotonically from frames and
  return the same object when unchanged (avoiding 30 Hz page re-renders).
- **Upload vs snapshot auto-run:** upload sources (sketch, example, dropped sheet) auto-run once
  (guarded by ref on upload id); project snapshots wait for user to pick scenario & Run.
- **Verdict runs & AC runs:** verdict runs (`.control` block) return 0 plots + log (render verdicts,
  not an error; unlabelled nets cannot be probed in `.control`). AC complex pairs decode to
  magnitude via `decodeSimPayload`.

## Schematic renderer (`sim/draw/`)

- **`SchematicView` is the sole schematic renderer** (project tab, simulator, editor). Viewport
  resets on `resetKey` only, never on content edit.
- **30 Hz live re-render rules:** inspector text fields are UNCONTROLLED (outside value reclaims
  only when changed and unfocused); never call `.focus()` inside a ref callback.
- **Theme:** colours come from `/api/sim/theme` (`Skyline-7S.json`, mirrored in `render/themes/`),
  with identical `FALLBACK_THEME`.
- **KiCad drawing quirks (checked against `kicad-cli sch export svg`):** field angle = own angle +
  symbol angle; label justification is already as-drawn (do not re-flip at 180°); body lettering
  renders after fills.

## Sketch editor (`sim/edit/`)

- **Always-editable live sketch:** no separate Edit mode; opens in Live. Click selects (and plots
  wire/pin), drag moves, double-click opens `PartPopup` (dragged by title bar, stops pointer events,
  read-only on KiCad project sheets). KiCad shortcuts: `w`, `r`, `m`, `l`, `t`, Delete, Esc, Ctrl+Z.
- **Fast reload (`sim/edit/netlist.ts`):** browser netlists sketches in <1 ms (`POST /api/sim/sketch?id=`
  auto-saves in place after 700 ms); `session.reload` debounces 120 ms on the same worker, passing
  `IC=%IC_<ref>%` on C/L + `rshunt=1e12` so state survives rewiring.
- **Node naming rules:** lowercase from birth; reuse running names (last netlist > server geometry)
  claiming labels/power first then descending pin count, once per build (prevents severed floating
  pins reclaiming a label and shorting in SPICE). Labels and pins attach mid-segment (`attach()`).
  Frame v2 carries its own overlay count for in-flight reload frames. Junctions are auto-derived
  (`autoJunctions`), never manually placed. Model library uses `%SIGMA_SIM_LIB%`.

## Field solver UI (`sim/field/`)

- **Canvas cross-section:** reads `--sim-hot`, `--sim-cold`, `--fs-signal`, `--fs-reference`,
  `--fs-mask`, `--fs-finish` via `getComputedStyle` per paint (SVG chart uses `var(...)`).
- **Async job (`useSolverJob.ts`):** polls, streams design-frequency field early, cancels on button
  or unmount.
- **Naming & permissions:** page calls single-ended `"single"`, solver expects `"microstrip"`
  (`cellParams` maps it). Stackup/rule-set editing gated on `useAuth().isAdmin` (matching API).
  Both `StackupTab` and `ProjectPanel` write the same commit-versioned endpoints.
