---
status: accepted
date: 2026-12-10
decision-makers: Mateusz Kowalik
---

# Serve the Layout Workbench in place of Gloss

## Context and Problem Statement

Decision [0117](0117-the-platform-serves-gloss.md) made Gloss the fifth package
of the personal PCM repository, as `com.sevensigma.gloss`. Gloss now grows into
a workbench: it keeps the Gloss tool and adds generators that draw layout
details inside rule areas, such as the edge stitching
([0118](0118-gloss-areas-keep-their-intent-in-the-board-file.md)). The project
owner named it "Layout Workbench" on 2026-12-10. Which package carries it?

## Decision Drivers

* The name in the PCM dialog, the toolbar and the plugin folder must say what
  the tool is.
* KiCad's Plugin and Content Manager keys a package by its identifier. A new
  identifier is a new package, not an update.
* One user had Gloss installed on 2026-12-10: the project owner.

## Considered Options

* A new package `com.sevensigma.workbench`, and the repository stops offering
  Gloss.
* Keep `com.sevensigma.gloss` and change only the shown name.
* A new package, and Gloss stays in the repository with no new version.

## Decision Outcome

Chosen option: "a new package, and the repository stops offering Gloss",
because the project owner chose it on 2026-12-10.

1. The source is `api/app/services/workbench_plugin/`. It holds the Gloss tool
   (`gloss_*.py`) and the Workbench generators (`wb_*.py`).
2. The package is `com.sevensigma.workbench`, named "Layout Workbench", type
   `plugin`, `kicad_version` 10.0, `runtime` `ipc`. Its version is the manual
   `WORKBENCH_VERSION`, and it starts at 1.0.0.
3. Every other rule of 0117 stays: which files ship, no token, and the hash of
   the files enters the build tag with no `BUILDER_REV` bump.
4. The packages document no longer lists `com.sevensigma.gloss`.

### Consequences

* Good, because the name in KiCad matches what the tool does.
* Bad, because KiCad does not move an installed Gloss to the new package. A
  user who has Gloss uninstalls it in the Plugin and Content Manager and
  installs the Layout Workbench. Until then the old Gloss stays installed and
  gets no update.

### Confirmation

`api/tests/pcm/test_workbench_package.py` checks the zip contents, the package
entry, and that the packages document has no Gloss entry.

## More Information

Decision 0117 holds the reasons for the packaging rules that this record
keeps.
