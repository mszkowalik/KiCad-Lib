# Layout Workbench plugin (`api/app/services/workbench_plugin`)

The Layout Workbench as a KiCad IPC plugin, served as the fifth package of the
platform's PCM repository, `com.sevensigma.workbench`. It holds Gloss (Altium's
Gloss Selected, `gloss_*.py`) and the area generators (`wb_*.py`). Why the
platform serves it:
[decision 0119](../../../../docs/decisions/0119-the-platform-serves-the-layout-workbench-in-place-of-gloss.md).
How an area keeps its intent in the board file:
[decision 0118](../../../../docs/decisions/0118-gloss-areas-keep-their-intent-in-the-board-file.md).
User-facing behaviour: [README.md](README.md). The platform never imports
these modules. `services/pcm.py` only zips the files.

- **Every top-level file in this folder ships to every user.** `pcm._workbench_files`
  zips them all into `plugins/`, except `README.md`, `CLAUDE.md` and
  `icon-pcm.png` (the package icon). A scratch file left here reaches every
  KiCad that updates. Folders (`tests/`, `tools/`, `__pycache__/`) never ship.
- **Bump `WORKBENCH_VERSION` in `services/pcm.py`** whenever a shipped file
  changes. The Plugin and Content Manager compares version strings only, so a
  new zip under the old version reaches nobody.
- **Test against a SANDBOX KiCad with a COPY of a board, never the user's open
  session.** The Workbench writes tracks, vias and zones. The sandbox recipe is in
  [select_similar_plugin/CLAUDE.md](../select_similar_plugin/CLAUDE.md).
- **The engine knows nothing about KiCad.** `gloss_engine.py` works on the
  `Model` dataclasses. `gloss_kipy.py` (IPC, the plugin) and
  `tools/gloss_file.py` (pcbnew, offline) fill it. A change to a rule goes in
  the engine, and a change to what KiCad reports goes in the adapter.
- **`wb_edge.py` is the method of the team script `scripts/edge_strip.py`**
  (CE Dongle V3.4, EVSE_20_CTRL, EVSE_20_DIO). A change to the method goes in
  both, or the boards drift apart. An option of `wb:edge` that the script does
  not have, such as `silk=ignore`, defaults to what the script does. Check it: on a copy of a board, one
  `wb:edge` area over the whole board must place the same vias as the script.
- **A generator deletes only the members of its group `wb:<area UUID>`.** Never
  find generated items by their position or size: `edge_strip.py` does that,
  and it deletes a hand-placed via that looks like a strip via.
- **Check a change with the KiCad DRC on a whole board.** `tools/gloss_file.py`
  writes a glossed copy. Run `kicad-cli pcb drc --severity-all --format json`
  on both copies, with the `.kicad_pro` and `.kicad_dru` beside each, and
  `tools/drc_diff.py` on the two reports. It must report `added: 0`.
- **Pan and zoom in `gloss_view.py` copy KiCad 10.0's
  `WX_VIEW_CONTROLS` (`common/view/wx_view_controls.cpp`,
  `zoom_controller.cpp`), with the user's settings from `kicad_common.json`.**
  Do not add pan or zoom gestures that KiCad does not have.
- **The panel uses wxPython, never Tk.** KiCad 10.0.8 ships Tk 8.6.12. On
  macOS 27.0.1 that Tk gets no mouse clicks: its buttons never fire
  (2026-12-10). The plugin environment sees KiCad's own wxPython, because
  KiCad builds it with `include-system-site-packages = true`. Check a panel
  change with a real mouse click, not with `invoke()` or a posted event.
- **The live impedance runs `services/fieldsolver` in the plugin** (decision
  [0122](../../../../docs/decisions/0122-a-line-area-solves-its-impedance-on-the-designers-computer.md)).
  `wb_solve.py` finds it beside this folder in the repository and in
  `plugins/fieldsolver` in the PCM zip, which `pcm._fieldsolver_files` fills. A
  solver package in `requirements.txt` without a platform marker stops the whole
  plugin on a computer with no wheel for it: KiCad then never marks the plugin
  ready, and the toolbar button does nothing.
- **KiCad 10 cannot write a stackup over the IPC API** (no `UpdateBoardStackup` handler, 10.0
  and master, 2026-12-12). `wb_kipy.write_stackup` saves the board, edits the file with
  `wb_stackup.py` and calls `revert()`. Do not use this path for anything that an IPC call can
  write: it drops the undo history.
- **The poll refills the parameter fields every 0.6 s.** A field the designer changed is in
  `AreasPage.edited` and keeps its value until the area name changes. A new field binds `_edit`,
  or its value goes back before Apply (a `wx.Choice` on macOS takes no focus).
- **Every generator geometry gets a regression case, and stays one.** A board
  opened after a year must draw the same copper, unless we changed the method on
  purpose. `tests/test_golden.py` runs each case of `tests/golden/cases.json` on
  a fixture board cut from a real board, and compares the vias, the zones and
  the notes with `tests/golden/expected/`. When a generator gets a new option, a
  new shape or a new fix for a real board, add a case in the same commit. Cut a
  new fixture with `tests/golden/make_fixtures.py` when the geometry is not on a
  fixture yet. Never delete a case, never edit an expected file by hand, and
  never run `--update` only to make a red test pass. A change of the method
  runs `--update`, and the commit names each changed expected file and says why
  it changed.
