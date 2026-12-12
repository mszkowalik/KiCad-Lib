# Field solver (`api/app/services/fieldsolver`)

Self-contained 2D quasi-TEM FEM solver (P1 triangles on Triangle mesh, scipy sparse solves)
backing Simulator → Field solver and the Layout Workbench KiCad plugin. Decisions:
[0002](../../../../docs/decisions/0002-field-solver-in-the-platform.md),
[0008](../../../../docs/decisions/0008-a-stackup-is-electrical-only.md),
[0122](../../../../docs/decisions/0122-a-line-area-solves-its-impedance-on-the-designers-computer.md).

## Packaging & Python 3.9 constraint

- **Zero platform imports & Python 3.9 compatible:** `services/pcm.py` zips `fieldsolver/*.py` and
  `fieldsolver/data/*.json` into the Layout Workbench plugin for KiCad's bundled Python 3.9.
  `api/tests/pcm` checks 3.9 syntax, but runtime-only 3.10 features (e.g. `X | Y` outside
  annotations) pass AST parsing and crash in KiCad. Changes ship to KiCad on the next
  `WORKBENCH_VERSION`.
- **`triangle` dependency:** personal/research licence only (must be replaced before any commercial
  release). `pyproject.toml` splits amd64 wheel vs arm64 git build (`v20250106`). Keep `mesh.py::_tr()`
  lazy so servers lacking `triangle` still boot and return 503 only on solver calls.

## Solver & physics invariants

- **Floored at 1 MHz (`F_MIN_HZ`):** quasi-TEM assumes perfect conductors; do not reintroduce a DC
  current-distribution view without reinstating an eddy-current solver.
- **One LU factorisation per sweep:** `fem.Solver(mesh, K, pre)` reuses the design-frequency LU as
  CG preconditioner across frequencies.
- **Cancellable jobs & capped worker pool:** progress callback checks cancel flag; reaper cancels
  jobs unpolled for 20 s. Cap search workers via `design.WORKERS` (default 4, `FIELDSOLVER_WORKERS`)
  and sweep orphans with `design.kill_stray_workers()`.
- **Tests:** `cd api && python -m pytest tests/fieldsolver -q`.

## Stackups, profiles & project data

- **Admin-only writes ([0045](../../../../docs/decisions/0045-configuration-is-an-administrators-surface.md)):**
  stackups (`FieldStackup`) and rule sets (`FieldRuleSet`) live in Postgres; call `_sync_library(db)`
  before reading/solving. Writes require `require_admin`.
- **Electrical only ([0008](../../../../docs/decisions/0008-a-stackup-is-electrical-only.md)):**
  never put mask/silk colours on stackups — colours are project data on `ProjectFieldRevision`
  (`/projects/{id}/appearance`). `soldermask`/`finish`/`silkscreen` mean top face (`faces: {top, bottom}`
  is per-face truth).
- **Normalisation & alignment:** `StackupLibrary.normalise` enforces `L1..Ln` copper naming and
  rejects adjacent copper layers. `field_state.stack_rows` is the single normal form aligning
  `.kicad_pcb` (including `addsublayer` prepreg sheets) with library stackups. Comparison reports
  differences without refusing.
- **Commit-versioned profiles (`services/field_state.py`):** copy-on-write per commit. Changing a
  stackup keeps profiles/results and marks them outdated via `stackup_sha` (layers/coating/finish
  only — renames do not invalidate). Save profiles via `POST /projects/{id}/profiles/batch` (atomic).
  Stored results keep summary/sweep/outline numbers only, never solved meshes. `field_workspaces`
  banks per-user scratch work by stackup.
