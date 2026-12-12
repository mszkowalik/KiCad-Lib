# KiCad plugins (`pcm_plugin`, `select_similar_plugin`, `workbench_plugin`)

Deep rules for the three KiCad IPC plugins packaged by `api/app/services/pcm.py`.
For Layout Workbench-specific generator/solver rules see
[api/app/services/workbench_plugin/AGENTS.md](../../api/app/services/workbench_plugin/AGENTS.md).
For PCM package retention and repository versioning see [pcm-packaging.md](pcm-packaging.md).

## Shared KiCad 10 IPC plugin rules

- **IPC plugin buttons appear in the PCB editor only** (`api.v1.schema.json` accepts five scopes,
  but KiCad 10 implements IPC toolbar buttons only in `pcbnew`). Extra scopes are harmless and
  stay for forward compatibility.
- **Every top-level file in a plugin folder ships to every user**, except the exclusions in
  `pcm._PLUGIN_NOT_SHIPPED` / `pcm._SIMILAR_NOT_SHIPPED` (`README.md`, `AGENTS.md`, `CLAUDE.md`,
  `icon-pcm.png`). Never leave scratch files at the top level.
- **Bump the manual version constant in `services/pcm.py`** (`PLUGIN_VERSION`, `SIMILAR_VERSION`,
  `WORKBENCH_VERSION`) whenever a shipped file changes. PCM compares version strings only. If
  `pcm.py` itself changes what a package advertises without changing plugin file bytes, bump
  `BUILDER_REV` too so `ensure_built()` does not return a stale `meta-<tag>.json`.
- **Use wxPython for plugin panels, never Tk.** KiCad 10.0.8 ships Tk 8.6.12 which receives no
  mouse `ButtonPress` on macOS 27.0.1. KiCad builds plugin venvs with
  `include-system-site-packages = true`, exposing KiCad's wxPython. Verify panel edits with a real
  mouse click.
- **KiCad's bundled Python has no usable CA store on macOS.** Build an SSL context from `certifi`
  (via `requirements.txt`) with `/etc/ssl/cert.pem` as stdlib fallback. Never disable verification.
- **Python IPC plugins require `requirements.txt`** or KiCad aborts venv setup and hides the
  toolbar button. KiCad runs `pip install --only-binary :all:`; one package without a wheel fails
  the whole plugin.
- **Package IDs allow no underscores** (dots/dashes only), while KiCad replaces dots with
  underscores for install dirs. `license` must be from the schema enum (`unrestricted` in-house).

## Testing against a sandbox KiCad (never the user's open session)

KiCad honours three path overrides so an isolated `pcbnew` runs on a copy of a board:

```bash
T=<scratch dir>; mkdir -p $T/config $T/docs/KiCad/10.0/plugins $T/cache
cp -R ~/Library/Preferences/kicad/10.0 $T/config/10.0   # api.enable_server must be true
ln -s "$PWD" $T/docs/KiCad/10.0/plugins/<package-id>
KICAD_CONFIG_HOME=$T/config KICAD_DOCUMENTS_HOME=$T/docs KICAD_CACHE_HOME=$T/cache \
  /Applications/KiCad/KiCad.app/Contents/Applications/pcbnew.app/Contents/MacOS/pcbnew <board copy> &
```

- First KiCad takes `/tmp/kicad/api.sock`; later ones get `api-<pid>.sock`. Pass `KICAD_API_SOCKET`
  or `KiCad(socket_path="ipc://...")`. Delete a killed sandbox's leftover socket file only.
- Test using the venv Python KiCad builds under `$T/cache/KiCad/10.0/python-environments/`.
- Set `TMPDIR` to a scratch folder when testing panels standalone so the launcher does not connect
  to a real panel's port file.
- Capture a covered window via `screencapture -x -o -l <window id>` (from `CGWindowListCopyWindowInfo`).

## Sync plugin (`api/app/services/pcm_plugin`)

Decision [0006](../decisions/0006-sync-button-owns-library-updates.md).

- **Canonical comparison, never a byte hash** (`kicad_canon.py`): KiCad rewrites whole library
  files with extra default tokens and fresh UUIDs on every save. Canonical form drops defaults and
  UUIDs, normalises numbers, and sorts unordered children for comparison only (never written back).
  Extend `DEFAULTS` when a KiCad upgrade adds new default tokens.
- **Unit of protection is the drawing, not the file.** `_conflicting_entries` / `_merge_symbols`
  protect edited entries inside `7Sigma_Base.kicad_sym` individually; kept entries must NOT be
  re-recorded (`_record_written(..., skip=...)`). Orphan upstream files are also split per entry
  and pruned with `kicad_canon.drop_symbols`.
- **Two-pass sync + single conflict dialog.** `_fetch_package` + `_scan_conflicts` gather all
  clashes (two-way, local-only, local-new) across all packages before writing anything;
  `conflict_ui.resolve` asks once; `_apply_package` writes. Every failure/cancel path in the UI
  resolves to `"mine"` (never destroy unsent work). `_WX_MAX_ROWS = 600`; `_SANE_ROWS = 200` gates
  the AppleScript fallback only.
- **Reconcile settled edits.** Both Sync and Push check flagged local edits against the live mirror
  so pushed+approved drawings update their baseline instead of staying "edited" forever. Missing
  baselines are flagged as unknown and settled against the live mirror (`_drop_settled`).
- **Stat-first 3D model tracking.** `models_state.json` stores `{"s": sha, "m": mtime, "z": size}`
  (keeping pre-1.3.0 bare-string fallback); `_model_edits` hashes only files whose size or mtime
  moved. Unrecorded or edited models survive prune unless released in the dialog. `local_state.json`
  stores `{"r": raw, "c": canonical}` (keeping pre-1.1.0 bare-string fallback).
- **Push uploads off-library 3D models first** (`model_paths.resolve` expands `${KICAD*_3RD_PARTY}`
  and `${KICAD*_3DMODEL_DIR}` from install layout), uploads to `/api/models3d/upload`, rewrites the
  footprint to `${THIRD_PARTY_VAR}`, and deliberately leaves the local baseline unrecorded so the
  next sync settles it canonically.
- **iCloud stray sweep on every run** (`_sweep_strays` + `_repair_lib_tables`): iCloud Drive
  uniquifies colliding dirs/files (`7Sigma 2.pretty`, `7Sigma_Base 2.kicad_sym`). Non-empty
  duplicates are moved to `strays/<stamp>/` (never deleted), and stale `com_sevensigma*` rows whose
  path no longer exists are removed from global `fp-lib-table` / `sym-lib-table`.
- **PCM record pinning** (`_record_pcm_installed`): updates `installed_packages.json` with the
  served versions and `pinned: true` for content packages so PCM stops offering stale updates while
  leaving the sync plugin itself unpinned.

## Select Similar plugin (`api/app/services/select_similar_plugin`)

Decisions [0096](../decisions/0096-select-similar-is-an-ipc-plugin-with-a-floating-panel.md) and
[0100](../decisions/0100-the-platform-serves-select-similar.md). Shared package carrying no token;
floating wxPython panel using KiCad's IPC `AddToSelection`.
