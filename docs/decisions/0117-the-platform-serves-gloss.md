---
status: "superseded by 0119-the-platform-serves-the-layout-workbench-in-place-of-gloss.md"
date: 2026-12-09
decision-makers: Mateusz Kowalik
---

# Serve Gloss from the platform's PCM repository, as a fifth package

## Context and Problem Statement

Gloss is Altium's Gloss Selected for the KiCad 10 PCB editor. It straightens
tracks, pulls track ends to the pad or via centre, moves via holes off pads,
snaps vias and tracks to a grid, and pulls parallel tracks together or spreads
them out. It is an IPC plugin with a floating panel, built like Select Similar
([0096](0096-select-similar-is-an-ipc-plugin-with-a-floating-panel.md)). The
project owner asked to install it from Henry, the same way as Select Similar.
How does Gloss reach the users?

## Decision Drivers

* Every user already has one personal repository URL. Decision
  [0100](0100-the-platform-serves-select-similar.md) put Select Similar there.
* `clients/` is not in the api image. The platform can only serve files the
  image carries.
* Adding a package must not re-version the library or the 260 MB models
  package ([pcm-packaging.md](../reference/pcm-packaging.md)).

## Considered Options

* A fifth package in the existing repository, built like Select Similar.
* Add Gloss to the Select Similar package.
* Keep "Install from File" with a zip built by hand.

## Decision Outcome

Chosen option: "a fifth package in the existing repository", because it uses
the URL every user already has and the rules that 0100 already proved.

1. The source is `api/app/services/gloss_plugin/`, and `pyproject.toml` lists
   it in `package-data`.
2. `services/pcm.py` zips every top-level file of that folder into
   `plugins/`, except `README.md`, `CLAUDE.md` and `icon-pcm.png` (the package
   icon). The folders `tests/` and `tools/` never ship. One function,
   `_tool_files`, now packs both Select Similar and Gloss.
3. The package is `com.sevensigma.gloss`, type `plugin`, `kicad_version` 10.0,
   `runtime` `ipc`.
4. Its version is the manual `GLOSS_VERSION`, under the same rule as
   `PLUGIN_VERSION` and `SIMILAR_VERSION`.
5. It carries no token, so it is one shared zip. The download URL carries the
   token, as every package URL does.
6. The hash of its files enters the build tag. `BUILDER_REV` stays at 13, so
   the four old packages keep their versions and zips.

### Consequences

* Good, because a user installs and updates Gloss from the dialog they already
  use, and installs it only if they want it.
* Good, because the sync plugin leaves it alone, for the reason 0100 gives.
* Bad, because every top-level file in the plugin folder reaches every user
  who updates. The folder's `CLAUDE.md` says so.
* Bad, because the plugin's own tests (`gloss_plugin/tests`) are outside
  `api/tests`, so the api suite does not run them. `api/tests/pcm` covers the
  packaging.

### Confirmation

`api/tests/pcm/test_gloss_package.py` checks the zip contents, the package
entry, the personal URL, an index from before the package, and that a Gloss
change keeps the versions of the other four packages. The packages document
validated against KiCad's `pcm.v1` schema. A sandbox KiCad 10.0.8 loaded the
built zip from `3rdparty/plugins/com_sevensigma_gloss` and built the plugin's
environment. With that environment and a copy of the CE Dongle V3.4 board,
Gloss changed 749 track segments and 124 vias, the KiCad DRC reported no new
finding, and Undo restored every track and via (2026-12-09).

## Pros and Cons of the Options

### A fifth package in the existing repository

* Good, because there is no new URL and no new credential path.
* Neutral, because the PCM lists one more plugin to every user.

### Add Gloss to the Select Similar package

* Good, because there is one tool package.
* Bad, because the two tools would share a version and a release cycle, and a
  user could not install one without the other.

### Keep "Install from File"

* Good, because it needs no platform change.
* Bad, because there are no updates: each user rebuilds and reinstalls by hand.
