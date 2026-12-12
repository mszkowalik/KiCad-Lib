# Layout Workbench plugin (`api/app/services/workbench_plugin`)

KiCad IPC plugin (`com.sevensigma.workbench`) holding Gloss (`gloss_*.py`) and area generators
(`wb_*.py`). Packaged by `api/app/services/pcm.py`; never imported by the platform.
Decisions: [0118](../../../../docs/decisions/0118-gloss-areas-keep-their-intent-in-the-board-file.md)–[0122](../../../../docs/decisions/0122-a-line-area-solves-its-impedance-on-the-designers-computer.md).
User docs: [README.md](README.md). Shared KiCad plugin & sandbox recipe:
[docs/reference/kicad-plugins.md](../../../../docs/reference/kicad-plugins.md).

## Packaging & testing rules

- **Every top-level file ships to every user**, except `README.md`, `AGENTS.md`, `CLAUDE.md`, and
  `icon-pcm.png` (`tests/`, `tools/`, `__pycache__/` never ship). Never leave scratch files here.
- **Bump `WORKBENCH_VERSION` in `services/pcm.py`** whenever a shipped file changes.
- **Always test against a sandbox KiCad on a COPY of a board**, never the user's open session (see
  [docs/reference/kicad-plugins.md](../../../../docs/reference/kicad-plugins.md)).
- **Check geometry changes with full-board KiCad DRC:** run `kicad-cli pcb drc --severity-all
  --format json` on before/after copies (with `.kicad_pro` and `.kicad_dru` beside each) and
  `tools/drc_diff.py` — must report `added: 0`.
- **Golden regression tests (`tests/test_golden.py`):** every new generator option, shape, or real
  board fix gets a case in `tests/golden/cases.json` in the same commit. Never delete cases, edit
  expected JSON by hand, or run `--update` just to pass a red test; intentional method changes name
  every changed expected file in the commit message.

## Architecture & traps

- **Engine vs adapter:** `gloss_engine.py` operates on pure `Model` dataclasses with zero KiCad
  imports; `gloss_kipy.py` (IPC) and `tools/gloss_file.py` (offline) adapt KiCad data.
- **Owned-group deletion only:** a generator deletes only members of its group `wb:<area UUID>`,
  never by position or size.
- **`wb_edge.py` mirrors `scripts/edge_strip.py`:** keep method changes in sync; one whole-board
  `wb:edge` area must place identical vias to the script.
- **Pan & zoom (`gloss_view.py`)** follow KiCad 10.0 `WX_VIEW_CONTROLS` + `kicad_common.json`
  settings only — do not invent extra gestures.
- **wxPython only, never Tk:** KiCad's Tk 8.6.12 misses mouse clicks on macOS 27.0.1. Verify panel
  changes with a real mouse click, not posted events.
- **Live impedance (`wb_solve.py`, [0122](../../../../docs/decisions/0122-a-line-area-solves-its-impedance-on-the-designers-computer.md)):**
  runs `fieldsolver` (beside this folder in repo, or `plugins/fieldsolver` in zip) in a child
  process. Every solver dep in `requirements.txt` must carry platform markers matching `triangle`
  wheels (macOS arm64, Windows x64, Linux x86_64) or KiCad's `--only-binary :all:` fails the whole
  plugin.
- **Apply stackup (`wb_stackup.py`, `wb_kipy.write_stackup`):** KiCad 10 IPC has no
  `UpdateBoardStackup`, so writing a stackup saves the board, edits `(stackup ...)` in `.kicad_pcb`
  and calls `revert()` (losing undo history). Never use file-edit+revert for anything IPC can write.
- **Panel poll vs user edits:** the 0.6 s poll refills fields unless listed in `AreasPage.edited`.
  Every new editable control must bind `_edit` (macOS `wx.Choice` takes no focus).
