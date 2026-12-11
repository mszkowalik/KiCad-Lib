"""The copper pour generator of the Layout Workbench: a zone along the board outline.

The pour outline is the board outline, grown by `margin`, inside the area. KiCad then fills it and
keeps the copper away from the board edge by the board rule. The outline is simplified as the area
outlines are, so KiCad fills it fast.
"""
import pcbnew

import wb_areas


def copper_layer_names(pcb) -> list:
    return [pcb.GetStandardLayerName(l) for l in pcb.GetEnabledLayers().CuStack()]


def compute_pour(pcb, s, area):
    """Return (vias, zones, pieces) in the form of wb_edge.compute_strip: no vias, one zone per piece."""
    import wb_edge
    from wb_outline import SIMPLIFY_MM, simplify_ring
    FM = pcbnew.FromMM
    layers = wb_areas.pour_layers(s["layers"], copper_layer_names(pcb))
    outline = pcbnew.SHAPE_POLY_SET()
    if not pcb.GetBoardPolygonOutlines(outline, True):
        raise wb_areas.AreaError("KiCad cannot make a closed board outline from Edge.Cuts.")
    outline.Inflate(FM(s["margin"]), pcbnew.CORNER_STRATEGY_ROUND_ALL_CORNERS,
                    FM(SIMPLIFY_MM / 2))
    outline.BooleanIntersection(area)
    outline.Simplify()
    zones = []
    for i in range(outline.OutlineCount()):
        rings = [simplify_ring(wb_edge.chain(outline.COutline(i)))]
        rings += [simplify_ring(wb_edge.chain(outline.CHole(i, h)))
                  for h in range(outline.HoleCount(i))]
        rings = [r for r in rings if len(r) >= 3]
        if rings and len(rings[0]) >= 3:
            zones.append(("POUR_" + s["net"], s["net"], layers, s["priority"], rings,
                          {"clearance": s["clearance"], "min_thickness": s["min_thickness"]}))
    return [], zones, duplicates(pcb, s, layers, outline)


def duplicates(pcb, s, layers, outline) -> list:
    """Warnings for the other zones of the same net and priority that overlap the pour.

    KiCad fills one of two such zones and leaves the other empty, with no error (KiCad 10.0.8,
    2026-12-10: the pour on the CE Dongle V3.4 board stayed empty beside its "main GND" zone).
    """
    out = []
    for z in pcb.Zones():
        if z.GetIsRuleArea() or z.GetNetname() != s["net"] or z.GetAssignedPriority() != s["priority"]:
            continue
        common = [pcb.GetLayerName(l) for l in z.GetLayerSet().Seq() if pcb.GetLayerName(l) in layers]
        if not common:
            continue
        both = outline.CloneDropTriangulation()
        both.BooleanIntersection(z.Outline())
        if both.OutlineCount():
            name = z.GetZoneName() or "(no name)"
            out.append(f"zone {name!r} has the same net and priority {s['priority']} on "
                       f"{', '.join(common)}: KiCad fills only one of the two. Set a priority, or delete one.")
    return out
