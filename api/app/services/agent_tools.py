"""The agent tools: the one tool surface every agent uses, over MCP.

The platform runs no agent of its own (decision 0062). Claude Code and other
agents reach these tools through the MCP server (`services/mcp_server/`), which calls
`routers/agent.py`, which dispatches `TOOLS` by name. Each tool is a plain
function wrapped by the Anthropic SDK's `beta_tool`, which derives its JSON
schema from the signature and the docstring.

Write tools PUBLISH IMMEDIATELY (auto-publish, user design 2026-08-23; skills
followed on 2026-08-24) — accountability lives on the review axis, not on a
gate. Read tools answer questions about the platform directly.
"""
from __future__ import annotations

import dataclasses
import json
import math
import re

from datetime import datetime, timezone

from anthropic import beta_tool
from sqlalchemy import func

from .. import models as M
from ..db import SessionLocal
from ..routers.util import category_path, current_version, props_dict, resolved_value
from ..services import memory, tracking
from ..services.fieldsolver import rules as fs_rules
from ..services.generator import PRICE_KEY_TO_COL
from ..services.lcsc import fetch_metadata
from ..services.suppliers import is_supplier_key


# ------------------------------------------------------------------ read tools
def _user_notes(db, target_type: str, target_id: int) -> list:
    """Human comments on any entity (component/symbol/footprint) as context."""
    return [
        {"author": c.author, "date": c.created_at.date().isoformat(), "note": c.body}
        for c in db.query(M.Comment)
        .filter_by(target_type=target_type, target_id=target_id)
        .order_by(M.Comment.created_at)
    ]


def _supplier_links(db, component_id: int) -> list:
    """A component's supplier links in the order that picks its price."""
    from . import suppliers

    priced = {src for (src,) in db.query(M.ComponentPricePoint.source)
              .filter_by(component_id=component_id).distinct()}
    return [
        {"supplier": ln.supplier.name, "part_number": ln.part_number, "url": ln.url,
         "note": ln.note, "own_order": ln.position is not None, "has_prices": ln.supplier.name in priced,
         "origin": ln.origin}
        for ln in suppliers.links_for(db, component_id)
    ]


SEARCH_CAP = 50


@beta_tool
def search_components(query: str = "", category: str = "") -> str:
    """Search the component library. Returns a compact JSON list of matching
    components (max 50) with name, description, value, footprint and category.
    `count` is every component that matches; when it is above 50 the list
    ends with a `_truncated` entry that says how many are not shown.

    Args:
        query: Case-insensitive text matched against names and property values. Empty = all.
        category: Optional category name filter (e.g. "Resistor", "Diodes").
    """
    from ..routers.util import components_with_current

    db = SessionLocal()
    try:
        # The list loader, not `current_version(comp)` per row: that lazy-loads
        # every component's whole history, and the search now always reads the
        # whole library to count it.
        comps, live = components_with_current(db)
        needle = query.lower()
        out = []
        for comp in comps:
            cv = live.get(comp.id)
            if cv is None:
                continue
            path = category_path(cv.category)
            if category and category.lower() not in path.lower():
                continue
            props = props_dict(cv)
            hay = comp.name.lower() + " " + " ".join((v or "").lower() for v in props.values())
            if needle and needle not in hay:
                continue
            out.append({
                "name": comp.name,
                "description": resolved_value(props.get("ki_description"), props),
                "value": props.get("Value") or "",
                "footprint": props.get("Footprint") or "",
                "category": path,
            })
        # Never silently (`_capped`): it stopped at 50 and answered
        # `count: 50` for an empty query that matched 503, so an agent could
        # not tell a short library from a cut list.
        shown = out[:SEARCH_CAP]
        if len(out) > SEARCH_CAP:
            shown.append({"_truncated": True, "shown": SEARCH_CAP, "total": len(out),
                          "note": f"{len(out) - SEARCH_CAP} more components not shown - "
                                  "narrow with `query` or `category`"})
        return json.dumps({"count": len(out), "components": shown})
    finally:
        db.close()


@beta_tool
def get_component(name: str) -> str:
    """Get full details of one component by exact name: ordered properties,
    base symbol, footprint, category, prices, datasheets and version history.

    Args:
        name: Exact component name (use search_components to find it first).
    """
    db = SessionLocal()
    try:
        comp = db.query(M.Component).filter_by(name=name).first()
        if comp is None:
            return json.dumps({"error": f"component {name!r} not found"})
        cv = current_version(comp)
        if cv is None:
            drafts = [v.version_no for v in comp.versions if v.status == "draft"]
            return json.dumps({"error": f"{name!r} has no published version", "draft_versions": drafts})
        from .ladder import effective_points, live_points

        price = db.query(M.ComponentPrice).filter_by(component_id=comp.id).first()
        points = effective_points(live_points(db, [comp.id])[comp.id])
        supply = db.query(M.ComponentSupply).filter_by(component_id=comp.id).first()
        private = db.query(M.JlcStockItem).filter_by(component_id=comp.id).first()
        sheets = (db.query(M.Datasheet)
                  .filter_by(component_id=comp.id, archived=False)
                  .order_by(M.Datasheet.position).all())
        return json.dumps({
            "name": comp.name,
            "category": category_path(cv.category),
            "base_component": cv.base_component,
            # False = virtual part (test point, logo, fiducial, mounting hole):
            # excluded from project BOM totals, orders and stock checks.
            "purchasable": comp.purchasable,
            "properties": [
                {"key": p.key, "value": None if p.is_null else p.value} for p in cv.properties
            ],
            "removed_properties": cv.removed_properties or [],
            "prices": None if price is None else {
                "@1": price.price_1, "@100": price.price_100, "@bulk": price.price_bulk,
                "bulk_qty": price.bulk_qty, "source": price.source, "updated": price.updated,
            },
            "price_ladder": [
                {"source": p.source, "qty_from": p.qty_from, "unit_price": p.unit_price,
                 "currency": p.currency}
                for p in points
            ],
            # Where the part is bought, in the order that picks its price
            # (decision 0055). The first entry with a ladder prices the BOM.
            "suppliers": _supplier_links(db, comp.id),
            "stock": {
                "lcsc_retail": supply.stock if supply else None,
                "jlcpcb_assembly": supply.jlc_stock if supply else None,
                "private_jlc_library": private.qty if private else 0,
                "moq": supply.moq if supply else None,
                "checked_at": (supply.checked_at.isoformat()
                               if supply and supply.checked_at else None),
            },
            "datasheets": [
                {"label": d.label, "url": d.source_url,
                 "has_local_copy": d.current_version_id is not None}
                for d in sheets
            ],
            "versions": [
                {"version_no": v.version_no, "status": v.status, "created_by": v.created_by,
                 "comment": v.comment}
                for v in comp.versions
            ],
            "user_notes": _user_notes(db, "component", comp.id),
            # Has a human checked this part for production? See
            # services/signoff.py. NOT the same thing as a version's
            # `approved_by`, which only means the edit was let into the library.
            "production_signoff": _signoff_summary(db, comp),
        })
    finally:
        db.close()


def _signoff_summary(db, comp) -> dict:
    from .signoff import state_for

    s = state_for(db, comp)
    row = s.get("signoff") or {}
    return {
        "state": s["state"],
        "signed_by": row.get("signed_by"),
        "signed_at": row.get("signed_at"),
        "how": row.get("kind"),
        "note": row.get("note"),
        "signed_version_no": s.get("signed_version_no"),
        # Why the sign-off did not follow the component to its current version.
        "needs_recheck_because": s.get("blockers") or [],
    }


@beta_tool
def list_signoffs(state: str = "") -> str:
    """List every component's production sign-off state.

    A sign-off records that a human checked the symbol, the land pattern and
    the part number before boards were built. It is separate from library
    approval: a published component may never have been checked.

    States: `signed` (the current version is checked), `stale` (an older
    version was checked and something material changed since), `revoked` (a
    sign-off was taken back), `unsigned` (never checked).

    Args:
        state: Optional filter — one of signed, stale, revoked, unsigned.
    """
    from .signoff import states_for

    db = SessionLocal()
    try:
        # Published components only, as the library list and the review queue
        # count them: one with no version has nothing to sign.
        comps = db.query(M.Component).filter(M.Component.current_version_id.isnot(None)).all()
        states = states_for(db, comps)
        counts: dict[str, int] = {}
        for s in states.values():
            counts[s["state"]] = counts.get(s["state"], 0) + 1
        wanted = state.strip().lower()
        items = [
            {"component": c.name, "state": states[c.id]["state"],
             "signed_by": (states[c.id]["signoff"] or {}).get("signed_by"),
             "signed_version_no": states[c.id].get("signed_version_no"),
             "needs_recheck_because": states[c.id].get("blockers") or []}
            for c in comps
            if not wanted or states[c.id]["state"] == wanted
        ]
        return json.dumps({"counts": counts, "total": len(items),
                           "components": _capped(items, "components")})
    finally:
        db.close()


@beta_tool
def list_categories() -> str:
    """List the category tree (id, full path, component count per category)."""
    db = SessionLocal()
    try:
        cats = db.query(M.Category).order_by(M.Category.position, M.Category.name).all()
        return json.dumps([{"id": c.id, "path": category_path(c)} for c in cats])
    finally:
        db.close()


LIST_CAP = 400


def _capped(rows: list, kind: str) -> list:
    """Cap a listing, but NEVER silently.

    The old `out[:150]` dropped the tail with nothing in the payload to say so,
    and an agent cannot tell a short library from a truncated one. A pin-1 audit
    on 2026-08-03 read 150 of 171 footprints and reported the library clean past
    "Texas…" — every VQFN was past the cut. If the cap is hit, the last element
    says so and names the filter that narrows the result.
    """
    if len(rows) <= LIST_CAP:
        return rows
    return rows[:LIST_CAP] + [{
        "_truncated": True,
        "shown": LIST_CAP,
        "total": len(rows),
        "note": f"{len(rows) - LIST_CAP} more {kind} not shown - narrow with the `query` filter",
    }]


@beta_tool
def list_base_symbols(query: str = "") -> str:
    """List available base symbols (graphical templates) with pin counts.

    Args:
        query: Optional case-insensitive name filter.
    """
    db = SessionLocal()
    try:
        out = []
        for s in db.query(M.Symbol).order_by(M.Symbol.name):
            if query and query.lower() not in s.name.lower():
                continue
            cur = next((v for v in s.versions if v.id == s.current_version_id), None)
            out.append({"name": s.name, "pins": (cur.parsed or {}).get("pin_count") if cur else None})
        return json.dumps(_capped(out, "symbols"))
    finally:
        db.close()


_FP_DESCR_RE = re.compile(r'\(descr\s+"((?:[^"\\]|\\.)*)"')
_FP_TAGS_RE = re.compile(r'\(tags\s+"((?:[^"\\]|\\.)*)"')


def _footprint_aliases(source_text: str | None) -> dict:
    """The two places a footprint records which packages it serves.

    A land that fits several vendor designations (QFN-16 / WQFN-16 / LFCSP-16
    on one 3x3 mm 0.5 mm copper) carries them in its ``tags`` and in ``descr``
    — see conventions-footprints, `fp.shared_land_record`. The search below
    matches on both, so an agent looking for "WQFN-16" finds the QFN-16 land
    instead of minting a duplicate.

    **These two fields, and no third one.** A hidden ``Equivalent Packages``
    property used to carry the same designations plus the evidence for each.
    It was dropped on 2026-09-14: KiCad's own footprint chooser searches the
    name, ``descr`` and ``tags`` and nothing else, so the property was only
    ever readable HERE — one reader for a field that cost a footprint version
    and a repoint of every component on the land whenever it was edited. The
    shipped KiCad 10 library makes the same judgement: 15,462 footprints use
    five property names between them, and a custom one appears twice.
    """
    src = source_text or ""
    m_d, m_t = _FP_DESCR_RE.search(src), _FP_TAGS_RE.search(src)
    return {
        "descr": m_d.group(1) if m_d else "",
        "tags": m_t.group(1) if m_t else "",
    }


@beta_tool
def list_footprints(query: str = "") -> str:
    """List available footprints (7Sigma library) with pad counts.

    Args:
        query: Optional case-insensitive filter. Matched against the NAME and
            also against the footprint's ``tags`` and ``descr``, so a search
            for a vendor package designation ("WQFN-16", "LFCSP-16", "RTE")
            returns the shared land that serves it. A hit made through one of
            those fields carries ``matched_on`` and the field's text, so you
            can see WHY the land is offered before you reuse it.
    """
    db = SessionLocal()
    try:
        out = []
        q = query.lower()
        for f in db.query(M.Footprint).order_by(M.Footprint.name):
            cur = next((v for v in f.versions if v.id == f.current_version_id), None)
            row = {"name": f.name, "pads": (cur.parsed or {}).get("pad_count") if cur else None}
            if q and q not in f.name.lower():
                aliases = _footprint_aliases(cur.source_text if cur else "")
                hit = next((k for k in ("tags", "descr") if q in aliases[k].lower()), None)
                if hit is None:
                    continue
                row["matched_on"] = hit
                row[hit] = aliases[hit]
            out.append(row)
        return json.dumps(_capped(out, "footprints"))
    finally:
        db.close()


# ---------------------------------------------------- geometry + archive reads
def _current_of(parent):
    return next((v for v in parent.versions if v.id == parent.current_version_id), None)


@beta_tool
def get_symbol(name: str) -> str:
    """Full detail of one base symbol: pin table (number, name, electrical
    type), unit count, which components use it, version history, and the raw
    .kicad_sym s-expression source (edit it with propose_symbol_edit).

    Args:
        name: Exact base symbol name (find it with list_base_symbols).
    """
    db = SessionLocal()
    try:
        sym = db.query(M.Symbol).filter_by(name=name.strip()).first()
        if sym is None:
            return json.dumps({"error": f"base symbol {name!r} not found"})
        cur = _current_of(sym)
        used_by = []
        for comp in db.query(M.Component).order_by(M.Component.name):
            cv = current_version(comp)
            if cv is not None and cv.base_component == sym.name:
                used_by.append(comp.name)
        parsed = (cur.parsed or {}) if cur else {}
        return json.dumps({
            "name": sym.name,
            "current_version_no": cur.version_no if cur else None,
            "pin_count": parsed.get("pin_count"),
            "pins": parsed.get("pins"),
            "unit_entry_count": parsed.get("unit_entry_count"),
            "used_by_count": len(used_by),
            "used_by_components": used_by[:100],
            "versions": [{"version_no": v.version_no, "status": v.status,
                          "created_by": v.created_by, "comment": v.comment}
                         for v in sym.versions],
            "user_notes": _user_notes(db, "symbol", sym.id),
            "source": cur.source_text if cur else None,
        })
    finally:
        db.close()


@beta_tool
def get_footprint(name: str) -> str:
    """Full detail of one footprint: pad table (number, type, shape, size,
    drill, layers), courtyard/fab presence, referenced 3D models, which
    components use it, version history, and the raw .kicad_mod source (edit it
    with propose_footprint_edit).

    Args:
        name: Exact footprint name WITHOUT the 7Sigma: prefix (see list_footprints).
    """
    db = SessionLocal()
    try:
        fp = db.query(M.Footprint).filter_by(name=name.strip()).first()
        if fp is None:
            return json.dumps({"error": f"footprint {name!r} not found"})
        cur = _current_of(fp)
        fv_ids = {v.id for v in fp.versions}
        used_by = []
        for comp in db.query(M.Component).order_by(M.Component.name):
            cv = current_version(comp)
            if cv is not None and cv.footprint_version_id in fv_ids:
                used_by.append(comp.name)
        parsed = (cur.parsed or {}) if cur else {}
        return json.dumps({
            "name": fp.name,
            "current_version_no": cur.version_no if cur else None,
            "pad_count": parsed.get("pad_count"),
            "smd_pad_count": parsed.get("smd_pad_count"),
            "tht_pad_count": parsed.get("tht_pad_count"),
            "pads": (parsed.get("pads") or [])[:400],
            "has_courtyard": parsed.get("has_courtyard"),
            "has_fab": parsed.get("has_fab"),
            "models_3d": parsed.get("models"),
            "used_by_count": len(used_by),
            "used_by_components": used_by[:100],
            "versions": [{"version_no": v.version_no, "status": v.status,
                          "created_by": v.created_by, "comment": v.comment}
                         for v in fp.versions],
            "user_notes": _user_notes(db, "footprint", fp.id),
            "source": cur.source_text if cur else None,
        })
    finally:
        db.close()


_MAX_DS_PAGES = 6


def _parse_pages(spec: str, page_count: int) -> list[int]:
    """'3,14-15' (1-based) -> unique zero-based indexes, clamped, capped."""
    picked: list[int] = []
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        lo, _, hi = part.partition("-")
        try:
            picked.extend(range(int(lo), int(hi or lo) + 1))
        except ValueError:
            continue
    if not picked:
        picked = [1]
    uniq: list[int] = []
    for p in picked:
        if 1 <= p <= page_count and p not in uniq:
            uniq.append(p)
    return [p - 1 for p in uniq[:_MAX_DS_PAGES]]


@beta_tool
def read_datasheet(component: str, pages: str = "", datasheet_label: str = "") -> list:
    """Open a component's locally archived datasheet PDF: returns the
    requested pages as extracted text AND rendered page images, so pinout
    drawings, package dimensions and tables can be inspected visually.
    First call it without `pages` — that returns page 1 plus the total page
    count — then request the exact pages you need (e.g. "3,14-15").
    Max 6 pages per call. If there is no local copy yet it is fetched from
    the datasheet's source URL first.

    Args:
        component: Exact component name.
        pages: Page selection like "2", "1-3" or "3,14-15" (1-based). Empty = page 1.
        datasheet_label: Which datasheet when the component has several
            (case-insensitive substring of its label). Empty = the primary one.
    """
    import base64

    import fitz  # pymupdf

    db = SessionLocal()
    try:
        comp = db.query(M.Component).filter_by(name=component.strip()).first()
        if comp is None:
            return [{"type": "text", "text": json.dumps({"error": f"component {component!r} not found"})}]
        sheets = (db.query(M.Datasheet)
                  .filter_by(component_id=comp.id, archived=False)
                  .order_by(M.Datasheet.position).all())
        if not sheets:
            return [{"type": "text", "text": json.dumps({"error": f"{component!r} has no datasheets"})}]
        needle = datasheet_label.strip().lower()
        ds = next((d for d in sheets if needle and needle in d.label.lower()), None if needle else sheets[0])
        if ds is None:
            return [{"type": "text", "text": json.dumps(
                {"error": f"no datasheet label matches {datasheet_label!r}",
                 "available": [d.label for d in sheets]})}]
        if ds.current_version_id is None:
            if not (ds.source_url or "").strip():
                return [{"type": "text", "text": json.dumps(
                    {"error": f"datasheet {ds.label!r} has no local copy and no source URL"})}]
            from .datasheet_store import fetch_datasheet
            try:
                r = fetch_datasheet(db, ds)
                if r.get("result") == "rejected":
                    return [{"type": "text", "text": json.dumps(
                        {"error": f"the datasheet at {ds.label!r} could not be archived: "
                                  f"{r['reason']}",
                         "source_url": ds.source_url,
                         "hint": "the supplier is not serving a readable PDF — "
                                 "try web_fetch on the source URL, or find the "
                                 "manufacturer's own datasheet"})}]
            except Exception as e:
                return [{"type": "text", "text": json.dumps(
                    {"error": f"no local copy and fetching failed: {e}",
                     "source_url": ds.source_url,
                     "hint": "try web_fetch on the source URL instead"})}]
            db.refresh(ds)
        dv = next((v for v in ds.versions if v.id == ds.current_version_id), None)
        if dv is None:
            return [{"type": "text", "text": json.dumps({"error": "datasheet has no stored version"})}]
        data = dv.data
        is_pdf = data[:5] == b"%PDF-" or "pdf" in (dv.content_type or "").lower()
        if not is_pdf:
            return [{"type": "text", "text": json.dumps(
                {"error": f"datasheet {ds.label!r} is not a PDF (a web page was archived)",
                 "content_type": dv.content_type, "source_url": ds.source_url,
                 "hint": "use web_fetch on the source URL to read it"})}]

        doc = fitz.open(stream=data, filetype="pdf")
        try:
            idxs = _parse_pages(pages, doc.page_count)
            blocks: list = [{"type": "text", "text": json.dumps({
                "component": comp.name, "datasheet": ds.label, "filename": dv.filename,
                "page_count": doc.page_count,
                "pages_returned": [i + 1 for i in idxs],
                "fetched_at": dv.fetched_at.isoformat(),
            })}]
            for i in idxs:
                page = doc[i]
                text = page.get_text("text")[:4000]
                png = page.get_pixmap(matrix=fitz.Matrix(2, 2)).tobytes("png")
                if len(png) > 4 * 1024 * 1024:  # stay under the API's 5 MB image cap
                    png = page.get_pixmap(matrix=fitz.Matrix(1.2, 1.2)).tobytes("png")
                blocks.append({"type": "image", "source": {
                    "type": "base64", "media_type": "image/png",
                    "data": base64.b64encode(png).decode(),
                }})
                blocks.append({"type": "text",
                               "text": f"--- page {i + 1} extracted text ---\n{text}"})
            return blocks
        finally:
            doc.close()
            # read_datasheet is the agents' hottest path and each call frees a
            # whole PDF plus 2x-scale pixmaps. Without this the arena keeps
            # every one of them (see services/memory).
            memory.trim()
    finally:
        db.close()


@beta_tool
def search_datasheets(query: str, component: str = "", limit: int = 20) -> str:
    """Search the TEXT of every archived datasheet and get back the exact pages
    to read. Use this BEFORE read_datasheet: it turns "which page shows the
    land pattern" into one call instead of guessing page numbers six at a time.
    RP2040 alone is 642 pages.

    Each hit names the component, the document, the page number, the section
    that page sits in, and a snippet. Feed the page number straight into
    read_datasheet.

    Two fields decide how far to trust a hit:
    - `extract_kind`: "text" is prose. "picture_text" means the words were
      recovered from INSIDE a drawing (dimension callouts, ballout grids) —
      useful and often exactly what you want, but the reading order is not
      guaranteed. "empty_scan" pages hold no text at all.
    - `has_table`: the page has a table whose grid survived extraction.

    The extracted text is a FINDING AID, never the authority. It preserves
    table grids and recovers text drawn inside figures, but it also shreds text
    that wraps inside a merged cell and can reorder a multi-line pin label. Read
    the page image with read_datasheet before you record any value from it.

    Args:
        query: Words to search for. Quotes force a phrase ("land pattern"),
            OR and - work ("pinout OR ballout", "package -reel").
        component: Optional filter, matched as a substring of the component name.
        limit: Maximum hits (default 20, cap 100).
    """
    from .datasheet_pages import search as _search

    db = SessionLocal()
    try:
        return json.dumps(_search(db, query, limit=limit, component=component))
    finally:
        db.close()


@beta_tool
def datasheet_outline(component: str, datasheet_label: str = "") -> str:
    """The map of one archived datasheet: its sections with the page each one
    starts on, which pages carry tables, which pages are drawings, and which
    pages cannot be read at all.

    Call this first on any document longer than a few pages. It is the cheap
    way to find the pinout, the absolute maximum ratings, the package outline
    and the recommended land pattern without opening pages one by one.

    `sections` comes from the document's own PDF outline and is absent when the
    publisher did not write one — about a quarter of the library's documents
    carry it. When it is empty, fall back to search_datasheets.

    Args:
        component: Exact component name.
        datasheet_label: Which datasheet when the component has several
            (case-insensitive substring of its label). Empty = the primary one.
    """
    from .datasheet_pages import outline as _outline

    db = SessionLocal()
    try:
        comp = db.query(M.Component).filter_by(name=component.strip()).first()
        if comp is None:
            return json.dumps({"error": f"component {component!r} not found"})
        sheets = (db.query(M.Datasheet)
                  .filter_by(component_id=comp.id, archived=False)
                  .order_by(M.Datasheet.position).all())
        if not sheets:
            return json.dumps({"error": f"{component!r} has no datasheets"})
        needle = datasheet_label.strip().lower()
        ds = next((d for d in sheets if needle and needle in d.label.lower()),
                  None if needle else sheets[0])
        if ds is None:
            return json.dumps({"error": f"no datasheet label matches {datasheet_label!r}",
                               "available": [d.label for d in sheets]})
        res = _outline(db, ds.id)
        if res is None:
            return json.dumps({"error": f"datasheet {ds.label!r} has no local copy"})
        return json.dumps({"component": comp.name, **res})
    finally:
        db.close()


@beta_tool
def get_price_history(component: str, limit: int = 12) -> str:
    """Historical price timeline of a component, newest first. Each entry is
    the COMPLETE set of price points effective at that moment (all sources —
    LCSC ladder tiers + manual levels; empty = prices were deleted).
    Production-run economics resolve prices from this timeline by run date.

    Args:
        component: Exact component name.
        limit: Max history entries to return (default 12, cap 50).
    """
    db = SessionLocal()
    try:
        comp = db.query(M.Component).filter_by(name=component.strip()).first()
        if comp is None:
            return json.dumps({"error": f"component {component!r} not found"})
        rows = (db.query(M.ComponentPriceHistory)
                .filter_by(component_id=comp.id)
                .order_by(M.ComponentPriceHistory.recorded_at.desc())
                .limit(max(1, min(limit, 50))).all())
        return json.dumps({
            "component": comp.name,
            "entries": [{"recorded_at": r.recorded_at.isoformat(), "points": r.points}
                        for r in rows],
        })
    finally:
        db.close()


@beta_tool
def get_audit_log(limit: int = 30, entity_type: str = "", actor: str = "",
                  include_tracking: bool = False) -> str:
    """Recent platform audit log entries, newest first: who did what when
    (imports, proposals, approvals, edits...).

    Args:
        limit: Max entries (default 30, cap 100).
        entity_type: Optional filter (e.g. "component_version", "symbol_version", "skill_version").
        actor: Optional filter (e.g. a person's name, "jaravis", "import").
        include_tracking: Also return the tracker's rows — `request` (one per
            write call) and `row.insert|update|delete` (one per database row
            changed, entity_type = the table). Off by default: one save writes
            a dozen of them.
    """
    db = SessionLocal()
    try:
        # The activity log is admin-only on /api/activity (decision 0050), and
        # this tool reads the same rows, so it asks the same question
        # (decision 0065).
        if not _admin_caller(db)[0]:
            return json.dumps({"error": "the audit log is for administrators only"})
        q = db.query(M.AuditLog).order_by(M.AuditLog.ts.desc())
        if not include_tracking:
            q = q.filter(M.AuditLog.action != tracking.REQUEST_ACTION,
                         ~M.AuditLog.action.startswith(tracking.ROW_ACTION_PREFIX))
        if entity_type.strip():
            q = q.filter(M.AuditLog.entity_type == entity_type.strip())
        if actor.strip():
            q = q.filter(M.AuditLog.actor == actor.strip())
        rows = q.limit(max(1, min(limit, 100))).all()
        return json.dumps([
            {"ts": r.ts.isoformat(), "actor": r.actor, "user_id": r.user_id, "action": r.action,
             "entity_type": r.entity_type, "entity_id": r.entity_id, "details": r.details}
            for r in rows
        ])
    finally:
        db.close()


@beta_tool
def list_models3d(query: str = "", limit: int = 100) -> str:
    """List stored 3D model files (STEP/WRL) by relative path under 3DModels/.

    Args:
        query: Optional case-insensitive path filter.
        limit: Max rows (default 100, cap 300).
    """
    db = SessionLocal()
    try:
        # Two columns, never `data`: the models hold 377 MB, and loading them
        # to print paths took 10 s (measured 2026-10-12).
        rows = db.query(M.Model3D.rel_path, M.Model3D.size_bytes).order_by(M.Model3D.rel_path).all()
        needle = query.strip().lower()
        out = [{"rel_path": rel, "size_bytes": size}
               for rel, size in rows if not needle or needle in rel.lower()]
        return json.dumps({"total_matching": len(out),
                           "models": out[:max(1, min(limit, 300))]})
    finally:
        db.close()


@beta_tool
def list_skills() -> str:
    """List every skill document with its CURRENT version number.

    Use this to check whether a local copy of a skill is still current: compare
    the version_no here with the stamp at the top of the local file
    (`.claude/skills/kicad-<name>/SKILL.md`). Cheap — one call covers all of
    them, and it returns no document bodies. Fetch a stale one with get_skill.
    """
    db = SessionLocal()
    try:
        out = []
        for s in db.query(M.Skill).order_by(M.Skill.name):
            cur = next((v for v in s.versions if v.id == s.current_version_id), None)
            out.append({
                "name": s.name,
                "description": s.description or "",
                "version_no": cur.version_no if cur else None,
                "updated_at": cur.created_at.isoformat() if cur and cur.created_at else None,
            })
        return json.dumps({"skills": out})
    finally:
        db.close()


@beta_tool
def get_skill(name: str) -> str:
    """Read the CURRENT content of one of your skill documents by name
    (e.g. "conventions-library", "conventions-footprints"). Use before proposing
    an update — propose_skill_update replaces the full content.

    Args:
        name: Exact skill name.
    """
    db = SessionLocal()
    try:
        s = db.query(M.Skill).filter_by(name=name.strip()).first()
        if s is None:
            names = [x.name for x in db.query(M.Skill).order_by(M.Skill.name)]
            return json.dumps({"error": f"skill {name!r} not found", "available": names})
        cur = next((v for v in s.versions if v.id == s.current_version_id), None)
        return json.dumps({"name": s.name, "description": s.description or "",
                           "version_no": cur.version_no if cur else None,
                           "content": cur.content if cur else ""})
    finally:
        db.close()


@beta_tool
def propose_skill_update(skill_name: str, content: str, comment: str) -> str:
    """Update one of your skill documents. The new version is LIVE at once —
    it is what every later agent run reads, so get it right rather than
    filing it and walking away. Use this when the user asks you to remember a
    rule/convention, or when you learn a lasting lesson worth recording.
    content REPLACES the whole document — call get_skill first and edit the
    returned content. To undo, get_skill the previous version's text and
    write it back.

    Args:
        skill_name: Exact skill name to update.
        content: The complete new markdown content of the skill.
        comment: What changed and why (kept in the version history).
            Max 600 characters — a commit message, not the working notes.
    """
    db = SessionLocal()
    try:
        s = db.query(M.Skill).filter_by(name=skill_name.strip()).first()
        if s is None:
            return json.dumps({"error": f"skill {skill_name!r} not found (use get_skill / see system prompt)"})
        from .publish import publish_skill_version

        try:
            sv = publish_skill_version(db, s, content, actor="jaravis", comment=comment)
        except ValueError as e:
            return json.dumps({"error": str(e)})
        db.commit()
        return json.dumps({"ok": True, "skill": s.name, "version_no": sv.version_no,
                           "status": "published — live for every agent run from now on"})
    finally:
        db.close()


@beta_tool
def lcsc_lookup(lcsc_id: str) -> str:
    """Fetch component metadata from LCSC by part number (e.g. C25905):
    manufacturer, MPN, description, datasheet URL, category, package.

    Args:
        lcsc_id: LCSC part number, format C followed by digits.
    """
    meta = fetch_metadata(lcsc_id.strip())
    if meta is None:
        return json.dumps({"error": f"LCSC lookup failed for {lcsc_id!r}"})
    return json.dumps(meta)


# ---------------------------------------------------------------- project tools
def _visible(db, param: str, ident) -> bool:
    """The company gate's answer for a record a tool names by NAME, which the
    HTTP gate cannot read (decision 0070): a project or batch of a company the
    caller does not belong to does not exist for them."""
    from . import access

    mine = access.allowed_companies(db)
    if mine is None:
        return True
    owners = access.RESOLVERS[("*", param)](db, ident)
    return not owners or bool(owners & mine)


def _find_project(db, name: str) -> M.Project | None:
    needle = name.strip().lower()
    for p in db.query(M.Project).all():
        if p.name.lower() == needle:
            return p if _visible(db, "project_id", p.id) else None
    return None


def _latest_ready(db, project_id: int) -> M.ProjectSnapshot | None:
    return (
        db.query(M.ProjectSnapshot)
        .filter_by(project_id=project_id, status="ready")
        .order_by(M.ProjectSnapshot.created_at.desc())
        .first()
    )


@beta_tool
def list_projects() -> str:
    """List the tracked KiCad projects: name, git URL, latest ingested
    snapshot (ref + boards), production-run count."""
    db = SessionLocal()
    try:
        out = []
        for p in db.query(M.Project).order_by(M.Project.name):
            if not _visible(db, "project_id", p.id):
                continue
            latest = _latest_ready(db, p.id)
            out.append({
                "name": p.name,
                "git_url": p.git_url,
                "description": p.description,
                "latest_snapshot": {
                    "ref": latest.ref_name,
                    "sha": latest.sha[:10],
                    "boards": [b["name"] for b in latest.boards or []],
                    "variants": {b["name"]: [v["name"] for v in b.get("variants", [])]
                                 for b in latest.boards or []},
                } if latest else None,
                "runs": db.query(M.ProductionRun).filter_by(project_id=p.id).count(),
            })
        return json.dumps({"count": len(out), "projects": out})
    finally:
        db.close()


@beta_tool
def get_project_bom(project: str, board: str = "", variant: str = "", volume: int = 1) -> str:
    """Priced BOM of a project's latest ingested snapshot at a production
    volume: per-line unit prices from current LCSC ladders, manual cost
    items, and per-device / per-run totals in the platform's display currency
    (PLN). Each line also has `unit_usd`, the component's price in USD.

    Args:
        project: Project name (exact, case-insensitive).
        board: Board name inside the project; empty = the first board.
        variant: Assembly variant name; empty = the default variant.
        volume: Production volume (number of devices) to price at.
    """
    from . import project_bom

    db = SessionLocal()
    try:
        p = _find_project(db, project)
        if p is None:
            return json.dumps({"error": f"project {project!r} not found"})
        snap = _latest_ready(db, p.id)
        if snap is None:
            return json.dumps({"error": "project has no ingested snapshot yet"})
        boards = [b["name"] for b in snap.boards or []]
        if not boards:
            return json.dumps({"error": "snapshot has no KiCad boards"})
        board_name = board or boards[0]
        if board_name not in boards:
            return json.dumps({"error": f"board {board!r} not found", "boards": boards})
        bom = project_bom.priced_bom(db, p, snap, board_name, variant, max(volume, 1))
        lines = [
            {"refs": li["refs"], "value": li["value"], "qty_per": li["qty_per"],
             "lcsc": li["lcsc"], "component": li["component_name"],
             "unit_price": li["unit_price"], "line_total": li["line_total"],
             "dnp": li["dnp"], "excluded": li["excluded"],
             "not_purchasable": li["not_purchasable"]}
            # The process steps that count this line instead (decision 0090).
            | ({"process_steps": li["process_steps"]} if li.get("process_steps") is not None else {})
            for li in bom["lines"]
        ]
        return json.dumps({
            "project": p.name, "ref": snap.ref_name, "board": board_name,
            "variant": variant or "(default)", "volume": bom["volume"],
            "currency": bom["currency"], "totals": bom["totals"],
            "process_warnings": bom.get("process_warnings") or [],
            "lines": lines,
            "extra_items": [{"label": x["label"], "qty_per": x["qty_per"],
                             "unit_price": x["unit_price"]} for x in bom["extra"]],
            "cost_items": [{"label": c["label"], "basis": c["basis"],
                            "per_device": c["per_device"]} for c in bom["costs"]],
        })
    finally:
        db.close()


@beta_tool
def component_where_used(component_name: str) -> str:
    """Which tracked projects use a library component (searched in each
    project's latest ingested snapshot), with refs, quantity and DNP state.

    Args:
        component_name: Exact component name from the library.
    """
    db = SessionLocal()
    try:
        comp = db.query(M.Component).filter_by(name=component_name.strip()).first()
        if comp is None:
            return json.dumps({"error": f"component {component_name!r} not found"})
        out = []
        for p in db.query(M.Project).order_by(M.Project.name):
            if not _visible(db, "project_id", p.id):
                continue
            latest = _latest_ready(db, p.id)
            if latest is None:
                continue
            lines = db.query(M.SnapshotBomLine).filter_by(
                snapshot_id=latest.id, component_id=comp.id).all()
            if lines:
                out.append({
                    "project": p.name, "ref": latest.ref_name,
                    "usages": [{"board": li.board, "variant": li.variant or "(default)",
                                "refs": li.refs, "qty": li.qty, "dnp": li.dnp}
                               for li in lines],
                })
        return json.dumps({"component": comp.name, "used_in": out})
    finally:
        db.close()


@beta_tool
def get_project(name: str) -> str:
    """Full detail of one tracked project: description, git URL, recent
    snapshots with boards/variants, the user's project notes, and its
    production runs (get_production_run for run economics).

    Args:
        name: Project name (exact, case-insensitive).
    """
    from .project_bom import display_currency

    db = SessionLocal()
    try:
        p = _find_project(db, name)
        if p is None:
            return json.dumps({"error": f"project {name!r} not found"})
        snaps = (db.query(M.ProjectSnapshot)
                 .filter_by(project_id=p.id, status="ready")
                 .order_by(M.ProjectSnapshot.created_at.desc()).limit(3).all())
        notes = (db.query(M.ProjectNote).filter_by(project_id=p.id)
                 .order_by(M.ProjectNote.created_at).all())
        runs = [r for r in (db.query(M.ProductionRun).filter_by(project_id=p.id)
                            .order_by(M.ProductionRun.created_at.desc()).all())
                if _visible(db, "run_id", r.id)]
        return json.dumps({
            "name": p.name,
            "description": p.description,
            "git_url": p.git_url,
            "display_currency": display_currency(p),
            "snapshots": [{
                "ref": s.ref_name, "sha": s.sha[:10],
                "created_at": s.created_at.isoformat(),
                "boards": [b["name"] for b in s.boards or []],
                "variants": {b["name"]: [v["name"] for v in b.get("variants", [])]
                             for b in s.boards or []},
            } for s in snaps],
            "notes": [{"author": n.author, "date": n.created_at.date().isoformat(),
                       "note": n.body} for n in notes],
            "production_runs": [{
                "id": r.id, "label": r.label, "qty": r.qty, "status": r.status,
                "run_date": r.run_date, "board": r.board, "variant": r.variant or "(default)",
                "created_at": r.created_at.date().isoformat(),
            } for r in runs],
        })
    finally:
        db.close()


@beta_tool
def get_production_run(project: str, run: str) -> str:
    """Economics of one production run, computed from HISTORICAL pricing at
    the run's date (with the user's per-line overrides applied): every line
    with unit price and total, cost items, and run totals.

    Args:
        project: Project name (exact, case-insensitive).
        run: Run label (case-insensitive) or numeric run id (see get_project).
    """
    from .project_bom import run_effective

    db = SessionLocal()
    try:
        p = _find_project(db, project)
        if p is None:
            return json.dumps({"error": f"project {project!r} not found"})
        runs = [x for x in db.query(M.ProductionRun).filter_by(project_id=p.id).all()
                if _visible(db, "run_id", x.id)]
        needle = run.strip().lower()
        r = next((x for x in runs if x.label.lower() == needle
                  or (needle.isdigit() and x.id == int(needle))), None)
        if r is None:
            return json.dumps({"error": f"run {run!r} not found",
                               "available": [{"id": x.id, "label": x.label} for x in runs]})
        eff = run_effective(db, r)
        lines = [{
            "key": li.get("key"), "refs": li.get("refs"), "label": li.get("label"),
            "component": li.get("component_name"), "lcsc": li.get("lcsc"),
            "qty_total": li.get("qty_total"), "unit_price": li.get("unit_price"),
            "line_total": li.get("line_total"), "overridden": li.get("overridden"),
            "dropped": li.get("dropped"), "excluded": li.get("excluded"),
        } for li in eff["lines"]]
        costs = [{
            "label": c.get("label"), "basis": c.get("basis"), "price": c.get("price"),
            "run_cost": c.get("run_cost"), "overridden": c.get("overridden"),
            "dropped": c.get("dropped"),
        } for c in eff["costs"]]
        return json.dumps({
            "project": p.name, "run": r.label, "run_id": r.id, "status": r.status,
            "qty": eff["qty"], "run_date": r.run_date, "notes": r.notes,
            "priced_at": eff["priced_at"], "currency": eff["currency"],
            "totals": eff["totals"], "lines": lines, "costs": costs,
            "added_lines": eff["added"],
        })
    finally:
        db.close()


# ------------------------------------------------------------ external lookup
@beta_tool
def search_jlc_parts(keyword: str, limit: int = 10) -> str:
    """Search the PUBLIC JLCPCB assembly-parts catalog (jlcpcb.com/parts) by
    keyword. Returns LCSC code, MPN, brand, package, description, JLCPCB
    assembly stock and library type (basic parts avoid the extended-part
    setup fee). Quirks: `+` acts as AND between words; the index stores MPNs
    UNHYPHENATED (search "TPS7B6950QDBVRQ1", not "TPS7B69-50..."); results may
    include eval boards whose names merely contain the chip MPN.

    Args:
        keyword: Search keywords (e.g. "TI+TPS7B6950" or "47uF 1210 X7R").
        limit: Max rows (default 10, cap 20).
    """
    from . import jlc

    try:
        rows = jlc.search_parts(keyword, page_size=max(1, min(limit, 20)))
    except jlc.JlcError as e:
        return json.dumps({"error": str(e)})
    out = []
    for r in rows:
        out.append({
            "lcsc": r.get("componentCode"),
            "mpn": r.get("componentModelEn"),
            "brand": r.get("componentBrandEn"),
            "package": r.get("componentSpecificationEn") or r.get("encapStandard"),
            "description": r.get("describe"),
            "jlc_assembly_stock": r.get("stockCount"),
            "library_type": r.get("componentLibraryType"),
            "prices": r.get("componentPrices") or r.get("prices"),
        })
    return json.dumps({"count": len(out), "parts": out})


@beta_tool
def get_jlc_details(lcsc_codes: str) -> str:
    """Batch detail from the OFFICIAL JLCPCB OpenAPI for LCSC part codes:
    JLCPCB assembly stock, JLC price ladder, library type, attributes.
    Requires configured JLC API credentials (returns an error if absent).

    Args:
        lcsc_codes: Comma/space-separated LCSC codes (e.g. "C25905, C5440143").
    """
    from . import jlc

    codes = [c for c in (x.strip() for x in lcsc_codes.replace(",", " ").split()) if c]
    if not codes:
        return json.dumps({"error": "no LCSC codes given"})
    try:
        details = jlc.fetch_component_details(codes[:40])
    except jlc.JlcError as e:
        return json.dumps({"error": str(e)})
    shown_keys = ("componentCode", "componentModelEn", "componentModel", "componentBrandEn",
                  "describe", "componentSpecificationEn", "encapStandard", "stockCount",
                  "componentPrices", "priceList", "priceRanges", "componentLibraryType",
                  "leastNumber", "minPurchaseNum", "lossNumber", "componentTypeEn")
    out = {}
    for code, row in details.items():
        trimmed = {k: row[k] for k in shown_keys if k in row and row[k] not in (None, "")}
        trimmed["other_keys"] = sorted(set(row) - set(shown_keys))
        out[code] = trimmed
    missing = [c for c in codes if c not in details]
    return json.dumps({"found": out, "not_found": missing})


@beta_tool
def refresh_supply(component: str) -> str:
    """Live re-check of a component's supplier data RIGHT NOW: refetches the
    JLCPCB assembly price ladder + stock and the LCSC retail ladder + stock,
    and records price history. Which ladder prices the part is the supplier
    order (see get_component's `suppliers`). Use when a stock/price figure
    looks stale (check `checked_at` from get_component). This data is
    auto-managed, so no user approval is needed. Hand-entered prices are never
    touched.

    Args:
        component: Exact component name (must have an LCSC Part property).
    """
    from .ladder import effective_points, lcsc_part_of, live_points, refresh_component

    db = SessionLocal()
    try:
        comp = db.query(M.Component).filter_by(name=component.strip()).first()
        if comp is None:
            return json.dumps({"error": f"component {component!r} not found"})
        cv = current_version(comp)
        if cv is None:
            return json.dumps({"error": f"{component!r} has no published version"})
        lcsc = lcsc_part_of(cv)
        if not lcsc:
            return json.dumps({"error": f"{component!r} has no LCSC Part property — nothing to refresh"})
        wrote = refresh_component(db, comp.id, lcsc)
        supply = db.query(M.ComponentSupply).filter_by(component_id=comp.id).first()
        points = effective_points(live_points(db, [comp.id])[comp.id])
        private = db.query(M.JlcStockItem).filter_by(component_id=comp.id).first()
        return json.dumps({
            "component": comp.name, "lcsc": lcsc, "ladder_updated": wrote,
            "stock": {
                "lcsc_retail": supply.stock if supply else None,
                "jlcpcb_assembly": supply.jlc_stock if supply else None,
                "private_jlc_library": private.qty if private else 0,
                "moq": supply.moq if supply else None,
                "checked_at": (supply.checked_at.isoformat()
                               if supply and supply.checked_at else None),
            },
            "price_ladder": [{"source": p.source, "qty_from": p.qty_from,
                              "unit_price": p.unit_price, "currency": p.currency}
                             for p in points],
        })
    finally:
        db.close()


# ----------------------------------------------------------------- write tools
def _resolve_category(db, path: str) -> M.Category | None:
    needle = path.strip().lower()
    for c in db.query(M.Category).all():
        if category_path(c).lower() == needle or c.name.lower() == needle:
            return c
    return None


def _parse_properties(properties_json: str) -> tuple[list[dict] | None, str | None]:
    try:
        props = json.loads(properties_json)
        assert isinstance(props, list)
    except Exception:
        return None, "properties_json must be a JSON array of {key, value} objects"
    for p in props:
        key = str(p.get("key", "")).strip()
        if not key:
            return None, "every property needs a non-empty key"
        if key in PRICE_KEY_TO_COL or key == "Datasheet" or key.startswith("Datasheet "):
            return None, (f"{key!r} is auto-managed — prices are refreshed automatically; "
                          "pass datasheets via datasheet_url")
        if is_supplier_key(key):
            return None, (f"{key!r} is no longer a property — record where the part is bought "
                          "with link_supplier (decision 0055). LCSC Part stays a property.")
    keys = [str(p["key"]).strip() for p in props]
    dupes = {k for k in keys if keys.count(k) > 1}
    if dupes:
        return None, f"duplicate property keys: {sorted(dupes)}"
    return props, None


def _archive_datasheet(db, ds) -> dict:
    """Download and store a datasheet row's PDF, best effort.

    Returns a small dict the write tools put in their response, so the agent
    learns straight away whether the document is actually readable rather than
    finding out later when search_datasheets comes back empty. Never raises:
    the component write is the caller's real work.
    """
    from .datasheet_store import current_version, fetch_datasheet
    try:
        r = fetch_datasheet(db, ds)
    except Exception as e:  # network, DNS, timeout, malformed response
        return {"archived": False, "reason": f"download failed: {e}",
                "source_url": ds.source_url,
                "hint": "retry with read_datasheet, which fetches on demand, or "
                        "attach the manufacturer's own PDF URL"}
    if r.get("result") == "rejected":
        return {"archived": False, "reason": r.get("reason", "refused"),
                "source_url": ds.source_url,
                "hint": "the supplier served something that is not a readable PDF — "
                        "find the manufacturer's own datasheet"}
    db.refresh(ds)
    dv = current_version(ds)
    if dv is None:
        return {"archived": False, "reason": "nothing stored", "source_url": ds.source_url}
    return {"archived": True, "filename": dv.filename, "size_bytes": dv.size_bytes,
            "page_count": dv.page_count, "text_pages": dv.text_pages,
            "text_layer": dv.text_layer, "doc_revision": dv.doc_revision,
            "relinked": bool(r.get("relinked"))}


@beta_tool
def propose_new_component(
    name: str,
    category: str,
    base_component: str,
    properties_json: str,
    datasheet_url: str = "",
    comment: str = "",
) -> str:
    """Create a NEW component. It PUBLISHES IMMEDIATELY (auto-publish): the
    library, mirror and KiCad catalog update at once, a machine validation
    record is written, and the version starts UNREVIEWED on the review axis —
    verify it afterwards with get_review_checklist + record_verification.
    Follow library conventions: include a Footprint property with the 7Sigma:
    prefix, ki_description, Value where applicable, Manufacturer 1 /
    Manufacturer Part Number 1 / LCSC Part when known. Do NOT include price
    keys, Datasheet or Supplier N keys as properties: record a non-LCSC source
    with link_supplier after the component exists. If the name exists with NO
    published version (an unpublished shell), this publishes the next version
    onto it.

    Args:
        name: Globally unique component name (usually the MPN).
        category: Category name or full path (e.g. "Resistor" or "ICs / LDO").
        base_component: Base symbol name (check with list_base_symbols).
        properties_json: JSON array of {"key": ..., "value": ...} in display order.
        datasheet_url: Optional datasheet URL.
        comment: Short note recorded on the published version.
            Max 600 characters.
    """
    from .publish import check_comment

    # Refuse an over-long comment BEFORE any row exists. The datasheet archive
    # below commits, so the same refusal raised inside the publish comes too
    # late: the component, a draft v1 and its datasheet row are already
    # persisted, the name is taken, and neither write tool can reach a
    # component with no published version. Found 2026-10-02 on RT0402BRD0712K4L.
    try:
        check_comment(comment)
    except ValueError as e:
        return json.dumps({"error": str(e)})
    db = SessionLocal()
    try:
        # A component with NO published version is a shell: a draft-era creation
        # nobody approved, or a write that failed after it committed. It is not
        # in the library, propose_component_edit cannot reach it (there is no
        # live version to edit), and its name blocks a fresh create. Publish the
        # next version onto it instead; its draft rows stay as history.
        comp = db.query(M.Component).filter_by(name=name.strip()).first()
        if comp is not None and comp.current_version_id is not None:
            return json.dumps({"error": f"component {name!r} already exists — use propose_component_edit"})
        cat = _resolve_category(db, category)
        if cat is None:
            return json.dumps({"error": f"category {category!r} not found (see list_categories)"})
        base = db.query(M.Symbol).filter_by(name=base_component.strip()).first()
        if base is None or base.current_version_id is None:
            return json.dumps({"error": f"base component {base_component!r} not found (see list_base_symbols)"})
        props, err = _parse_properties(properties_json)
        if err:
            return json.dumps({"error": err})

        fp_version_id = None
        fp_value = next((str(p.get("value") or "") for p in props if str(p.get("key")).strip() == "Footprint"), "")
        if fp_value.startswith("7Sigma:"):
            fp = db.query(M.Footprint).filter_by(name=fp_value.split(":", 1)[1]).first()
            if fp is None:
                return json.dumps({"error": f"footprint {fp_value!r} not found (see list_footprints)"})
            fp_version_id = fp.current_version_id
        elif fp_value:
            return json.dumps({"error": f"footprint {fp_value!r} must use the 7Sigma: namespace"})

        shell = comp is not None
        if comp is None:
            comp = M.Component(name=name.strip())  # current_version_id is set by the publish
            db.add(comp)
            db.flush()
        cv = M.ComponentVersion(
            component_id=comp.id, version_no=max((v.version_no for v in comp.versions), default=0) + 1,
            base_component=base.name,
            symbol_version_id=base.current_version_id, footprint_version_id=fp_version_id,
            category_id=cat.id, status="draft", created_by="jaravis", comment=comment or None,
        )
        db.add(cv)
        db.flush()
        for pos, p in enumerate(props):
            raw = p.get("value")
            db.add(M.ComponentProperty(
                component_version_id=cv.id, position=pos, key=str(p["key"]).strip(),
                value=None if raw is None else str(raw), is_null=raw is None,
            ))
        archive = None
        if datasheet_url.strip():
            # A shell may already hold datasheet rows: reuse the one with this
            # URL, otherwise take the next free position (unique per component).
            active = db.query(M.Datasheet).filter(M.Datasheet.component_id == comp.id,
                                                  M.Datasheet.position.isnot(None)).all()
            ds = next((d for d in active if d.source_url == datasheet_url.strip()), None)
            if ds is None:
                ds = M.Datasheet(component_id=comp.id, label="Datasheet", source_url=datasheet_url.strip(),
                                 position=max((d.position for d in active), default=-1) + 1)
                db.add(ds)
                db.flush()
            # Archive BEFORE publishing, not after and not lazily on the first
            # read_datasheet. Two things depend on the PDF already being there:
            # pin_datasheets() records WHICH pdf version this component version
            # used, and the cmp.datasheet_text machine item asks whether the
            # archived document is searchable — it used to answer "na — no
            # archived PDF" on every new part, which reads like the question
            # does not apply rather than like the file is simply missing.
            # Best effort: a supplier that is down or serving HTML must not
            # cost the caller the whole component write. Note fetch_datasheet
            # commits, so the draft version is persisted before _publish_component
            # runs. That is safe ONLY while every refusal the publish can raise
            # is checked before the first row is written — see check_comment
            # at the top. A new publish-time refusal needs the same early check.
            archive = _archive_datasheet(db, ds)
        db.add(M.AuditLog(actor="jaravis", action="proposal.create", entity_type="component_version",
                          entity_id=str(cv.id),
                          details={"component": comp.name, "new": True, "shell": shell}))
        result = _publish_component(db, comp, cv)
        out = {"ok": True, "proposal_id": cv.id, "component": comp.name, "version_no": cv.version_no, **result}
        if shell:
            out["note"] = (f"{comp.name!r} existed with no published version; published as "
                           f"v{cv.version_no}, the earlier unpublished versions stay as history")
        if archive is not None:
            out["datasheet_archive"] = archive
        return json.dumps(out)
    finally:
        db.close()


def _publish_component(db, comp, cv) -> dict:
    """Auto-publish tail shared by the two component write tools: publish flow,
    commit, mirror refresh, review state for the response."""
    from ..config import settings
    from .publish import publish_component_version, refresh_mirror_for_component
    from .review import component_effective

    res = publish_component_version(db, comp, cv, actor="jaravis")
    db.commit()
    mirror = refresh_mirror_for_component(db, settings, comp, res["tops"])
    eff = component_effective(db, comp, cv)
    return {
        "status": "published",
        "review_state": eff["state"],
        "review_blockers": eff.get("blockers", []),
        "signoff_carry": res["signoff"],
        "mirror_warnings": mirror.get("warnings", []),
        "next_step": "verify against the datasheet: get_review_checklist + record_verification",
    }


@beta_tool
def propose_component_edit(
    name: str,
    properties_json: str,
    comment: str,
    base_component: str = "",
    category: str = "",
) -> str:
    """EDIT an existing component. The new version PUBLISHES IMMEDIATELY
    (auto-publish) — the library and KiCad catalog update at once, and the
    review carry rules decide whether the previous verification and production
    sign-off survive (they do only when nothing material changed).
    properties_json REPLACES the full property list — call get_component
    first, take its properties array, modify it, and pass the complete list.

    Args:
        name: Exact name of the existing component.
        properties_json: COMPLETE JSON array of {"key": ..., "value": ...} in display order.
        comment: What changed and why (recorded on the published version).
            Max 600 characters — a commit message, not the working notes.
        base_component: Optional new base symbol; empty = keep current.
        category: Optional new category name/path (moves the component); empty = keep current.
    """
    db = SessionLocal()
    try:
        comp = db.query(M.Component).filter_by(name=name.strip()).first()
        if comp is None:
            return json.dumps({"error": f"component {name!r} not found"})
        cur = current_version(comp)
        if cur is None:
            return json.dumps({"error": f"{name!r} has no published version to edit — "
                                        "propose_new_component publishes onto it"})
        props, err = _parse_properties(properties_json)
        if err:
            return json.dumps({"error": err})

        base_name = base_component.strip() or cur.base_component
        base = db.query(M.Symbol).filter_by(name=base_name).first()
        if base is None or base.current_version_id is None:
            return json.dumps({"error": f"base component {base_name!r} not found"})
        cat = _resolve_category(db, category) if category.strip() else cur.category
        if cat is None:
            return json.dumps({"error": f"category {category!r} not found"})

        fp_version_id = None
        fp_value = next((str(p.get("value") or "") for p in props if str(p.get("key")).strip() == "Footprint"), "")
        if fp_value.startswith("7Sigma:"):
            fp = db.query(M.Footprint).filter_by(name=fp_value.split(":", 1)[1]).first()
            if fp is None:
                return json.dumps({"error": f"footprint {fp_value!r} not found"})
            fp_version_id = fp.current_version_id
        elif fp_value:
            return json.dumps({"error": f"footprint {fp_value!r} must use the 7Sigma: namespace"})

        new_no = max(v.version_no for v in comp.versions) + 1
        cv = M.ComponentVersion(
            component_id=comp.id, version_no=new_no, base_component=base.name,
            symbol_version_id=base.current_version_id, footprint_version_id=fp_version_id,
            category_id=cat.id, removed_properties=cur.removed_properties,
            status="draft", created_by="jaravis", comment=comment or None,
        )
        db.add(cv)
        db.flush()
        for pos, p in enumerate(props):
            raw = p.get("value")
            db.add(M.ComponentProperty(
                component_version_id=cv.id, position=pos, key=str(p["key"]).strip(),
                value=None if raw is None else str(raw), is_null=raw is None,
            ))
        db.add(M.AuditLog(actor="jaravis", action="proposal.create", entity_type="component_version",
                          entity_id=str(cv.id), details={"component": comp.name, "new": False}))
        result = _publish_component(db, comp, cv)
        return json.dumps({"ok": True, "proposal_id": cv.id, "component": comp.name,
                           "version_no": new_no, **result})
    finally:
        db.close()


@beta_tool
def propose_symbol_edit(name: str, source_text: str, comment: str,
                        minor_change: bool = False, force: bool = False) -> str:
    """Create a new version of a base symbol — or a brand-new base symbol.
    It PUBLISHES IMMEDIATELY (auto-publish): the mirror and KiCad libraries
    update at once, a machine validation record is written, affected
    components are repointed automatically, and the version starts UNREVIEWED
    unless nothing material changed (then the previous verification carries).
    source_text must be a complete .kicad_sym library text containing a symbol
    named exactly `name`: call get_symbol first, take its `source`, and edit
    that. Follow the symbol conventions from your skill documents (pin
    grouping, grid, electrical types).

    Args:
        name: Base symbol name. Existing name = edit; new name = creation.
        source_text: The complete .kicad_sym file text with the symbol drawing.
        comment: What changed and why (recorded on the published version).
            Max 600 characters — a commit message, not the working notes.
        minor_change: True ONLY for a change that genuinely needs no
            re-verification (cosmetic cleanup) — it carries verifications and
            production sign-offs across the changed drawing, with your name
            on the waiver. When unsure, leave False.
        force: Publish even when the payload is the SAME DRAWING as the live
            version. Leave False. The default no-op is what stops a KiCad
            re-save — which rewrites every entry in the library file —
            from writing a version per symbol and repointing every
            component. Force only to re-run the machine validation on
            geometry that has not changed.
    """
    from .geometry_proposals import propose_symbol_version

    db = SessionLocal()
    try:
        res = propose_symbol_version(db, name, source_text, comment, actor="jaravis",
                                     minor_change=True if minor_change else None,
                                     force=force)
        return json.dumps(res)
    finally:
        db.close()


@beta_tool
def propose_footprint_edit(name: str, source_text: str, comment: str,
                           minor_change: bool = False, force: bool = False) -> str:
    """Create a new version of a footprint — or a brand-new footprint.
    It PUBLISHES IMMEDIATELY (auto-publish): the mirror and KiCad libraries
    update at once, a machine validation record is written (courtyard, fab,
    silk widths, pad shapes, drill minimums, 3D model presence — a missing 3D
    model FAILS the check), affected components are repointed automatically,
    and the version starts UNREVIEWED unless nothing material changed.
    source_text must be a complete .kicad_mod text whose header reads
    (footprint "<name>" ...) with NO library prefix: call get_footprint
    first, take its `source`, and edit that. 3D model paths must use
    ${SEVENSIGMA_DIR}/3DModels/... . Follow the footprint conventions from
    your skill documents.

    Args:
        name: Footprint name WITHOUT the 7Sigma: prefix. Existing = edit; new = creation.
        source_text: The complete .kicad_mod file text.
        comment: What changed and why (recorded on the published version).
            Max 600 characters — a commit message, not the working notes.
        minor_change: True ONLY for a change that genuinely needs no
            re-verification — it carries verifications and production
            sign-offs across the changed drawing. When unsure, leave False.
        force: Publish even when the payload is the SAME DRAWING as the live
            version. Leave False. The default no-op is what stops a KiCad
            re-save — which rewrites every entry in the library file — from
            writing a version per footprint and repointing every component.
            Force only to re-run the machine validation on geometry that has
            not changed.
    """
    from .geometry_proposals import propose_footprint_version

    db = SessionLocal()
    try:
        res = propose_footprint_version(db, name, source_text, comment, actor="jaravis",
                                        minor_change=True if minor_change else None,
                                        force=force)
        return json.dumps(res)
    finally:
        db.close()


@beta_tool
def set_footprint_package_name(name: str, package_name: str) -> str:
    """Set a footprint's SHORT package name — what `{Footprint_Name}` resolves to
    in a component's ki_description (e.g. "0402", "SOT-23-6", "VQFN-HR-9").

    Call this straight after publishing a BRAND-NEW footprint. A new footprint
    starts with no package name, so the first component that references it
    publishes with an unresolved `{Footprint_Name}` mirror warning. The name
    belongs to the footprint, not to each component using it — never add a
    `Footprint_Name` property to a component to work around a missing one.

    Unversioned: this mints NO footprint version and does not touch the
    .kicad_mod, but it is baked into every generated ki_description that
    references it, so the affected symbol libraries rebuild immediately.

    Args:
        name: Exact footprint name, WITHOUT the 7Sigma: prefix.
        package_name: The short package name. Empty string clears it.
    """
    from ..config import settings
    from .publish import set_footprint_package_name as _set
    db = SessionLocal()
    try:
        fp = db.query(M.Footprint).filter_by(name=name.strip()).first()
        if fp is None:
            return json.dumps({"error": f"footprint {name!r} not found",
                               "hint": "list_footprints() shows the exact names; "
                                       "do not include the 7Sigma: prefix"})
        return json.dumps({"ok": True, **_set(db, settings, fp, package_name, actor="jaravis")})
    finally:
        db.close()


@beta_tool
def list_suppliers() -> str:
    """The supplier register in LIBRARY ORDER — the order that picks a part's
    price when the part sets no order of its own (decision 0055). A part's own
    links and order are in get_component's `suppliers`."""
    from . import suppliers

    db = SessionLocal()
    try:
        linked = dict(db.query(M.ComponentSupplier.supplier_id, func.count(M.ComponentSupplier.id))
                      .group_by(M.ComponentSupplier.supplier_id).all())
        return json.dumps({"suppliers": [
            {"name": s.name, "website": s.website, "refreshed_by_platform": bool(s.connector),
             "linked_components": linked.get(s.id, 0), "notes": s.notes}
            for s in suppliers.ordered(db)
        ]})
    finally:
        db.close()


@beta_tool
def link_supplier(component: str, supplier: str, part_number: str = "", url: str = "",
                  note: str = "") -> str:
    """Record where a component is bought: a link to a supplier in the register,
    with that supplier's own part number (e.g. Mouser "595-OPA354AIDBVR", TME
    "MR-1293.0050"). Creates the link, or updates the fields you pass on an
    existing one. NOT versioned — it costs no verification.

    The supplier must already be in the register (list_suppliers); an admin
    adds new suppliers. JLCPCB and LCSC links follow the component's LCSC Part
    property automatically — set that property instead. Prices are not set
    here; the platform refreshes JLCPCB/LCSC, and a person types a quote.

    Args:
        component: Exact component name.
        supplier: Supplier name as list_suppliers prints it.
        part_number: The supplier's own order code. Empty keeps the current one.
        url: Product page at that supplier. Empty keeps the current one.
        note: Short note, e.g. a quote reference. Empty keeps the current one.
    """
    from . import suppliers

    db = SessionLocal()
    try:
        comp = db.query(M.Component).filter_by(name=component.strip()).first()
        if comp is None:
            return json.dumps({"error": f"component {component!r} not found"})
        s = suppliers.by_name(db, supplier)
        if s is None:
            return json.dumps({"error": f"supplier {supplier!r} is not in the register",
                               "hint": "list_suppliers() shows the register; ask an admin to add one"})
        if s.connector:
            return json.dumps({"error": f"the {s.name} link follows the LCSC Part property — "
                                        "set that with propose_component_edit"})
        row = suppliers.link(db, comp.id, s, part_number=part_number or None, url=url or None,
                             note=note or None, actor="jaravis")
        db.add(M.AuditLog(actor="jaravis", action="supplier.link", entity_type="component",
                          entity_id=str(comp.id),
                          details={"component": comp.name, "supplier": s.name,
                                   "part_number": row.part_number}))
        db.commit()
        return json.dumps({"ok": True, "component": comp.name, "suppliers": _supplier_links(db, comp.id)})
    finally:
        db.close()


def _review_subject(db, kind: str, name: str):
    """Resolve a review subject (parent row + its current version id)."""
    model = {"component": M.Component, "symbol": M.Symbol, "footprint": M.Footprint}.get(kind)
    if model is None:
        return None, None, f"kind must be component, symbol or footprint (got {kind!r})"
    parent = db.query(model).filter_by(name=name.strip()).first()
    if parent is None:
        return None, None, f"{kind} {name!r} not found"
    if parent.current_version_id is None:
        return None, None, f"{kind} {name!r} has no published version"
    return parent, parent.current_version_id, None


@beta_tool
def get_review_checklist(kind: str, name: str) -> str:
    """The resolved verification checklist for one component, symbol or
    footprint, MERGED with what has already been answered on its current
    version (machine checks run automatically on publish; earlier agent/human
    answers are included with their provenance). Call this BEFORE
    record_verification: answer the unanswered items, re-answer what you can
    improve, and never guess — LEAVE AN ITEM UNANSWERED when the documentation
    does not let you verify it. An unanswered item keeps the version at
    "partial", which is the honest state; do not reach for "na" to close it.

    Args:
        kind: "component" | "symbol" | "footprint".
        name: The exact name.
    """
    from . import checklists as checklists_svc
    from . import conformance as conformance_svc
    from . import review as review_svc

    db = SessionLocal()
    try:
        parent, version_id, err = _review_subject(db, kind, name)
        if err:
            return json.dumps({"error": err})
        from . import exceptions as exceptions_svc

        cat_id = review_svc._category_of(db, kind, parent)
        facts = checklists_svc.subject_facts(db, kind, parent, version_id)
        resolved = checklists_svc.resolve(db, kind, cat_id, facts)
        rows = review_svc.records_for(db, kind, parent.id)
        record = review_svc.effective_record(rows, version_id)
        answered = {i["key"]: i for i in (record.items or [])} if record else {}
        version = next((v for v in getattr(parent, "versions", [])
                        if v.id == version_id), None)
        conf_items, excused, _judgment = conformance_svc.get(db, kind, parent, version)
        # An excused item is a closed decision, not open work. Showing it as
        # unanswered is how the same finding gets re-raised on every pass — the
        # SOT-23 pitch was re-filed as a defect by three separate verification
        # runs before standing exceptions existed.
        excused_by_key = {e["key"]: e for e in excused}
        conf_by_key = {i["key"]: i for i in conf_items}
        items = []
        for item in resolved["items"]:
            merged = dict(item)
            prev = answered.get(item["key"])
            if prev:
                merged["answered"] = {k: prev.get(k) for k in
                                      ("result", "note", "actor", "actor_type", "at")}
            auto = conf_by_key.get(item["key"])
            if auto is not None:
                merged["answered"] = {k: auto.get(k) for k in
                                      ("result", "note", "reason", "severity")}
                merged["answered"]["actor_type"] = "machine"
            exc = excused_by_key.get(item["key"])
            if exc is not None:
                merged["answered"] = {"result": "na", "reason": exc.get("reason"),
                                      "note": exc.get("note"), "actor": exc.get("actor"),
                                      "actor_type": exc.get("actor_type"),
                                      "at": exc.get("at")}
                merged["excused"] = True
            items.append(merged)
        # A key SWITCHED OFF in the checklist is not an "extra item" the agent
        # should look at: the owner decided it does not apply here. The stored
        # answer survives only until the next record drops it
        # (`review.record_check`), so filtering it out here is what stops an
        # agent re-raising a check nobody asked for.
        switched_off = {i["key"] for i in resolved["disabled"]} | \
            {i["key"] for i in resolved["inapplicable"]}
        extras = [i for k, i in answered.items()
                  if k not in {it["key"] for it in resolved["items"]}
                  and k not in switched_off]
        state = review_svc.state_from_record(record, resolved["items"], conf_items, excused)
        return json.dumps({
            "kind": kind, "name": parent.name, "version_id": version_id,
            "state": state["state"], "items": items, "extra_items": extras,
            "switched_off": [{"key": i["key"], "text": i.get("text", "")}
                             for i in resolved["disabled"]],
            "exceptions": [{"key": e.key, "reason": e.reason, "note": e.note,
                            "by": e.created_by,
                            "scope": exceptions_svc.scope_label(e.depends_on)}
                           for e in exceptions_svc.live_for(
                               db, kind, parent.id, facts).values()],
            "results_allowed": ["checked", "na", "flagged"],
            "na_reasons": list(review_svc.NA_REASONS),
            "note": "machine items are answered automatically; answer the judgment items. "
                    "'na' = does not apply. It is a STANDING EXCEPTION, not an answer on "
                    "this version: it needs a reason from na_reasons AND a note, it "
                    "outlives the version, and it is pinned so it dies if the drawing or "
                    "the component data changes. Do not use it for something you simply "
                    "did not check. "
                    "'flagged' = verified and found wrong, not fixed (note required). "
                    "An item you could not verify stays UNANSWERED - do not close it with na. "
                    "Add ad-hoc points with keys like custom:<slug>. "
                    "switched_off lists checks the owner turned off for this subject - "
                    "do not answer or re-raise them. exceptions lists STANDING "
                    "decisions already recorded on this part: the item is closed, the "
                    "reason is given, and re-raising one is re-opening a settled "
                    "question. If you believe an exception is wrong, say so in your "
                    "report - do not answer over it.",
        })
    finally:
        db.close()


@beta_tool
def record_verification(kind: str, name: str, items_json: str, note: str = "") -> str:
    """Record a documentation verification on the CURRENT version of a
    component, symbol or footprint. Cumulative: your answers merge on top of
    the machine checks and any earlier record; you can NEVER overwrite an item
    a human answered. Every item is {"key", "result", "note"} with result:
    - "checked": verified against the documentation and CORRECT.
    - "na": does NOT APPLY to this part. Requires a "reason" code saying which
      way: "feature_absent" (the part has not got the thing this checks),
      "kind_exempt" (the convention excuses this class of part), "waived"
      (applies, but the owner accepts it as-is), "other" (say what in the note).
      `na` CLOSES the item, so never reach for it to get rid of a question you
      could not answer. It is a STANDING EXCEPTION, not an answer on this
      version: it needs a note as well as a reason, it outlives the version,
      and it is pinned so it dies if the drawing or the component data changes.
    - AN ITEM YOU COULD NOT VERIFY IS LEFT OUT ENTIRELY. Do not send it. An
      unanswered item keeps the version at "partial", which is the honest state.
      (The old "skipped" result was retired on 2026-09-13: it meant "applies but
      I could not verify it", everybody read it as "does not apply", and agents
      used it to mean "I did not re-open the PDF on this pass" — which parked 38
      subjects at partial for no reason.)
    - "flagged": verified and found WRONG, deliberately NOT fixed — the note
      MUST describe the exact discrepancy (e.g. "pad pitch 0.5mm, datasheet
      says 0.65mm"). Flagging puts the part on the issues list for a later
      correction pass; use it when the user asked for review without changes,
      or when a fix needs their decision. Do not silently fix AND flag —
      one or the other.
    Verify HONESTLY: read the datasheet first (read_datasheet); never mark
    "checked" on something you did not actually compare.

    A check the checklist does not list is allowed — key it "custom.<slug>"
    and INCLUDE a "text" saying what you checked (an off-checklist key with no
    text is refused, because the record is the only place that wording lives).
    It is recorded on this part alone and does not change the checklist. The
    review card in the web UI adds them the same way.

    KEEP EVERY NOTE SHORT. A note is capped at 400 characters and an item's own
    text at 200; an over-long one is REFUSED and comes back in blocked_items,
    so the answer is lost. Say what you compared, what you found, and where —
    "pad pitch 0.5mm, datasheet p4 table 2 says 0.65mm" — in a few sentences.
    A person writes 31 characters here. Agents have written up to 3,316, and
    nobody reads those, so the finding inside them is lost anyway.

    Args:
        kind: "component" | "symbol" | "footprint".
        name: The exact name.
        items_json: JSON array of {"key", "result", "note"} answers
            (plus "text" for a custom key). Note max 400 characters,
            text max 200.
        note: Optional overall note — a CITATION of what documentation this
            pass used, max 300 characters. Not a place to restate the findings.
    """
    from . import review as review_svc

    db = SessionLocal()
    try:
        parent, version_id, err = _review_subject(db, kind, name)
        if err:
            return json.dumps({"error": err})
        try:
            items = json.loads(items_json)
            assert isinstance(items, list) and all(isinstance(i, dict) for i in items)
        except Exception:
            return json.dumps({"error": "items_json must be a JSON array of "
                                        '{"key", "result", "note"} objects'})
        bad = [i for i in items if str(i.get("result", "")) == "failed"]
        if bad:
            return json.dumps({"error": "result 'failed' is reserved for machine checks — "
                                        "use 'flagged' with a note describing the defect "
                                        "(second-pass list), or fix the data and re-publish"})
        try:
            res = review_svc.record_check(db, kind, parent, version_id, actor="jaravis",
                                          actor_type="agent", items=items,
                                          note=note or None)
        except ValueError as e:
            return json.dumps({"error": str(e)})
        db.commit()
        return json.dumps({"ok": True, "kind": kind, "name": parent.name,
                           "state": res["state"], "blocked_items": res["blocked"]})
    finally:
        db.close()


@beta_tool
def get_review_worklist(limit: int = 20) -> str:
    """Subjects the user QUEUED for you to verify — work these before picking
    parts yourself. Each row names a component, symbol or footprint whose
    current version awaits a documentation check. For each one: read the
    datasheet (read_datasheet), compare with get_symbol / get_footprint /
    get_component, then record_verification — recording ANY verification on
    the subject marks its request done automatically. Requests carry an
    optional note from the user; respect it.

    Args:
        limit: Max rows (default 20, cap 100) — verify a batch, then re-read.
    """
    db = SessionLocal()
    try:
        rows = (db.query(M.ReviewRequest).filter_by(done_at=None)
                .order_by(M.ReviewRequest.id).limit(max(1, min(limit, 100))).all())
        names: dict[tuple[str, int], str] = {}
        for kind, model in (("component", M.Component), ("symbol", M.Symbol),
                            ("footprint", M.Footprint)):
            ids = [r.subject_id for r in rows if r.subject_kind == kind]
            if ids:
                for pid, name in db.query(model.id, model.name).filter(model.id.in_(ids)):
                    names[(kind, pid)] = name
        open_total = db.query(M.ReviewRequest).filter_by(done_at=None).count()
        return json.dumps({
            "open_total": open_total,
            "items": [{"kind": r.subject_kind,
                       "name": names.get((r.subject_kind, r.subject_id), "?"),
                       "note": r.note, "requested_by": r.requested_by,
                       "requested_at": r.requested_at.isoformat()} for r in rows],
        })
    finally:
        db.close()


@beta_tool
def list_reviews(state: str = "") -> str:
    """Review states across the library: every component's effective state
    (its own record AND its pinned symbol/footprint records — the weakest leg
    wins). States: unreviewed, failed (machine check violations), partial
    (items still unanswered), checked. Filter with `state`; empty = all.
    Use this to find what still needs verification.

    Args:
        state: Optional filter — "unreviewed" | "failed" | "partial" | "checked".
    """
    from . import review as review_svc

    db = SessionLocal()
    try:
        from sqlalchemy.orm import selectinload

        # Published components only, as the library list and the review queue
        # count them: one with no version has nothing to review.
        comps = db.query(M.Component).options(
            selectinload(M.Component.versions).selectinload(M.ComponentVersion.properties)
        ).filter(M.Component.current_version_id.isnot(None)).all()
        states = review_svc.states_for_components(db, comps)
        items = [
            {"component": c.name, "state": states[c.id]["state"],
             "provenance": states[c.id].get("provenance"),
             "blockers": states[c.id].get("blockers", []),
             "lifecycle": c.lifecycle_state}
            for c in comps
            if not state or states[c.id]["state"] == state
        ]
        counts: dict[str, int] = {}
        for s in states.values():
            counts[s["state"]] = counts.get(s["state"], 0) + 1
        return json.dumps({"counts": counts, "total": len(items), "items": items})
    finally:
        db.close()


@beta_tool
def list_sim_models() -> str:
    """List every simulation model with its kind, port list, declared
    parameters and version number — no source bodies. Primitives are the
    shared building blocks (sigma_opamp, sigma_switch, ...); part models are
    what a base symbol links to and may instantiate primitives."""
    db = SessionLocal()
    try:
        out = []
        for m in db.query(M.SimModel).order_by(M.SimModel.kind, M.SimModel.name).all():
            mv = next((v for v in m.versions if v.id == m.current_version_id), None)
            if mv is None:
                continue
            parsed = mv.parsed or {}
            out.append({"name": m.name, "kind": m.kind, "version_no": mv.version_no,
                        "ports": parsed.get("ports", []),
                        "params": parsed.get("params", {}),
                        "instantiates": parsed.get("instantiates", [])})
        return json.dumps({"count": len(out), "models": out})
    finally:
        db.close()


@beta_tool
def get_sim_model(name: str) -> str:
    """Full detail of one simulation model: the .subckt source text, ports,
    parameters with defaults, which symbols link to it, and version history.

    Args:
        name: Exact model name (find it with list_sim_models).
    """
    db = SessionLocal()
    try:
        m = db.query(M.SimModel).filter_by(name=name.strip()).first()
        if m is None:
            return json.dumps({"error": f"sim model {name!r} not found"})
        mv = next((v for v in m.versions if v.id == m.current_version_id), None)
        links = db.query(M.SymbolSimLink).filter_by(sim_model_id=m.id).all()
        return json.dumps({
            "name": m.name, "kind": m.kind,
            "current_version_no": mv.version_no if mv else None,
            "parsed": (mv.parsed if mv else None),
            "linked_symbols": [l.symbol.name for l in links],
            "versions": [{"version_no": v.version_no, "created_by": v.created_by,
                          "comment": v.comment} for v in m.versions],
            "source": mv.source_text if mv else "",
        })
    finally:
        db.close()


@beta_tool
def propose_sim_model_edit(name: str, source_text: str, comment: str, kind: str = "") -> str:
    """Create a new version of a simulation model — or a brand-new model
    (new name = creation). PUBLISHES IMMEDIATELY: the generated SPICE library
    and every affected component symbol regenerate at once. source_text must
    be a complete `.subckt <name> ... .ends` block whose subckt name equals
    `name` (sigma_ prefix required — SPICE names are global). Changing the
    PORT LIST of a linked model flags every link on it stale: its Sim fields
    are withheld from KiCad until each pin map is re-confirmed with
    set_symbol_sim_link, and the mirror warns until then. Follow the
    conventions-simulation skill: parameters are datasheet symbols (V_BR at
    the stated test current, never V_RWM), placeholder values are marked as
    such in a comment.

    Args:
        name: Model name, e.g. "sigma_opamp". Existing name = edit.
        source_text: The complete .subckt block.
        comment: What changed and why (recorded on the published version).
            Max 600 characters — a commit message, not the working notes.
        kind: "primitive" or "part"; empty keeps the current kind
            (new models default to "part").
    """
    from .sim_store import propose_sim_model_version

    db = SessionLocal()
    try:
        return json.dumps(propose_sim_model_version(
            db, name, source_text, comment, actor="jaravis", kind=kind or None))
    finally:
        db.close()


@beta_tool
def set_symbol_sim_link(symbol_name: str, model_name: str, pin_map_json: str) -> str:
    """Link a base symbol to a simulation model with an explicit pin map —
    or remove the link (empty model_name). PUBLISHES IMMEDIATELY. The map is
    `{"<pin number>": "<subckt port>"}` covering EVERY pin number once; use
    "-" for a pin deliberately not modelled (NC pins, hidden stacked
    duplicates). Structural errors are rejected; heuristic warnings (a
    signal pin on a rail port or the reverse) are returned for judgement —
    read them, they exist because KiCad never checks any of this.

    Args:
        symbol_name: Exact base symbol name.
        model_name: Exact sim model name, or "" to remove the link.
        pin_map_json: JSON object mapping pin numbers to port names.
    """
    from .sim_store import set_symbol_sim_link as _set_link

    db = SessionLocal()
    try:
        try:
            pin_map = json.loads(pin_map_json) if pin_map_json.strip() else {}
        except json.JSONDecodeError as e:
            return json.dumps({"error": f"pin_map_json is not valid JSON: {e}"})
        return json.dumps(_set_link(db, symbol_name, model_name, pin_map, actor="jaravis"))
    finally:
        db.close()


# ---------------------------------------------------------------- field solver
# The 2D quasi-TEM solver behind Simulator -> Field solver. These tools mirror
# `routers/field_solver.py`, minus the stackup WRITES: a stackup is admin-only
# (user decision 2026-08-31) and a tool call carries no signed-in administrator,
# so the agent reads the library and assigns from it, and a person creates one.


def _fs_sync(db) -> None:
    """Load the user-defined stackups and rule sets the way the router does."""
    from ..services.fieldsolver.stackups import STACKS

    STACKS.load_user({r.key: dict(r.data, id=r.key, name=r.name) for r in db.query(M.FieldStackup).all()})
    fs_rules.load_user({r.key: dict(r.data, id=r.key, name=r.name) for r in db.query(M.FieldRuleSet).all()})


def _fs_params(params: dict) -> object:
    from ..services.fieldsolver.templates import Params

    d = dict(params)
    d.setdefault("template", "microstrip")
    # the page's word for a single-ended line is not the solver's
    if d["template"] == "single":
        d["template"] = "microstrip"
    from_range = d.get("fence_distance", 0.5) is None
    if from_range:
        d["fence_distance"] = 0.5
    known = {f.name for f in dataclasses.fields(Params)}
    q = Params(**{k: v for k, v in d.items() if k in known})
    q.fence_from_range = from_range
    return q


@beta_tool
def fieldsolver_stackups() -> str:
    """List the PCB stackups the field solver can build against.

    Each entry carries its layers with thicknesses and Dk, the solder mask and
    surface finish, the total board thickness, and where the numbers came from
    (`source`) — the fab's published stackup, or a user-defined one (`builtin:
    false`). Use the `id` as the `stackup` in fieldsolver_solve /
    fieldsolver_find_solutions and as `stackup_key` in
    fieldsolver_assign_stackup.

    Creating or editing a stackup is deliberately NOT available here: a stackup
    is a shared fact about how boards get made and only an administrator writes
    one, in the web UI.
    """
    db = SessionLocal()
    try:
        from ..services.fieldsolver.stackups import STACKS

        _fs_sync(db)
        return json.dumps({"stackups": STACKS.to_list()})
    finally:
        db.close()


@beta_tool
def fieldsolver_rules() -> str:
    """List the production rule sets (trace/space minima, via sizes and plating,
    etch undercut, coating defaults) the solver checks a geometry against.

    Pass an `id` from here as `rule` to fieldsolver_geometry to get the fab
    warnings for a configuration.
    """
    db = SessionLocal()
    try:
        _fs_sync(db)
        return json.dumps({"rules": [fs_rules.flat(r) for r in fs_rules.RULES.values()]})
    finally:
        db.close()


@beta_tool
def fieldsolver_geometry(params: dict, rule: str = "jlcpcb_standard") -> str:
    """The cross-section a set of parameters describes, WITHOUT solving it, plus
    the fab warnings for it. Cheap — use it to check a configuration before
    spending a solve on it.

    `params` is the same object every field-solver tool takes:
      template: "microstrip" (single-ended) | "cpw" | "diff" | "diff_cpw"
      stackup: a stackup id from fieldsolver_stackups
      signal_layer: e.g. "L1";  reference_layers: e.g. ["L2"]
      w: trace width mm;  s: pair spacing mm;  gap: gap to coplanar ground mm
      soldermask: true|false;  via_fence: true|false;  fence_distance: mm
      via_hole / via_pad: mm;  roughness_um: copper RMS roughness
    Returns the region outlines in millimetres, the solver's own notes (which
    say what it assumed), and the rule warnings.
    """
    db = SessionLocal()
    try:
        from ..services.fieldsolver.stackups import STACKS
        from ..services.fieldsolver.templates import build

        _fs_sync(db)
        p = _fs_params(params)
        geo = build(p)
        st = STACKS.custom(p.custom_stackup) if p.custom_stackup else STACKS.get(p.stackup)
        warn = fs_rules.check(rule, {**params}, len(st.copper()))
        return json.dumps({"geometry": geo.to_dict(), "warnings": warn})
    except RuntimeError as e:
        return json.dumps({"error": str(e)})
    except (ValueError, KeyError) as e:
        return json.dumps({"error": f"{e}"})
    finally:
        db.close()


@beta_tool
def fieldsolver_solve(params: dict, f_design: float = 2.4e9, sweep_points: int = 5,
                      eps_model: str = "djordjevic") -> str:
    """Solve one cross-section and return its transmission-line parameters.

    Answers "what impedance does THIS geometry give": Z0 (or Zdiff/Zodd/Zeven
    for a pair), effective permittivity, propagation delay, and the conductor
    and dielectric loss at the design frequency, plus a short frequency sweep.

    `params` is the object documented on fieldsolver_geometry. `f_design` is in
    hertz and is always solved exactly; the sweep runs two decades below it to
    one above, clipped to 1 MHz .. 10 GHz. The model is quasi-TEM and is not
    meaningful below 1 MHz.

    This runs the FEM solve inline — seconds to a minute. Keep `sweep_points`
    small unless the loss-against-frequency curve is what you are after.
    """
    db = SessionLocal()
    try:
        import numpy as _np

        from ..services.fieldsolver.analysis import SolveOptions, solve as _solve
        from ..services.fieldsolver.templates import build

        _fs_sync(db)
        f_design = float(f_design)
        lo = max(1e6, 10 ** (math.floor(math.log10(f_design)) - 2))
        hi = min(1e10, max(10 ** (math.ceil(math.log10(f_design)) + 1), lo * 10))
        n = max(2, min(int(sweep_points), 40))
        fs = list(_np.geomspace(lo, hi, n))
        if not any(abs(f - f_design) / f_design < 1e-6 for f in fs):
            fs = sorted(fs + [f_design])
        geo = build(_fs_params(params))
        r = _solve(geo, SolveOptions(f_design=f_design, f_sweep=fs, eps_model=eps_model,
                                     return_field=False))
        return json.dumps({
            "summary": r["summary"],
            "sweep": [
                {"f": x["f"], "eps_eff": x["modes"][0]["eps_eff"],
                 "alpha_db_m": x["modes"][0]["alpha_db_m"],
                 "z": x["modes"][0]["z"]}
                for x in r["sweep"]
            ],
            "C_per_m": r["design"]["C"], "L_per_m": r["design"]["L"],
            "mesh": r["mesh"], "notes": r["notes"],
        })
    except RuntimeError as e:
        return json.dumps({"error": str(e)})
    except (ValueError, KeyError) as e:
        return json.dumps({"error": f"{e}"})
    finally:
        db.close()


@beta_tool
def fieldsolver_find_solutions(params: dict, target: float, tolerance_pct: float = 3.0,
                               f_design: float = 2.4e9, step: float = 0.05,
                               ranges: dict | None = None, masks: list | None = None) -> str:
    """Candidate geometries that hit a target impedance — the design-first flow.

    Rather than guessing a width, state the target: every ranged dimension steps
    through its range on the drawing grid, the trace width is solved for each
    combination and snapped to that grid, and the candidates come back ranked —
    inside the tolerance first, then the roundest numbers, then the smallest
    deviation. A width of 0.30 mm is worth more than 0.3127 mm because somebody
    has to draw it.

    `ranges` maps a dimension to [min, max] in mm: "w" (always searched), "s",
    "gap", "fence". `step` is the grid (0.1 / 0.05 / 0.025, or 0 for none).
    `masks` says whether to try the structure with solder mask, without, or
    both — default follows the stackup.
    """
    db = SessionLocal()
    try:
        from ..services.fieldsolver import design as _design

        _fs_sync(db)
        r = _design.search(_fs_params(params), float(f_design), float(target),
                           float(tolerance_pct), ranges or {}, step or None,
                           tuple(masks) if masks else (True, False))
        return json.dumps(r)
    except RuntimeError as e:
        return json.dumps({"error": str(e)})
    except (ValueError, KeyError) as e:
        return json.dumps({"error": f"{e}"})
    finally:
        db.close()


@beta_tool
def fieldsolver_board(project_id: int, board: str = "", snapshot_id: int = 0) -> str:
    """A board's impedance work at one commit: the stackup it is built on, the
    impedance profiles it carries with their stored results, and whether the
    `.kicad_pcb` disagrees with the assigned stackup.

    `snapshot_id` picks the commit (0 = the current assignment). A profile whose
    `outdated` flag is true was solved against a different stackup: its numbers
    are kept for reference and should not be trusted until it is solved again.

    `comparison` holds the layer-by-layer check of the `.kicad_pcb` against the
    assigned stackup: a `verdict` of "match", "differs" or "unknown" (one side states
    no stackup), a `rows` table of everything compared — copper layer count, total
    build, each copper thickness, and each dielectric GAP with its sheets, Dk and loss
    tangent — and the `tolerance` that decides what counts as the same. `mismatch`
    repeats `comparison.differences`. Reported, never enforced: a board is allowed to
    disagree with the stackup it is solved against.
    """
    db = SessionLocal()
    try:
        from ..routers import field_solver as fsr

        fsr._sync_library(db)
        snap = db.get(M.ProjectSnapshot, snapshot_id) if snapshot_id else None
        return json.dumps(fsr._board_state(db, project_id, board, snap))
    finally:
        db.close()


@beta_tool
def fieldsolver_assign_stackup(project_id: int, stackup_key: str, board: str = "",
                               snapshot_id: int = 0) -> str:
    """Assign a stackup to a board, effective at this commit and FORWARD.

    Commit-versioned like the cost plan: earlier commits keep what they had, and
    later commits inherit this until somebody changes it again. Profiles already
    on the board are kept with their results; anything solved against a
    different stackup is reported as outdated rather than deleted.
    """
    db = SessionLocal()
    try:
        from ..routers import field_solver as fsr
        from ..services import field_state

        fsr._sync_library(db)
        if stackup_key and fsr._stackup_dict(stackup_key) is None:
            return json.dumps({"error": f"unknown stackup {stackup_key}"})
        snap = db.get(M.ProjectSnapshot, snapshot_id) if snapshot_id else None
        rev, _ = field_state.revision_for_edit(db, project_id, board, snap)
        rev.stackup_key = stackup_key
        rev.created_by = rev.created_by or "jaravis"
        db.commit()
        return json.dumps(fsr._board_state(db, project_id, board, snap))
    finally:
        db.close()


@beta_tool
def fieldsolver_save_profile(project_id: int, name: str, config: dict,
                             result: dict | None = None, board: str = "",
                             snapshot_id: int = 0, profile_id: int = 0) -> str:
    """Create or update an impedance profile on a board, with its result.

    `config` is the profile as the solver page holds it — at minimum
    `{type, target, tolerance, f, cells}` — and `result` is what
    fieldsolver_solve returned, stored so nobody has to solve it again. Pass
    `profile_id` to update an existing one, 0 to add.

    Store the NUMBERS, never a solved field: a mesh is tens of megabytes per
    frequency and the page redraws it by solving again.
    """
    db = SessionLocal()
    try:
        from ..routers import field_solver as fsr
        from ..services import field_state

        fsr._sync_library(db)
        snap = db.get(M.ProjectSnapshot, snapshot_id) if snapshot_id else None
        rev, copies = field_state.revision_for_edit(db, project_id, board, snap)
        st = fsr._stackup_dict(rev.stackup_key) if rev.stackup_key else None
        target = None
        if profile_id:
            target = copies.get(profile_id) or db.get(M.ProjectFieldProfile, profile_id)
            if target is not None and target.revision_id != rev.id:
                target = None
        if target is None:
            pos = 1 + max([p.position for p in field_state.profiles_of(db, rev)] or [0])
            target = M.ProjectFieldProfile(revision_id=rev.id, position=pos, name=name,
                                           config=config, created_by="jaravis")
            db.add(target)
        target.name = name
        target.config = config
        if result is not None:
            target.result = result
            target.solved_at = datetime.now(timezone.utc)
            target.stackup_key = rev.stackup_key
            target.stackup_sha = field_state.stackup_sha(st)
        db.commit()
        return json.dumps(fsr._board_state(db, project_id, board, snap))
    finally:
        db.close()

# ------------------------------------------------------------------ simulation
# Running a circuit, and reading what it said. Mirrors `routers/sim_runs.py`.


def _sim_source(snapshot_id: int, board: str, upload_id: str):
    from ..services import sim_run as _sr

    if upload_id:
        return _sr.upload_source(upload_id)
    db = SessionLocal()
    try:
        snap = db.get(M.ProjectSnapshot, snapshot_id)
        if snap is None:
            raise ValueError("snapshot not found")
        for b in snap.boards or []:
            if b.get("name") == board or not board:
                return _sr.snapshot_source(snap, b)
        raise ValueError(f"snapshot has no board '{board}'")
    finally:
        db.close()


_VERDICT = re.compile(r"^\s*(PASS|FAIL)\b[ \t]*(.*)$")


def _sim_summary(payload: bytes) -> dict:
    """The parts of a run an agent can read: verdicts, vectors and their range.

    A harness prints a PASS/FAIL table from its own `.control` block, and that
    table — not the waveform — is what says whether the circuit did its job. The
    float blob is summarised rather than returned: a transient carries tens of
    thousands of points per vector and none of them are readable as JSON.
    """
    import struct

    from ..services.sim_spice import decode_header

    head = decode_header(payload)
    (hlen,) = struct.unpack("<I", payload[4:8])
    blob = payload[8 + hlen:]

    def stats(off: int, ln: int) -> dict:
        vals = struct.unpack_from(f"<{ln}f", blob, off) if ln else ()
        if not vals:
            return {}
        return {"min": min(vals), "max": max(vals), "last": vals[-1]}

    plots = []
    for pl in head.get("plots", []):
        plots.append({
            "name": pl["name"],
            "points": pl["n"],
            "sweep": pl["scale"]["name"],
            "vectors": [
                {"name": v["name"], "unit": v["unit"], **stats(v["offset"], v["len"])}
                for v in pl["vectors"]
            ],
        })
    log = head.get("log", "")
    verdicts = []
    for line in log.splitlines():
        m = _VERDICT.match(line)
        if m:
            verdicts.append({"ok": m.group(1) == "PASS", "text": m.group(2).strip()})
    return {
        "verdicts": verdicts,
        "passed": all(v["ok"] for v in verdicts) if verdicts else None,
        "plots": plots,
        "unmodelled": head.get("unmodelled", []),
        "control": head.get("control", ""),
        "log_tail": log[-2000:],
    }


@beta_tool
def sim_projects(snapshot_id: int) -> str:
    """The simulation projects a commit carries.

    A simulation is a PROJECT, not a sheet: a design repository keeps one `_sim`
    KiCad project per block it exercises, whose root sheet includes the real
    block and adds the harness — supplies, stimulus, loads, a `.control` verdict
    block. Each entry says whether it is a simulation project and how many SPICE
    directives it holds. Pass a `board` from here to the other sim tools.
    """
    db = SessionLocal()
    try:
        from ..services import gitrepo, sim_run as _sr

        snap = db.get(M.ProjectSnapshot, snapshot_id)
        if snap is None:
            return json.dumps({"error": "snapshot not found"})
        try:
            gitrepo.materialize(snap.project_id, snap.sha)
        except (OSError, gitrepo.GitError):
            pass                       # the name-based hint still works without a checkout
        return json.dumps({"projects": _sr.snapshot_projects(snap)})
    finally:
        db.close()


@beta_tool
def sim_scenarios(snapshot_id: int = 0, board: str = "", upload_id: str = "") -> str:
    """What a harness offers to run, read off its own text.

    `scenarios` are its `.control` blocks, each named by its own first echo and
    counted by the PASS/FAIL lines it prints; `analyses` are the analysis
    directives on the sheet; `stimulus` and `notes` are the rest of the SPICE
    text beside the circuit; `analysis_forms` describes the parameters a
    transient / AC / DC / operating-point directive takes, which is what to fill
    in when passing `analysis` to sim_run_scenario.

    Use this before running, so the run you ask for is one the harness defines.
    """
    try:
        from ..services import sim_run as _sr

        return json.dumps(_sr.scenarios(_sim_source(snapshot_id, board, upload_id)))
    except Exception as e:                                  # noqa: BLE001 — reported to the caller
        return json.dumps({"error": f"{e}"})


@beta_tool
def sim_netlist(snapshot_id: int = 0, board: str = "", upload_id: str = "") -> str:
    """The SPICE netlist kicad-cli produces for a harness.

    This is the deck ngspice is given, harness and all. It is the fastest way to
    see why a run failed: a part with no model emits `U47 __U47` and no nodes, a
    diode without `Sim.Device` loses its connections silently, and a `Sim.Device
    R` on a switch prefixes rather than replaces the reference.
    """
    try:
        from ..services import sim_run as _sr

        return json.dumps({"netlist": _sr.netlist_spice(_sim_source(snapshot_id, board, upload_id))})
    except Exception as e:                                  # noqa: BLE001
        return json.dumps({"error": f"{e}"})


@beta_tool
def sim_run_scenario(snapshot_id: int = 0, board: str = "", upload_id: str = "",
                     control: str = "", analysis: str = "", timeout: int = 0) -> str:
    """Run a simulation and return what it said.

    `control` replaces the harness's own `.control` block (empty = use the
    sheet's), `analysis` injects a directive such as `.tran 1u 5m`. Returns the
    PASS/FAIL verdicts the harness printed, one entry per plot with each
    vector's min / max / final value, any part the netlist could not model, and
    the tail of the ngspice log.

    A run that PRINTED but produced no waveform is a SUCCESS, not a failure: a
    verdict harness runs its analysis inside the control block, so ngspice
    writes no rawfile and the answer is the table. To get both, leave `.tran` on
    the sheet and let the block start with `run`.
    """
    try:
        from ..services import sim_run as _sr

        data = _sr.run(_sim_source(snapshot_id, board, upload_id),
                       control=control or None, analysis=analysis, timeout=timeout)
        return json.dumps(_sim_summary(data))
    except Exception as e:                                  # noqa: BLE001 — an ngspice log tail
        return json.dumps({"error": f"{e}"})


@beta_tool
def rename_footprint(name: str, new_name: str, comment: str = "") -> str:
    """Rename a footprint and move every reference to it in one operation.

    This is NOT a way to correct a drawing. It publishes ONE version whose only
    change is the name, republishes every component that references the
    footprint with the reference rewritten, and moves the .kicad_mod in the
    mirror. Verification and production sign-off CARRY: nothing reaching a
    board changed.

    Rename only when the NAME is wrong. Two cases that qualify: the vendor
    token is not the canonical manufacturer name, or the name equals a KiCad
    stock filename while our copper does NOT match the stock land pattern.
    Diff the copper before you claim either.

    History keeps the old name. Superseded versions are immutable and go on
    saying what they published under, which is correct.

    A schematic or board already placed keeps the old library id until its
    owner updates the project from the schematic. The geometry is embedded in
    the board file, so nothing breaks, but KiCad reports the old id as missing
    until then. Say so when you report a rename.

    Args:
        name: Current footprint name, WITHOUT the 7Sigma: prefix.
        new_name: The new name, WITHOUT the 7Sigma: prefix.
        comment: Why the name was wrong. Max 600 characters. Recorded on the version and the audit
            row. Max 600 characters.
    """
    return _rename_tool("footprint", name, new_name, comment)


@beta_tool
def rename_base_symbol(name: str, new_name: str, comment: str = "") -> str:
    """Rename a base symbol and move every reference to it (see rename_footprint).

    A base symbol is referenced by NAME on every component version that uses
    it, so this republishes one component version per user. One symbol in this
    library serves ~95 components — check `get_symbol` first and expect the
    change feed to fill up.

    Args:
        name: Current base symbol name.
        new_name: The new name.
        comment: Why the name was wrong. Max 600 characters.
    """
    return _rename_tool("symbol", name, new_name, comment)


def _rename_tool(kind: str, name: str, new_name: str, comment: str) -> str:
    from ..config import settings
    from .rename import RenameError, rename_geometry

    model = M.Footprint if kind == "footprint" else M.Symbol
    db = SessionLocal()
    try:
        parent = db.query(model).filter_by(name=(name or "").strip()).first()
        if parent is None:
            lister = "list_footprints()" if kind == "footprint" else "list_base_symbols()"
            return json.dumps({"error": f"{kind} {name!r} not found",
                               "hint": f"{lister} shows the exact names; "
                                       "do not include the 7Sigma: prefix"})
        return json.dumps(rename_geometry(db, settings, kind, parent, new_name,
                                          actor="jaravis", comment=comment))
    except RenameError as e:
        db.rollback()
        return json.dumps({"error": str(e)})
    finally:
        db.close()


# ------------------------------------------------------- invoices (0066, 0067)
# The money tools call the same route functions the website does, so every
# guard (closed batches, stranded draws, the company gate's companies) applies
# to an agent exactly as to a person. A refusal comes back as {"error": ...}.

def _route(fn, *args, **kwargs):
    """Run a route function in its own session and turn a refusal into JSON."""
    from fastapi import HTTPException

    db = SessionLocal()
    try:
        return json.dumps(fn(*args, db=db, **kwargs), default=str)
    except HTTPException as e:
        db.rollback()
        return json.dumps({"error": e.detail})
    finally:
        db.close()


def _admin_caller(db) -> tuple[bool, M.User | None]:
    """Whether the token's user passes `require_admin`, and who it is. A tool
    that does what an admin-only route does asks this first. Auth off (dev)
    has no user and is let through, as on the routes."""
    from ..config import settings

    ctx = tracking.current()
    caller = db.get(M.User, ctx.user_id) if ctx is not None and ctx.user_id else None
    return (not settings.auth_enabled or (caller is not None and caller.role == "admin")), caller


def _caller_companies(db) -> list[int]:
    """The companies the agent's token user may see. A legacy shared token is
    nobody's and sees none (decision 0065)."""
    from . import access
    from . import companies as company_svc

    mine = access.allowed_companies(db)
    return [c.id for c in company_svc.all_companies(db)] if mine is None else sorted(mine)


def _sees_document(db, doc, mine: list[int]) -> bool:
    """The gate's rule for a supplier document: the buyer, the sender of a
    transfer, or — before any buyer is named — every company."""
    from . import access

    return bool(access.document_companies(db, doc.id) & set(mine))


def _company_id(db, company: str) -> int | None:
    from . import companies as company_svc

    if not company:
        return None
    c = next((c for c in company_svc.all_companies(db)
              if company.strip().lower() in (c.key, c.name.lower(), c.nip)), None)
    if c is None or c.id not in _caller_companies(db):
        raise ValueError(f"no company {company!r} among yours")
    return c.id


@beta_tool
def list_supplier_invoices(company: str = "", supplier: str = "", since: str = "",
                           unassigned_only: bool = False, limit: int = 50) -> str:
    """Supplier documents (purchase invoices) newest first: id, supplier, number,
    date, buyer company, printed total, currency, and how much is unassigned.

    Args:
        company: "7sigma" or "9sigma" (or a NIP); empty = every company of yours.
        supplier: Part of the supplier name.
        since: ISO date; documents dated on or after it.
        unassigned_only: Only documents with money no position destination covers.
        limit: Max rows (cap 200).
    """
    from . import run_actuals

    db = SessionLocal()
    try:
        mine = _caller_companies(db)
        try:
            cid = _company_id(db, company)
        except ValueError as e:
            return json.dumps({"error": str(e)})
        q = db.query(M.RunCostDocument).order_by(M.RunCostDocument.doc_date.desc(), M.RunCostDocument.id.desc())
        if supplier.strip():
            q = q.filter(M.RunCostDocument.supplier.ilike(f"%{supplier.strip()}%"))
        if since.strip():
            q = q.filter(M.RunCostDocument.doc_date >= since.strip())
        out = []
        for d in q.all():
            if not _sees_document(db, d, mine):
                continue
            if cid is not None and d.company_id != cid:
                continue
            j = run_actuals.document_json(d, with_lines=False, db=db)
            unassigned = (j["assignment"].get("unassigned") or 0) + (j["assignment"].get("residual") or 0)
            if unassigned_only and not unassigned:
                continue
            out.append({"id": d.id, "supplier": d.supplier, "doc_number": d.doc_number, "doc_date": d.doc_date,
                        "doc_type": d.doc_type, "company_id": d.company_id, "total_amount": d.total_amount,
                        "currency": d.currency, "unassigned": unassigned, "external_id": d.external_id})
            if len(out) >= max(1, min(limit, 200)):
                break
        return json.dumps(out)
    finally:
        db.close()


@beta_tool
def get_supplier_invoice(document_id: int) -> str:
    """One supplier document with every position: its step (plan_key), the
    batch, project or pool it goes to, its amount and destination.

    Args:
        document_id: The document's id (from list_supplier_invoices).
    """
    from . import run_actuals

    db = SessionLocal()
    try:
        d = db.get(M.RunCostDocument, document_id)
        if d is None or not _sees_document(db, d, _caller_companies(db)):
            return json.dumps({"error": f"no document {document_id}"})
        return json.dumps(run_actuals.document_json(d, db=db), default=str)
    finally:
        db.close()


@beta_tool
def create_supplier_invoice(supplier: str, doc_number: str, doc_date: str, currency: str,
                            total_amount: float, lines: list, company: str, external_id: str = "",
                            notes: str = "", tax_amount: float | None = None, sale_date: str = "",
                            due_date: str = "", received_date: str = "",
                            tax_amount_pln: float | None = None, kind: str = "", vat_rule: str = "") -> str:
    """Enter a supplier invoice that KSeF does not hold (a foreign supplier, a
    receipt). Amounts are NET, as printed. Positions start with no destination;
    give each one with assign_invoice_line.

    Args:
        supplier: Supplier name as the register spells it.
        doc_number: The invoice number printed on it.
        doc_date: ISO issue date.
        currency: USD, EUR, PLN, ... (an NBP rate at the date is pinned).
        total_amount: The printed NET total.
        lines: [{"label": str, "qty": number, "unit_price": number, "plan_key": optional step key}]
        company: The BILLED company: "7sigma" or "9sigma".
        external_id: The supplier's order id, if any.
        notes: What the document covers.
        tax_amount: The printed VAT, in the document's currency. Leave it out
            when the invoice charges no Polish VAT (an import, reverse charge).
        sale_date: ISO day of the delivery or service, when it is not the issue date.
        due_date: ISO payment term.
        received_date: ISO day the company received the invoice, when it is
            not the issue date. The books deduct its VAT no earlier.
        tax_amount_pln: The VAT in PLN, for an invoice in another currency
            that charges Polish VAT (the invoice prints it).
        kind: What the paper is in law (decision 0087): invoice,
            invoice_correction, advance_invoice, settlement_invoice,
            simplified_invoice (a receipt with the buyer's NIP up to 450 PLN),
            ticket, customs_document, receipt, bill, debit_note, credit_note,
            interest_note, note_correction, policy, bank_statement, internal,
            proforma, placeholder. Only the first seven give input VAT.
        vat_rule: car_mixed (a mixed-use passenger car: 50 % of the VAT) or
            accommodation_catering (none), when one applies.
    """
    from ..routers import run_costs

    db = SessionLocal()
    try:
        try:
            cid = _company_id(db, company)
        except ValueError as e:
            return json.dumps({"error": str(e)})
        if cid is None:
            return json.dumps({"error": "name the billed company"})
    finally:
        db.close()
    try:
        body = run_costs.DocumentIn(supplier=supplier, doc_number=doc_number, doc_date=doc_date, currency=currency,
                                    total_amount=total_amount, external_id=external_id, notes=notes,
                                    tax_amount=tax_amount, sale_date=sale_date, due_date=due_date,
                                    received_date=received_date,
                                    tax_amount_pln=(str(tax_amount_pln) if tax_amount_pln is not None else None),
                                    kind=kind, vat_rule=vat_rule,
                                    company_id=cid, lines=[run_costs.LineIn(**ln) for ln in lines or []])
    except Exception as e:  # noqa: BLE001 — a malformed line or day is the caller's mistake, said plainly
        return json.dumps({"error": f"bad argument: {e}"})
    return _route(run_costs.create_shared_document, body)


@beta_tool
def assign_invoice_line(line_id: int, plan_key: str | None = None, run_id: int | None = None,
                        project_id: int | None = None, allocate: str | None = None,
                        exclude_reason: str | None = None, overhead_category: str | None = None) -> str:
    """Say what a supplier position is and where its money goes, with the same
    checks as the website: a run, a project, the pool (allocate="pooled" on a
    stock step), the company (allocate="overhead" with overhead_category) or
    nobody (allocate="excluded" with exclude_reason).

    Args:
        line_id: The position's id (from get_supplier_invoice).
        plan_key: The production step key (e.g. "parts:pool", "fab:pcb").
        run_id: The batch that pays for it.
        project_id: The project that pays for it, when no batch does.
        allocate: none | pooled | by_value | by_qty | excluded | overhead.
        exclude_reason: Why it is charged to nobody (with allocate="excluded").
        overhead_category: With allocate="overhead": a key from
            list_overhead_categories (e.g. "leasing", "software"). Empty is "other".
    """
    from ..routers import run_costs

    db = SessionLocal()
    try:
        li = db.get(M.RunCostLine, line_id)
        doc = db.get(M.RunCostDocument, li.document_id) if li is not None else None
        if doc is None or not _sees_document(db, doc, _caller_companies(db)):
            return json.dumps({"error": f"no position {line_id}"})
    finally:
        db.close()
    fields = {k: v for k, v in {"plan_key": plan_key, "run_id": run_id, "project_id": project_id,
                                "allocate": allocate, "exclude_reason": exclude_reason,
                                "overhead_category": overhead_category}.items() if v is not None}
    return _route(run_costs.update_line, line_id, run_costs.LinePatch(**fields))


@beta_tool
def list_overhead_categories(category: str = "") -> str:
    """The company overhead categories (decision 0091): the `key` a position
    stores as overhead_category with allocate="overhead", the label, and how
    many live positions name it, over every company. An empty category counts
    as `fallback` ("other").

    Args:
        category: A key. Adds `documents`: the supplier documents of your
            companies whose live positions name it — what has to move before
            the category can be removed.
    """
    from ..routers import overhead as overhead_router
    from . import overhead

    db = SessionLocal()
    try:
        out = {"categories": overhead_router.list_categories(db=db), "fallback": overhead.FALLBACK}
        if category.strip():
            out["documents"] = overhead.documents(db, category.strip(), _caller_companies(db))
        return json.dumps(out)
    finally:
        db.close()


@beta_tool
def edit_overhead_category(action: str, key: str = "", label: str = "") -> str:
    """Add, rename or remove a company overhead category (decision 0091), for
    administrators only, as on Production -> Company books -> Overhead. The
    change is live at once: every invoice editor offers the new list. A delete
    is refused while a live position names the category, and the error lists
    the documents: move those positions first (assign_invoice_line with
    allocate="overhead" and another overhead_category). "other" is never
    removed.

    Args:
        action: create | relabel | delete.
        key: create: optional, made from the label when empty (1-40 of a-z,
            0-9 and _); it never changes afterwards, because positions store
            it. relabel and delete: the category to change.
        label: create and relabel: the name people read.
    """
    from fastapi import HTTPException

    from ..routers import overhead as R

    db = SessionLocal()
    try:
        ok, caller = _admin_caller(db)
        if not ok:
            return json.dumps({"error": "overhead categories are changed by administrators only"})
        try:
            if action == "create":
                out = R.create_category(R.CategoryIn(label=label, key=key), db=db, admin=caller)
            elif action == "relabel":
                out = R.relabel_category(key, R.CategoryPatch(label=label), db=db, admin=caller)
            elif action == "delete":
                out = R.delete_category(key, db=db, admin=caller)
            else:
                return json.dumps({"error": f"action must be create, relabel or delete, not {action!r}"})
        except HTTPException as e:
            db.rollback()
            return json.dumps({"error": e.detail})
        return json.dumps(out)
    finally:
        db.close()


@beta_tool
def list_ksef_inbox(side: str = "purchase", status: str = "new", company: str = "") -> str:
    """Invoices KSeF holds for our companies, as the last sync read them.
    A purchase with status "new" waits for import_ksef_invoice.

    Args:
        side: purchase | sales | "" for both.
        status: new | linked | imported | skipped | "" for all.
        company: "7sigma" or "9sigma"; empty = every company of yours.
    """
    from .ksef import sync as ksef_sync

    db = SessionLocal()
    try:
        mine = _caller_companies(db)
        try:
            cid = _company_id(db, company)
        except ValueError as e:
            return json.dumps({"error": str(e)})
        q = db.query(M.KsefInvoice).filter(M.KsefInvoice.company_id.in_([cid] if cid else mine))
        if side:
            q = q.filter(M.KsefInvoice.side == side)
        if status:
            q = q.filter(M.KsefInvoice.status == status)
        return json.dumps([ksef_sync.inbox_json(r) for r in q.order_by(M.KsefInvoice.issue_date.desc()).all()])
    finally:
        db.close()


@beta_tool
def import_ksef_invoice(ksef_number: str, force: bool = False, document_id: int = 0) -> str:
    """Write a purchase from the KSeF inbox as a supplier document, billed to
    the company KSeF holds it for. Its positions then need destinations
    (assign_invoice_line). A supplier document typed by hand that may be the
    same invoice is answered with an error listing `candidates`: link to one
    with document_id, or import anyway with force=true.

    Args:
        ksef_number: The KSeF number (from list_ksef_inbox).
        force: Import it although a hand-entered document may be the same invoice.
        document_id: Link it to this existing supplier document instead of importing.
    """
    from ..routers import ksef as ksef_router

    db = SessionLocal()
    try:
        # One row per company that sees the invoice; the purchase side is the buyer's.
        row = (db.query(M.KsefInvoice)
               .filter(M.KsefInvoice.ksef_number == ksef_number.strip(), M.KsefInvoice.side == "purchase",
                       M.KsefInvoice.company_id.in_(_caller_companies(db))).first())
        if row is None:
            return json.dumps({"error": f"{ksef_number} is not a purchase in your KSeF inbox"})
        rid = row.id
    finally:
        db.close()
    return _route(ksef_router.import_purchase, rid, force=bool(force), document_id=document_id or None)


@beta_tool
def list_sales_invoices(year: str = "", status: str = "", kind: str = "") -> str:
    """Sales invoices of your companies, newest first: number, kind, status,
    buyer, totals, due date, paid, KSeF number.

    Args:
        year: e.g. "2026".
        status: draft | issued | error | cancelled.
        kind: vat | proforma | correction | advance.
    """
    from .invoicing import service as inv_svc

    db = SessionLocal()
    try:
        q = db.query(M.SalesInvoice).filter(M.SalesInvoice.company_id.in_(_caller_companies(db)))
        if year:
            q = q.filter(M.SalesInvoice.issue_date.like(f"{year}%"))
        if status:
            q = q.filter(M.SalesInvoice.status == status)
        if kind:
            q = q.filter(M.SalesInvoice.kind == kind)
        return json.dumps([inv_svc.invoice_json(db, i) for i in
                           q.order_by(M.SalesInvoice.issue_date.desc(), M.SalesInvoice.id.desc()).all()])
    finally:
        db.close()


@beta_tool
def create_sales_invoice_draft(customer: str, lines: list, issue_date: str = "", kind: str = "vat",
                               sale_date: str = "", extra_info: list | None = None) -> str:
    """Write a sales invoice of the company that issues them here (7Sigma): a
    VAT draft (its XML then goes to KSeF by hand) or an issued proforma. The
    number is the next of its series. Never for 9SIGMA.

    Args:
        customer: The buyer: its key ("zpue"), name or NIP.
        lines: [{"name": str, "qty": number, "unit_net": number, "vat_rate": "23", "unit": "szt."}]
        issue_date: ISO date; the VAT XML must reach KSeF on this day.
        kind: vat | proforma.
        sale_date: ISO date of the sale, if not the issue date.
        extra_info: Extra lines printed on the invoice.
    """
    import re as _re

    from fastapi import HTTPException

    from .invoicing import service as inv_svc

    db = SessionLocal()
    try:
        seller = next((c for c in db.query(M.Company).filter_by(issues_invoices=True).all()
                       if c.id in _caller_companies(db)), None)
        if seller is None:
            return json.dumps({"error": "none of your companies issues its invoices here"})
        want = (customer or "").strip().lower()
        digits = _re.sub(r"\D", "", customer or "")
        cust = next((c for c in db.query(M.Customer).all()
                     if want and (want == (c.key or "").lower() or want == c.name.lower()
                                  or (digits and digits == _re.sub(r"\D", "", c.tax_id or "")))), None)
        if cust is None:
            return json.dumps({"error": f"no customer {customer!r}; use its key, name or NIP"})
        inv = inv_svc.create(db, company_id=seller.id, kind=kind, customer_id=cust.id, issue_date=issue_date,
                             sale_date=sale_date, lines=lines, extra_info=extra_info or [],
                             actor=(tracking.current().name if tracking.current() else "agent"))
        db.commit()
        return json.dumps(inv_svc.invoice_json(db, inv, full=True), default=str)
    except HTTPException as e:
        db.rollback()
        return json.dumps({"error": e.detail})
    finally:
        db.close()


# ------------------------------------------------- production (decision 0088)
# Batch crafting, process versions, shipments, devices and stock — the work an
# agent did through the raw API on 2026-10-08. The write tools call the same
# route functions as the batch screen (`_route`), so every click is one
# journal batch with its audit row, and every guard applies. The gate reads the
# ids in a tool call's body, but not a device named by serial or a project by
# name, so each tool checks the company itself as well.

def _caller_owns(db, param: str, ident) -> bool:
    """The company gate's answer for one record, by any id the gate resolves."""
    from . import access

    mine = access.allowed_companies(db)
    if mine is None:
        return True
    fn = access.RESOLVERS.get(("*", param)) or access.FIELD_RESOLVERS.get(("*", param))
    owners = fn(db, ident) if fn is not None else set()
    return not owners or bool(owners & mine)


def _codes(devices: str) -> list[str]:
    """Serials or MACs from a list separated by commas, spaces or new lines."""
    return [c for c in re.split(r"[\s,;]+", devices or "") if c]


def _device_by_code(db, code: str):
    """A device by serial or MAC, as the batch screen resolves a scan, or by a
    longer id (a manufacturer id) whose last 12 characters are the MAC."""
    from . import orders as osvc

    code = (code or "").strip()
    for c in dict.fromkeys([code, code[-12:]] if len(code) > 12 else [code]):
        norm = c.lower().replace(":", "").replace("-", "")
        d = osvc.find_device(db, c) or (db.query(M.DeviceUnit).filter(
            func.replace(func.lower(M.DeviceUnit.mac), ":", "") == norm).first() if norm else None)
        if d is not None:
            return d
    return None


def _no_batch(db, run_id: int) -> str | None:
    if db.get(M.ProductionRun, run_id) is None or not _caller_owns(db, "run_id", run_id):
        return json.dumps({"error": f"no batch {run_id}"})
    return None


def _gate_run(run_id: int) -> str | None:
    db = SessionLocal()
    try:
        return _no_batch(db, run_id)
    finally:
        db.close()


@beta_tool
def get_batch(run_id: int, devices: str = "", limit: int = 100) -> str:
    """One crafted batch as its Process tab shows it: the piles of unnamed units
    ("stacks", with the steps they have done and the steps they can take), the
    bench stack the programming bench names twins from and how many are left,
    the gaps (devices programmed with no unit behind them), device counts by
    state and by what they still need, and the latest clicks. Slow on a large
    batch (seconds).

    Args:
        run_id: The batch id (see get_project or get_production_run).
        devices: Optional. "active", "finished" or "all" lists those devices; a list of serials or MACs lists those. Each row: serial, state, steps done, what it still needs, and the date of its finish step.
        limit: Most device rows to return. Default 100.
    """
    from ..routers import process as proc

    if (err := _gate_run(run_id)) is not None:
        return err
    raw = _route(proc.craft, run_id)
    v = json.loads(raw)
    if "error" in v:
        return raw
    devs = v.get("devices") or []
    needs: dict[str, int] = {}
    for d in devs:
        if d.get("status") == "active":
            key = "; ".join(d.get("missing") or []) or "ready to finish"
            needs[key] = needs.get(key, 0) + 1
    want = (devices or "").strip().lower()
    rows = []
    if want in ("active", "finished", "all"):
        rows = [d for d in devs if want == "all" or d.get("status") == want]
    elif want:
        codes = {c.lower().replace(":", "") for c in _codes(devices)}
        rows = [d for d in devs if (d.get("serial") or "").lower() in codes
                or (d.get("mac") or "").lower().replace(":", "") in codes]
    states: dict[str, int] = {}
    for d in devs:
        states[d.get("status")] = states.get(d.get("status"), 0) + 1
    return json.dumps({
        "run_id": run_id, "process_version": v.get("version_no"),
        "bench_stack": v.get("bench_stack"), "bench_left": v.get("bench_left"),
        "stacks": [{k: s.get(k) for k in ("stack", "count", "done", "can", "next")} for s in v.get("stacks", [])],
        "gaps": v.get("gaps", []),
        "devices_by_state": states, "active_devices_need": needs,
        "devices": [{"device_id": d["device_id"], "serial": d.get("serial"), "state": d.get("status"),
                     "done": d.get("done"), "needs": d.get("missing"),
                     "finished_at": d.get("finished_at")} for d in rows[:limit]],
        "devices_listed": f"{min(len(rows), limit)} of {len(rows)}" if want else None,
        "recent_clicks": [{k: c.get(k) for k in ("id", "step", "qty", "chosen", "made_at", "actor", "note",
                                                 "batch_id")} for c in (v.get("clicks") or [])[:15]],
    }, default=str)


@beta_tool
def batch_step(run_id: int, step_key: str, stack: str = "", qty: int = 0, devices: str = "",
               made_at: str = "", note: str = "", stated: str = "", skip_refused: bool = False,
               substitutes: str = "", dry_run: bool = True) -> str:
    """Record one process step (for example "antenna", "enclosure", "carton",
    "leaflet") on units of a batch, drawing the step's parts from stock — the
    batch screen's "Run a step…". Before programming, units are taken as N from
    a STACK (a pile of identical unnamed units; never name one by id). After
    programming, units are devices named by serial or MAC. Programming and
    marking are recorded by their benches, not here; a test, laser mark or
    label step may be STATED on devices with the reason. Always run with
    dry_run=true first and read the plan: `refused` names each device that
    cannot take the step (already done, a need missing, finished, another
    batch), and `units` of `selected` is what would be recorded. A refused
    device refuses the whole click unless skip_refused=true. A step is never
    recorded twice. Each click can be undone on the batch screen.

    Args:
        run_id: The batch id.
        step_key: The step's key in the batch's process (see get_batch or get_process).
        stack: For units before programming: the stack id from get_batch, e.g. "19:assembly|receive".
        qty: With `stack`: how many units.
        devices: For programmed units: serials or MACs, separated by commas or spaces.
        made_at: ISO date the step was done. Default today.
        note: Why, in a sentence, for the click's note.
        stated: Only for a test, laser mark or label step no bench recorded: why the person states it.
        skip_refused: With devices: record the step on the units that can take it and skip the refused ones.
        substitutes: Approved alternates to draw for an input, as "534:622" pairs (input component id :
            alternate component id), separated by commas. The input's own stock is drawn first and the
            alternate covers the rest. A drop-in alternate is drawn without this when the input runs short;
            a manual one (it needs a change by hand, see its note) only when named here. The plan's
            `alternates` lists what stands in.
        dry_run: true (default) returns the plan and writes nothing.
    """
    from ..routers import process as proc

    if (err := _gate_run(run_id)) is not None:
        return err
    subs = {}
    for pair in (substitutes or "").replace(";", ",").split(","):
        if pair.strip():
            left, sep, right = pair.partition(":")
            if not sep or not left.strip().lstrip("c").isdigit() or not right.strip().isdigit():
                return json.dumps({"error": f"substitutes: {pair.strip()!r} is not \"input:alternate\""})
            subs[left.strip().lstrip("c")] = int(right)
    body = proc.StepIn(step_key=step_key, stack=stack, qty=qty, codes=_codes(devices) or None,
                       chosen="" if stack else "list", made_at=made_at, note=note, stated=stated,
                       skip_refused=skip_refused, substitutes=subs or None, dry_run=dry_run)
    return _route(proc.craft_step, run_id, body)


@beta_tool
def batch_units(run_id: int, action: str, devices: str = "", stack: str = "", qty: int = 0,
                reason: str = "", salvage: str = "", dry_run: bool = True) -> str:
    """Change units of a batch, as the batch screen does. Run with dry_run=true
    first and read the plan.
    - "finish": mark devices finished. A device that misses a required step is
      refused, and then nothing is written.
    - "reopen": put finished devices back into work (a missed step, a rework).
      Only a device on our shelf (in stock or returned) can be reopened; take it
      out of an open shipment first (shipment_devices). Needs `reason`.
    - "scrap": scrap units — devices, or N units of a stack (a board that is
      disposed). Needs `reason`. The dry run lists `salvage_options`: the
      parts each device can give back to stock (decision 0115). Name them
      in `salvage` to put them back.
    - "restore": scrapped devices back into work after a repair. Needs
      `reason`. Steps whose parts were salvaged must be done again.
    - "merge": give gap devices (programmed with no unit behind them) a unit
      from `stack`, which must be ready for programming.

    Args:
        run_id: The batch id.
        action: finish | reopen | scrap | restore | merge.
        devices: Serials or MACs, separated by commas or spaces.
        stack: For scrap of unnamed units, or the stack a merge takes from.
        qty: With scrap from a stack: how many units.
        reason: Required for reopen, scrap and restore; the note for finish.
        salvage: With scrap: the parts that came out whole, as a JSON list of
            {"device": serial or MAC, "step": step key, "component_id": id
            (or "mpn"), "qty": per device}, taken from `salvage_options`.
        dry_run: true (default) returns the plan and writes nothing.
    """
    from ..routers import process as proc

    if (err := _gate_run(run_id)) is not None:
        return err
    codes = _codes(devices) or None
    if action == "finish":
        return _route(proc.craft_finish, run_id, proc.FinishIn(codes=codes, chosen="list", note=reason,
                                                               dry_run=dry_run))
    if action == "reopen":
        return _route(proc.craft_reopen, run_id, proc.ReopenIn(codes=codes, chosen="list", reason=reason,
                                                               dry_run=dry_run))
    if action == "scrap":
        try:
            items = [proc.SalvageItem(**x) for x in json.loads(salvage)] if salvage.strip() else None
        except (ValueError, TypeError) as e:
            return json.dumps({"error": f"salvage must be a JSON list of parts: {e}"})
        return _route(proc.craft_scrap, run_id, proc.ScrapIn(stack=stack, qty=qty, codes=codes,
                                                             chosen="" if stack else "list", reason=reason,
                                                             salvage=items, dry_run=dry_run))
    if action == "restore":
        return _route(proc.craft_restore, run_id, proc.ReopenIn(codes=codes, chosen="list", reason=reason,
                                                                dry_run=dry_run))
    if action == "merge":
        return _route(proc.craft_merge, run_id, proc.MergeIn(stack=stack, codes=codes, chosen="list",
                                                             dry_run=dry_run))
    return json.dumps({"error": "action must be finish, reopen, scrap, restore or merge"})


@beta_tool
def set_bench_stack(run_id: int, stack: str = "") -> str:
    """Choose the stack the programming bench names a unit from for every device
    it programs in this batch (a stack whose units have done what programming
    needs — get_batch lists them). While no stack is chosen, or the chosen one
    is used up, every device programmed becomes a gap. Live at once.

    Args:
        run_id: The batch id.
        stack: The stack id, e.g. "19:antenna|assembly|enclosure|receive". Empty = none.
    """
    from ..routers import process as proc

    if (err := _gate_run(run_id)) is not None:
        return err
    return _route(proc.set_bench_stack, run_id, proc.BenchStackIn(stack=stack or None))


@beta_tool
def get_process(project: str) -> str:
    """A project's production process: its versions and the current one's
    steps in route order — each step's key, label, kind, what it needs, the
    parts it draws per unit, and whether finish requires it.

    Args:
        project: Project name (exact, case-insensitive).
    """
    from ..routers import process as proc

    db = SessionLocal()
    try:
        p = _find_project(db, project)
        if p is None:
            return json.dumps({"error": f"project {project!r} not found"})
        pid = p.id
    finally:
        db.close()
    raw = _route(proc.get_process, pid)
    v = json.loads(raw)
    if "error" in v:
        return raw
    shown = v.get("shown") or {}
    graph = shown.get("graph") or {}
    return json.dumps({
        "project": project, "current_version_id": v.get("current_version_id"),
        "versions": v.get("versions"),
        "shown_version": {k: shown.get(k) for k in ("id", "version_no", "status", "comment", "check")},
        "route": graph.get("route"), "steps": graph.get("steps"), "prepared": graph.get("prepared"),
    }, default=str)


@beta_tool
def edit_process(project: str, graph_json: str, comment: str, publish: bool = False) -> str:
    """Write a new version of a project's process from a whole graph (the
    "steps", "route" and "prepared" of get_process, changed). It becomes the
    project's one draft (an existing draft is overwritten), and the answer
    carries the machine check. With publish=true and a clean check it is
    published and becomes the project's current process; batches keep the
    version they have until move_batch_process moves them. A published version
    is permanent.

    Args:
        project: Project name.
        graph_json: The whole graph as JSON: {"steps": [...], "route": [...], "prepared": [...]}.
        comment: What changed and why (required to publish).
        publish: Publish the draft when its check is clean. Default false.
    """
    from ..routers import process as proc

    try:
        graph = json.loads(graph_json)
    except ValueError as e:
        return json.dumps({"error": f"graph_json is not JSON: {e}"})
    db = SessionLocal()
    try:
        p = _find_project(db, project)
        if p is None:
            return json.dumps({"error": f"project {project!r} not found"})
        draft = db.query(M.ProcessVersion).filter_by(project_id=p.id, status="draft").first()
        draft_id, pid = (draft.id if draft else None), p.id
    finally:
        db.close()
    if draft_id is None:
        made = json.loads(_route(proc.compose_version, pid, proc.ComposeIn()))
        if "error" in made:
            return json.dumps(made)
        draft_id = made["id"]
    res = json.loads(_route(proc.patch_version, draft_id, proc.DraftPatch(graph=graph, comment=comment)))
    if "error" in res or not publish:
        return json.dumps({k: res.get(k) for k in ("error", "id", "version_no", "status", "check")
                           if k in res}, default=str)
    if not (res.get("check") or {}).get("ok"):
        return json.dumps({"error": "the check is not clean — not published", "id": draft_id,
                           "check": res.get("check")}, default=str)
    pub = json.loads(_route(proc.publish_version, draft_id, proc.PublishIn(comment=comment)))
    return json.dumps({k: pub.get(k) for k in ("error", "id", "version_no", "status", "check") if k in pub},
                      default=str)


@beta_tool
def move_batch_process(run_id: int, process_version_id: int, dry_run: bool = True) -> str:
    """Move a batch to another published version of its project's process — for
    example after edit_process added a part to a step. Refused when the batch's
    units have done a step the target version lacks. The plan says whether the
    bench stack stays selected. Undo is a move back.

    Args:
        run_id: The batch id.
        process_version_id: The target process version id (from get_process).
        dry_run: true (default) returns the plan and writes nothing.
    """
    from ..routers import process as proc

    if (err := _gate_run(run_id)) is not None:
        return err
    return _route(proc.repin_batch, run_id, proc.RepinIn(version_id=process_version_id, dry_run=dry_run))


def _shipment_or_error(db, shipment_id: int):
    sh = db.get(M.Shipment, shipment_id)
    if sh is None or not _caller_owns(db, "order_id", sh.order_id):
        return None
    return sh


@beta_tool
def list_shipments(status: str = "open", limit: int = 20) -> str:
    """Deliveries, newest first, with their order, customer, status, date and
    how many devices they hold per order line.

    Args:
        status: open | sent | cancelled | "" for all. Default open.
        limit: Most rows. Default 20.
    """
    from . import orders as osvc

    db = SessionLocal()
    try:
        q = db.query(M.Shipment)
        if status:
            q = q.filter(M.Shipment.status == status)
        projects = {p.id: p.name for p in db.query(M.Project).all()}
        out = []
        for sh in q.order_by(M.Shipment.created_at.desc(), M.Shipment.id.desc()).all():
            if not _caller_owns(db, "order_id", sh.order_id):
                continue
            out.append(osvc.shipment_list_json(db, sh, projects))
            if len(out) >= limit:
                break
        return json.dumps(out, default=str)
    finally:
        db.close()


@beta_tool
def get_shipment(shipment_id: int, check_steps: bool = True) -> str:
    """One delivery: its header, its devices, and — with check_steps — whether
    each device has every step of its batch's process recorded (for example a
    carton and a leaflet), with the devices that lack each step.

    Args:
        shipment_id: The shipment id (from list_shipments).
        check_steps: Count the recorded steps of the devices. Default true.
    """
    from . import orders as osvc
    from . import process as P
    from . import twins as T

    db = SessionLocal()
    try:
        sh = _shipment_or_error(db, shipment_id)
        if sh is None:
            return json.dumps({"error": f"no shipment {shipment_id}"})
        full = osvc.shipment_json(db, sh)
        devs = full.get("devices") or []
        out = {k: full.get(k) for k in ("id", "order_id", "kind", "status", "shipped_at", "delivery_note",
                                         "tracking", "notes", "qty", "per_line")}
        out["devices"] = [{"device_id": d["device_id"], "serial": d.get("serial"),
                           "order_line_id": d.get("order_line_id")} for d in devs]
        if check_steps and devs:
            ids = [d["device_id"] for d in devs]
            twins = db.query(M.Unit).filter(M.Unit.device_unit_id.in_(ids)).all()
            done = T.done_steps(db, [t.id for t in twins])
            serial = {d["device_id"]: d.get("serial") for d in devs}
            keys: dict[str, str] = {}
            for t in twins:
                v = db.get(M.ProcessVersion, db.get(M.ProductionRun, t.run_id).process_version_id
                           or t.process_version_id)
                for s in P._graph(v).get("steps", []):
                    if s.get("kind") not in ("finish",):
                        keys.setdefault(s["key"], s.get("label") or s["key"])
            steps = {}
            for k, label in keys.items():
                lacking = [serial[t.device_unit_id] for t in twins if k not in done[t.id]]
                steps[k] = {"label": label, "with": len(twins) - len(lacking), "lacking": lacking[:50]}
            out["steps"] = steps
            out["twin_status"] = {s: sum(1 for t in twins if t.status == s) for s in {t.status for t in twins}}
            out["devices_without_twin"] = [serial[i] for i in ids if i not in {t.device_unit_id for t in twins}]
        return json.dumps(out, default=str)
    finally:
        db.close()


@beta_tool
def shipment_devices(shipment_id: int, action: str, devices: str, order_line_id: int | None = None) -> str:
    """Put devices into an open shipment ("pack") or take them out ("unpack"),
    as the shipment page does. All or nothing: the first device that may not go
    is refused by name and nothing is written. A device taken out is back in
    stock. Live at once.

    Args:
        shipment_id: An OPEN shipment's id.
        action: pack | unpack.
        devices: Serials or MACs, separated by commas or spaces.
        order_line_id: With pack: the order line the devices are for, when the order has more than one.
    """
    from fastapi import HTTPException

    from ..routers.util import acting_name, audit
    from . import orders as osvc

    db = SessionLocal()
    try:
        sh = _shipment_or_error(db, shipment_id)
        if sh is None:
            return json.dumps({"error": f"no shipment {shipment_id}"})
        ids, missing = [], []
        for c in _codes(devices):
            d = _device_by_code(db, c)
            (ids.append(d.id) if d is not None else missing.append(c))
        if missing:
            return json.dumps({"error": f"no device for {', '.join(missing)}"})
        actor = acting_name()
        if action == "pack":
            n = osvc.pack_devices(db, sh, ids, order_line_id=order_line_id, actor=actor)
        elif action == "unpack":
            n = osvc.unpack_devices(db, sh, ids, actor=actor)
        else:
            return json.dumps({"error": "action must be pack or unpack"})
        audit(db, f"shipment.{action}", "sales_order", sh.order_id, {"shipment_id": sh.id, "devices": n},
              actor=actor)
        db.commit()
        return json.dumps({"shipment_id": sh.id, action: n, "qty": len(osvc.packed_devices(db, sh))})
    except HTTPException as e:
        db.rollback()
        return json.dumps({"error": e.detail}, default=str)
    finally:
        db.close()


@beta_tool
def find_device(code: str) -> str:
    """One device by its serial or MAC (a manufacturer id that ends in the MAC
    works too): its batch, state, notes, its unit's recorded steps and what it
    still needs, and its latest programming and marking runs with their errors.

    Args:
        code: Serial, MAC, or a longer id whose last 12 characters are the MAC.
    """
    from . import process as P
    from . import twins as T

    db = SessionLocal()
    try:
        d = _device_by_code(db, code)
        if d is None or not _caller_owns(db, "device_ids", d.id):
            return json.dumps({"error": f"no device for {code!r}"})
        tw = db.query(M.Unit).filter_by(device_unit_id=d.id).first()
        twin = None
        if tw is not None:
            done = T.done_steps(db, [tw.id])[tw.id]
            v = db.get(M.ProcessVersion, db.get(M.ProductionRun, tw.run_id).process_version_id
                       or tw.process_version_id)
            g = P._graph(v)
            # A reopened unit is judged from its reopen on, as the batch screen
            # judges it (decision 0074): its old Finish is not "already done".
            since = T.since_reopen(db, [tw.id]).get(tw.id)
            twin = {"status": tw.status, "batch_id": tw.run_id, "origin_batch_id": tw.origin_run_id,
                    "done": sorted(done),
                    "needs": T.needs_met(g, P.step_of_kind(g, "finish") or {}, done, since)
                    if tw.status == "active" else []}
        runs = (db.query(M.ProgrammingRun).filter_by(device_unit_id=d.id)
                .order_by(M.ProgrammingRun.id.desc()).limit(10).all())
        names = {}
        for r in runs:
            dv = db.get(M.DeploymentVersion, r.deployment_version_id) if r.deployment_version_id else None
            dep = db.get(M.Deployment, dv.deployment_id) if dv else None
            names[r.id] = dep.name if dep else ""
        return json.dumps({
            "device_id": d.id, "serial": d.serial, "mac": d.mac, "project_id": d.project_id,
            "batch_id": d.production_run_id, "state": d.state, "notes": d.notes, "twin": twin,
            "runs": [{"id": r.id, "procedure": names[r.id], "status": r.status, "started_at": r.started_at,
                      "batch_id": r.production_run_id, "error": r.error} for r in runs],
        }, default=str)
    finally:
        db.close()


@beta_tool
def set_device_note(code: str, note: str, replace: bool = False) -> str:
    """Write on a device's notes — why it was scrapped, held, swapped. By
    default the note is added below the existing notes with today's date.

    Args:
        code: Serial or MAC.
        note: The text.
        replace: Replace the existing notes instead of adding below them.
    """

    db = SessionLocal()
    try:
        d = _device_by_code(db, code)
        if d is None or not _caller_owns(db, "device_ids", d.id):
            return json.dumps({"error": f"no device for {code!r}"})
        stamp = datetime.now(timezone.utc).date().isoformat()
        d.notes = note if replace else "\n".join(x for x in (d.notes or "", f"{stamp}: {note}") if x)
        db.commit()
        return json.dumps({"device_id": d.id, "serial": d.serial, "notes": d.notes})
    finally:
        db.close()


@beta_tool
def get_stock(project: str, part: str = "") -> str:
    """The stock a project's batches draw from, part by part: bought, used,
    lost, on hand, and the moving average unit cost in USD. Parts that are not
    library components (cartons, leaflets, labels) are listed by their MPN key.

    Args:
        project: Project name.
        part: Optional text that the part's name or MPN must contain.
    """
    from ..routers import run_costs

    db = SessionLocal()
    try:
        p = _find_project(db, project)
        if p is None:
            return json.dumps({"error": f"project {project!r} not found"})
        pid = p.id
    finally:
        db.close()
    raw = _route(run_costs.get_pool, pid, as_of=None)
    v = json.loads(raw)
    if "error" in v:
        return raw
    want = (part or "").strip().lower()
    rows = [x for x in v.get("parts", [])
            if not want or want in " ".join(str(x.get(k) or "") for k in ("mpn", "name", "lcsc", "key")).lower()]
    return json.dumps({"as_of": v.get("as_of"), "total_value_usd": v.get("total_value_usd"),
                       "parts": rows}, default=str)


# ------------------------------------------------------- undo (decision 0089)
# Every change to the database is recorded by a trigger, grouped by request.
# These tools read that record and put a request back. A user sees and undoes
# their own requests; an administrator, anybody's.

def _rc_call(fn, *args, **kwargs) -> str:
    from fastapi import HTTPException

    db = SessionLocal()
    try:
        return json.dumps(fn(db, *args, **kwargs), default=str)
    except HTTPException as e:
        db.rollback()
        return json.dumps({"error": e.detail}, default=str)
    finally:
        db.close()


@beta_tool
def list_changes(everyone: bool = False, client: str = "", table: str = "", limit: int = 20) -> str:
    """Your recent requests that changed data, newest first: when, the route
    (method and path), the client that sent it (browser, token, mcp for an
    agent, job), and how many rows of each table it inserted, updated and
    deleted. Each has a `key`; get_change shows its rows and undo_change puts it
    back. Use it to find a misclick or what an agent did.

    Args:
        everyone: An administrator's view of everybody's requests. Default false: your own.
        client: Only requests from browser, token, mcp or job.
        table: Only requests that changed this table, e.g. "run_cost_lines".
        limit: Most requests. Default 20.
    """
    from . import row_changes as rc

    return _rc_call(rc.list_groups, everyone=everyone, client=client, table=table, limit=limit)


@beta_tool
def get_change(key: str, limit: int = 100) -> str:
    """One recorded request: each row it changed, with the values before
    (`old`) and after (`new`). A deleted row's `old` is the whole record.

    Args:
        key: The request's key, from list_changes or row_history.
        limit: Most rows. Default 100.
    """
    from . import row_changes as rc

    return _rc_call(rc.detail, key, limit=limit)


@beta_tool
def undo_change(key: str, dry_run: bool = True) -> str:
    """Put back everything one request changed: a deleted row returns with its
    id, an updated row gets its old values, an inserted row is removed. Run
    with dry_run=true first. It refuses when a row was changed again since
    (it names the later request: undo that one first), when a row holds a
    credential, when the stock would go below zero, or when it touches a closed
    batch. The undo is itself a recorded request, so undoing the undo redoes
    the change.

    Args:
        key: The request's key, from list_changes.
        dry_run: true (default) returns the plan and writes nothing.
    """
    from . import row_changes as rc

    return _rc_call(rc.undo, key, dry_run=dry_run)


@beta_tool
def row_history(table: str, row_id: int) -> str:
    """Every recorded change of one row, newest first, with the request that
    made it: how to find what a deleted record held and which request to undo.

    Args:
        table: The table, e.g. "run_cost_lines", "comments", "material_lots".
        row_id: The row's id.
    """
    from . import row_changes as rc

    return _rc_call(rc.row_history, table, {"id": row_id})


TOOLS = [
    # library reads
    search_components, get_component, list_categories, list_base_symbols,
    list_footprints, get_symbol, get_footprint, read_datasheet,
    search_datasheets, datasheet_outline,
    get_price_history, get_audit_log, list_models3d, list_skills, get_skill,
    list_signoffs,
    # review axis
    get_review_checklist, record_verification, list_reviews, get_review_worklist,
    # external lookup
    lcsc_lookup, search_jlc_parts, get_jlc_details, refresh_supply,
    # projects
    list_projects, get_project, get_project_bom, get_production_run,
    component_where_used,
    # writes — every one of these auto-publishes (skills included, 2026-08-24)
    propose_new_component, propose_component_edit,
    propose_symbol_edit, propose_footprint_edit, propose_skill_update,
    set_footprint_package_name,
    rename_footprint, rename_base_symbol,
    # suppliers (decision 0055) — the register is read-only here; a link is library work
    list_suppliers, link_supplier,
    # simulation models
    list_sim_models, get_sim_model, propose_sim_model_edit, set_symbol_sim_link,
    # running a simulation
    sim_projects, sim_scenarios, sim_netlist, sim_run_scenario,
    # controlled impedance (the 2D field solver)
    fieldsolver_stackups, fieldsolver_rules, fieldsolver_geometry, fieldsolver_solve,
    fieldsolver_find_solutions, fieldsolver_board, fieldsolver_assign_stackup,
    fieldsolver_save_profile,
    # invoices: supplier documents, KSeF, sales (decisions 0063-0067)
    list_supplier_invoices, get_supplier_invoice, create_supplier_invoice, assign_invoice_line,
    # company overhead categories (decision 0091) — the edit is admin-only
    list_overhead_categories, edit_overhead_category,
    list_ksef_inbox, import_ksef_invoice, list_sales_invoices, create_sales_invoice_draft,
    # production: batches, process versions, shipments, devices, stock (decision 0088)
    get_batch, batch_step, batch_units, set_bench_stack, get_process, edit_process,
    move_batch_process, list_shipments, get_shipment, shipment_devices, find_device,
    set_device_note, get_stock,
    # undo any change (decision 0089)
    list_changes, get_change, undo_change, row_history,
]
