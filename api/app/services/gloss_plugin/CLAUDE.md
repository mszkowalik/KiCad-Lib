# Gloss plugin (`api/app/services/gloss_plugin`)

Altium's Gloss Selected as a KiCad IPC plugin, served as the fifth package of
the platform's PCM repository. Why the platform serves it, and why it follows
Select Similar:
[decision 0117](../../../../docs/decisions/0117-the-platform-serves-gloss.md).
User-facing behaviour: [README.md](README.md). The platform never imports
these modules. `services/pcm.py` only zips the files.

- **Every top-level file in this folder ships to every user.** `pcm._gloss_files`
  zips them all into `plugins/`, except `README.md`, `CLAUDE.md` and
  `icon-pcm.png` (the package icon). A scratch file left here reaches every
  KiCad that updates. Folders (`tests/`, `tools/`, `__pycache__/`) never ship.
- **Bump `GLOSS_VERSION` in `services/pcm.py`** whenever a shipped file
  changes. The Plugin and Content Manager compares version strings only, so a
  new zip under the old version reaches nobody.
- **Test against a SANDBOX KiCad with a COPY of a board, never the user's open
  session.** Gloss writes tracks and vias. The sandbox recipe is in
  [select_similar_plugin/CLAUDE.md](../select_similar_plugin/CLAUDE.md).
- **The engine knows nothing about KiCad.** `gloss_engine.py` works on the
  `Model` dataclasses. `gloss_kipy.py` (IPC, the plugin) and
  `tools/gloss_file.py` (pcbnew, offline) fill it. A change to a rule goes in
  the engine, and a change to what KiCad reports goes in the adapter.
- **Check a change with the KiCad DRC on a whole board.** `tools/gloss_file.py`
  writes a glossed copy. Run `kicad-cli pcb drc --severity-all --format json`
  on both copies, with the `.kicad_pro` and `.kicad_dru` beside each, and
  `tools/drc_diff.py` on the two reports. It must report `added: 0`.
