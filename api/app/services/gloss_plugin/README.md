# Gloss for KiCad

Gloss cleans up routed tracks in the KiCad 10 PCB editor. It works like
"Gloss Selected" in Altium Designer. Gloss keeps the topology: every track
keeps its net, its layer, its width and its pads and vias.

## What Gloss does

| Operation | Result |
|---|---|
| Move via holes off pads | A via whose hole touches a pad of its own net moves to the nearest free place, at most 1 mm away. The via ring may stay on the pad. "Hole to pad edge" sets a minimum distance from the hole edge to the pad edge (default 0 mm). Vias in a pad of 2 mm² or more stay, because they are thermal vias. |
| Pull track ends to the centre | A track that ends inside a pad or a via, but not at its centre, is extended to the centre. A track that lies fully inside its own pad or via is removed. |
| Straighten tracks | Gloss replaces each bend sequence with the shortest 45-degree path that keeps the clearances. "weak", "normal" and "strong" set how many corners one shortcut can remove (3, 6 or all). |
| Vias and tracks to grid | Gloss moves vias and straight track runs onto the grid (default 0.1 mm), if the clearances allow it. |
| Parallel tracks | "Pull together" packs parallel tracks to the minimum pitch around their middle track. "Spread out" divides the free space between the neighbours equally. Tracks are one group when their copper gap is at most the group gap (default 0.6 mm). |

Gloss accepts a change only when it keeps the clearance to every item of
another net, or when it does not make an existing shortfall worse. The limits
come from the project file (`.kicad_pro`), the net classes and the custom
rules (`.kicad_dru`).

Gloss does not move:

* locked tracks and locked vias,
* arcs,
* tracks and vias of the net classes in "Leave these net classes alone"
  (by default, every class except Default),
* vias in a solder mask opening.

## Install

1. In KiCad, open the Plugin and Content Manager and click **Refresh**.
2. On the **Plugins** tab, install **Gloss** from the 7Sigma repository.
   If the KiCad API is off, KiCad offers to switch it on. Gloss needs it.
3. Start the PCB editor again. KiCad builds a Python environment for the
   plugin from `requirements.txt`. It downloads `kicad-python` from PyPI.
4. Click the Gloss button on the toolbar.

Later versions arrive as ordinary updates in the Plugin and Content Manager.

## Use

1. Choose the scope: the whole board, the selected tracks and vias, or all
   tracks and vias of the nets of the selection.
2. Set the operations.
3. Click **Preview**. Gloss changes nothing. KiCad selects the tracks and
   vias that Gloss would change, and the panel lists the counts.
4. Click **Gloss**. Gloss writes all changes as one commit and refills the
   zones.
5. To go back, click **Undo**. Each click reverts one Gloss run, newest
   first. Undo warns you when a track or via changed after the run.

"Compare the KiCad DRC before and after" runs `kicad-cli pcb drc` on the
board before and after the run, and lists the findings that Gloss adds or
removes. On a board with 941 pads, this took 5.5 s more (measured 2026-12-09).

The panel lists the places that Gloss left as they are, with the reason.

## Run without the PCB editor

`tools/gloss_file.py` runs Gloss on a board file with the Python that ships
with KiCad. The board must not be open in KiCad. The tools are in this folder
of the platform repository, not in the installed plugin.

```bash
/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 \
  tools/gloss_file.py IN.kicad_pcb OUT.kicad_pcb --skip-class SC_50 --opt bus=spread
```

`tools/drc_diff.py BEFORE.json AFTER.json` compares two DRC reports.

## Limits

* KiCad 10.0.8 has no DRC check for a track that ends inside a pad but not at
  its centre. `track_not_centered_on_via` covers vias only.
* The DRC comparison matches a solder mask bridge by its mask opening, and an
  unconnected item by its net. KiCad names a different second item for these
  findings when copper moves.
* The undo history of the panel ends when the panel closes. KiCad's own undo
  history stays.

## Files

| File | Content |
|---|---|
| `gloss_engine.py` | The engine. It works on a plain model in nanometres. |
| `gloss_geom.py` | 45-degree geometry and distances. |
| `gloss_rules.py` | The parser for the minimum values in a `.kicad_dru`. |
| `gloss_kipy.py` | Reads the open board through the KiCad IPC API, writes and undoes a run. |
| `gloss_panel.py`, `gloss.py` | The panel and the toolbar script. |
| `gloss_drc.py` | The DRC report comparison. |
| `tools/gloss_file.py` | The same engine on a board file, through `pcbnew`. |
| `tools/make_icons.py` | Draws the toolbar icons and the package icon. |
| `tests/` | `python3 -m unittest discover -s tests`, from this folder. |
