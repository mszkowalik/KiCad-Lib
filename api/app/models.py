"""Data model.

Three independently versioned artifact families (symbol, footprint, component
data) with immutable version rows. A component version PINS the exact symbol
version and footprint version it was built against (real FKs). Categories are
a tree; a component version records its category, so moving a component
between categories is itself a versioned change.

`current_version_id` pointers are plain integers (not FK constraints) to avoid
circular-dependency pain — the DB is wiped and reloaded by the import station,
and every write path goes through the service layer.
"""
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- categories
class Category(Base):
    """Tree. Top-level categories correspond to today's library names and map
    1:1 to generated .kicad_sym files; children are free-form (ICs / LDO)."""

    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0)
    # Top-level only: import defaults from the YAML `defaults:` block
    # (base_component, footprint_map, ignore_packages).
    defaults: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    parent: Mapped["Category | None"] = relationship(remote_side=[id], backref="children")

    __table_args__ = (UniqueConstraint("parent_id", "name", name="uq_category_parent_name"),)


# ------------------------------------------------------------------- symbols
class Symbol(Base):
    """A base symbol identity (graphical template, e.g. 'R', 'C_Pol')."""

    __tablename__ = "symbols"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    current_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    versions: Mapped[list["SymbolVersion"]] = relationship(back_populates="symbol", order_by="SymbolVersion.version_no")


class SymbolVersion(Base):
    __tablename__ = "symbol_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol_id: Mapped[int] = mapped_column(ForeignKey("symbols.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    # Canonical artifact: the full .kicad_sym library text containing this one symbol.
    source_text: Mapped[str] = mapped_column(Text)
    # Derived cache for search/rules/preview: pins, units, ...
    parsed: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="published")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="import")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Production sign-off support — see ComponentSignoff and services/material.py.
    # `material_sha` caches the fingerprint of the pins (derived, "" = not yet
    # computed or unparseable). `recheck_required` is the approver's answer to
    # "does this change need a new verification?"; NULL = nobody was ever asked,
    # which is every row published before this landed.
    # (Both added by startup migration.)
    material_sha: Mapped[str] = mapped_column(String(64), default="", server_default="")
    recheck_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    symbol: Mapped[Symbol] = relationship(back_populates="versions")

    __table_args__ = (UniqueConstraint("symbol_id", "version_no", name="uq_symbol_version"),)


# ---------------------------------------------------------------- footprints
class Footprint(Base):
    """A footprint and its version history.

    ``display_name`` is the short human name of the package ("0402",
    "VQFN-14-EP 3.5x3.5mm") that `ki_description` templates reference as
    ``{Footprint_Name}``. It belongs to the footprint, not to each component
    that uses it: the generator injects it, so a component never has to carry
    (and drift on) its own copy. Unversioned — it labels the footprint, not a
    revision of its geometry.
    """

    __tablename__ = "footprints"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    display_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    current_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    versions: Mapped[list["FootprintVersion"]] = relationship(
        back_populates="footprint", order_by="FootprintVersion.version_no"
    )


class FootprintVersion(Base):
    __tablename__ = "footprint_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    footprint_id: Mapped[int] = mapped_column(ForeignKey("footprints.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    source_text: Mapped[str] = mapped_column(Text)  # full .kicad_mod text
    parsed: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # pads, layers, ...
    models: Mapped[list | None] = mapped_column(JSONB, nullable=True)  # 3D model rel-paths referenced
    status: Mapped[str] = mapped_column(String(20), default="published")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="import")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    # See SymbolVersion for what these two mean. Here the fingerprint covers
    # pads, drills, layers and the courtyard — never silkscreen, fab or 3D.
    # (Both added by startup migration.)
    material_sha: Mapped[str] = mapped_column(String(64), default="", server_default="")
    recheck_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    footprint: Mapped[Footprint] = relationship(back_populates="versions")

    __table_args__ = (UniqueConstraint("footprint_id", "version_no", name="uq_footprint_version"),)


# ----------------------------------------------------------------- 3D models
class Model3D(Base):
    """3D model files, content-addressed. rel_path mirrors 3DModels/<rel_path>."""

    __tablename__ = "models3d"

    id: Mapped[int] = mapped_column(primary_key=True)
    rel_path: Mapped[str] = mapped_column(String(500), unique=True)
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ------------------------------------------------------------- field solver
class FieldStackup(Base):
    """A user-defined PCB stackup for the 2D field solver.

    The built-in fab stackups ship as JSON inside the solver package; anything the
    user builds in the UI lives here, so it survives a redeploy and is shared by
    everyone on the platform. `data` holds the same shape as the JSON entries.
    """

    __tablename__ = "field_stackups"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(120), unique=True)      # the id used by the solver
    name: Mapped[str] = mapped_column(String(200))
    data: Mapped[dict] = mapped_column(JSONB)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ProjectFieldRevision(Base):
    """Immutable revision of a project board's impedance work — which stackup the
    board is built on and which impedance profiles it carries, versioned together.

    Same commit-anchored rule as ProjectCostRevision: a revision created at commit X
    applies from X forward, editing at commit Y copies what is visible at Y into a
    new revision anchored at Y, and earlier commits keep what they had. That is what
    makes an assignment travel with later commits until somebody changes it."""

    __tablename__ = "project_field_revisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    # A repository can hold several boards; "" is the project's only/default board.
    board: Mapped[str] = mapped_column(String(200), default="")
    effective_sha: Mapped[str] = mapped_column(String(64), default="")
    effective_ref: Mapped[str] = mapped_column(String(200), default="")
    effective_committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # the library stackup this board is built on, by FieldStackup.key or a builtin id
    stackup_key: Mapped[str] = mapped_column(String(120), default="")
    # How the board LOOKS, which belongs to the project and never to the stackup: a
    # green board and a red one built to the same stackup conduct identically, so
    # putting colour in the library would fill it with a variant per colour for no
    # electrical reason. Versioned with the assignment above, by the same rule.
    mask_color: Mapped[str] = mapped_column(String(32), default="")
    silk_color: Mapped[str] = mapped_column(String(32), default="")
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_field_rev_project_board", "project_id", "board"),)


class ProjectFieldProfile(Base):
    """One impedance requirement of a board — "100 Ω differential at 2.4 GHz" — with
    the geometry the solver found for it and, when it has been run, the result.

    `result` deliberately holds the NUMBERS (summary, per-frequency sweep, C/L, notes,
    geometry outline) and not the solved mesh: a field is tens of megabytes per frame
    and is cheap to redraw only by re-solving. `stackup_sha` records what the numbers
    were computed against, which is what makes an outdated result visible instead of
    silently wrong after the board moves to another stackup."""

    __tablename__ = "project_field_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey("project_field_revisions.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(120))
    # the whole profile as the solver page holds it: type, target, tolerance,
    # design frequency, ranges, per-layer cells
    config: Mapped[dict] = mapped_column(JSONB)
    result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    solved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stackup_key: Mapped[str] = mapped_column(String(120), default="")
    stackup_sha: Mapped[str] = mapped_column(String(64), default="")
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class FieldWorkspace(Base):
    """The field solver page as one person left it — stackup, rule set, profiles.

    Scratch space, not a library. A profile only means anything against a particular
    stackup, so a shared catalogue of loose profiles would be a catalogue of things
    nobody can use without asking which board they came from. What this table exists
    for is narrower and was the actual complaint: work built in the solver used to
    live in React state and a refresh threw it away.

    Keyed by `owner`, the actor name, NOT by a foreign key onto `users.id` — with
    `AUTH_ENABLED=0` (dev) there is no user row at all and `actor_of` answers "user".
    One row per person, overwritten in place; history is not wanted here, and the
    moment work matters it is saved to a project, which IS versioned.
    """

    __tablename__ = "field_workspaces"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str] = mapped_column(String(120), unique=True)
    data: Mapped[dict] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class FieldRuleSet(Base):
    """A user-defined production rule set (trace/space minima, via sizes, plating,
    etch undercut, coating defaults) for the field solver."""

    __tablename__ = "field_rulesets"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(120), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    data: Mapped[dict] = mapped_column(JSONB)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# ---------------------------------------------------------------- simulation
class SimModel(Base):
    """A SPICE subcircuit and its version history.

    Mirrors `Symbol`: an identity plus immutable versions. `name` IS the
    `.subckt` name the generated library emits, so it lives in SPICE's flat
    global namespace — hence the `sigma_` prefix the validator enforces.

    `kind` labels three populations in one table:
      - `primitive`: a building block (`sigma_opamp`, `sigma_switch`).
      - `part`: a hand-written wrapper for one device.
      - `composed`: GENERATED from a symbol's block design
        (`services/simcompose.py`), named `sigma_sym_<symbol>`, and owned by
        the link that built it — it is deleted when that link is.
    A symbol may link to a primitive or a part alike: a diode, a switch or a
    5-pin op-amp IS the primitive. The label is otherwise cosmetic, ordering
    the generated `.sp` and nothing else. All three are emitted into that one
    file, so name resolution is plain SPICE lookup and the file is
    self-contained.
    """

    __tablename__ = "sim_models"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    kind: Mapped[str] = mapped_column(String(20), default="part", server_default="part")
    current_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    versions: Mapped[list["SimModelVersion"]] = relationship(
        back_populates="sim_model", order_by="SimModelVersion.version_no"
    )


class SimModelVersion(Base):
    __tablename__ = "sim_model_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    sim_model_id: Mapped[int] = mapped_column(ForeignKey("sim_models.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    # Canonical artifact: the full `.subckt ... .ends` text of this model.
    source_text: Mapped[str] = mapped_column(Text)
    # Derived cache: {"ports": [...], "params": {name: default}, "instantiates": [...]}
    parsed: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="published")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="agent")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    # See SymbolVersion. Here the fingerprint covers the PORT LIST only — the
    # one thing a stored pin map depends on. Changing a parameter default or
    # the internal topology leaves every link valid; adding, removing or
    # reordering a port does not.
    material_sha: Mapped[str] = mapped_column(String(64), default="", server_default="")
    recheck_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    sim_model: Mapped[SimModel] = relationship(back_populates="versions")

    __table_args__ = (UniqueConstraint("sim_model_id", "version_no", name="uq_sim_model_version"),)


class SymbolSimLink(Base):
    """Which sim model a base symbol uses, and how its pins map to that
    model's subcircuit ports.

    Keyed on the SYMBOL, not on a symbol version, for the same reason
    `Footprint.display_name` is unversioned: it describes the symbol, not a
    revision of its geometry. Versioning it would mean a new symbol version
    per link — sixty of them to seed the library — and a version bump can
    strip verification.

    `pin_map` is `{symbol pin number: subcircuit port name}` and is REQUIRED
    stored state, not something the generator can derive. Name matching fails
    on real symbols: SN74HC21's ten gate pins carry no names at all, BTS723GW
    repeats `Vbb` on four pins, and D_TVS_Dual_AAC's `common` would not match
    a port called `com`. A pin may also map to the sentinel `-` meaning
    "deliberately not connected to the model" — correct for NC pins and for
    hidden stacked duplicates, both of which KiCad nets together anyway.

    `symbol_material_sha` / `model_material_sha` stamp the two fingerprints
    this map was authored against. Either one moving means the map may no
    longer mean what its author intended, which the validator reports rather
    than silently emitting a plausible but mis-wired netlist. The symbol side
    uses `simmodel.link_material_sha` (pin numbers + electrical types only),
    NOT the geometry `material_sha` — a cosmetic pin-length edit must not
    flag every link on the symbol as stale.
    """

    __tablename__ = "symbol_sim_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol_id: Mapped[int] = mapped_column(ForeignKey("symbols.id"), unique=True)
    sim_model_id: Mapped[int] = mapped_column(ForeignKey("sim_models.id"))
    pin_map: Mapped[dict] = mapped_column(JSONB)
    # `model` links one hand-written subcircuit and stores the map its author
    # typed. `composed` builds the subcircuit out of library blocks
    # (services/simcompose.py) and DERIVES the map, so the map cannot be
    # mis-authored — the failure mode validate_pin_map admits it cannot catch.
    # The generated wrapper is a real SimModel row with kind="composed", which
    # is why the mirror, the generator and the validator needed no change.
    mode: Mapped[str] = mapped_column(String(20), default="model", server_default="model")
    # The authored state in composed mode: blocks, their nodes, tie resistors
    # and the pins deliberately left out. NULL in `model` mode.
    composition: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    symbol_material_sha: Mapped[str] = mapped_column(String(64), default="", server_default="")
    model_material_sha: Mapped[str] = mapped_column(String(64), default="", server_default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by: Mapped[str] = mapped_column(String(100), default="agent")

    symbol: Mapped[Symbol] = relationship()
    sim_model: Mapped[SimModel] = relationship()


# A per-COMPONENT model override (two parts sharing one symbol but needing
# different topology) is deliberately not built yet. The case the library has
# today is the opposite: SM712 and PESD1CAN share D_TVS_Dual_AAC and differ
# only in Sim.Params, which the symbol-level link already handles. Add it when
# a symbol genuinely needs two topologies, not before.


# ---------------------------------------------------------------- components
class Component(Base):
    __tablename__ = "components"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Globally unique across ALL libraries — matches today's validator rule.
    name: Mapped[str] = mapped_column(String(200), unique=True)
    current_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # False = BOM-only part (cable, enclosure, ...): never emitted into the
    # generated KiCad libraries / HTTP catalog, but priceable and usable in
    # project BOMs. Needs no symbol/footprint. (Added by startup migration.)
    in_library: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # False = virtual part that is never bought (test point, logo, fiducial,
    # mounting hole): it lives in the library and lands on the board, but
    # project BOM lines matching it are excluded from totals, order
    # quantities and stock checks. (Added by startup migration.)
    purchasable: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # True = an INTERNAL PART: a production stage ("assembled unprogrammed
    # Aqua", "enclosure with holes") that a process recipe makes from other
    # parts, never bought (decision 0058). It has no supplier, no symbol and no
    # published version — it exists so the component pool can hold, count and
    # value unfinished work under its own key. Always `in_library=False`.
    # (Added by startup migration.)
    internal: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Usage-fitness lifecycle, separate from any review state (user design
    # 2026-08-23): what the part may be USED for, not whether it was checked.
    #   in_design  — default; the part exists but nobody vouched for it yet
    #   released   — auto-promoted on the FIRST human production sign-off
    #   deprecated — do not use in new designs; hidden from KiCad (chooser,
    #                generated libraries), still fully visible on the platform
    #   obsolete   — hidden from KiCad, kept for history
    # Set manually via PATCH /api/components/{id}/lifecycle except the one
    # automatic promotion. Distributor status (LCSC EOL etc.) may SUGGEST a
    # change in the UI but never sets this silently.
    # (Added by startup migration.)
    lifecycle_state: Mapped[str] = mapped_column(String(20), default="in_design",
                                                 server_default="in_design")

    versions: Mapped[list["ComponentVersion"]] = relationship(
        back_populates="component", order_by="ComponentVersion.version_no"
    )


class ComponentVersion(Base):
    __tablename__ = "component_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    base_component: Mapped[str] = mapped_column(String(200))
    # The strict pins: exact symbol/footprint versions this component version uses.
    symbol_version_id: Mapped[int | None] = mapped_column(ForeignKey("symbol_versions.id"), nullable=True)
    footprint_version_id: Mapped[int | None] = mapped_column(ForeignKey("footprint_versions.id"), nullable=True)
    # Categorization is versioned data — moving a component is a new version.
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"))
    removed_properties: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="published")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="import")
    approved_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    component: Mapped[Component] = relationship(back_populates="versions")
    category: Mapped[Category] = relationship()
    symbol_version: Mapped[SymbolVersion | None] = relationship()
    footprint_version: Mapped[FootprintVersion | None] = relationship()
    properties: Mapped[list["ComponentProperty"]] = relationship(
        back_populates="component_version", order_by="ComponentProperty.position", cascade="all, delete-orphan"
    )

    __table_args__ = (UniqueConstraint("component_id", "version_no", name="uq_component_version"),)


class ComponentProperty(Base):
    """Ordered key/value rows — order matters (template resolution, BOM)."""

    __tablename__ = "component_properties"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_version_id: Mapped[int] = mapped_column(ForeignKey("component_versions.id"))
    position: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(200))
    value: Mapped[str | None] = mapped_column(Text, nullable=True)  # NULL == explicit "N/A" (YAML null)
    is_null: Mapped[bool] = mapped_column(Boolean, default=False)
    hide: Mapped[bool] = mapped_column(Boolean, default=True)
    show_name: Mapped[bool] = mapped_column(Boolean, default=False)
    # Dormant per-property layout extras from YAML (position/effects/showName).
    layout: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    component_version: Mapped[ComponentVersion] = relationship(back_populates="properties")

    __table_args__ = (UniqueConstraint("component_version_id", "position", name="uq_property_position"),)


# -------------------------------------------------------- prices / datasheets
class ComponentPrice(Base):
    """Auto-managed LCSC pricing — component-scoped (NOT versioned; prices are
    robot bookkeeping refreshed on a schedule, audited rather than versioned).
    Values stay formatted strings, exactly as the legacy YAML carried them.
    They are injected back into generated symbols so KiCad output is unchanged."""

    __tablename__ = "component_prices"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"), unique=True)
    price_1: Mapped[str | None] = mapped_column(String(50), nullable=True)      # Price @1 USD
    price_100: Mapped[str | None] = mapped_column(String(50), nullable=True)    # Price @100 USD
    price_bulk: Mapped[str | None] = mapped_column(String(50), nullable=True)   # Price @Bulk USD
    bulk_qty: Mapped[str | None] = mapped_column(String(50), nullable=True)     # Price Bulk Qty
    source: Mapped[str | None] = mapped_column(String(50), nullable=True)       # Price Source
    updated: Mapped[str | None] = mapped_column(String(50), nullable=True)      # Price Updated


class Datasheet(Base):
    """Datasheet identity — component-scoped, multiple per component. The
    first (position 0) maps to KiCad's native Datasheet field; the rest are
    emitted as hidden custom fields ("Datasheet 2", ...). The fetched history
    lives in DatasheetVersion rows; the bytes themselves live ONCE per
    distinct content in `Document` (see there). current_version_id points at
    the latest version that carried a real content change."""

    __tablename__ = "datasheets"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"))
    # NULL position = archived (removed from the active set, history preserved)
    position: Mapped[int | None] = mapped_column(Integer, default=0, nullable=True)
    label: Mapped[str] = mapped_column(String(200), default="Datasheet")
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)

    versions: Mapped[list["DatasheetVersion"]] = relationship(
        back_populates="datasheet", order_by="DatasheetVersion.version_no"
    )

    __table_args__ = (UniqueConstraint("component_id", "position", name="uq_datasheet_position"),)


class Document(Base):
    """One distinct file, stored ONCE, addressed by its bytes (user decision
    2026-09-10: "don't duplicate files, just relink them").

    Before this table each DatasheetVersion carried its own copy of the PDF.
    Three TPS7A20 variants therefore held the same 2.4 MB TI document three
    times, and TI re-signs every PDF about every two days with nothing but
    the ModDate changed, so one datasheet had accumulated 32 byte-different,
    text-identical copies. The row here is what a version POINTS AT; two
    versions of two components that fetched the same bytes share one row.

    Two identities live side by side:

    ``sha256``      the bytes. Unique. Answers "have we stored exactly this
                    file before" — the dedupe key on every store.
    ``text_sha256`` the extracted text of every page, whitespace-collapsed.
                    Answers "is this the same document" — the REVISION key.
                    A re-signed PDF has a new sha256 and the same text hash;
                    a real revision changes both. NULL for a scan (no text)
                    and for non-PDF files, where the byte hash is the only
                    identity there is.
    ``doc_revision`` the revision label parsed from the PDF metadata or the
                    first/last page ("SLVSF14B", "Rev. C", "Revised March
                    2023"). Informational: it goes in the note and the UI. It
                    never decides — vendors edit text without touching the
                    label, and the text hash catches that.
    ``page_hashes`` per-page text hashes, so a revision change can say WHICH
                    pages changed without re-opening the old file.

    The classification columns (`text_layer`, `page_count`, `text_pages`) and
    the page index marker moved here from DatasheetVersion: they describe the
    bytes, so they belong to the bytes. `data` is deferred — every list view
    reads the small columns and must never drag megabytes along.
    """

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    size_bytes: Mapped[int] = mapped_column(Integer)
    content_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    data: Mapped[bytes] = deferred(mapped_column(LargeBinary))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # "" = not classified yet, then "text" | "mixed" | "scan" | "none" | "error".
    # See services/datasheet_store.classify_text_layer.
    text_layer: Mapped[str] = mapped_column(String(10), default="", server_default="")
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    text_pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    text_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    doc_revision: Mapped[str | None] = mapped_column(String(120), nullable=True)
    page_hashes: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    # When the per-page extraction last ran. NULL = never, which is what the
    # backfill sweep claims. A separate marker rather than "has any page
    # rows", because a non-PDF legitimately yields ZERO pages.
    pages_indexed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    versions: Mapped[list["DatasheetVersion"]] = relationship(back_populates="document")


class DatasheetVersion(Base):
    """One fetch of a datasheet row that carried a CONTENT change — an entry
    in the row's history, pointing at the `Document` that holds the bytes.

    A new version is created only when the fetched document's text differs
    from the current one (or, for files without text, its bytes). A vendor
    re-signing the same PDF refreshes the validators on the current version
    and creates nothing — that is what keeps the history readable.

    `filename`, `fetched_at` and the HTTP validators are per fetch and stay
    here; everything that describes the bytes lives on the document and is
    proxied below for the readers that predate the split."""

    __tablename__ = "datasheet_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    datasheet_id: Mapped[int] = mapped_column(ForeignKey("datasheets.id"))
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    filename: Mapped[str | None] = mapped_column(String(300), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Validators from the response that produced (or last confirmed) this
    # copy, replayed as If-None-Match / If-Modified-Since by the nightly
    # re-check so an unchanged document costs one 304 instead of a download.
    etag: Mapped[str | None] = mapped_column(String(300), nullable=True)
    last_modified: Mapped[str | None] = mapped_column(String(100), nullable=True)

    datasheet: Mapped[Datasheet] = relationship(back_populates="versions")
    document: Mapped[Document] = relationship(back_populates="versions")

    __table_args__ = (UniqueConstraint("datasheet_id", "version_no", name="uq_datasheet_version"),)

    # Read-through to the document, for the readers written before the split.
    @property
    def data(self) -> bytes:
        return self.document.data

    @property
    def sha256(self) -> str:
        return self.document.sha256

    @property
    def size_bytes(self) -> int:
        return self.document.size_bytes

    @property
    def content_type(self) -> str | None:
        return self.document.content_type

    @property
    def text_layer(self) -> str:
        return self.document.text_layer

    @property
    def page_count(self) -> int | None:
        return self.document.page_count

    @property
    def text_pages(self) -> int | None:
        return self.document.text_pages

    @property
    def text_sha256(self) -> str | None:
        return self.document.text_sha256

    @property
    def doc_revision(self) -> str | None:
        return self.document.doc_revision


class DatasheetPage(Base):
    """One page of an archived document, extracted for search and navigation.

    A DERIVED CACHE, never an authority. The layout extractor preserves the
    row/column association of a table and recovers the text drawn inside a
    mechanical figure, both of which plain text extraction destroys — but it
    also shreds text that wraps inside a merged cell ("voltage must be
    supplied from" came back as "voage mus e suppe rom" on STM32H725 p117) and
    reorders multi-line pin labels ("PC15-OSC32_OUT" became
    "OSC32_OUTPC15-"). So these rows are for FINDING a page. Every value that
    enters the library is still read off the page image.

    Keyed on ``document_id``: the bytes are immutable, so a row never goes
    stale, and a document shared by three components is extracted once.
    Rebuildable from the stored file at any time
    (``services/datasheet_pages.py``).

    ``extract_kind`` is the load-bearing column and the page-level twin of
    ``Document.text_layer``. An empty ``content`` must never be ambiguous:
    the layout extractor returns zero characters on a scanned page in 0.08s
    with no error, so an unmarked empty row would make search return nothing
    and let a reader conclude the page is blank."""

    __tablename__ = "datasheet_pages"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"))
    page_no: Mapped[int] = mapped_column(Integer)  # 1-based, as printed and as read_datasheet takes it
    # Markdown, not plain text: tables keep their grid and figure text is
    # fenced in picture-text markers. Column is `content` and not `text`
    # because `to_tsvector('simple', text)` reads as the TYPE inside the
    # generated-column expression.
    content: Mapped[str] = mapped_column(Text, default="")
    chars: Mapped[int] = mapped_column(Integer, default=0)
    # "text" | "picture_text" (all of it came from inside a drawing) |
    # "fallback_text" (layout extractor failed, plain extraction used) |
    # "empty_scan" (no text layer — the image is the only content) |
    # "failed" (nothing extracted and not a known scan).
    extract_kind: Mapped[str] = mapped_column(String(16), default="")
    # Section path this page sits in ("6 Specifications / 6.1 Absolute Maximum
    # Ratings"), carried forward from the PDF outline. NULL when the document
    # has no outline — 96 of the ~390 archived documents carry one.
    section: Mapped[str | None] = mapped_column(Text, nullable=True)
    has_table: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        UniqueConstraint("document_id", "page_no", name="uq_document_page"),
        Index("ix_datasheet_page_document", "document_id"),
    )


class FetchHost(Base):
    """What one supplier host accepts from our fetcher.

    No single request shape works everywhere (measured 2026-09-10): Infineon
    and Nexperia answer 403 or a WAF challenge to `curl/8.1` and serve a
    browser string, onsemi does the exact opposite, Diodes and Renesas take
    either. A fetch tries the remembered agent first and the other on refusal;
    the one that worked is written here so the next night gets it right first
    time. Rows are learned, never configured."""

    __tablename__ = "fetch_hosts"

    host: Mapped[str] = mapped_column(String(253), primary_key=True)
    user_agent: Mapped[str] = mapped_column(String(300))
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ComponentVersionDatasheet(Base):
    """Pin: which exact datasheet version (PDF content) a component version
    was associated with. Answers "which pdf was used in which component
    version". datasheet_version_id is NULL when no local copy existed yet."""

    __tablename__ = "component_version_datasheets"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_version_id: Mapped[int] = mapped_column(ForeignKey("component_versions.id"))
    datasheet_id: Mapped[int] = mapped_column(ForeignKey("datasheets.id"))
    datasheet_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("datasheet_versions.id"), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("component_version_id", "datasheet_id", name="uq_cv_datasheet"),
    )


# ------------------------------------------------------------------ comments
class ComponentComment(Base):
    """LEGACY component-only notes table. Superseded by the generic ``Comment``
    table below; kept only as the source for the one-time startup migration in
    ``main.py`` (rows are copied out and the table drained). Do not write here."""

    __tablename__ = "component_comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"))
    author: Mapped[str] = mapped_column(String(100), default="user")
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Comment(Base):
    """Free-form notes on any entity — future-reference remarks, gotchas,
    sourcing notes. Not versioned; the agent tools read them as context. One table
    for all targets; ``target_type`` selects the parent family.

    target_type ∈ {"component", "symbol", "footprint"}; ``target_id`` is that
    parent's id. (No FK — the parent is polymorphic; routers validate existence.)"""

    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(primary_key=True)
    target_type: Mapped[str] = mapped_column(String(20))
    target_id: Mapped[int] = mapped_column(Integer)
    author: Mapped[str] = mapped_column(String(100), default="user")
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_comments_target", "target_type", "target_id"),)


# ------------------------------------------------------------ production sign-off
class Conformance(Base):
    """What the machine tier says about one version — a DERIVED CACHE.

    Machine answers used to be written into `ReviewRecord` like any other
    verification, and that one choice caused most of the review axis's pain.
    Measured 2026-09-14: **2,442 of 6,819 stored answers were machine answers**,
    recomputable in milliseconds, yet written on every publish, copied forward by
    **675 carry records**, and impossible to backfill — which is why publishing
    `cmp.datasheet_text` moved **418 components** from checked to partial at
    once, and why "Re-run auto checks" and "Apply to existing parts" had to
    exist at all.

    They are not a verification. Nobody looked at anything; the code did, and it
    will say the same thing again in a millisecond. So this table is a CACHE, in
    the same sense `FootprintVersion.material_sha` is: safe to be missing, safe
    to delete, never migrated, never carried.

    **`digest` is what makes it self-invalidating.** It covers everything the
    answers depend on — the resolved checklist (so editing a check re-evaluates
    the whole library with no backfill), the subject's facts, and the live
    exceptions. A row whose digest no longer matches is recomputed on the next
    read. Nothing has to remember to invalidate it, which is the only kind of
    cache worth having here.

    Judgment answers — agent and human — stay in `ReviewRecord`, because those
    ARE verifications: somebody looked, and no amount of recomputation will
    reproduce that.
    """

    __tablename__ = "conformance"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_kind: Mapped[str] = mapped_column(String(20))
    subject_version_id: Mapped[int] = mapped_column(Integer)
    #: sha of (resolved checklist + subject facts + live exception ids).
    digest: Mapped[str] = mapped_column(String(64))
    items: Mapped[list] = mapped_column(JSONB, default=list)
    #: JUDGMENT items closed by a standing exception, in answer shape. They are
    #: computed here for the same reason the machine answers are: an exception
    #: is a decision about the PART, so writing its effect into a per-version
    #: record made granting one on an open item do nothing at all until some
    #: unrelated save picked it up (measured 2026-09-14: `fp.model_fit` granted,
    #: item still open, 0/6 answered). Excused items leave the denominator —
    #: they are not work for anybody — and are counted separately, so a part
    #: closed by exceptions never looks like a part that was judged.
    excused: Mapped[list] = mapped_column(JSONB, default=list)
    #: The JUDGMENT items TODAY's checklist expects of this subject — key and
    #: text only, no hint. Cached here because resolving a checklist per subject
    #: costs 33 ms, and a list surface showing 862 of them cannot pay 28 s.
    #:
    #: A list row used to measure completeness against the RECORD's own snapshot
    #: of the checklist, so a subject answered under an older, shorter list read
    #: `checked` while opening it read `partial` — the row and the card
    #: contradicting each other on screen (user report 2026-09-14). The snapshot
    #: is right for rendering HISTORY and wrong for the live state of a current
    #: version: adding a judgment check genuinely re-opens the parts it reaches.
    #:
    #: It rides on the same `digest` as `items`, which already covers the
    #: resolved checklist, so it invalidates itself the moment a check changes.
    judgment: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("subject_kind", "subject_version_id", name="uq_conformance_subject"),
    )


class ReviewException(Base):
    """A standing decision that one check does not apply to one subject.

    **The point is that it outlives the version.** A `na (waived)` answer is an
    answer on ONE version, so a pad move refuses the carry and the decision is
    gone. Measured 2026-09-14: the library held **zero** waivers, while agents
    had invented 188 distinct `custom:` keys — people were recording decisions
    wherever they could, because the place meant for them did not last.

    The shape is KiCad's, which has shipped `drc_exclusions` for years: an
    exclusion names the RULE and the ITEMS it fired on, carries a comment, and
    survives every edit that does not touch those items.

    - **`subject_id` is the PART, never a version.** That is the whole change.
    - **`depends_on` is what it was granted against**, as `{fact: value}` taken
      at grant time (`checklists.subject_facts`). The exception is live while
      every one of them still holds. An empty map means "this part, always" —
      a decision about the part itself rather than about the drawing.
      `{"$material_sha": "…"}` means "this drawing only", and dies the moment
      the copper changes. Choosing which is the whole safety question: a
      blanket waiver that silently covers a future edit is the failure mode,
      and naming the dependency is what prevents it.
    - **`note` is required.** An exception nobody explained is one nobody can
      review, and it is the only place the reason will ever live.
    - **Append-only**, like `component_signoffs`: revoking stamps `revoked_at`,
      granting again adds a row, and there is deliberately no unique
      constraint. The live exception is the newest non-revoked row for
      (subject, key, variant).

    Applied in ONE place — `review.record_check`, after the tier merge — so the
    validator, the agent and the review card are all covered by one rule, and
    the finding it replaces is kept in the answer's `superseded`.
    """

    __tablename__ = "review_exceptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_kind: Mapped[str] = mapped_column(String(20))
    subject_id: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(120))
    #: Which VARIANT of the key, when it has several. Empty means the key as a
    #: whole, which is also what a key with no variants always uses.
    variant: Mapped[str] = mapped_column(String(120), default="", server_default="")
    #: One of `review.NA_REASONS`. `waived` is the usual one — "applies, but
    #: accepted as-is by the owner".
    reason: Mapped[str] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(Text)
    #: A datasheet page, a decision record, an LCSC code — where the reasoning
    #: can be checked. Optional, unlike the note.
    evidence: Mapped[str] = mapped_column(Text, default="", server_default="")
    depends_on: Mapped[dict] = mapped_column(JSONB, default=dict)

    created_by: Mapped[str] = mapped_column(String(120))
    actor_type: Mapped[str] = mapped_column(String(20), default="human")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_review_exceptions_subject", "subject_kind", "subject_id"),
    )


class ComponentSignoff(Base):
    """A human's record that they checked a component before production.

    **This is NOT `ComponentVersion.approved_by`.** That column means "this
    edit was approved into the library" — an editorial act. This table means
    "I looked at the symbol, the land pattern and the part number, and I am
    willing to build boards with it" — a manufacturing act. The two are
    deliberately separate words and separate rows: a proposal can be perfectly
    good library data and still deserve a fresh look at the drawing.

    **The row names a `component_version_id`, never just a component.** A
    component version pins the exact `symbol_version_id` and
    `footprint_version_id` it was drawn against, so naming the version names
    the exact three drawings that were checked. Version rows are immutable, so
    the record can never quietly come to mean something else. A component's
    state is therefore DERIVED (`services/signoff.py::state_for`): signed when
    a live row exists on `components.current_version_id`, stale when the live
    row sits on an older version, unsigned when there is no row at all.

    **Append-only, like everything else here.** Nothing is updated in place and
    nothing is deleted. Revoking sets `revoked_at`; signing again after a
    revoke adds another row. There is deliberately no unique constraint — the
    live sign-off of a version is the newest row for it with `revoked_at IS
    NULL`.

    `kind` records HOW the signature got here, because that is the difference
    between evidence and bookkeeping:

    - ``checked``      — a human opened the drawing and said yes.
    - ``auto-carried`` — the new geometry's material fingerprint was byte-equal
      to the signed one, so nothing that reaches the board changed. Provable,
      not a judgement.
    - ``carried``      — the fingerprint DID change and a human still waived
      the re-check on the geometry version (`recheck_required=False`). Their
      name is on it.

    `carried_from_id` is a soft pointer to the sign-off this one descends from,
    so a chain of carries leads back to the last time somebody actually looked.
    """

    __tablename__ = "component_signoffs"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"))
    component_version_id: Mapped[int] = mapped_column(ForeignKey("component_versions.id"))
    kind: Mapped[str] = mapped_column(String(20), default="checked")
    carried_from_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    signed_by: Mapped[str] = mapped_column(String(100), default="user")
    signed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_signoff_component", "component_id"),
        Index("ix_signoff_version", "component_version_id"),
    )


# ----------------------------------------------------------- review checklists
class Checklist(Base):
    """A named inspection checklist for verifying library entities against
    their documentation (user design 2026-08-23).

    Scoped by ``subject_kind`` (component | symbol | footprint) and optionally
    by ``category_id``: a check against a part resolves the base checklist for
    its kind PLUS every category-scoped checklist on the part's category path,
    merged (``services/checklists.py``). Items live on the version rows.

    Seeded from code on first startup (``services/checklists.py::seed``);
    edited in the web UI, where a human save publishes directly — same
    rationale as ``components.create_version`` (the user saving IS the
    approval). The agent never edits checklists.
    """

    __tablename__ = "checklists"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    subject_kind: Mapped[str] = mapped_column(String(20))  # component | symbol | footprint
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"), nullable=True)
    description: Mapped[str] = mapped_column(String(500), default="", server_default="")
    current_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    versions: Mapped[list["ChecklistVersion"]] = relationship(
        back_populates="checklist", order_by="ChecklistVersion.version_no"
    )


class ChecklistVersion(Base):
    """One immutable revision of a checklist's item list.

    ``items`` is a JSON array of ``{key, text, hint?, machine?}``. ``key`` is
    the STABLE identity of an item across checklist versions — check records
    reference items by key, so renaming an item's text never orphans history.
    ``machine: true`` marks an item ``services/validator.py`` answers
    automatically on publish; everything else is a judgment call for an agent
    or a human.
    """

    __tablename__ = "checklist_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    checklist_id: Mapped[int] = mapped_column(ForeignKey("checklists.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    items: Mapped[list] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="published")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="seed")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    checklist: Mapped[Checklist] = relationship(back_populates="versions")

    __table_args__ = (UniqueConstraint("checklist_id", "version_no", name="uq_checklist_version"),)


# --------------------------------------------------------------- review records
class ReviewRecord(Base):
    """A verification of ONE version of a component, symbol or footprint
    against its documentation (user design 2026-08-23).

    **This is the review axis, not the publish axis.** Versions publish
    immediately (auto-publish); this table records who has actually looked at
    each version and what exactly they inspected. It is a different act again
    from `ComponentSignoff` (the human production sign-off): a check says "the
    drawing matches the documentation", a sign-off says "I will build boards
    with it".

    **Append-only and cumulative.** Each record stores a FULL merged snapshot
    of the item results so far — a follow-up verification starts from the
    previous record's items, answers what it can, and writes a new complete
    record. The effective record of a version is simply the newest non-revoked
    one. Every item carries its own provenance ``{actor, actor_type, at}``, so
    an item a human answered in March keeps their name when the agent extends
    the record in June, and precedence (machine < agent < human) is enforced
    per item at write time.

    ``items``: JSON array of ``{key, text?, result, note?, actor, actor_type,
    at}`` with ``result`` in ``checked | na | skipped | failed``. ``na`` =
    does not apply to this part; ``skipped`` = applies but could not be
    verified (missing documentation) — the honest escape hatch that makes the
    version read *checked (partial)*; ``failed`` = a machine check found a
    concrete violation. Ad-hoc points beyond the checklist use ``custom:``
    keys. Items are matched to the checklist named by
    ``checklist_version_id``; unanswered checklist items count as partial. The
    checklist those items come from is snapshotted in ``checklist_items`` (see
    the column comment) — never re-resolved on read, or an edit to a checklist
    would rewrite the state of every past check.

    ``kind``: ``check`` (someone verified) | ``carry`` (the record moved to a
    new version because nothing material changed, or the change was waived —
    same rules as the sign-off carry). The version's state is DERIVED
    (``services/review.py::version_state``), never stored.

    The subject reference is polymorphic (``subject_kind`` +
    ``subject_version_id``), same pattern as ``Comment`` — no FK on purpose.
    """

    __tablename__ = "review_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_kind: Mapped[str] = mapped_column(String(20))  # component | symbol | footprint
    subject_id: Mapped[int] = mapped_column(Integer)       # parent row id
    subject_version_id: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20), default="check")  # check | carry
    carried_from_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    checklist_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("checklist_versions.id"), nullable=True
    )
    items: Mapped[list | None] = mapped_column(JSONB, nullable=True)  # None = one-click human check
    #: The RESOLVED checklist this record was measured against — base checklist
    #: plus every category-scoped one that applied, snapshotted. Without it
    #: `checklist_version_id` names the base version alone, so a category-scoped
    #: item was expected while the check was being written and forgotten on the
    #: next page load: an unanswered one silently upgraded the state from
    #: "partial" to "checked". NULL on rows written before 2026-08-24, which
    #: fall back to the pinned base version.
    checklist_items: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String(100), default="user")
    actor_type: Mapped[str] = mapped_column(String(20), default="human")  # machine | agent | human
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_review_subject_version", "subject_kind", "subject_version_id"),
        Index("ix_review_subject", "subject_kind", "subject_id"),
    )


class ReviewRequest(Base):
    """One subject queued for AGENT verification (user design 2026-08-24).

    The review tiers (machine < agent < human) always allowed the agent to
    verify, but nothing pointed it at the queue — 469 unreviewed subjects and
    the only way to use the agent was naming parts one at a time. A request is
    that pointer: the user queues rows from the Reviews page, the agent reads
    them back with `get_review_worklist`, and `record_check` marks the request
    done the moment a verification for that subject lands (whoever wrote it —
    a human answering first is just as done).

    Deliberately NOT a draft or a gate: the request carries no content and
    blocks nothing. Open = `done_at IS NULL`; requests are small and append-
    only enough that nothing prunes them — history is cheap and answers "when
    did I ask".
    """

    __tablename__ = "review_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_kind: Mapped[str] = mapped_column(String(20))  # component | symbol | footprint
    subject_id: Mapped[int] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[str] = mapped_column(String(100), default="user")
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    done_by: Mapped[str | None] = mapped_column(String(100), nullable=True)

    __table_args__ = (
        Index("ix_review_request_subject", "subject_kind", "subject_id"),
    )


class SnapshotReview(Base):
    """The end-of-design review of one project snapshot (user design
    2026-08-23): "I walked the BOM of commit <sha> and finished the review".

    One row per completed review pass; append-only, newest wins. ``summary``
    stores the component states AT the moment of completion (counts plus the
    per-component state list), so a later production run can say precisely
    "3 components changed since the review" instead of "something moved".
    Production-run creation warns from this — it never blocks on it.
    """

    __tablename__ = "snapshot_reviews"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(Integer)
    snapshot_id: Mapped[int] = mapped_column(Integer)
    sha: Mapped[str] = mapped_column(String(40), default="")
    reviewed_by: Mapped[str] = mapped_column(String(100), default="user")
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (Index("ix_snapshot_review_snapshot", "snapshot_id"),)


# --------------------------------------------------------------------- rules
class Rule(Base):
    """DORMANT since 2026-09-14 — nothing reads this table.

    It held the validator's configuration as JSON blocks: one `global` row with
    the numbers for eleven different checks, and one `library` row per top-level
    category seeded from the YAML `validation_rules`. The category rows were
    never read by anything, so a category could state that a Capacitor carries
    Value and Voltage and no part was ever measured against it.

    Every one of those settings is now `params` on the checklist item of the
    check that uses it (`validator._CHECK_SPECS`,
    `checklists.migrate_rules_onto_items`, decision record 0014). The rows are
    kept because the migration reads them and because they are the only record
    of what the YAML libraries declared — including
    `conditional_required_properties`, which no check implements yet. Do not add
    a reader; put the setting on the check.
    """

    __tablename__ = "rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    scope: Mapped[str] = mapped_column(String(20))  # "global" | "library"
    #: The YAML library this row came from — a top-level category's name, kept
    #: as written. `category_id` is what RESOLUTION uses; this stays so the
    #: provenance of an imported row is still readable.
    library_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    #: The category a `library` row applies to, it and everything under it.
    #: Backfilled from `library_name` at startup (`_PHASE1_DDL`). A name is not
    #: a reference: resolving by it would break the moment a category is
    #: renamed, and would never reach a sub-category at all.
    category_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    block: Mapped[dict] = mapped_column(JSONB)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# -------------------------------------------------------------------- skills
class Skill(Base):
    """Skills — versioned convention documents, editable in the UI.

    ``description`` is when-to-use metadata, NOT part of the document: it is the
    one-liner that tells an agent whether this skill is relevant before reading
    it. Deliberately unversioned (a label on the skill, not on its text) — it
    feeds the `list_skills` agent tool and the Claude Code skill mirror's frontmatter.
    """

    __tablename__ = "skills"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    description: Mapped[str] = mapped_column(String(500), default="", server_default="")
    current_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    versions: Mapped[list["SkillVersion"]] = relationship(back_populates="skill", order_by="SkillVersion.version_no")


class SkillVersion(Base):
    __tablename__ = "skill_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    skill_id: Mapped[int] = mapped_column(ForeignKey("skills.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="published")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="import")
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    skill: Mapped[Skill] = relationship(back_populates="versions")

    __table_args__ = (UniqueConstraint("skill_id", "version_no", name="uq_skill_version"),)


# ------------------------------------------------------------ jaravis chats
# The in-platform chat (`jaravis_sessions`, `jaravis_messages`) was removed by
# decision 0062. Its tables stay in the database with their history; no code
# reads or writes them, and nothing new may.

class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str] = mapped_column(String(100), default="user")
    action: Mapped[str] = mapped_column(String(100))
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # The signed-in person whose request wrote this row, and that request.
    # Filled by `services/tracking.py` from the request context, never by a
    # call site — so an `actor` that names a robot ("agent", "review") still
    # says which person set it going. NULL for background jobs. The same module
    # writes two more kinds of row here: `request` (one per write call) and
    # `row.insert|update|delete` (one per ORM row changed). Decision 0050.
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    request_id: Mapped[str | None] = mapped_column(String(32), nullable=True)

    __table_args__ = (Index("ix_audit_log_user_ts", "user_id", "ts"),
                      Index("ix_audit_log_request", "request_id"),
                      Index("ix_audit_log_action", "action"))


class WriteBatch(Base):
    """One reversible unit of money movement.

    The audit log records that something happened; this records enough to UNDO
    it. That distinction is the whole reason eleven one-off scripts and a run of
    raw `UPDATE`s were the only way to correct the 2026-07 backfill: the
    appliers were careful, gated and idempotent, and had no way back.

    A batch wraps ONE endpoint call. `identity_before`/`identity_after` hold
    `jlc_apply.identity_snapshot`, so a reversal can re-assert the register
    against the state this batch actually started from rather than against zero —
    `_assert_identities` compares absolutely (`jlc_apply.py:67`), which is right
    going forwards and wrong for an undo, because a pre-existing gap would
    otherwise make every batch permanently irreversible.

    A reversal is itself an ordinary batch, so it is itself reversible.
    """

    __tablename__ = "write_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    # jlc.parts.import | jlc.mfg.import | jlc.decision.apply | draws.void |
    # doc.create | doc.classify | reverse | ...
    kind: Mapped[str] = mapped_column(String(40))
    source_ref: Mapped[str] = mapped_column(String(200), default="")  # W… / POB… / SMT… / doc:14
    actor: Mapped[str] = mapped_column(String(100), default="")
    summary: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    identity_before: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    identity_after: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reversed_by_batch_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    # The signed-in person and the request that ran the batch, from the request
    # context (decision 0050). `request_id` joins the batch to its `audit_log`
    # rows, which is how Admin → Activity and the Write log point at each other.
    # `actor` is that person's name too — never a name the client sent.
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    request_id: Mapped[str | None] = mapped_column(String(32), nullable=True)

    rows: Mapped[list["WriteBatchRow"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan")

    __table_args__ = (Index("ix_write_batch_kind", "kind", "created_at"),
                      Index("ix_write_batch_request", "request_id"))


class WriteBatchRow(Base):
    """One row a batch touched, with enough of its prior state to put it back.

    `after_hash` is the guard that makes an undo honest. Before reversing, every
    row is re-hashed; a mismatch means someone edited it since, and the reversal
    REFUSES and names the row. Silently discarding a later hand correction to
    satisfy an undo is exactly how the `C2837531` substitution link was destroyed
    twice during the backfill.
    """

    __tablename__ = "write_batch_rows"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("write_batches.id", ondelete="CASCADE"))
    table_name: Mapped[str] = mapped_column(String(60))
    row_id: Mapped[int] = mapped_column(Integer)
    op: Mapped[str] = mapped_column(String(10))  # insert | update | delete
    before: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # NULL for insert
    after_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)  # NULL for delete

    batch: Mapped[WriteBatch] = relationship(back_populates="rows")

    __table_args__ = (
        Index("ix_wbr_batch", "batch_id"),
        Index("ix_wbr_row", "table_name", "row_id"),
    )



class RowChange(Base):
    """One row changed in the database, as the database saw it (decision 0089).

    Written ONLY by the `row_change_capture` trigger (`services/row_changes.py`),
    never through the ORM, so nothing escapes it: a cascade Postgres runs
    itself, a bulk `UPDATE`, a script. `old` holds what an undo needs to put
    back — the whole row of a delete, the prior values of the columns an update
    changed. `new` holds what the change left, for the "changed since?" guard:
    the whole row of an insert, the new values of an update; a long value is
    kept as {"$md5": ...}. Secret columns are never stored.
    """

    __tablename__ = "row_changes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    # The request's id, or "tx:<transaction id>" for work no request started.
    group_key: Mapped[str] = mapped_column(String(48))
    request_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # No foreign key: a deleted account's history stays readable.
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor: Mapped[str] = mapped_column(String(100), default="", server_default="")
    # browser | token | mcp | job — who drove the request
    client: Mapped[str] = mapped_column(String(20), default="", server_default="")
    table_name: Mapped[str] = mapped_column(String(64))
    op: Mapped[str] = mapped_column(String(1))  # I | U | D
    pk: Mapped[dict] = mapped_column(JSONB)
    old: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    new: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        Index("ix_row_changes_group", "group_key"),
        Index("ix_row_changes_row", "table_name", "pk"),
        Index("ix_row_changes_user_at", "user_id", "at"),
    )


class ChangeUndo(Base):
    """A request that was undone, and the request that undid it (decision 0089)."""

    __tablename__ = "change_undos"

    id: Mapped[int] = mapped_column(primary_key=True)
    group_key: Mapped[str] = mapped_column(String(48), index=True)
    undo_group_key: Mapped[str] = mapped_column(String(48))
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor: Mapped[str] = mapped_column(String(100), default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ImportRun(Base):
    __tablename__ = "import_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="running")
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    report: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


# ------------------------------------------------------------- price ladders
class ComponentPricePoint(Base):
    """Full supplier price ladder, one row per quantity break. Unlike the
    legacy 3-point ComponentPrice summary (kept for KiCad symbol injection),
    these rows carry every tier with its own currency and refresh date, so
    project BOMs can price any production volume exactly. `source` is a
    `Supplier.name` (decision 0055). JLCPCB and LCSC rows are replaced
    wholesale on refresh; every other source is typed by hand and never
    touched by the robot. "Manual" (and "Pool average (landed)") are legacy
    rows that name no supplier; they rank before every supplier."""

    __tablename__ = "component_price_points"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"))
    source: Mapped[str] = mapped_column(String(50), default="LCSC")
    qty_from: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(10), default="USD")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("component_id", "source", "qty_from", name="uq_price_point"),
    )


class ComponentPriceHistory(Base):
    """Append-only historical pricing. One row = the component's COMPLETE
    effective point set (all sources — LCSC ladder + manual levels, or points
    synthesized from the legacy summary for ladder-less parts) at
    `recorded_at`; `points` = [{source, qty_from, unit_price, currency, rank}].
    `rank` is the source's place in the supplier order in effect when the row
    was written (decision 0055), so a run is priced by the order of ITS date;
    a row without `rank` predates the register and resolves with the old
    JLCPCB-hides-LCSC rule. A new row is appended only when the set actually
    changed (an empty list records a deletion). Production-run economics
    resolve prices from here by run date — latest row at-or-before the date,
    else the earliest after ("closest you can find"). Never mutate or delete
    rows."""

    __tablename__ = "component_price_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"), index=True)
    points: Mapped[list] = mapped_column(JSONB)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class ComponentSupply(Base):
    """Supplier availability bookkeeping. `stock` is LCSC retail stock
    (lcsc.com webshop); `jlc_stock` is JLCPCB assembly-parts stock
    (jlcpcb.com/parts) — the two are SEPARATE pools that routinely disagree
    (a part can be sold out on LCSC while JLCPCB holds 100k+ for assembly).
    Component-scoped, refreshed with the ladder and on explicit stock checks."""

    __tablename__ = "component_supply"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"), unique=True)
    stock: Mapped[int | None] = mapped_column(Integer, nullable=True)
    jlc_stock: Mapped[int | None] = mapped_column(Integer, nullable=True)
    moq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    order_multiple: Mapped[int | None] = mapped_column(Integer, nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------------------------------------------------------- supplier register
class Supplier(Base):
    """One place a part is bought — decision 0055. The register's ORDER
    (`position`, ascending) is the library-wide supplier order, which prices a
    part that sets no order of its own. `services/suppliers.py` owns it.

    `name` is the key a price refers to (`ComponentPricePoint.source`, and
    every `ComponentPriceHistory.points[].source`), so it never changes once
    created: a rename would detach every price and every snapshot that names
    it. `connector` names the robot that refreshes the supplier's prices
    ("jlcpcb", "lcsc"), or is empty for a supplier whose prices are typed."""

    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    website: Mapped[str] = mapped_column(String(300), default="", server_default="")
    notes: Mapped[str] = mapped_column(Text, default="", server_default="")
    connector: Mapped[str] = mapped_column(String(20), default="", server_default="")
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="user")


class ComponentSupplier(Base):
    """A component's link to one supplier: where it is bought and under which
    part number. NOT versioned — where a part is bought is not which part it
    is, so editing a link costs no verification (decision 0055).

    `position` is the component's OWN supplier order; NULL follows the library
    order. `origin` says where the link came from: "migrated" (the retired
    `Supplier N` properties), "lcsc_part" (follows the component's `LCSC Part`
    property, which stays authoritative for JLCPCB and LCSC) or "user"."""

    __tablename__ = "component_suppliers"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    part_number: Mapped[str] = mapped_column(String(100), default="", server_default="")
    url: Mapped[str] = mapped_column(String(500), default="", server_default="")
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    origin: Mapped[str] = mapped_column(String(20), default="user", server_default="user")
    # Decision 0107 item 15: how long this supplier takes, and how many it can
    # send at once, with where the figure came from and when it was read.
    # `qty_at_once` arrives `at_once_days` after the order (empty: 0); a
    # quantity beyond it takes `lead_days`. One distributor holding stock and
    # back-ordering the rest from its manufacturer is one link, not two.
    lead_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    qty_at_once: Mapped[int | None] = mapped_column(Integer, nullable=True)
    at_once_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lead_source: Mapped[str] = mapped_column(String(300), default="", server_default="")
    lead_as_of: Mapped[str] = mapped_column(String(10), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="user")

    supplier: Mapped[Supplier] = relationship()

    __table_args__ = (UniqueConstraint("component_id", "supplier_id", name="uq_component_supplier"),)


class ComponentAlternate(Base):
    """A part another part may stand in for, approved once on the library
    (decision 0108). ONE direction: `component_id` may be replaced by
    `alternate_id`. NOT versioned, like a supplier link: approving an
    alternate does not change which part a component is.

    `buy`: a purchase proposal for the part names this alternate. At most one
    per part. An approved alternate ends the standing substitution finding
    (0038 item 7) and counts as the part in a plan's balance."""

    __tablename__ = "component_alternates"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"), index=True)
    alternate_id: Mapped[int] = mapped_column(ForeignKey("components.id"), index=True)
    buy: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    #: `drop_in`: fits 1:1, so a production step may draw it on its own when
    #: the part runs short. `manual`: needs a change by hand (another hole, a
    #: rework), so a step draws it only when a person chooses it in the click,
    #: and the `note` says what to change. Feedback #2, 2026-12-09.
    kind: Mapped[str] = mapped_column(String(10), default="drop_in", server_default="drop_in")
    note: Mapped[str] = mapped_column(String(500), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="user")

    __table_args__ = (UniqueConstraint("component_id", "alternate_id", name="uq_component_alternate"),
                      CheckConstraint("component_id <> alternate_id", name="ck_component_alternate_self"))


class ProjectAlternateBlock(Base):
    """A project that refuses an approved alternate (decision 0108 item 4).
    `refs` empty: every position of the part in the project; otherwise the
    comma-separated designators where the circuit cares."""

    __tablename__ = "project_alternate_blocks"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("components.id"))
    alternate_id: Mapped[int] = mapped_column(ForeignKey("components.id"))
    refs: Mapped[str] = mapped_column(String(200), default="", server_default="")
    note: Mapped[str] = mapped_column(String(500), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="user")

    __table_args__ = (UniqueConstraint("project_id", "component_id", "alternate_id", "refs",
                                       name="uq_project_alternate_block"),)


# ---------------------------------------------------------- JLC private stock
class JlcStockItem(Base):
    """One part in the user's PRIVATE JLCPCB parts library (components JLC
    holds on consignment for assembly). Replaced wholesale on each sync from
    the JLCPCB OpenAPI; `raw` keeps the untouched API payload. Valuation is
    computed at sync time from the LCSC price ladder at the held quantity."""

    __tablename__ = "jlc_stock_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    lcsc: Mapped[str] = mapped_column(String(50), default="")
    description: Mapped[str] = mapped_column(String(500), default="")
    mpn: Mapped[str] = mapped_column(String(200), default="")
    manufacturer: Mapped[str] = mapped_column(String(200), default="")
    package: Mapped[str] = mapped_column(String(100), default="")
    qty: Mapped[int] = mapped_column(Integer, default=0)
    unit_price_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    component_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    raw: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RunSubstitution(Base):
    """A part FITTED on a batch in place of the one the design specifies.

    The design says what was specified; this says what went on the board. The
    two are separate facts with separate sources and separate correction paths,
    for the same reason a supplier's draw and the run that pays for it are
    separate rows ([0034](../../docs/decisions/0034-stock-moves-when-the-supplier-says-so.md)):
    the snapshot is a record of a moment and must never be rewritten to match
    what a factory did afterwards.

    **Keyed by DESIGNATOR, not by BOM line id.** `ProductionRun.overrides` —
    which this replaces for the substitution case — keyed on
    `b<SnapshotBomLine.id>`, and those ids belong to one snapshot, so every
    override silently stopped matching the next time the BOM was exported. A
    designator survives a re-export, which is what a substitution meant to
    carry into the next batch needs.

    **Per batch, per position.** Per device falls out of it: a device belongs to
    a batch, so what was fitted on the batch is what is in the device. A batch
    that split mid-run would need more than this, and none has.

    Found 2026-09-19 on CE_Dongle_V2 C1/C2: batches 7 and 8 were built with
    C7223 where the schematic says C110548 (KEMET T491D107K016AT). Nothing
    recorded it, so three months later 476 more of the superseded part were
    bought at $1.23 against a historic $0.34 — the design was still asking for
    it.
    """

    __tablename__ = "run_substitutions"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("production_runs.id", ondelete="CASCADE"))
    board: Mapped[str] = mapped_column(String(200), default="")
    variant: Mapped[str] = mapped_column(String(100), default="")
    #: The reference designator as the DESIGN numbers it. JLC's stored BOM for
    #: an old board can carry the pre-KiCad numbering (`C1` where the schematic
    #: says `C2`, `USB2` for `J1`), so `supplier_designator` keeps theirs.
    designator: Mapped[str] = mapped_column(String(100), default="")
    supplier_designator: Mapped[str] = mapped_column(String(100), default="")
    specified_component_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    specified_lcsc: Mapped[str] = mapped_column(String(50), default="")
    specified_mpn: Mapped[str] = mapped_column(String(200), default="")
    fitted_component_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fitted_lcsc: Mapped[str] = mapped_column(String(50), default="")
    fitted_mpn: Mapped[str] = mapped_column(String(200), default="")
    qty_per_device: Mapped[float] = mapped_column(Float, default=1.0)
    #: WHERE THE CHANGE WAS DEFINED — not who decided it. `supplier`: it lives
    #: in the supplier's own order and the platform read it from their BOM;
    #: `us`: somebody recorded it here by hand.
    #:
    #: It is NOT "the factory changed it" (user correction 2026-09-19). The
    #: common case is us picking a different part on the supplier's web page
    #: while placing the order — our decision, made outside the schematic, which
    #: is exactly why the design never caught up and why JLC reports
    #: `matchType: "update"`. Reading `supplier` as "ask the factory about it"
    #: sends the question to the wrong party. Either way the design still
    #: specifies the other part until `design_updated` says otherwise.
    source: Mapped[str] = mapped_column(String(20), default="supplier")
    #: WHO SUPPLIED the part, which is a different question and was being
    #: INFERRED from the absence of a draw. `supplier` — the factory's own
    #: stock, billed inside the assembly fee, so no draw can exist; `pool` —
    #: our consigned stock, so there is one; `both` when JLC says both.
    #: Inference was wrong in the other direction too: a part we supplied but
    #: never drew is a missing draw, and reading it as supplier-supplied would
    #: have hidden it.
    supplied_by: Mapped[str] = mapped_column(String(20), default="")
    #: JLC's own word for it (`shop` | `preSale` | `preSaleAndShop`), kept raw
    #: because the mapping above is ours and theirs may gain a value.
    supplier_source: Mapped[str] = mapped_column(String(40), default="")
    #: What proves it: the SMT order code, and JLC's `matchType` for the line.
    evidence: Mapped[str] = mapped_column(String(300), default="")
    #: TRUE while the design has not caught up. It is what makes a substitution
    #: a standing finding rather than a note nobody reads, and the only thing
    #: that would have stopped the 2026-08-06 purchase.
    design_updated: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[str] = mapped_column(String(100), default="")
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    #: The assembly step that recorded it, when "Record assembly" did (0072).
    step_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        UniqueConstraint("run_id", "board", "variant", "designator",
                         name="uq_run_substitution_position"),
    )


class JlcStockChange(Base):
    """One movement in JLCPCB's OWN inventory ledger for one private-library part.

    The only place JLC states WHY a quantity moved, and the only source for a
    movement no document reports: on 2024-10-22 JLC took 8 pieces of C965790 and
    3 of C778132 "up to complete SMT order" under code `T241022013`, which
    appears on no invoice and in no BOM. A cancelled purchase is equally visible
    here by ABSENCE — lot 754166 settled 3,470 LEDs and the ledger records no
    receipt for them.

    `qty_before + change_qty == qty_after` on every row JLC has returned, so the
    ledger replays to the balance `jlc_stock_items.qty` reports, and a part whose
    ledger does not replay is a fetch problem, not an accounting one.

    Rows are immutable at JLC and keyed by `customerPresaleStockChangeKeyId`, so
    a sync UPSERTS and never replaces wholesale — unlike `JlcStockItem`, which is
    a balance and is rewritten every time.
    """

    __tablename__ = "jlc_stock_changes"

    id: Mapped[int] = mapped_column(primary_key=True)
    change_key_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    stock_key_id: Mapped[int] = mapped_column(BigInteger, index=True)
    lcsc: Mapped[str] = mapped_column(String(50), default="", index=True)
    mpn: Mapped[str] = mapped_column(String(200), default="")
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    qty_before: Mapped[int] = mapped_column(Integer, default=0)
    change_qty: Mapped[int] = mapped_column(Integer, default=0)
    qty_after: Mapped[int] = mapped_column(Integer, default=0)
    paid_usd: Mapped[float] = mapped_column(Float, default=0.0)
    # `bussinessCode` (JLC's spelling): POB…/SIP… for a parts order, SMT… for an
    # assembly order, T… for a warehouse action. `business_type` is JLC's
    # `bussinessType`: 5 = parts order, 4 = SMT order, 10 = warehouse pick, as
    # observed across the account — unlisted values are kept, never guessed at.
    business_code: Mapped[str] = mapped_column(String(60), default="", index=True)
    business_type: Mapped[int] = mapped_column(Integer, default=0)
    change_type: Mapped[int] = mapped_column(Integer, default=0)
    change_status: Mapped[int] = mapped_column(Integer, default=0)
    remark: Mapped[str] = mapped_column(String(500), default="")
    raw: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_jlc_stock_changes_part_time", "lcsc", "changed_at"),
    )


class JlcImport(Base):
    """A fetched JLC payload, staged before anything is decided or written.

    Exists so the decision UI is not a live scraper: computing proposals for 35
    invoices means re-deriving panel factors and run candidates on every page
    load, and re-fetching them from JLC would take a minute and depend on a
    session that may be dead. The payload is kept verbatim — JLC's shape is
    undocumented and unversioned, so the raw response IS the evidence, exactly
    as `JlcStockItem.raw` is.

    `status` is the decision state of the FETCH, not of the money:
      `staged`   — fetched, nothing decided
      `imported` — a cost document was created from it
      `skipped`  — deliberately not imported
    Keyed `(kind, external_id)` so re-syncing refreshes a row rather than
    appending one.
    """

    __tablename__ = "jlc_imports"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), default="assembly")  # assembly | parts
    external_id: Mapped[str] = mapped_column(String(100), default="")  # W… / POB…
    invoice_no: Mapped[str] = mapped_column(String(100), default="")
    doc_date: Mapped[str] = mapped_column(String(20), default="")
    total_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    presale_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="staged")
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Panelisation per smtOrderCode, from `orderCenter/selectPersonOrder`. Cached
    # here because it lives on a DIFFERENT endpoint from the invoice, and the
    # decision queue would otherwise make one extra round trip per batch on every
    # page load. Shape: {smtOrderCode: {panel_factor, panels, devices, pcb_order}}.
    panel_info: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # JLC's own per-(order, part) BOM result, from `smtOrder/getSmtOrderDetail`.
    # It carries `componentSource` — `preSale` (drawn from YOUR consigned stock),
    # `shop` (JLC supplied and charged for it) or `preSaleAndShop`. Without it a
    # draw silently assumes every part came out of the pool, which is how parts
    # JLC supplied itself were charged to the pool twice. Shape:
    # {smtOrderCode: [{lcsc, mpn, qty, componentSource, ...}]}.
    bom_info: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    #: JLC's OWN status for the batch, copied from the order listing every sync:
    #: `shipped` | `inProduction` | `cancelled` | `waitPay` | `waitReview`.
    #:
    #: Kept apart from `status`, which is OUR lifecycle (staged -> imported).
    #: A cancelled order is never invoiced, and neither is one still in
    #: production, so `payload == {}` cannot tell them apart — three batches sat
    #: in "not imported" indefinitely with nothing to import. The listing
    #: `sync_stage` already fetches carries the answer and was discarding it.
    jlc_status: Mapped[str] = mapped_column(String(20), default="", server_default="")
    # Per-order fee breakdown from `orderCenter/selectPersonOrderDetail` — the
    # ONLY place JLC itemizes an order's price (`orderCountTolls` for PCB
    # orders, `smtPriceInfo` for assembly orders; the invoice endpoint prints
    # one figure per line). Raw tolls are kept verbatim, same policy as
    # `payload`. Shape: {"orders": {<orderCode>: {kind, board, dummy, paicl,
    # carriage, tariff, tolls|spi}}}.
    fee_info: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("kind", "external_id", name="uq_jlc_import_source"),
    )


class JlcOrderDecision(Base):
    """What the operator decided about ONE JLC assembly order.

    Separate from the money it moves, and keyed on the supplier's own
    `smtOrderCode`, so the decision survives re-import, re-fetch and document
    deletion — decide once, and every later invoice or credit note for the same
    order self-attributes.

    `outcome`:
      `link_run`  — charge it to `run_id`
      `external`  — a project outside this platform: stock movement only, no owner
      `pending`   — seen, not yet decided

    `panel_factor` is stored because it is DERIVED (from BOM votes) rather than
    given: JLC's own quantity is panels when the order was panelised and there is
    no field saying so, so the factor is a conclusion worth keeping alongside the
    evidence that produced it.
    """

    __tablename__ = "jlc_order_decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    smt_order_code: Mapped[str] = mapped_column(String(60), default="")
    batch_num: Mapped[str] = mapped_column(String(60), default="")
    outcome: Mapped[str] = mapped_column(String(20), default="pending")
    run_id: Mapped[int | None] = mapped_column(ForeignKey("production_runs.id"), nullable=True)
    panel_factor: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[str] = mapped_column(String(20), default="")  # what the robot proposed
    decided_by: Mapped[str] = mapped_column(String(100), default="")
    note: Mapped[str] = mapped_column(String(500), default="")
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("smt_order_code", name="uq_jlc_decision_order"),
    )


class JlcWebSession(Base):
    """Browser session for JLCPCB's WEB API — a SINGLETON row (id=1).

    Separate from the JOP credentials in `settings` because it is a different
    authority with a different lifetime: the official partner API has no PCBA
    surface at all, so per-assembly-order component consumption is reachable
    only through the endpoints the user-center SPA calls, which authenticate
    with real browser cookies (see `services/jlc_web.py`).

    `cookies_enc` holds the whole pasted blob encrypted (crypto.py Fernet,
    same as `Project.git_token_enc`) rather than parsed columns, because JLC
    can add cookies at any time and a session is only useful intact. It is
    decryptable — the client needs the cleartext to send — but never leaves
    the API: responses expose only whether a session is set and when it last
    worked.

    `last_ok_at` is the honest liveness signal. Cookies present is NOT the
    same as cookies working: the session dies server-side (HTTP 460) with no
    local warning, so the UI must distinguish "configured" from "verified".
    """

    __tablename__ = "jlc_web_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    cookies_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    label: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When the session was first observed DEAD, and what JLC said. Recorded
    # because the session's real lifetime is unknown and worth learning: the
    # 30-minute figure everyone assumes belongs to `secretkey` and `XSRF-TOKEN`,
    # both of which this client already renews by itself. One session was measured
    # alive for 3.15 hours. `died_at - updated_at` is the only way to find out
    # whether JLC expires on IDLE (in which case the keep-alive below makes the
    # problem disappear) or on an ABSOLUTE cap (in which case nothing local can).
    died_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(String(300), default="")
    # Successful keep-alive touches on the CURRENT session, so a long-lived one is
    # visible as evidence rather than anecdote.
    keepalive_count: Mapped[int] = mapped_column(Integer, default=0)


# ----------------------------------------------------------- exchange rates
class ExchangeRate(Base):
    """One row per currency: how many USD one unit is worth. source="auto"
    rows are refreshed daily (frankfurter.app / ECB); source="manual" rows
    are pinned by the user and never overwritten by the robot."""

    __tablename__ = "exchange_rates"

    id: Mapped[int] = mapped_column(primary_key=True)
    currency: Mapped[str] = mapped_column(String(10), unique=True)
    rate_usd: Mapped[float] = mapped_column(Float)  # 1 <currency> = rate_usd USD
    source: Mapped[str] = mapped_column(String(20), default="auto")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ExchangeRateHistory(Base):
    """Append-only FX history — one row per (currency, change). Run economics
    convert historical prices with the rate closest to the run date, same
    resolution rule as ComponentPriceHistory. Never mutate or delete rows."""

    __tablename__ = "exchange_rate_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    currency: Mapped[str] = mapped_column(String(10), index=True)
    rate_usd: Mapped[float] = mapped_column(Float)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# ----------------------------------------------------------------- projects
class GitCredential(Base):
    """One git hosting ACCOUNT's access token, shared by every project on it.

    The token used to live on the project row, one copy per project. Three
    projects pointing at the same GitHub account therefore held three copies of
    one secret, rotating it meant editing three projects, and nothing compared
    them — so production carried one project (`CE_Aqua_V2`) whose copy had been
    revoked while its two siblings worked. It surfaced only as a fetch failing
    with "could not read Username", which reads like a prompt bug rather than a
    dead credential, and it went unnoticed long enough that the project also
    lost its git mirror (decision 0009, 2026-09-12).

    A credential is the account, named by a human. A project points at one.
    Rotating a token is then one edit in one place, and a token cannot differ
    between two projects that are supposed to share it, because there is only
    one row.
    """

    __tablename__ = "git_credentials"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    # Informational only — the token is the whole credential. But a list of
    # secrets with no owner on it is unusable the moment there is more than
    # one, which is exactly the state this table exists to end.
    host: Mapped[str] = mapped_column(String(200), default="")
    username: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    # Fernet-encrypted with SECRET_KEY; never returned by the API.
    token_enc: Mapped[str] = mapped_column(Text)
    # Set by the Check action: whether the provider accepted it, and when.
    # A credential nobody has tested is not claimed to be good.
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    check_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    check_detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="user")

    projects: Mapped[list["Project"]] = relationship(back_populates="git_credential")


class Company(Base):
    """One of the user's companies: 7Sigma (sole proprietorship) and 9SIGMA
    (sp. z o.o., from 2024-07-22). Decision 0063.

    A project belongs to a company over time (`ProjectOwnership`); a batch, a
    sales order and a supplier invoice each name their own company, because
    history does not follow one rule (a batch made before 9Sigma existed, an
    order sold by the other company). The seller data here prints on the
    invoices the platform issues; a bank account lives in the database only,
    never in code or fixtures."""

    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(20), unique=True)          # '7sigma' | '9sigma'
    name: Mapped[str] = mapped_column(String(100))                     # short, for screens
    legal_name: Mapped[str] = mapped_column(String(300), default="")
    nip: Mapped[str] = mapped_column(String(20), unique=True)          # digits only
    address_l1: Mapped[str] = mapped_column(String(300), default="")
    address_l2: Mapped[str] = mapped_column(String(300), default="")
    country: Mapped[str] = mapped_column(String(2), default="PL")
    email: Mapped[str] = mapped_column(String(200), default="")
    place_of_issue: Mapped[str] = mapped_column(String(100), default="")
    issuer_name: Mapped[str] = mapped_column(String(200), default="")
    bank_name: Mapped[str] = mapped_column(String(200), default="")
    bank_account: Mapped[str] = mapped_column(String(64), default="")
    swift: Mapped[str] = mapped_column(String(20), default="")
    payment_terms_days: Mapped[int] = mapped_column(Integer, default=14)
    started_on: Mapped[str] = mapped_column(String(10), default="")    # ISO date; '' = always
    # Decision 0066: whether the platform issues this company's sales invoices.
    # 9SIGMA has its own invoicing system and is only READ from KSeF.
    issues_invoices: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Decision 0068: how income tax is estimated on the company page. "" means
    # not stated, and then no tax is estimated: pit_linear | pit_scale | lump |
    # cit_9 | cit_19. `lump_rate` is the ryczałt percentage on revenue.
    # 2026-10-06: what the company IS decides its income tax. A sole trader
    # pays PIT (linear, scale or lump sum); a company (sp. z o.o.) pays CIT.
    legal_form: Mapped[str] = mapped_column(String(20), default="", server_default="")   # sole_trader | company
    tax_form: Mapped[str] = mapped_column(String(20), default="", server_default="")
    lump_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UserCompany(Base):
    """A user belongs to a company and sees its projects (decision 0063). An
    admin sees every company whether or not it holds a membership."""

    __tablename__ = "user_companies"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True)


class ProjectOwnership(Base):
    """Which company owns a project FROM a date (decision 0063). The owner on a
    day is the row with the latest `from_date` on or before it; a move adds a
    row and never edits one, so the books can always say who owned the project
    when an invoice was issued."""

    __tablename__ = "project_ownership"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    from_date: Mapped[str] = mapped_column(String(10))                 # ISO date
    note: Mapped[str] = mapped_column(String(500), default="")
    created_by: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("project_id", "from_date", name="uq_project_ownership_day"),)


class Project(Base):
    """A KiCad design project tracked from a git repository."""

    __tablename__ = "projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    git_url: Mapped[str] = mapped_column(String(500))
    # The named account this project authenticates as. NULL means it uses its
    # own `git_token_enc`, or nothing at all for a public repo.
    git_credential_id: Mapped[int | None] = mapped_column(
        ForeignKey("git_credentials.id"), nullable=True, index=True
    )
    # A token typed on THIS project, for a one-off repo that does not warrant a
    # named account. Fernet-encrypted with SECRET_KEY; never returned by the
    # API. `git_credential_id` WINS when both are set — a project shows which
    # of the two it is using, so the pair can never be ambiguous the way two
    # silent copies of one secret were (decision 0010).
    git_token_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    default_branch: Mapped[str] = mapped_column(String(100), default="main")
    # Overrides settings.default_currency for this project's cost totals.
    display_currency: Mapped[str | None] = mapped_column(String(10), nullable=True)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # The process version a NEW batch resolves to (decision 0074). Not the
    # highest published one: a version published for the history of older
    # devices is never current. A plain integer like `current_version_id`.
    current_process_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    git_credential: Mapped["GitCredential | None"] = relationship(back_populates="projects")
    snapshots: Mapped[list["ProjectSnapshot"]] = relationship(
        back_populates="project", order_by="ProjectSnapshot.created_at.desc()"
    )


class ProjectSnapshot(Base):
    """An ingested git ref (immutable — keyed by commit sha). Holds the
    discovered KiCad boards (a repo may contain several .kicad_pro), their
    variants, and the extracted BOM lines. Renders are cached in MinIO keyed
    by sha, so they never invalidate."""

    __tablename__ = "project_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    sha: Mapped[str] = mapped_column(String(40))
    # Human label at ingest time: tag name, branch name, or short sha.
    ref_name: Mapped[str] = mapped_column(String(200), default="")
    is_tag: Mapped[bool] = mapped_column(Boolean, default=False)
    commit_message: Mapped[str] = mapped_column(Text, default="")
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|ingesting|ready|error
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # [{name, dir, pro, sch, pcb, variants: [{name, description}], layers: [...]}]
    boards: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    report: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    project: Mapped[Project] = relationship(back_populates="snapshots")
    bom_lines: Mapped[list["SnapshotBomLine"]] = relationship(
        back_populates="snapshot", cascade="all, delete-orphan"
    )

    __table_args__ = (UniqueConstraint("project_id", "sha", name="uq_snapshot_sha"),)


class SnapshotBomLine(Base):
    """One grouped BOM line as extracted by kicad-cli for a given board and
    variant ("" = KiCad's default variant). component_id is a soft pointer to
    the matched library component (matched by ${SYMBOL_NAME}, then LCSC)."""

    __tablename__ = "snapshot_bom_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("project_snapshots.id"))
    board: Mapped[str] = mapped_column(String(200))
    variant: Mapped[str] = mapped_column(String(100), default="")
    position: Mapped[int] = mapped_column(Integer, default=0)
    refs: Mapped[str] = mapped_column(Text, default="")
    qty: Mapped[int] = mapped_column(Integer, default=0)
    value: Mapped[str] = mapped_column(String(500), default="")
    footprint: Mapped[str] = mapped_column(String(500), default="")
    lcsc: Mapped[str] = mapped_column(String(50), default="")
    mpn: Mapped[str] = mapped_column(String(200), default="")
    manufacturer: Mapped[str] = mapped_column(String(200), default="")
    symbol_name: Mapped[str] = mapped_column(String(200), default="")
    symbol_library: Mapped[str] = mapped_column(String(200), default="")
    dnp: Mapped[bool] = mapped_column(Boolean, default=False)
    exclude_from_bom: Mapped[bool] = mapped_column(Boolean, default=False)
    exclude_from_board: Mapped[bool] = mapped_column(Boolean, default=False)
    component_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The "7S Version" field the generator bakes into every emitted symbol
    # ("c5 s3 f7") as it appeared in the schematic at this commit — the answer
    # to "which component version was this board actually drawn with", straight
    # from the committed source rather than inferred later. Empty on lines whose
    # symbols predate the field. (Added by startup migration.)
    lib_version: Mapped[str] = mapped_column(String(60), default="", server_default="")

    snapshot: Mapped[ProjectSnapshot] = relationship(back_populates="bom_lines")


class ProjectCostRevision(Base):
    """Immutable revision of a project's manual cost data — the cost items
    AND extra BOM items visible at a given commit, versioned together.

    Each revision is anchored at the git commit (snapshot) where it was
    created and applies from that commit FORWARD: the revision in effect for
    a snapshot S is the one with the latest effective_committed_at that is
    <= S's commit date (anchor sha "" / committed_at NULL = "since the
    beginning of time" — migrated pre-versioning data and edits made with no
    snapshot context). Editing the list while viewing commit Y copies the
    items visible at Y into a new revision anchored at Y (copy-on-write);
    further edits at Y mutate that same revision in place. Commits before Y
    keep the older revision — changes never propagate backward."""

    __tablename__ = "project_cost_revisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    effective_sha: Mapped[str] = mapped_column(String(40), default="")
    effective_ref: Mapped[str] = mapped_column(String(200), default="")
    effective_committed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("project_id", "effective_sha", name="uq_cost_rev_anchor"),
    )


class ProjectExtraBomItem(Base):
    """Manually added BOM line (per device): parts that exist outside the
    schematic — cables, enclosures, fasteners. Either links a component
    (including BOM-only, in_library=False parts — priced via its ladder) or
    carries a freehand unit price. Rows belong to a ProjectCostRevision —
    the commit-anchored version of the whole manual cost list."""

    __tablename__ = "project_extra_bom_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    # Nullable only for the startup migration; every code path sets it.
    revision_id: Mapped[int | None] = mapped_column(
        ForeignKey("project_cost_revisions.id"), nullable=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    label: Mapped[str] = mapped_column(String(300))
    qty: Mapped[float] = mapped_column(Float, default=1.0)  # per device
    component_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    manufacturer: Mapped[str] = mapped_column(String(200), default="")
    mpn: Mapped[str] = mapped_column(String(200), default="")
    unit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(10), default="USD")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProjectCostItem(Base):
    """Free-form manufacturing cost line — PCB fab, assembly, enclosure
    rework, programming, ... Keys are NOT hardcoded; the label is free text.
    basis: "per_device" or "per_run" (amortized over the run quantity).
    Rows belong to a ProjectCostRevision (commit-anchored list version)."""

    __tablename__ = "project_cost_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    # Nullable only for the startup migration; every code path sets it.
    revision_id: Mapped[int | None] = mapped_column(
        ForeignKey("project_cost_revisions.id"), nullable=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    label: Mapped[str] = mapped_column(String(300))
    basis: Mapped[str] = mapped_column(String(20), default="per_device")  # per_device|per_run
    price: Mapped[float] = mapped_column(Float, default=0.0)
    # Optional quantity breaks, mirroring ComponentPricePoint's qty_from
    # convention: [{"qty_from": int, "price": float}] sorted ascending. The
    # step with the largest qty_from <= run volume overrides `price` (which
    # acts as the qty-1 tier). Same item currency applies to all steps.
    steps: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    currency: Mapped[str] = mapped_column(String(10), default="USD")
    company: Mapped[str] = mapped_column(String(200), default="")
    mpn: Mapped[str] = mapped_column(String(200), default="")
    # Production-step identity from services/cost_steps.py ("pcba:setup",
    # "final:device", ...). An invoice line billed under the same step key IS
    # this item's actual — the plan-vs-actual match keys on it, never on labels.
    # Empty = a free-form item matched only by explicit `c<id>` links.
    step_key: Mapped[str] = mapped_column(String(40), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProjectNote(Base):
    """Free-form project notes — gathered information, decisions, links.
    Notes are PROJECT-scoped (never filtered by the selected revision); sha /
    ref_name only record which commit was being viewed when the note was
    written. (Columns added by startup migration on existing DBs.)"""

    __tablename__ = "project_notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    author: Mapped[str] = mapped_column(String(100), default="user")
    body: Mapped[str] = mapped_column(Text)
    sha: Mapped[str] = mapped_column(String(40), default="", server_default="")
    ref_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------- production runs
class ProductionRun(Base):
    """A physical production batch. Economics are computed ON DEMAND from
    historical pricing (ComponentPriceHistory / ExchangeRateHistory) resolved
    at the run's date — see project_bom.run_effective; `overrides` layers user
    corrections (final negotiated prices, changed quantities, extra lines) on
    top by line key. `frozen` is a LEGACY blob from the old freeze-at-creation
    model — kept for archival, no longer written or read."""

    __tablename__ = "production_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    label: Mapped[str] = mapped_column(String(200))
    snapshot_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    board: Mapped[str] = mapped_column(String(200), default="")
    variant: Mapped[str] = mapped_column(String(100), default="")
    qty: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(30), default="planned")
    run_date: Mapped[str] = mapped_column(String(20), default="")  # ISO date, free
    notes: Mapped[str] = mapped_column(Text, default="")
    frozen: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    overrides: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Dormant: nothing reads or writes these two since 2026-11-07. A batch's process
    # names its procedures (decision 0076). The columns stay because old journal rows
    # name them, and a reversal must still find them.
    deployment_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deployment_channel: Mapped[str] = mapped_column(String(40), default="")
    # Must a unit of THIS batch pass the project's test to count as programmed?
    # The requirement belongs to the batch, not to the project: "batch 9 was
    # tested, batch 10 was not" is a real sentence, and a project-wide switch
    # re-judged 555 finished devices every time it moved (user decision
    # 2026-09-16). A new batch takes its default from the project's active test
    # deployment; every programming run then COPIES the answer, so changing
    # this later cannot re-judge units already made.
    requires_test: Mapped[bool] = mapped_column(Boolean, default=False)
    # Decisions 0058/0059. The process version this batch resolved when it was
    # created (soft pointer). A batch that has one is CRAFTED: its units are
    # twins, it holds one assembly order, and its BOM draw is refused.
    process_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Decision 0063: the company that made the batch. Copied from the project's
    # owner on the batch date when the batch is created, and kept: a batch
    # made before a project moved stays with the company that made it.
    company_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Decision 0059 §7. The STACK the programming bench names twins from:
    # "<origin run id>:<stack key>". A stack may belong to another batch of the
    # project — a twin moves to the batch that programs it. Empty = no stack
    # selected; a device programmed then is a gap.
    bench_stack: Mapped[str] = mapped_column(String(400), default="", server_default="")
    # Decision 0059 §13. The origin-batch share per twin, frozen when the books
    # close (decision 0044); NULL while the batch is open, so it is computed.
    closed_twin_share_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    # --- baseline pinning: without these, a later cost edit or a qty change
    # silently rewrites what a historical run "expected". All soft pointers.
    plan_revision_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    plan_frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    plan_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Units that actually passed. Actual per-device cost divides by THIS, not by
    # the planned qty; can be filled from ProgrammingRun outcomes.
    qty_good: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # --- the SALE side, so income and margin sit next to cost.
    # A price per device, not a batch total: the batch total is derived, and a
    # per-device figure survives a quantity correction. `sale_currency` empty =
    # the project's display currency. `qty_sold` is what the customer was billed
    # for, which is not always what passed test (samples, held-back stock), so
    # revenue divides by it rather than by qty_good.
    sale_unit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    sale_currency: Mapped[str] = mapped_column(String(10), default="")
    qty_sold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    customer: Mapped[str] = mapped_column(String(200), default="")
    order_ref: Mapped[str] = mapped_column(String(200), default="")  # customer's PO / order no
    order_date: Mapped[str] = mapped_column(String(20), default="")  # ISO date, like run_date
    # --- CLOSING THE BOOKS on a batch (decision 0044).
    #
    # Set, and this batch's cost stops being editable in place: every document
    # that charges it AND predates the close is refused by
    # `run_actuals.closed_lock`, and the only way to change the figure is a
    # CORRECTION document dated when the correction was made. Nothing is locked
    # until somebody closes a batch, so an open batch behaves exactly as before.
    #
    # Only DIRECT costs are protected here. A `part` line feeding the pool is
    # already harmless to a closed batch, because its draws snapshot
    # `unit_cost_usd` at draw time — locking pool invoices would block ordinary
    # stock corrections and buy nothing.
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by: Mapped[str] = mapped_column(String(100), default="")
    #: What the batch cost at the moment it was closed, and over how many units.
    #: A later correction is then a VISIBLE variance against the figure that was
    #: quoted, instead of a number that reads as though it was always this way.
    #: `closed_units` is the `produced` count at that moment (decision 0043), so
    #: `closed_cost_usd / closed_units` is the per-device cost as it stood.
    closed_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    closed_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Decision 0107: the plan a planned batch belongs to. While `status` is
    # `planned`, the plan decides its snapshot and the batch's nodes its dates.
    plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    attachments: Mapped[list["RunAttachment"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    devices: Mapped[list["RunDevice"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )


class ProductionFileSet(Base):
    """Versioned set of production files (gerbers, JLC BOM/CPL) attached to a
    production run. Immutable versions: importing from the repo's production/
    dir, uploading replacements, or generating a kicad-cli fab bundle each
    create a NEW version; the highest version_no is current."""

    __tablename__ = "run_production_sets"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("production_runs.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(20))  # repo | upload | generated
    comment: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    files: Mapped[list["ProductionFile"]] = relationship(
        back_populates="pset", cascade="all, delete-orphan", order_by="ProductionFile.filename"
    )

    __table_args__ = (UniqueConstraint("run_id", "version_no", name="uq_production_set_version"),)


class ProductionFile(Base):
    """One file in a production set. kind: jlc_bom | jlc_cpl | gerber_zip |
    gerber | drill | other. Gerber zips are ALSO stored extracted (kind
    gerber/drill, extracted=True) so the gerber viewer can address layers."""

    __tablename__ = "run_production_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    set_id: Mapped[int] = mapped_column(ForeignKey("run_production_sets.id"))
    filename: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(20), default="other")
    extracted: Mapped[bool] = mapped_column(Boolean, default=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    minio_key: Mapped[str] = mapped_column(String(500))

    pset: Mapped[ProductionFileSet] = relationship(back_populates="files")


class RunAttachment(Base):
    """File attached to a production run OR to a supplier document (serial-number
    lists, scanned invoices, test reports). Bytes live in MinIO under the stored key.

    Exactly one owner is set. A document attachment must NOT be stored under the
    run's MinIO prefix even when the document names a run: `delete_run` wipes that
    prefix, and a financial record's evidence has to outlive the run — the same
    reason `RunCostDocument` is owned by the project rather than the run.
    """

    __tablename__ = "run_attachments"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("production_runs.id"), nullable=True)
    # Soft pointer, mirroring `RunCostDocument.attachment_id` in the other direction.
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    filename: Mapped[str] = mapped_column(String(300))
    content_type: Mapped[str] = mapped_column(String(100), default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    minio_key: Mapped[str] = mapped_column(String(500))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[ProductionRun | None] = relationship(back_populates="attachments")


class RunDevice(Base):
    """Structured serial-number registry: one row per produced device.

    This is the batch's PLANNED list — serials entered by hand for a run. It is
    deliberately NOT the flashing identity: a device that fails programming has
    no serial yet, and the same physical unit can be reprogrammed under another
    run. Reality is recorded by DeviceUnit (keyed by MAC) + ProgrammingRun; the
    two are reconciled by serial for a per-batch coverage report.
    """

    __tablename__ = "run_devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("production_runs.id"))
    serial: Mapped[str] = mapped_column(String(200))
    note: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[ProductionRun] = relationship(back_populates="devices")

    __table_args__ = (UniqueConstraint("run_id", "serial", name="uq_run_serial"),)


# ------------------------------------------- production cost actuals (post factum)
class RunCostDocument(Base):
    """A supplier document whose cost is split across production runs —
    invoice, proforma, receipt, credit note or correction.

    Owned by the PROJECT, not the run (`run_id` is optional), for three
    reasons: an invoice can cover several runs or stock for later; costs like
    certification or tooling belong to no run at all; and a financial record
    must survive `delete_run`, which hard-deletes and wipes its MinIO prefix.

    FX is pinned at entry (`fx_rate_usd`, plus the converted `display_amount`)
    because `fx.convert` pivots through USD and `Project.display_currency` is
    editable — and because historical invoices predate the rate history
    entirely (it starts 2026-07-19).
    """

    __tablename__ = "run_cost_documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    # NULL = a SHARED document that belongs to no single project: one JLC parts
    # invoice routinely covers several products (e.g. Dongle + Aqua), and the
    # components land in a company-wide pool that every project draws from.
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), nullable=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("production_runs.id"), nullable=True)
    # Decision 0063: the company that was BILLED (the buyer on the invoice), and
    # how that was found — the invoice's own tax id, a supplier's billing data,
    # the date (before 9Sigma existed), or a person. The bill-to wins over the
    # ship-to and over the folder the file sits in.
    company_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    company_source: Mapped[str] = mapped_column(String(40), default="")
    # Decision 0064: on an in-house transfer (`doc_type='transfer'`) the
    # company that SENT the stock. `company_id` is the one that received it.
    counterparty_company_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Decision 0067: the seller's tax id as the invoice states it (a KSeF import
    # fills it). Two sellers may print the same invoice number.
    seller_tax_id: Mapped[str] = mapped_column(String(40), default="")
    doc_type: Mapped[str] = mapped_column(String(20), default="invoice")
    supplier: Mapped[str] = mapped_column(String(200), default="")
    doc_number: Mapped[str] = mapped_column(String(100), default="")
    # Supplier's own order id (JLC "Batch No" POB0…) — the idempotency key on import.
    external_id: Mapped[str] = mapped_column(String(100), default="")
    doc_date: Mapped[str] = mapped_column(String(20), default="")  # ISO date, like run_date
    paid_at: Mapped[str] = mapped_column(String(20), default="")
    currency: Mapped[str] = mapped_column(String(10), default="USD")
    fx_rate_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    fx_rate_display: Mapped[float | None] = mapped_column(Float, nullable=True)
    display_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    tax_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    attachment_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr → run_attachments
    #: This document CORRECTS an earlier one (decision 0044). A soft pointer, like
    #: every other cross-reference here, so deleting the original cannot take the
    #: correction with it.
    #:
    #: A correction is an ordinary document in every other respect — it
    #: reconciles, it assigns, it feeds the pool or a run — so no money path
    #: special-cases it. That is the point: once a batch is closed, its documents
    #: stop being editable and the ONLY way to move its cost is to write a new
    #: document, dated when the correction was made, that says what changed. A
    #: credit is simply a negative line. The original keeps its printed figures
    #: forever, exactly as a split parent does.
    corrects_document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Decision 0079: when the accountant got this document, and how (mail,
    # kpir = she booked it, manual, history). A KSeF document needs no row:
    # the accountant reads KSeF (services/accountant.state).
    accountant_sent_at: Mapped[str] = mapped_column(String(10), default="", server_default="")
    accountant_sent_via: Mapped[str] = mapped_column(String(20), default="", server_default="")
    accountant_sent_ref: Mapped[str] = mapped_column(String(200), default="", server_default="")
    # Decision 0084: the invoice's tax data, in the KSeF (FA(3)) structure the
    # sales side already uses. `total_amount` and `tax_amount` stay the net and
    # the VAT in `currency`; these add what the books need beside them.
    #: P_6, the day of the delivery or the service ("" = the issue date).
    sale_date: Mapped[str] = mapped_column(String(10), default="", server_default="")
    #: The payment term (Platnosc/TerminPlatnosci).
    due_date: Mapped[str] = mapped_column(String(10), default="", server_default="")
    #: The day the buyer RECEIVED it: for a KSeF invoice the day KSeF gave it
    #: its number (art. 106na ust. 3 of the VAT act). "" = the issue date.
    received_date: Mapped[str] = mapped_column(String(10), default="", server_default="")
    #: The VAT in PLN of a document in ANOTHER currency (FA(3) P_14_xW). A PLN
    #: document's VAT is `tax_amount`; this stays empty there.
    tax_amount_pln: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    #: The invoice as printed, in the shape of `SalesInvoice.body` (seller,
    #: buyer, positions with their rates, totals per rate, payment). Written
    #: by an import from the supplier's own data, never edited.
    body: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Decision 0087: what the paper IS in law (`services/doc_kinds.KINDS`: a VAT
    # invoice, a debit note, a customs document, ...), "" = not decided yet,
    # and a VAT limit on what was bought (`VAT_RULES`: a mixed-use passenger
    # car 50 %, accommodation or catering 0 %). Together they decide how much
    # of `tax_amount` the books count as deductible. `doc_type` still decides
    # how the money is counted.
    kind: Mapped[str] = mapped_column(String(30), default="", server_default="")
    vat_rule: Mapped[str] = mapped_column(String(30), default="", server_default="")
    created_by: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    lines: Mapped[list["RunCostLine"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="RunCostLine.position"
    )

    __table_args__ = (
        Index("ix_run_cost_doc_project", "project_id"),
        Index("ix_run_cost_doc_run", "run_id"),
        # Same supplier invoice number twice in a project is a duplicate entry.
        Index(
            "uq_run_cost_doc_number", "project_id", "supplier", "doc_number",
            unique=True, postgresql_where=text("doc_number <> ''"),
        ),
    )


class RunCostLine(Base):
    """One actual cost line off a supplier document.

    **`plan_key` — the production STEP — says what this position IS.** A line on
    a stock step (`parts:pool`, `parts:prepaid`, `parts:attrition`,
    `pcba:parts`) with no `run_id` feeds the **component cost pool**; runs draw
    from it via ComponentConsumption at a moving average. Every other step is a
    direct cost of its run. There is deliberately no separate purchases table:
    the pool IS the set of stock-step lines.

    There was a second field, `kind`, saying the same thing more coarsely —
    typed beside the step and free to disagree with it, which it did on 12 rows.
    It is GONE since decision 0047. The coarse bucket every report still wants
    ("this is assembly money") is derived with `cost_steps.kind_of(plan_key)`,
    and `cost_steps.PART_STEPS` / `run_actuals.IS_STOCK` are the one definition
    of what counts as stock. Do not re-add it.

    Rows are never deleted — `voided_at` retires one and `superseded_by_id`
    chains a correction, so a money figure always has a visible history.

    Lines form a TREE via `parent_line_id`, which is how one invoice position is
    split. Two uses, one mechanism: shares of a position charged to different
    runs, and a supplier's own sub-breakdown (JLC prints one "SMT Assembly"
    figure whose stencil / manual-assembly / surcharge components appear only on
    their website). **A line with live children is a HEADER worth zero** — only
    leaves carry money, or the same amount would be counted twice. That rule
    lives in `run_actuals.header_ids` and nowhere else.
    """

    __tablename__ = "run_cost_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("run_cost_documents.id"))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("production_runs.id"), nullable=True)
    # A share destined for a project but not yet for a specific run (an Aqua
    # portion of a shared freight line, tooling that predates its batch). Without
    # it such a remainder could only be described in `notes` — i.e. lost.
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), nullable=True)
    # Decision 0058 §4: a CONVERSION COST — this position's money is part of
    # what one process transformation's output is worth (a UV-print service,
    # the drilling of 200 enclosures). The fourth destination beside a run, the
    # pool and nobody; it excludes the other three. Soft pointer.
    transformation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Soft pointer, deliberately not a FK: `RunCostDocument.lines` cascades
    # delete-orphan, and a self-FK inside a cascaded collection makes delete
    # ordering fragile. Same choice as `superseded_by_id` below.
    parent_line_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    basis: Mapped[str] = mapped_column(String(20), default="per_run")  # per_device|per_run
    label: Mapped[str] = mapped_column(String(300), default="")
    qty: Mapped[float] = mapped_column(Float, default=1.0)
    unit_price: Mapped[float] = mapped_column(Float, default=0.0)  # NET, in `currency`
    currency: Mapped[str] = mapped_column(String(10), default="")  # "" inherits the document
    # none|by_value|by_qty — a freight/duty line spread over the part lines of
    # the same document (derived on read; the carrier row is never consumed).
    allocate: Mapped[str] = mapped_column(String(20), default="none")
    # Decision 0068: with `allocate="overhead"`, what kind of company cost this
    # is (leasing, telecom, ...). The company is the document's buyer.
    overhead_category: Mapped[str] = mapped_column(String(40), default="")
    # WHY this line is charged to nobody. `allocate='excluded'` is a legal bucket
    # in the conservation identity, so an exclusion is invisible to every check
    # the platform has: all 115 imported manufacturing lines were once excluded —
    # $14,443 charged to nobody — while the register read `gap_usd 0.0272`,
    # `pool balanced`, `0 issues`. Naming the reason is what makes the bucket
    # checkable. Closed list, enforced in the router:
    #   prepaid_components | reclaimable_vat | external_project |
    #   cancelled_order_fee | dev_bench | duplicate_superseded |
    #   legacy_unstated (backfill only) | other
    exclude_reason: Mapped[str] = mapped_column(String(300), default="")
    # The supplier's own identity for this line — for JLC, the `smtOrderCode` the
    # charge belongs to (`jlc_import.plan_manufacturing_document` computes it and
    # nothing stored it, so the line -> order join survived only inside `label`
    # text and had to be reverse-engineered by `fix_alloc.py` and
    # `mark_external.py`). With it, a decision reclassifies its own lines by key.
    external_line_id: Mapped[str] = mapped_column(String(120), default="")
    component_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    mpn: Mapped[str] = mapped_column(String(200), default="")  # JLC invoices carry MPN, not LCSC
    lcsc: Mapped[str] = mapped_column(String(50), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    # Link to the PLANNED line this is the actual for; "" = a genuine late position.
    plan_key: Mapped[str] = mapped_column(String(40), default="")
    plan_kind: Mapped[str] = mapped_column(String(10), default="")  # bom|extra|cost|""
    #: An explicit link to ONE `ProjectCostItem`, for a position the step catalog
    #: cannot match on its own. Its own column since decision 0047, because it
    #: used to be written into `plan_key` — and `plan_key` is now what says what
    #: the position IS. Linking a part line to a cost item would have replaced
    #: its step with an integer, dropping it out of `PART_STEPS` and therefore
    #: out of the pool: a stock purchase silently stops being one. Zero live rows
    #: were in the old form when this was split out.
    plan_item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    plan_ref: Mapped[str] = mapped_column(String(300), default="")  # stable natural key
    # The supplier's own per-lot key (JLC `presaleGoodsKeyId`). A LOT IS THIS
    # ROW — a leaf part line with no run — so naming it here makes lots
    # first-class without a parallel table that could drift from the money.
    # Non-empty means a draw can cite WHICH purchase it consumed as reported
    # fact; empty means lot assignment can only ever be inferred (FIFO).
    lot_ref: Mapped[str] = mapped_column(String(120), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    ocr_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)  # importer provenance
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    superseded_by_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    document: Mapped[RunCostDocument] = relationship(back_populates="lines")

    __table_args__ = (
        Index("ix_run_cost_line_run", "run_id"),
        Index("ix_run_cost_line_component", "component_id"),
        # The "is this stock" question is asked on the STEP now (decision 0047),
        # by `run_actuals.IS_STOCK`, and it is the hot one — every pool replay
        # runs it.
        Index("ix_run_cost_line_step", "plan_key"),
        Index("ix_run_cost_line_parent", "parent_line_id"),
    )


# ------------------------------------------------------- processes (0058)
class ProcessVersion(Base):
    """One version of a project's PRODUCTION PROCESS (decision 0058).

    The document is the stage graph: which internal parts a project's units
    pass through, the RECIPES that make each one (inputs per unit of output,
    expected scrap, a `preferred` flag where alternatives exist), and exactly
    ONE programmable form — the stage that goes on the bench.

    The lifecycle is the deployment-version one: an edit mints a DRAFT, a
    published version is immutable, and publishing needs a comment and a clean
    machine check (`services/process.py::check`). A batch records the version it
    resolved at creation, and every transformation records the version and the
    recipe it ran under (decision 0021, generalised). Stock does NOT follow
    versions: lots belong to parts, so publishing a new process moves nothing.

    `graph` shape::

        {"stages":  [{"key": "s1", "component_id": 7, "programmable": false}],
         "recipes": [{"key": "r1", "label": "Glue antenna", "output": "s1",
                      "inputs": [{"component_id": 3, "qty": 1}],
                      "expected_scrap_pct": 0, "preferred": true}]}
    """

    __tablename__ = "process_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|published|rejected
    graph: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    comment: Mapped[str] = mapped_column(String(500), default="")
    created_by: Mapped[str] = mapped_column(String(100), default="")
    approved_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("project_id", "version_no", name="uq_process_version"),
    )


# ------------------------------------------------- material ledger (0097, 0098)
#
# Stock, work and units in one model (decision 0097), the only one since the
# cut-over (decision 0098). Seven records: what a thing is (item), a quantity
# whose members nobody can tell apart (lot), one operation (event), one change
# of an item's quantity (move) and the lots it came from or went to (move
# lots), the lots an operation acted on (event lots), and an invoice position
# aimed at work (cost aim). A PURCHASE lot is its invoice line (`L<line id>`)
# and has no lot row: the line is the one truth of what was bought, and a copy
# could drift from the money (decision 0073). Design:
# docs/material-ledger/design.md; rules: docs/reference/material-ledger.md.

class MaterialItem(Base):
    """What a thing is. Work never changes it (0097 §1)."""

    __tablename__ = "material_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    #: The pool identity (`run_actuals._key`: `c<id>`, `m<MPN>`, `l<LCSC>`) of a
    #: part, or `p<project id>` for a project's product unit.
    key: Mapped[str] = mapped_column(String(220), unique=True)
    kind: Mapped[str] = mapped_column(String(10), default="part")  # part | product
    component_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    mpn: Mapped[str] = mapped_column(String(200), default="")
    lcsc: Mapped[str] = mapped_column(String(50), default="")
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    uom: Mapped[str] = mapped_column(String(10), default="pcs")
    #: What the floor states at a use: `count` (nobody asked), `lot` (the lot,
    #: once per batch), `serial` (the unit, by its identifier).
    tracking: Mapped[str] = mapped_column(String(10), default="count")
    identifier_kind: Mapped[str] = mapped_column(String(20), default="")  # mac | engraved | label
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OrganizerBox(Base):
    """One compartment of a parts organizer in the office (decision 0104).

    A box belongs to no company: both companies share the organizers. What is
    in it belongs to a company, on `OrganizerMove`. The code is what is printed
    on the box. It is unique inside its organizer only, so a new organizer may
    number its boxes from 1 again."""

    __tablename__ = "organizer_boxes"

    id: Mapped[int] = mapped_column(primary_key=True)
    organizer: Mapped[str] = mapped_column(String(60))
    code: Mapped[str] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("organizer", "code", name="uq_organizer_box_code"),)


class OrganizerMove(Base):
    """One change of what one box holds of one item, for one company (0104).

    Append-only: a box's balance is the sum of its moves, never stored. It says
    where the pieces ARE. The money stays in the material ledger, and
    `material_move_id` names the draw or the adjustment a move wrote there. A
    move between boxes and a batch's take for a crafted batch write none."""

    __tablename__ = "organizer_moves"

    id: Mapped[int] = mapped_column(primary_key=True)
    box_id: Mapped[int] = mapped_column(ForeignKey("organizer_boxes.id"))
    item_id: Mapped[int] = mapped_column(ForeignKey("material_items.id"))
    company_id: Mapped[int] = mapped_column(Integer)
    qty: Mapped[float] = mapped_column(Float, default=0.0)  # signed
    kind: Mapped[str] = mapped_column(String(12))  # opening | count | take | move | clear
    #: A take only: research (a cost of no batch) | batch
    purpose: Mapped[str] = mapped_column(String(12), default="")
    at: Mapped[str] = mapped_column(String(20), default="")  # ISO date
    material_move_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    note: Mapped[str] = mapped_column(String(500), default="")
    actor: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_organizer_move_box", "box_id", "item_id"),
        Index("ix_organizer_move_item", "item_id"),
    )


class MaterialStateMap(Base):
    """A person's statement that an internal part is a STATE of another item:
    component 577 "SIM6-12-3W cut" is component 233 with four `cut_*`
    properties. Read by the work that turns states into properties (0097
    phase 4); nothing reads it for stock or cost."""

    __tablename__ = "material_state_maps"

    id: Mapped[int] = mapped_column(primary_key=True)
    component_id: Mapped[int] = mapped_column(Integer, unique=True)  # the internal part
    item_component_id: Mapped[int] = mapped_column(Integer)  # the item it is a state of
    properties: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # {name: value}
    note: Mapped[str] = mapped_column(String(500), default="")
    decided_by: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MaterialEvent(Base):
    """One operation (0097 §6): who, when, which batch, under which rule.

    `kind` says what it is. `step` is a CLICK of a process step on N units
    (`Click`), `make` a recipe carried out on stock (`Make`, 0058 §3), and
    `stock` any other operation on stock: a draw a supplier reported, a BOM or
    hand draw, an in-house transfer, a write-off, a count. Its moves are the
    quantities it changed; its event lots are the units it acted on.

    A step that happened is history: a click is not voided. A make is voided
    with its moves, and only while nothing drew from its output (0040)."""

    __tablename__ = "material_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # step | make | stock
    #: ISO date; the day the work was done, which the replay orders by.
    at: Mapped[str] = mapped_column(String(20), default="")
    actor: Mapped[str] = mapped_column(String(100), default="")
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), nullable=True)
    company_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The batch the work was done in. For a make it is context only: the
    #: batch pays when it draws the output lot.
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    process_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr, pinned
    #: The step (or the recipe) AS IT READ THEN, so history keeps its words
    #: when the process changes (decision 0021, generalised).
    step_key: Mapped[str] = mapped_column(String(40), default="")
    step_label: Mapped[str] = mapped_column(String(200), default="")
    #: The step's kind: assembly, receive, step, program, test, mark_laser,
    #: label, finish, and the clicks the platform writes itself: scrap,
    #: reopen, merge.
    step_kind: Mapped[str] = mapped_column(String(20), default="")
    #: A click: the units it acted on. Each owns 1/units of its draws.
    units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: How the units were chosen: stack, scanned, list, bench, merge, found,
    #: supplier (an assembly from a JLC order), manual (another house),
    #: rebuilt, stated. A scan is an observation, a pick a person's statement.
    chosen: Mapped[str] = mapped_column(String(20), default="")
    #: Who did an assembly and under which order or invoice (decision 0072).
    assembler: Mapped[str] = mapped_column(String(120), default="", server_default="")
    reference: Mapped[str] = mapped_column(String(200), default="", server_default="")
    note: Mapped[str] = mapped_column(String(500), default="")
    #: A make: units made and scrapped, what it made, what its inputs were
    #: worth at their frozen prices, and the lot it deposited. Its conversion
    #: cost is NOT stored: it is the invoice positions aimed at it
    #: (`RunCostLine.transformation_id`), read on every replay.
    qty: Mapped[float | None] = mapped_column(Float, nullable=True)
    scrap: Mapped[float | None] = mapped_column(Float, nullable=True)
    output_component_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    input_value_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    output_lot_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    void_reason: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __mapper_args__ = {"polymorphic_on": "kind", "polymorphic_identity": "stock"}
    __table_args__ = (
        Index("ix_material_event_run", "run_id"),
        Index("ix_material_event_kind", "kind"),
    )


class Click(MaterialEvent):
    """A process step done on N units at once (decision 0059)."""

    __mapper_args__ = {"polymorphic_identity": "step"}


class Make(MaterialEvent):
    """A recipe carried out on stock: inputs drawn, one output lot deposited
    (decision 0058 §3)."""

    __mapper_args__ = {"polymorphic_identity": "make"}


class MaterialLot(Base):
    """A quantity of one item whose members are identical in the record
    (0097 §2). Its quantity is the sum of what its moves put in and took out;
    it is never stored.

    `kind` is `stock` for a lot a move made (a count, a found pile, the output
    of a make) and `unit` for one product unit (`Unit`). A purchase lot has no
    row: it is its invoice line."""

    __tablename__ = "material_lots"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # stock | unit
    item_id: Mapped[int] = mapped_column(ForeignKey("material_items.id"))
    company_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    label: Mapped[str] = mapped_column(String(120), default="")
    at: Mapped[str] = mapped_column(String(20), default="")  # ISO date it came into being
    created_event_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    split_from_lot_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Read off the object (a MAC, an engraved code), never invented.
    identifier: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # --- a unit (decision 0059)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), nullable=True)
    #: The batch the board was received in. Fixed: the unit's origin share is
    #: a share of THAT batch, wherever it is programmed (0059 §12).
    origin_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    #: The batch it is in now: the one that programmed it, for a moved unit.
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    process_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    device_unit_id: Mapped[int | None] = mapped_column(Integer, nullable=True, unique=True)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | finished | scrapped
    #: The STACK this unnamed unit is in: the steps done and the prepared-part
    #: lots used ("antenna|enclosure@A785|receive"). Units of one batch with the
    #: same key are one physical pile, so naming any of them is no guess.
    stack_key: Mapped[str] = mapped_column(String(400), default="")
    #: Entered at a stock count at zero value: its cost sits in the closed
    #: books of its origin batch (0058).
    found: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(String(500), default="")
    named_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scrapped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __mapper_args__ = {"polymorphic_on": "kind", "polymorphic_identity": "stock"}
    __table_args__ = (
        Index("ix_material_lot_item", "item_id"),
        Index("ix_material_lot_stack", "run_id", "stack_key"),
        Index("ix_material_lot_origin", "origin_run_id"),
    )


class Unit(MaterialLot):
    """One product unit, from the first step that touches it (decision 0059).

    **Its id is internal: it is never printed, never shown as a unit's
    identity, and no endpoint addresses an unnamed unit by it.** A step takes
    "N from this stack" and the platform picks which. Programming names it:
    `device_unit_id` and `identifier` (the MAC)."""

    __mapper_args__ = {"polymorphic_identity": "unit"}


class MaterialMove(Base):
    """One change of one item's quantity, in one event (0097 §3).

    `qty` is SIGNED: positive into stock, negative out of it. Its lots are
    its `MaterialMoveLot` rows; what they do not cover changed a lot nobody
    recorded. `kind` is `draw` (`Draw`) or `adjust` (`Adjustment`).

    `unit_cost_usd` is the price SNAPSHOTTED at the move, so a purchase entered
    later (a backfill inserts older rows) never rewrites a closed batch. NULL on
    an adjustment means "the moving average at the replay"."""

    __tablename__ = "material_moves"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # draw | adjust
    event_id: Mapped[int] = mapped_column(ForeignKey("material_events.id"))
    item_id: Mapped[int] = mapped_column(ForeignKey("material_items.id"))
    #: The part as the writer named it. `item_id` is its pool identity; these
    #: three are what identity OVERLAP matches on (`run_actuals._identity_keys`).
    component_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    mpn: Mapped[str] = mapped_column(String(200), default="")
    lcsc: Mapped[str] = mapped_column(String(50), default="")
    qty: Mapped[float] = mapped_column(Float, default=0.0)
    unit_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    #: ISO date; drives the replay. Its event's day for new work. In history it
    #: can differ: a rebuild fed a batch's earlier draws to later clicks.
    at: Mapped[str] = mapped_column(String(20), default="")
    #: WHO PAYS. On a draw, NULL means the stock left and nobody is charged
    #: yet: a draw JLC reported for an order not linked to a batch. Quantity is
    #: reported by the supplier; attribution is a judgement, written at its own
    #: time (2026-09-18). The only field a later correction may move (0029).
    #: On an adjustment, the batch that carries the loss; NULL leaves it at
    #: project level.
    run_id: Mapped[int | None] = mapped_column(ForeignKey("production_runs.id"), nullable=True)
    #: Whose stock moved (decision 0064). Stamped on insert (`companies.stamp_stock`).
    company_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), nullable=True)
    #: A draw: how the quantity is known, so an estimate is never read as a
    #: measurement: measured (JLC stock deltas), bom (BOM x units), allocated
    #: (historical backfill), manual (typed), step, transformation, transfer,
    #: research (used for R&D: a cost no batch pays, 0104), external (used by a
    #: project the platform does not track; uncharged, 0104).
    basis: Mapped[str] = mapped_column(String(20), default="")
    #: An adjustment: attrition | scrap | miscount | opening_balance |
    #: correction | external_project | transformation | found
    reason: Mapped[str] = mapped_column(String(30), default="")
    #: Provenance of an IMPORTED move, backed by a partial unique index per
    #: kind: a re-run of an import is a no-op, not a second draw.
    import_ref: Mapped[str] = mapped_column(String(120), default="")
    note: Mapped[str] = mapped_column(String(500), default="")
    actor: Mapped[str] = mapped_column(String(100), default="")
    #: A draw is retired by VOIDING it, never deleted: reversing the import
    #: that superseded a forecast must put the forecast back. Every read goes
    #: through `run_actuals.live_consumption`.
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    void_reason: Mapped[str] = mapped_column(String(40), default="")
    #: The sender's side of an in-house transfer: the transfer document's
    #: position that put this stock into the other company (0064).
    transfer_line_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: A positive adjustment: the stock lot it made.
    lot_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __mapper_args__ = {"polymorphic_on": "kind", "polymorphic_identity": "move"}
    __table_args__ = (
        Index("ix_material_move_event", "event_id"),
        Index("ix_material_move_item", "item_id"),
        Index("ix_material_move_run", "run_id"),
        Index("ix_material_move_component", "component_id"),
        Index("uq_material_draw_import", "import_ref", unique=True,
              postgresql_where=text("kind = 'draw' AND import_ref <> ''")),
        Index("uq_material_adjust_import", "import_ref", unique=True,
              postgresql_where=text("kind = 'adjust' AND import_ref <> ''")),
    )


class Draw(MaterialMove):
    """What LEFT stock, and which batch pays for it. `taken` is the quantity
    as a positive number; `qty` keeps the ledger's sign."""

    __mapper_args__ = {"polymorphic_identity": "draw"}

    @hybrid_property
    def taken(self) -> float:
        return -(self.qty or 0.0)

    @taken.inplace.setter
    def _taken_set(self, value: float) -> None:
        self.qty = -(value or 0.0)

    @taken.inplace.expression
    @classmethod
    def _taken_expr(cls):
        return -cls.qty


class Adjustment(MaterialMove):
    """Attrition and reconciliation, a first-class part of the model: parts
    get lost in production, so the platform's quantity is never expected to
    match JLCPCB's exactly. A positive adjustment makes a stock lot (`lot_id`):
    an opening balance, found units, a make's output."""

    __mapper_args__ = {"polymorphic_identity": "adjust"}


class MaterialMoveLot(Base):
    """WHICH lot a move took from, and at what that lot really cost.

    One move may have several: a draw across two lots splits. The move's
    `unit_cost_usd` is the weighted average of its lots while it is priced by
    them, so the two views always total the same figure. `lot_line_id` is a
    purchase lot (its invoice line), `lot_id` a stored lot; NEITHER set means
    the draw could not be attributed (priced from the average as before).

    `source` records HOW it was decided, so an inference is never mistaken
    for a fact: reported (the supplier said so, JLC `presaleGoodsKeyId`),
    fifo (oldest eligible first), fifo_history (the 0073 history job), manual
    (a person or a prepared-part pick), unallocated, legacy_average."""

    __tablename__ = "material_move_lots"

    id: Mapped[int] = mapped_column(primary_key=True)
    move_id: Mapped[int] = mapped_column(ForeignKey("material_moves.id", ondelete="CASCADE"))
    lot_line_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    lot_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    qty: Mapped[float] = mapped_column(Float, default=0.0)
    #: The LOT's landed unit cost, snapshotted at bind time.
    unit_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[str] = mapped_column(String(20), default="fifo")
    ext_ref: Mapped[str] = mapped_column(String(120), default="")
    note: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_material_move_lot_move", "move_id"),
        Index("ix_material_move_lot_line", "lot_line_id"),
        Index("ix_material_move_lot_lot", "lot_id"),
    )


class MaterialEventLot(Base):
    """A unit took part in a click. A unit's history is these rows."""

    __tablename__ = "material_event_lots"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("material_events.id", ondelete="CASCADE"))
    lot_id: Mapped[int] = mapped_column(ForeignKey("material_lots.id", ondelete="CASCADE"))
    #: The bench run that did this step on THIS unit, and the deployment
    #: version it ran (decision 0074). NULL for a step no bench did.
    programming_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deployment_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_material_event_lot_event", "event_id"),
        Index("ix_material_event_lot_lot", "lot_id"),
    )


class MaterialCostAim(Base):
    """An invoice position aimed at work (0097 §7). `click`: it paid for one
    click (decisions 0060, 0061); the twins of all its clicks share it. `step`:
    it paid for a WHOLE step of a batch (decision 0074), every click of
    `step_key` in `run_id`, also the clicks the benches record later; each new
    click gets its `click` aim when it is written. The money stays charged to
    the position's batch: an aim is a label, not a destination."""

    __tablename__ = "material_cost_aims"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # click | step
    line_id: Mapped[int] = mapped_column(ForeignKey("run_cost_lines.id", ondelete="CASCADE"))
    event_id: Mapped[int | None] = mapped_column(ForeignKey("material_events.id", ondelete="CASCADE"),
                                                 nullable=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    step_key: Mapped[str] = mapped_column(String(40), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __mapper_args__ = {"polymorphic_on": "kind"}
    __table_args__ = (
        Index("ix_material_cost_aim_event", "event_id"),
        Index("uq_material_cost_aim_click", "line_id", "event_id", unique=True,
              postgresql_where=text("kind = 'click'")),
        Index("uq_material_cost_aim_step", "line_id", "run_id", "step_key", unique=True,
              postgresql_where=text("kind = 'step'")),
    )


class ClickCost(MaterialCostAim):
    """A position that paid for one click."""

    __mapper_args__ = {"polymorphic_identity": "click"}


class StepCost(MaterialCostAim):
    """A position that paid for every click of one step in one batch."""

    __mapper_args__ = {"polymorphic_identity": "step"}


class MaterialLink(Base):
    """A lot inside another lot: a bundle (0097 §4)."""

    __tablename__ = "material_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    parent_lot_id: Mapped[int] = mapped_column(Integer)
    child_lot_id: Mapped[int] = mapped_column(Integer)
    qty: Mapped[float] = mapped_column(Float, default=1.0)
    role: Mapped[str] = mapped_column(String(40), default="")
    kind: Mapped[str] = mapped_column(String(20), default="permanent")  # permanent | transient
    attached_event_id: Mapped[int] = mapped_column(Integer)
    detached_event_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        Index("ix_material_link_parent", "parent_lot_id"),
        Index("ix_material_link_child", "child_lot_id"),
    )


class MaterialProperty(Base):
    """A fact about a lot, stated by an event (0097 §5): a state is a
    property, not an item."""

    __tablename__ = "material_properties"

    id: Mapped[int] = mapped_column(primary_key=True)
    lot_id: Mapped[int] = mapped_column(Integer)
    event_id: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(60))
    value: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # any JSON value
    cleared: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (Index("ix_material_property_lot", "lot_id"),)


# ------------------------------------------------- firmware releases (flasher)
class FirmwareAsset(Base):
    """A firmware binary. CONTENT-ADDRESSED: the same build uploaded twice is
    one row, because the sha256 is the identity. Bytes live in MinIO."""

    __tablename__ = "firmware_assets"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    filename: Mapped[str] = mapped_column(String(300))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    chip: Mapped[str] = mapped_column(String(30), default="")  # esp32 | esp32c6 | …
    # factory | app | filesystem | safeboot — what the image IS, which decides
    # the default flash offset and whether writing it wipes device settings.
    kind: Mapped[str] = mapped_column(String(20), default="factory")
    minio_key: Mapped[str] = mapped_column(String(500))
    # Free label from the build (e.g. Tasmota's BuildDateTime) for the UI.
    build_label: Mapped[str] = mapped_column(String(100), default="")
    # Is this actually writable to a device? Decided at upload from the bytes:
    # an ESP image carries magic 0xE9 at offset 0, or at 0x1000 for a padded
    # whole-flash image (ESP32 keeps its bootloader there). False for the
    # retro PLACEHOLDER assets, whose real firmware was never archived —
    # flashing one would brick a unit, so the validator refuses it.
    flashable: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str] = mapped_column(String(500), default="")
    # The commit the image was built from, as the uploader states it. The
    # bytes cannot say, and a firmware project requires a build from a PUSHED
    # commit, so the publish gate warns about an image without one. Nothing
    # here checks the remote (user decision 2026-10-18).
    git_commit: Mapped[str] = mapped_column(String(64), default="", server_default="")
    uploaded_by: Mapped[str] = mapped_column(String(100), default="")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("project_id", "sha256", name="uq_firmware_project_sha"),)


class FileBlob(Base):
    """CONTENT, addressed by its sha256 and shared by every file set on the
    platform (decision 0029). The same driver JSON in three projects is one
    row. Text is LF-normalised so the same source always hashes the same; a
    file that is not UTF-8 text (or carries a NUL) keeps its bytes in
    `content_bytes` with `is_binary` set. A blob has no name: the name lives
    on the set entry that uses it."""

    __tablename__ = "file_blobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    content: Mapped[str] = mapped_column(Text, default="")
    is_binary: Mapped[bool] = mapped_column(Boolean, default=False)  # `binary` is reserved in SQL
    content_bytes: Mapped[bytes | None] = deferred(mapped_column(LargeBinary, nullable=True))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FileSet(Base):
    """A RELEASE: an immutable, ordered manifest of (filename, blob), platform
    wide, identified by the fingerprint of its content. It is the unit a
    deployment version pins and the unit the user sees — `release-1.3.11`,
    not eighteen per-file version numbers (decision 0029). `kind` says what
    the set is for: `berryware` is what the device downloads, `artwork` is
    what the laser engraves (one drawing per set). A changed file is a new
    set; the same folder imported twice, under any name, is the same set."""

    __tablename__ = "file_sets"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), default="berryware")  # berryware | artwork
    label: Mapped[str] = mapped_column(String(120))  # "release-1.3.11", "Side_Info.lbrn2"
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    comment: Mapped[str] = mapped_column(String(300), default="")
    created_by: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    entries: Mapped[list["FileSetEntry"]] = relationship(
        back_populates="file_set", cascade="all, delete-orphan", order_by="FileSetEntry.position"
    )


class FileSetEntry(Base):
    """One file of a set: the name the device (or the laser) sees, and the
    blob behind it. `position` is the download order — autoexec.be last, so
    a partial download never leaves a bootable-but-incomplete device."""

    __tablename__ = "file_set_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    file_set_id: Mapped[int] = mapped_column(ForeignKey("file_sets.id"))
    blob_id: Mapped[int] = mapped_column(ForeignKey("file_blobs.id"))
    filename: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0)

    file_set: Mapped[FileSet] = relationship(back_populates="entries")
    blob: Mapped[FileBlob] = relationship()

    __table_args__ = (UniqueConstraint("file_set_id", "filename", name="uq_file_set_entry"),)


class Deployment(Base):
    """A named programming target for a project ("Dongle_V3 production").

    Its versions are THE unit of change: one version binds firmware images,
    berryware files, the procedure and the parameter wiring, so "what does a
    device get" has exactly one answer (user decision 2026-07-29). Channels
    point at a version by name; `current_version_id` is the newest published.
    """

    __tablename__ = "deployments"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    # The parameter set this deployment WORKS AGAINST — the default a new
    # version inherits, and the answer to "which parameters is this deployment
    # linked to" (user question 2026-09-17). It is NOT the authority for a run:
    # each version pins its own `param_set_id` at creation and keeps it
    # forever, so changing this never rewrites what a published version used.
    # Before it, the link existed only on the versions, so a brand-new
    # deployment had no parameters until somebody chose a set inside the
    # composer, three screens into making its first version.
    param_set_id: Mapped[int | None] = mapped_column(
        ForeignKey("param_sets.id"), nullable=True
    )
    chip: Mapped[str] = mapped_column(String(30), default="")  # esp32 | esp32c6 | …
    # What this procedure IS, so the bench can offer the right button rather
    # than guessing from the name: flash | test | mark. A rename must not be
    # able to take a station's Test button away.
    kind: Mapped[str] = mapped_column(String(20), default="flash")
    # On a TEST deployment: the DEFAULT for a new batch of this project. It is
    # not the rule itself — the rule lives on the batch (`ProductionRun
    # .requires_test`) and is copied onto every programming run, so that a
    # change here can never re-judge devices already made (user decision
    # 2026-09-16, after one project-wide switch would have unverified 555
    # finished units). Flash and mark deployments carry the flag and nothing
    # reads it.
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    current_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    versions: Mapped[list["DeploymentVersion"]] = relationship(
        back_populates="deployment",
        cascade="all, delete-orphan",
        order_by="DeploymentVersion.version_no",
    )

    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_deployment_name"),)


class DeploymentVersion(Base):
    """THE immutable revision: firmware + berryware + procedure + parameters.

    Everything a device receives is pinned here, so a programming run records
    one id and the whole truth follows from it. The firmware fingerprint is
    DERIVED (sha256 over the ordered image list) and stored so the UI can say
    "firmware unchanged since v5" without re-reading every image row — cache,
    never authority. The files need no such cache: the version pins a
    `FileSet` for berryware and one for artwork, and a set's fingerprint is
    its identity (decision 0029).

    Parameter VALUES stay out (user decision 2026-07-27): they come from a
    ParamSet at run time and are snapshotted per ProgrammingRun, so rotating a
    WiFi password never mints a version. The SIM PIN resolves at run time too:
    operator field on the bench, else the param set default, else a mid-run
    prompt — a deployment for PIN-less SIMs simply has no lte_sim_pin step.
    """

    __tablename__ = "deployment_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    deployment_id: Mapped[int] = mapped_column(ForeignKey("deployments.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|published|rejected
    created_by: Mapped[str] = mapped_column(String(100), default="")
    approved_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    comment: Mapped[str] = mapped_column(String(500), default="")
    # uart_bridge | usb_serial_jtag — decides reset strategy and whether the
    # monitor phase may touch DTR/RTS at all (see docs/flasher/design.md §7).
    transport_profile: Mapped[str] = mapped_column(String(40), default="uart_bridge")
    monitor_baud: Mapped[int] = mapped_column(Integer, default=115200)
    flash_config: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # mode/freq/size
    steps: Mapped[list | None] = mapped_column(JSONB, nullable=True)  # ordered op list
    param_set_id: Mapped[int | None] = mapped_column(
        ForeignKey("param_sets.id"), nullable=True
    )
    param_defaults: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # non-secret
    # WHICH parameters this version needs, and what each one MEANS. Computed
    # from the steps on publish (`services/flasher/params.py`) and frozen here,
    # because the steps say `{MqttHost}` and nothing said what that is or who
    # still depends on it. It is the CONTRACT; the ParamSet holds the values.
    # Without it, editing a project's parameters could break a version
    # published months ago and the platform found out at the bench, mid-run
    # (decision 0024).
    param_schema: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Derived identity of the firmware half — see the class docstring. The
    # files half needs no cache: the version pins a FileSet, whose fingerprint
    # IS its identity (decision 0029).
    firmware_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    # What the device downloads (a berryware release) and what the laser
    # engraves (one artwork drawing). Either may be empty: a test version
    # pins nothing, a mark version pins artwork only.
    file_set_id: Mapped[int | None] = mapped_column(ForeignKey("file_sets.id"), nullable=True)
    artwork_set_id: Mapped[int | None] = mapped_column(ForeignKey("file_sets.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    deployment: Mapped[Deployment] = relationship(back_populates="versions")
    images: Mapped[list["DeploymentImage"]] = relationship(
        back_populates="version",
        cascade="all, delete-orphan",
        order_by="DeploymentImage.position",
    )
    file_set: Mapped[FileSet | None] = relationship(foreign_keys=[file_set_id])
    artwork_set: Mapped[FileSet | None] = relationship(foreign_keys=[artwork_set_id])

    __table_args__ = (
        UniqueConstraint("deployment_id", "version_no", name="uq_deployment_version"),
    )


class DeploymentImage(Base):
    """One firmware image at one flash offset inside a deployment version. A
    blank ESP32-C6 needs two (factory @0x0 + LittleFS @0x4B0000)."""

    __tablename__ = "deployment_images"

    id: Mapped[int] = mapped_column(primary_key=True)
    deployment_version_id: Mapped[int] = mapped_column(ForeignKey("deployment_versions.id"))
    firmware_asset_id: Mapped[int] = mapped_column(ForeignKey("firmware_assets.id"))
    address: Mapped[str] = mapped_column(String(12), default="0x0")
    position: Mapped[int] = mapped_column(Integer, default=0)

    version: Mapped[DeploymentVersion] = relationship(back_populates="images")
    asset: Mapped[FirmwareAsset] = relationship()

    __table_args__ = (
        UniqueConstraint("deployment_version_id", "address", name="uq_deployment_image_addr"),
    )


class DeploymentChannel(Base):
    """A named pointer at one deployment version ("production", "bench").

    This is what a batch or the bench follows by name, so rolling back is
    repointing a channel rather than editing history. A run always records the
    version that actually resolved, never the channel.
    """

    __tablename__ = "deployment_channels"

    id: Mapped[int] = mapped_column(primary_key=True)
    deployment_id: Mapped[int] = mapped_column(ForeignKey("deployments.id"))
    name: Mapped[str] = mapped_column(String(40))  # production | bench | …
    deployment_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("deployment_versions.id"), nullable=True
    )
    updated_by: Mapped[str] = mapped_column(String(100), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    version: Mapped[DeploymentVersion | None] = relationship()

    __table_args__ = (UniqueConstraint("deployment_id", "name", name="uq_deployment_channel"),)


class ParamSet(Base):
    """Scenario placeholder values for a project ("production", "bench"):
    WiFi credentials, MQTT host/port, credential salt. Fernet-encrypted at rest
    via services/crypto.py — these are the SHARED secrets whose leak affects
    every device (per-device credentials are stored in the clear by decision)."""

    __tablename__ = "param_sets"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    name: Mapped[str] = mapped_column(String(100))
    values_enc: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[str] = mapped_column(String(100), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_param_set_name"),)


class ParamSetRevision(Base):
    """One recorded edit of a ParamSet — append-only, secrets never in the clear.

    A ParamSet is deliberately NOT versioned: rotating a WiFi password must not
    mint a new version of every deployment that uses it (decision 2026-07-27,
    and 0024 keeps it). But that left a whole class of change invisible. A key
    whose NAME survives and whose MEANING changes — `MqttHost` repointed from
    staging to production, `creds_salt` rotated — passes every check the
    platform has, and an old version happily runs against the new meaning.

    So each write appends a row here. `keys_added` / `keys_removed` name what
    moved; `changed` names the keys whose value changed WITHOUT saying to what,
    because a secret's old value must not outlive its rotation. A
    ProgrammingRun points at the revision it used, so the question "which salt
    did this unit get" has an answer that is not the secret itself.
    """

    __tablename__ = "param_set_revisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    param_set_id: Mapped[int] = mapped_column(ForeignKey("param_sets.id"))
    # 1, 2, 3 … per set. The number an operator quotes.
    revision_no: Mapped[int] = mapped_column(Integer, default=1)
    keys_added: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    keys_removed: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    changed: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    # Non-secret values as they stood AFTER this edit, for DISPLAY. A key whose
    # name matches SECRET_RE is listed as present and nothing more, so the
    # history page can be read over somebody's shoulder.
    values_public: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # The full values after this edit, Fernet-encrypted exactly as the set
    # itself is — which is what makes REVERT possible (user request
    # 2026-09-17). The trade is deliberate and stated in 0024: a revert that
    # silently skipped the secrets would restore a configuration that has never
    # existed, so the alternative was worse. It does mean a rotated secret stays
    # recoverable from history by anyone holding SECRET_KEY, which is the same
    # condition under which the CURRENT secret is readable.
    values_enc: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(String(500), default="")
    updated_by: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("param_set_id", "revision_no", name="uq_param_set_revision"),
    )


# ------------------------------------------------ devices + programming runs
class DeviceUnit(Base):
    """A PHYSICAL device, identified by the MAC read out of the chip.

    The MAC is the identity on purpose: esptool reports it seconds into a run,
    long before the firmware boots, so a device that fails programming is still
    attributable. Tasmota's topic/device id is read later and kept as a label.
    """

    __tablename__ = "device_units"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    # NULLABLE for retroactively imported devices: the V2-era reports carry
    # only the topic's 6-hex suffix (the MAC's last 3 bytes), never the full
    # MAC. Live programming always fills it. NULLs don't collide on UNIQUE.
    mac: Mapped[str | None] = mapped_column(String(20), nullable=True)  # "58:8c:81:2f:74:74"
    chip: Mapped[str] = mapped_column(String(60), default="")
    tasmota_id: Mapped[str] = mapped_column(String(120), default="")  # topic, e.g. dongle_588C…
    serial: Mapped[str] = mapped_column(String(60), default="")  # MAC w/o separators, for marking
    # LTE module + SIM identity, captured during programming (user requirement
    # 2026-07-29). Written by the engine when a step captures the matching
    # reserved variable name (imei, iccid, imsi, modem_model, modem_fw).
    imei: Mapped[str] = mapped_column(String(20), default="")
    iccid: Mapped[str] = mapped_column(String(24), default="")
    imsi: Mapped[str] = mapped_column(String(18), default="")
    modem_model: Mapped[str] = mapped_column(String(60), default="")
    modem_fw: Mapped[str] = mapped_column(String(60), default="")
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_status: Mapped[str] = mapped_column(String(20), default="")  # pass|fail of the newest run
    notes: Mapped[str] = mapped_column(Text, default="")
    # Where the device is NOW — a cache of its newest DeviceEvent, rebuilt by
    # `orders.refresh_device_state`. "" means no event has ever been written
    # (a legacy unit whose batch was never recorded). See decision 0003.
    #   in_stock | allocated | shipped | returned | disposed | missing
    state: Mapped[str] = mapped_column(String(20), default="")
    #: WHAT the device is, independent of WHERE it is. `state` answers location
    #: — in_stock, shipped, returned, disposed — and cannot also say "here, but
    #: never to be sold". Before this existed the 32 old-button units had to be
    #: filed `disposed`, which claimed they were destroyed and hid them from
    #: stock, because `in_stock` would have let a shipment pick them.
    #:
    #: `ok` is the only condition a shipment accepts. Every stock figure and
    #: every pick filters on it, so a unit that is present but unsellable stays
    #: visible and stays put.
    condition: Mapped[str] = mapped_column(String(20), default="ok", server_default="ok")
    # The batch the `produced` event named. Soft pointer, cached here so stock
    # per run is one indexed query instead of a scan over the event log.
    production_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    runs: Mapped[list["ProgrammingRun"]] = relationship(
        back_populates="device", order_by="ProgrammingRun.started_at.desc()"
    )
    events: Mapped[list["DeviceEvent"]] = relationship(
        back_populates="device", cascade="all, delete-orphan",
        order_by="DeviceEvent.at, DeviceEvent.id", foreign_keys="DeviceEvent.device_id",
    )
    configs: Mapped[list["DeviceConfigValue"]] = relationship(
        back_populates="device", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("mac", name="uq_device_mac"),
        Index("ix_device_units_state", "state"),
        Index("ix_device_units_prod_run", "production_run_id"),
    )


class ProgrammingRun(Base):
    """ONE ATTEMPT at programming one device — pass or fail, always kept.

    Created BEFORE the first step runs, so an attempt that dies before the MAC
    can be read still exists with its production run, station, operator, time
    and full log; `device_unit_id` stays NULL and the run shows up as an
    unidentified attempt that can be linked to a device afterwards.
    """

    __tablename__ = "programming_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_unit_id: Mapped[int | None] = mapped_column(ForeignKey("device_units.id"), nullable=True)
    # WHICH BATCH SESSION THIS ATTEMPT BELONGED TO — a different fact from
    # `produced.production_run_id`, which says where the device was BUILT, once.
    # A unit built in Batch 1 and reflashed while Batch 2 was on the bench has
    # attempts in both, and this column is the ONLY record that Batch 2 ever
    # touched it: nothing else can reconstruct it, because batches overlap in
    # time and several can pin the same deployment version. So it is not
    # redundant with the produced event, and the two disagreeing is normal.
    # The money never follows it. `good_units` — the denominator of every
    # per-device figure — counts `produced` events (decision 0030), so a
    # reflash cannot dilute a batch's cost.
    # `orders.rebatch_devices` DOES move it, in one case only: the bench had
    # the wrong batch selected, so the attempts naming that batch were part of
    # the same mis-selection and belonged to no session (decision 0029).
    # NULLABLE for retro imports whose batch is unknown (user decision
    # 2026-07-29: never guess the batch). Live run creation still requires it.
    production_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("production_runs.id"), nullable=True
    )
    # Pinned, never a soft pointer: this is exactly what was executed. One id
    # carries firmware + berryware + procedure + parameter wiring.
    # NULL for a bench action that runs no procedure — an erase. The device and
    # its log still belong in the one history this table is for; what is absent
    # is a version, not the event.
    deployment_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("deployment_versions.id"), nullable=True
    )
    # "program" | "erase". A run with no version is not a broken program run.
    action: Mapped[str] = mapped_column(String(20), default="program")
    # Did the unit have to pass a test to count as programmed, AS OF THIS RUN?
    # Pinned like the fingerprints beside it: the batch (or the project default
    # for a bench trial) answers once, at run creation, and the verdict reads
    # this copy forever after. Legacy and imported runs carry false, which is
    # the truth about them — nothing was required back then.
    test_required: Mapped[bool] = mapped_column(Boolean, default=False)
    # Denormalised at run start so a run stays readable even if a version is
    # later rejected: which firmware/berryware set it actually carried.
    firmware_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    files_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    # True when the bench ran a DRAFT version (allowed on the bench, never for
    # a batch) — keeps candidate testing visible instead of indistinguishable.
    draft_run: Mapped[bool] = mapped_column(Boolean, default=False)
    # Set when the operator programmed with something other than the batch's
    # assigned deployment (also written to the audit log).
    release_override_reason: Mapped[str] = mapped_column(String(300), default="")
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    operator: Mapped[str] = mapped_column(String(100), default="")
    station: Mapped[str] = mapped_column(String(40), default="")
    status: Mapped[str] = mapped_column(String(20), default="running")  # running|pass|fail|aborted
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Raw readings, kept on the run even when no device row could be created.
    mac_read: Mapped[str] = mapped_column(String(20), default="")
    chip_read: Mapped[str] = mapped_column(String(60), default="")
    results: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # captured vars
    params_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # values applied
    # The ParamSet revision the values came from. `params_snapshot` masks every
    # secret, so it cannot answer "which salt did this unit get?" after a
    # rotation — the revision id can, without storing the secret twice.
    param_set_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey("param_set_revisions.id"), nullable=True
    )
    client_info: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # UA, USB ids

    device: Mapped[DeviceUnit | None] = relationship(back_populates="runs")
    steps: Mapped[list["ProgrammingStep"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="ProgrammingStep.idx"
    )

    __table_args__ = (
        Index("ix_programming_runs_prod", "production_run_id"),
        Index("ix_programming_runs_device", "device_unit_id"),
        Index("ix_programming_runs_status", "status"),
    )


class ProgrammingStep(Base):
    """One step of a run's scenario, with its own outcome and duration."""

    __tablename__ = "programming_steps"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("programming_runs.id"))
    idx: Mapped[int] = mapped_column(Integer)
    op: Mapped[str] = mapped_column(String(40))
    label: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(20), default="running")  # running|pass|fail|skipped
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    response: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # A step becomes a FUNCTIONAL CHECK by carrying `check: "relay.2"` in the
    # procedure. The name is the vocabulary key the device view groups by, so
    # the same functionality keeps one name across versions and products.
    check_name: Mapped[str] = mapped_column(String(60), default="")

    run: Mapped[ProgrammingRun] = relationship(back_populates="steps")

    __table_args__ = (UniqueConstraint("run_id", "idx", name="uq_programming_step_idx"),)


class RunCheck(Base):
    """ONE named functionality, proven or disproven by ONE run.

    DERIVED, never authored: `services.flasher.checks.recompute()` rebuilds
    every row of a run from that run's own steps and results. Drop the table and
    it comes back identical — which is what makes it safe to improve an
    extractor later. Two sources feed it:

      * a step that carries a `check` name — the live path, where the step's
        own pass/fail IS the check;
      * the `results` of an imported run, which has no steps at all: the V2-era
        reports kept the relay snapshots, the WiFi status and the download
        sizes, so the same checks are recoverable from evidence.

    `device_unit_id` is denormalised so one query paints a device's grid, and a
    roll-up over a batch is a plain GROUP BY.
    """

    __tablename__ = "run_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("programming_runs.id"))
    device_unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("device_units.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(60))  # "relay.2", "wifi.join"
    label: Mapped[str] = mapped_column(String(120), default="")  # "Relay 2 (Switch8)"
    # identity | firmware | connectivity | berryware | hardware
    category: Mapped[str] = mapped_column(String(40), default="")
    status: Mapped[str] = mapped_column(String(20), default="unknown")  # pass|fail|unknown
    detail: Mapped[str] = mapped_column(Text, default="")  # the sentence a human reads
    value: Mapped[dict | None] = mapped_column(JSONB, nullable=True)  # the measurement
    position: Mapped[int] = mapped_column(Integer, default=0)  # order inside the category
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("run_id", "name", name="uq_run_check_name"),
        Index("ix_run_checks_device", "device_unit_id"),
        Index("ix_run_checks_name", "name"),
    )


class ProgrammingLog(Base):
    """Append-only communication log for a run: every line, in order.

    Everything is kept including esptool progress (user decision 2026-07-27),
    so expect a few thousand rows per run. `device_ts` holds the device's own
    timestamp ("00:00:04.248") when the line carries one — useful because it
    survives independently of server clock skew. Never UPDATE or DELETE rows.

    **`(run_id, seq)` IS the primary key.** A surrogate `id` sat beside it until
    2026-09-12, carrying its own index of 52 MB that had never been scanned once
    — `idx_scan` read 0 against 2.44 M rows, because nothing addresses a log
    line by anything but its run and its sequence. Dropping it and promoting the
    unique constraint took the table from 375 MB to 304 MB. The table is the
    largest row count in the database and it only grows, so a column that costs
    4 bytes a row and answers no query is worth this note.
    """

    __tablename__ = "programming_logs"

    run_id: Mapped[int] = mapped_column(
        ForeignKey("programming_runs.id"), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    device_ts: Mapped[str] = mapped_column(String(20), default="")
    dir: Mapped[str] = mapped_column(String(10))  # tx|rx|app|err|esptool
    text: Mapped[str] = mapped_column(Text, default="")


class DeviceConfigValue(Base):
    """A configuration key applied to a device (mqtt_user, mqtt_password,
    mqtt_host, …), stamped with the run that set it.

    Values are stored in the CLEAR by user decision 2026-07-27 (the broker and
    support tooling need them, matching today's reports/*.json and
    mosquitto_passwords.txt). Consequence: never include them in list
    endpoints — detail views only, fetched explicitly. History is kept:
    `current` marks the newest value per key so reprogramming leaves a trail.
    `set_by_run_id` is NULL on an account DERIVED from the topic of a device
    named from the broker, which no run programmed (decision 0054).
    """

    __tablename__ = "device_config_values"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_unit_id: Mapped[int] = mapped_column(ForeignKey("device_units.id"))
    key: Mapped[str] = mapped_column(String(80))
    value: Mapped[str] = mapped_column(Text, default="")
    is_secret: Mapped[bool] = mapped_column(Boolean, default=False)  # mask in the UI by default
    set_by_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    current: Mapped[bool] = mapped_column(Boolean, default=True)

    device: Mapped[DeviceUnit] = relationship(back_populates="configs")

    __table_args__ = (Index("ix_device_config_key", "device_unit_id", "key"),)


class DevicePresence(Base):
    """What the MQTT broker says about one device, kept current by
    `services/mqtt_monitor.py`. One row per TOPIC, not per device unit.

    **The topic is the key, and `device_unit_id` is nullable, on purpose.** The
    broker is the wider fleet: it carries devices this platform never
    programmed (field replacements, units from before the flasher existed, and
    whatever else was provisioned by hand). Keying on the topic means an
    unrecognised device still gets a row and shows up in the "unlinked" list,
    which is the whole point of watching the broker — discovering devices we do
    not know about. `link_devices()` resolves the pointer whenever a matching
    `DeviceUnit.tasmota_id` appears, so a device imported later adopts its
    history instead of starting a second one.

    DERIVED AND DISPOSABLE. Every column here is a cache of the newest MQTT
    message on that topic. Truncate the table and a reconnect rebuilds the
    retained half of it (`LWT`, `PERSIST_SAVE`) within seconds, because the
    broker replays retained messages to a fresh subscriber. Nothing here is a
    source of truth and nothing here may gate a business decision — a device
    that is `offline` is a device the broker has not heard from, which is not
    the same claim as a device that is broken. The one exception is a
    procedure's `broker_heard` step, which an author adds on purpose (decision
    0093).

    `last_seen_at` advances on any LIVE message from the topic, so it survives
    a device that drops off without a clean `Offline` LWT. A RETAINED message
    the broker replays on a reconnect never moves it (decision 0056). One unit
    can own several rows — a reflash renames a device and the broker keeps the
    old name — so a reader picks the main row with
    `mqtt_monitor.presence_order`, never "the" row by `device_unit_id`.
    """

    __tablename__ = "device_presence"

    id: Mapped[int] = mapped_column(primary_key=True)
    # The Tasmota topic, e.g. "dongle_D4E9F4F48380". UNIQUE — it is the identity.
    topic: Mapped[str] = mapped_column(String(120), unique=True)
    # Resolved against DeviceUnit.tasmota_id. NULL = on the broker, not in the
    # platform. See the class docstring.
    device_unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("device_units.id"), nullable=True
    )
    # "" until the first LWT arrives; then "Online" / "Offline" verbatim.
    lwt: Mapped[str] = mapped_column(String(20), default="")
    online: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # When the LWT last CHANGED state, not when it was last received.
    last_online_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    last_offline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    # Any message at all on this topic — the real "last heard from".
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # tele/<id>/SENSOR -> ESP32.Temperature, degrees C.
    temperature_c: Mapped[float | None] = mapped_column(Float, nullable=True)
    temperature_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    # tele/<id>/STATE -> Wifi.Ping, milliseconds. These builds publish a
    # TRIMMED state (Time + Wifi only) — no MAC, no uptime, no firmware
    # version. See docs/reference/mqtt-presence.md.
    wifi_ping_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # tele/<id>/PERSIST_SAVE, retained: the device's own configuration —
    # inverter model and serial, dongle type and version, smart meter.
    # Stored whole because the schema is the dongle firmware's, not ours, and
    # it changes without telling us.
    persist: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    persist_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    # The MAC the DEVICE ITSELF reported, from `stat/<id>/STATUS5`. Distinct
    # from the one the topic encodes: this one is the device speaking, the
    # topic is a string it was configured with. Empty until something asks a
    # device for its status — this module never asks (mqtt_monitor rule 2).
    reported_mac: Mapped[str] = mapped_column(String(20), default="")
    # WHERE in the payload the MAC was found, e.g. "StatusNET.Mac". Recorded
    # rather than assumed, so the schema actually seen is on the record.
    reported_mac_field: Mapped[str] = mapped_column(String(120), default="")
    reported_mac_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    # From the retained `tasmota/discovery/<mac>/config` announcement: the
    # hardware build the firmware was compiled for ("CE_Dongle_v1"), the
    # Tasmota version, and the address the device last had on its own LAN.
    # The IP is a fact about somebody else's network — useful for support, and
    # never an identity.
    hw_model: Mapped[str] = mapped_column(String(60), default="")
    tasmota_version: Mapped[str] = mapped_column(String(40), default="")
    ip_address: Mapped[str] = mapped_column(String(45), default="")
    # Flattened out of `persist` so the device list can filter and sort on them.
    inverter: Mapped[str] = mapped_column(String(60), default="")
    inverter_sn: Mapped[str] = mapped_column(String(60), default="")
    dongle_version: Mapped[str] = mapped_column(String(40), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    device: Mapped[DeviceUnit | None] = relationship()

    __table_args__ = (
        Index("ix_device_presence_device", "device_unit_id"),
        Index("ix_device_presence_online", "online"),
        Index("ix_device_presence_seen", "last_seen_at"),
    )


class MqttConfig(Base):
    """How to reach the fleet's MQTT broker. ONE row, id = 1.

    **Not an `AppSetting` and not an environment variable, deliberately** (user
    decision 2026-09-18). The stored credential is a live fleet credential: it
    reads the topics of every customer device on the broker. That puts it in a
    different class from the render theme and the KiCad refresh interval, which
    is what `app_settings` and the Setup page are for.

    So it lives here instead, with three properties those do not have:

      * `secrets_enc` is Fernet-encrypted at rest (services/crypto.py), like
        `ParamSet` and `GitCredential` and for the same reason.
      * Every route that reads or writes it requires `role == "admin"`.
      * The password is never returned by any endpoint — responses say whether
        one is set, never what it is. There is no `reveal` parameter, because
        nobody needs to read it back out of the UI.

    Keeping it out of the environment is the point of the table: a compose
    file, a `.env`, a shell history and a CI secret store are all readable by
    more people than should hold a key to the whole fleet.
    """

    __tablename__ = "mqtt_config"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    host: Mapped[str] = mapped_column(String(200), default="")
    port: Mapped[int] = mapped_column(Integer, default=8883)
    tls: Mapped[bool] = mapped_column(Boolean, default=True)
    username: Mapped[str] = mapped_column(String(120), default="")
    # JSON {"password": "…"}, Fernet-encrypted. A blob rather than a column so
    # a second secret later needs no migration.
    secrets_enc: Mapped[str] = mapped_column(Text, default="")
    # Seconds between buffer flushes to Postgres. See services/mqtt_monitor.py.
    flush_s: Mapped[int] = mapped_column(Integer, default=15)
    keepalive_s: Mapped[int] = mapped_column(Integer, default=60)
    # Prefix only — the monitor appends a per-process suffix, so this can never
    # collide with a real device's client id and disconnect it.
    client_id: Mapped[str] = mapped_column(String(60), default="7sigma-platform")
    updated_by: Mapped[str] = mapped_column(String(100), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ------------------------------------------------------------------- settings
class AppSetting(Base):
    """A runtime override for one `Settings` field, editable in the UI.

    Precedence is DB > environment > code default: a row here wins, and
    deleting it reverts to whatever the environment or the default gave.
    Only keys in `services/appconfig.py::KNOBS` may be written — infrastructure
    (database_url, minio_*, data_dir) and SECRET_KEY are deliberately absent,
    because changing them under a running platform either breaks it or makes
    stored git tokens undecryptable.

    Values are stored as text and coerced back by the knob's declared kind.
    """

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by: Mapped[str] = mapped_column(String(100), default="user")


# ----------------------------------------------------------------------- auth
class User(Base):
    """A person who may sign in. Created by an admin only.

    There is no self-registration and no password recovery, by user decision
    2026-07-31: this is a small private platform, and an admin resetting a
    password in the Setup page is the whole recovery story.

    `username` is stored lowercase (`services/auth.py::normalize_username`) so
    a login can never fork on case. `role` is `admin` or `user`; admin is what
    gates user management and the Setup page's configuration writes.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(60), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(String(120), default="")
    role: Mapped[str] = mapped_column(String(20), default="user")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Light, dark, or follow the operating system. It lives on the ACCOUNT, not
    # in the browser, so the same person gets the same platform on the bench
    # machine and on their laptop without setting it twice. `system` is the
    # default and means "whatever the OS asks for"; the browser still caches
    # the answer, because the choice has to be applied before the first paint
    # and `/api/auth/me` has not answered yet then (`web/src/theme.ts`).
    theme: Mapped[str] = mapped_column(String(10), default="dark")
    # The Google account a remote MCP sign-in must come from (decision 0111).
    # An admin writes it; NULL means this user cannot sign in with Google.
    # Stored lowercase, unique by `ux_users_email`.
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    # The home LDAP uid whose directory password also signs this user in
    # (decision 0114). An admin writes it; NULL means local password only.
    # Stored lowercase, unique by `ux_users_ldap_uid`.
    ldap_uid: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    tokens: Mapped[list["ApiToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan")
    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan")


class ApiToken(Base):
    """A user's machine credential: KiCad, the sync plugin, MCP.

    TWO copies of the secret are stored, and each has one job:

    - `token_hash` (SHA-256) is what a request is verified against. It is a
      plain digest, not a password hash, because the secret is 32 random bytes
      — there is nothing to brute-force, and verification sits on the KiCad
      symbol chooser's critical path where argon2 would cost ~100 ms a call.
    - `token_enc` (Fernet, `services/crypto.py`) exists so the Setup page can
      show a user their token AGAIN, months later. User decision 2026-07-31:
      the token is baked into a personal PCM repository URL, so "show it once
      and never again" would mean a rotation and a KiCad re-install every time
      somebody loses the link. The tradeoff is explicit — a database dump plus
      SECRET_KEY yields every token.

    `prefix` is the first 8 characters, kept in the clear for display and for
    naming a token in the audit log without revealing it.
    """

    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    label: Mapped[str] = mapped_column(String(120), default="")
    prefix: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    token_enc: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped[User] = relationship(back_populates="tokens")

    __table_args__ = (Index("ix_api_token_user", "user_id"),)


class UserSession(Base):
    """A browser session. The cookie carries only `id`, which is random.

    Server-side rows rather than a signed stateless cookie, so that deleting a
    user, deactivating one, or clicking Log out ends the session immediately
    instead of at the next expiry.
    """

    __tablename__ = "user_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    user_agent: Mapped[str] = mapped_column(String(300), default="")
    ip: Mapped[str] = mapped_column(String(60), default="")

    user: Mapped[User] = relationship(back_populates="sessions")

    __table_args__ = (Index("ix_user_session_user", "user_id"),)


# --------------------------------------------------------------- feedback
class FeedbackReport(Base):
    """A bug report or a feature request about the platform itself, filed by a
    person in the web app or by their agent over MCP. Shared by everyone who
    signs in; an administrator sets the status and answers."""

    __tablename__ = "feedback_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # bug | feature
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    # Where it happened: a page address, a tool name. Free text.
    page: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(12), default="open")  # open | planned | done | declined
    response: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(120), default="")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # browser | mcp | token: how it was filed (`tracking.current().client`)
    client: Mapped[str] = mapped_column(String(20), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

# ------------------------------------------------- remote MCP OAuth (decision 0111)
class OAuthClient(Base):
    """A client that registered itself (RFC 7591), e.g. a Claude connector.
    `info` is the SDK's `OAuthClientInformationFull` as JSON."""

    __tablename__ = "oauth_clients"

    client_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    info: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OAuthRequest(Base):
    """An /authorize request waiting for the Google sign-in. Used once."""

    __tablename__ = "oauth_requests"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(100))
    params: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The Google leg: state, nonce and PKCE verifier, set when the user leaves for Google.
    google_state: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    google_nonce: Mapped[str] = mapped_column(String(64), default="")
    google_verifier: Mapped[str] = mapped_column(String(128), default="")


class OAuthCode(Base):
    """An authorization code, stored as its SHA-256. Used once, five minutes."""

    __tablename__ = "oauth_codes"

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(100))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    data: Mapped[dict] = mapped_column(JSONB)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OAuthToken(Base):
    """An access or refresh token, stored as its SHA-256. `pair` is the hash
    of the other token of the same issue, so revoking one revokes both."""

    __tablename__ = "oauth_tokens"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # access | refresh
    client_id: Mapped[str] = mapped_column(String(100))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    scopes: Mapped[list] = mapped_column(JSONB, default=list)
    resource: Mapped[str | None] = mapped_column(Text, nullable=True)
    pair: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_oauth_token_user", "user_id"),)


class LoginAttempt(Base):
    """Failed sign-in counter, per username. Feeds the lockout backoff.

    Keyed on the username rather than the IP: the platform sits behind
    Cloudflare and an nginx hop, so the address a request appears to come from
    is not a stable identity, while the username being guessed is exactly what
    needs protecting.
    """

    __tablename__ = "login_attempts"

    username: Mapped[str] = mapped_column(String(60), primary_key=True)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    first_failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ------------------------------------------------- sales: orders, shipments, device history
# Decision record docs/decisions/0003-orders-shipments-and-device-history.md.
# A sale is no longer a set of columns on a production run: it is an ORDER of
# one or more products, closed by invoices, fulfilled by shipments whose content
# is a set of devices — and every device carries its own append-only history.
# All money on this side is NET; VAT is printed, never computed with.


class Customer(Base):
    """Who buys. A table rather than a string on the run, because orders recur
    and the payment terms feed every invoice's due date."""

    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    tax_id: Mapped[str] = mapped_column(String(40), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    payment_terms_days: Mapped[int] = mapped_column(Integer, default=14)
    notes: Mapped[str] = mapped_column(Text, default="")
    # Decision 0066: what an invoice prints for the buyer. `legal_name` is the
    # registered name (the short `name` labels lists); `key` is the short handle
    # 7Sigma's script used ("zpue"). Customers are shared by both companies and
    # matched by `tax_id` (NIP).
    key: Mapped[str] = mapped_column(String(40), default="")
    legal_name: Mapped[str] = mapped_column(String(512), default="")
    address_l1: Mapped[str] = mapped_column(String(512), default="")
    address_l2: Mapped[str] = mapped_column(String(512), default="")
    country: Mapped[str] = mapped_column(String(2), default="PL")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SalesOrder(Base):
    """One customer order, above the project: an Aqua and a dongle sit on one
    order. `status` is DERIVED from shipments (`orders.refresh_order_status`)
    and never set by hand; `cancelled` is the one manual flag."""

    __tablename__ = "sales_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    order_ref: Mapped[str] = mapped_column(String(200), default="")  # the customer's PO / our ref
    order_date: Mapped[str] = mapped_column(String(20), default="")  # ISO date
    currency: Mapped[str] = mapped_column(String(10), default="PLN")
    vat_pct: Mapped[float] = mapped_column(Float, default=23.0)  # printed only
    status: Mapped[str] = mapped_column(String(20), default="open")  # open|partial|fulfilled|cancelled
    cancelled: Mapped[bool] = mapped_column(Boolean, default=False)
    # Decision 0063: the company that sold it (the seller on its invoices).
    company_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    # Decision 0107. A DRAFT is a planned order the customer has not placed: it
    # counts in no demand, revenue or Home figure, and takes no shipment,
    # allocation or invoice. `plan_key` is the plan's own name for it ("V3-3").
    # `advance_due` overrides the plan's "order date + advance_days".
    draft: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    plan_key: Mapped[str] = mapped_column(String(40), default="", server_default="")
    advance_due: Mapped[str] = mapped_column(String(10), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    customer: Mapped[Customer] = relationship()
    lines: Mapped[list["SalesOrderLine"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="SalesOrderLine.position"
    )
    invoices: Mapped[list["OrderInvoice"]] = relationship(
        back_populates="order", cascade="all, delete-orphan",
        order_by="OrderInvoice.issue_date, OrderInvoice.id",
    )
    shipments: Mapped[list["Shipment"]] = relationship(
        back_populates="order", cascade="all, delete-orphan",
        order_by="Shipment.shipped_at, Shipment.id",
    )


class SalesOrderLine(Base):
    """One product on an order: a project (optionally a board + variant), a
    quantity and a NET unit price in the order's currency."""

    __tablename__ = "sales_order_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id"))
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    board: Mapped[str] = mapped_column(String(200), default="")
    variant: Mapped[str] = mapped_column(String(100), default="")
    product: Mapped[str] = mapped_column(String(200), default="")  # what the invoice calls it
    qty_ordered: Mapped[int] = mapped_column(Integer, default=0)
    unit_price: Mapped[float] = mapped_column(Float, default=0.0)  # net, order currency
    position: Mapped[int] = mapped_column(Integer, default=0)
    # Set by the startup migration that turned a run's sale columns into an
    # order line (decision 0003 §10). UNIQUE so the migration is idempotent.
    migrated_from_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    order: Mapped[SalesOrder] = relationship(back_populates="lines")

    __table_args__ = (
        Index("ix_order_lines_order", "order_id"),
        Index("ix_order_lines_project", "project_id"),
        UniqueConstraint("migrated_from_run_id", name="uq_order_line_migrated_run"),
    )


class OrderInvoice(Base):
    """A document issued against an order. `advance` + `final` + `correction`
    are expected to sum to the order's net total (a warning, never a block);
    a `proforma` is not money and counts towards nothing. Revenue converts per
    invoice AT ITS ISSUE DATE — the rate the accounting uses."""

    __tablename__ = "order_invoices"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id"))
    kind: Mapped[str] = mapped_column(String(20), default="final")  # proforma|advance|final|correction
    number: Mapped[str] = mapped_column(String(100), default="")
    issue_date: Mapped[str] = mapped_column(String(20), default="")  # ISO
    due_date: Mapped[str] = mapped_column(String(20), default="")  # ISO; default issue + terms
    net_amount: Mapped[float] = mapped_column(Float, default=0.0)
    currency: Mapped[str] = mapped_column(String(10), default="")  # empty = the order's
    paid_at: Mapped[str] = mapped_column(String(20), default="")  # ISO; "" = unpaid
    attachment_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft -> run_attachments
    notes: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    order: Mapped[SalesOrder] = relationship(back_populates="invoices")

    __table_args__ = (Index("ix_order_invoices_order", "order_id"),)


class Shipment(Base):
    """A header: when, under which delivery note, which way. Its CONTENT is the
    set of `shipped` (or `returned`) device events pointing at it — and nothing
    else. There was a `ShipmentLine` carrying a per-line quantity for stock with
    no device rows behind it; it is gone (decision 0049), because a quantity is a
    guess and a guess cannot be told from an observation once it is written."""

    __tablename__ = "shipments"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id"))
    kind: Mapped[str] = mapped_column(String(20), default="delivery")  # delivery|return
    shipped_at: Mapped[str] = mapped_column(String(20), default="")  # ISO date
    delivery_note: Mapped[str] = mapped_column(String(200), default="")
    tracking: Mapped[str] = mapped_column(String(200), default="")
    notes: Mapped[str] = mapped_column(String(500), default="")
    # open | sent | cancelled (decision 0053). An OPEN shipment is a box being
    # packed: its devices carry an `allocated` event naming it and nothing has
    # left. `sent` writes their `shipped` events. Every shipment recorded before
    # the status existed was a delivery that had left, hence the default.
    status: Mapped[str] = mapped_column(String(12), default="sent")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    order: Mapped[SalesOrder] = relationship(back_populates="shipments")

    __table_args__ = (Index("ix_shipments_order", "order_id"),)


class DeviceEvent(Base):
    """The append-only history of one device. The newest event IS the state.

    kind            references                              state after
    produced        production_run_id                       in_stock
    allocated       order_line_id, shipment_id when packed  allocated
                    into an OPEN shipment (decision 0053)
    unallocated     order_line_id, shipment_id — taken out  in_stock
                    of the box before it was sent. No
                    shipment: a reservation released.
    shipped         order_line_id, shipment_id,             shipped
                    replaces_device_id (a replacement),
                    auto (FIFO picked it, nobody typed it)
    unshipped       shipment_id — a delivery that never     in_stock
                    carried it: a whole shipment taken back
                    (0028) or one device off one (0057)
    returned        order_line_id, shipment_id, reason      returned
    repaired        cost lines                              in_stock
    disposed        reason                                  disposed
    missing         note — a stock count did not find it    missing
                    (decision 0057); a delivery may still
                    ship it
    found           note — it turned up on our side         in_stock

    Fulfilment counts `shipped` events with NO `replaces_device_id`; a device
    re-shipped to the same order after repair names ITSELF as the replaced
    device, so it is never counted twice.
    """

    __tablename__ = "device_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("device_units.id"))
    kind: Mapped[str] = mapped_column(String(20))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str] = mapped_column(String(100), default="")
    note: Mapped[str] = mapped_column(String(500), default="")
    reason: Mapped[str] = mapped_column(String(60), default="")
    auto: Mapped[bool] = mapped_column(Boolean, default=False)
    production_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft
    order_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_order_lines.id"), nullable=True
    )
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipments.id"), nullable=True)
    replaces_device_id: Mapped[int | None] = mapped_column(
        ForeignKey("device_units.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    device: Mapped[DeviceUnit] = relationship(back_populates="events", foreign_keys=[device_id])
    cost_lines: Mapped[list["RepairCostLine"]] = relationship(
        back_populates="event", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_device_events_device", "device_id", "at"),
        Index("ix_device_events_line", "order_line_id"),
        Index("ix_device_events_shipment", "shipment_id"),
        Index("ix_device_events_kind", "kind"),
    )


class RepairCostLine(Base):
    """What a repair cost, charged to the order the device was last shipped
    to. `labour` or `material`; a material line may name a library component
    drawn from the parts pool. Labour is not recorded yet — the kind exists so
    it can be (decision 0003 §7)."""

    __tablename__ = "repair_cost_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("device_events.id"))
    kind: Mapped[str] = mapped_column(String(20), default="material")  # labour|material
    amount: Mapped[float] = mapped_column(Float, default=0.0)  # net
    currency: Mapped[str] = mapped_column(String(10), default="PLN")
    component_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft
    qty: Mapped[float] = mapped_column(Float, default=1.0)
    note: Mapped[str] = mapped_column(String(300), default="")

    event: Mapped[DeviceEvent] = relationship(back_populates="cost_lines")


# ---------------------------------------------------- sales invoices (0066)
class SalesInvoice(Base):
    """A sales document a company issued: a VAT invoice, a proforma, a
    correction, an advance or a settlement invoice (decision 0066).

    The DOCUMENT is `body` — seller and buyer as printed, the positions, the
    totals per rate, payment, bank account, extra lines, the correction and
    advance blocks — kept whole because an invoice is read as one printed page
    and imported history must stay exactly as it was issued, arithmetic errors
    included (`body.notes` says so). The typed columns are what lists, filters,
    numbering and the books need. Amounts are exact decimals.

    `status`: `draft` (a VAT document before KSeF accepted it), `issued`,
    `error` (issued with a mistake a correction fixes), `cancelled` (a draft
    never sent). A proforma is issued when written: it never goes to KSeF.
    """

    __tablename__ = "sales_invoices"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer)                      # the seller
    kind: Mapped[str] = mapped_column(String(20), default="vat")          # vat|proforma|correction|advance|settlement
    status: Mapped[str] = mapped_column(String(20), default="draft")      # draft|issued|error|cancelled
    number: Mapped[str] = mapped_column(String(60), default="")
    issue_date: Mapped[str] = mapped_column(String(10), default="")
    sale_date: Mapped[str] = mapped_column(String(10), default="")
    customer_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    buyer_nip: Mapped[str] = mapped_column(String(40), default="")
    buyer_name: Mapped[str] = mapped_column(String(512), default="")
    currency: Mapped[str] = mapped_column(String(3), default="PLN")
    net_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    vat_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    gross_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    amount_due: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    due_date: Mapped[str] = mapped_column(String(10), default="")
    paid: Mapped[bool] = mapped_column(Boolean, default=False)
    paid_date: Mapped[str] = mapped_column(String(10), default="")
    corrects_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # soft ptr
    order_id: Mapped[int | None] = mapped_column(Integer, nullable=True)     # soft ptr
    template_key: Mapped[str] = mapped_column(String(40), default="")
    ksef_number: Mapped[str] = mapped_column(String(64), default="")
    ksef_hash: Mapped[str] = mapped_column(String(64), default="")
    ksef_received_at: Mapped[str] = mapped_column(String(40), default="")
    # MinIO keys: the official XML downloaded from KSeF once it is issued.
    official_xml_key: Mapped[str] = mapped_column(String(300), default="")
    # Decision 0079, as on a supplier document.
    accountant_sent_at: Mapped[str] = mapped_column(String(10), default="", server_default="")
    accountant_sent_via: Mapped[str] = mapped_column(String(20), default="", server_default="")
    accountant_sent_ref: Mapped[str] = mapped_column(String(200), default="", server_default="")
    source: Mapped[str] = mapped_column(String(40), default="platform")    # platform|script|ksef
    body: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_by: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        Index("ix_sales_invoices_company_date", "company_id", "issue_date"),
        Index("ix_sales_invoices_number", "company_id", "kind", "number"),
        # Two writers taking the same next number: the second is refused (the
        # service takes an automatic number again). Imported history keeps the
        # numbers it printed, duplicates included, so it is outside the index.
        Index("uq_sales_invoices_number", "company_id", "kind", "number", unique=True,
              postgresql_where=text("number <> '' AND status <> 'cancelled' AND source NOT LIKE 'script%'")),
    )


class SalesInvoiceTemplate(Base):
    """A recurring invoice: the buyer and positions issued again every month
    (7Sigma's `cykliczne.json`). "Generate for a month" writes a draft dated the
    template's day of that month (decision 0066)."""

    __tablename__ = "sales_invoice_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(String(500), default="")
    customer_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    day: Mapped[str] = mapped_column(String(10), default="last")          # "last" or 1..28
    payment_terms_days: Mapped[int] = mapped_column(Integer, default=14)
    lines: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    extra_info: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("company_id", "key", name="uq_sales_template_key"),)


class SalesProduct(Base):
    """A company's price list: the name a position is invoiced under, its
    usual net price, rate and unit (7Sigma's `produkty.json`)."""

    __tablename__ = "sales_products"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(512))
    unit_net: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    vat_rate: Mapped[str] = mapped_column(String(10), default="23")
    unit: Mapped[str] = mapped_column(String(20), default="szt.")
    source: Mapped[str] = mapped_column(String(100), default="")          # the document the price came from
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (UniqueConstraint("company_id", "name", name="uq_sales_product_name"),)


# ------------------------------------------------------------- KSeF (0067)
class KsefCredential(Base):
    """A company's KSeF token, for READING its invoices (decision 0067). One row
    per company.

    Like the broker credential (`MqttConfig`): encrypted at rest (`token_enc`,
    services/crypto.py), every route is admin-only, and the token is never
    returned — only whether one is set. Never an environment variable.
    """

    __tablename__ = "ksef_credentials"

    company_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_enc: Mapped[str] = mapped_column(Text, default="")
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(String(500), default="")
    #: KSeF limits queries per hour; a sync before this time is refused.
    rate_limited_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: The newest issue date read so far, per side; the next sync starts a week before.
    sales_read_to: Mapped[str] = mapped_column(String(10), default="")
    purchases_read_to: Mapped[str] = mapped_column(String(10), default="")
    updated_by: Mapped[str] = mapped_column(String(100), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class KsefInvoice(Base):
    """One invoice KSeF holds for a company, as fetched (decision 0067).

    The INBOX: fetching writes here and nowhere else, so reading KSeF never
    moves money. A sales invoice is LINKED to the platform's own record of it;
    a purchase is IMPORTED as a supplier document when a person or an agent
    decides, or SKIPPED with a reason.
    """

    __tablename__ = "ksef_invoices"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer)
    side: Mapped[str] = mapped_column(String(10))                       # sales | purchase
    # Unique PER COMPANY (`uq_ksef_invoices_company_number`): an invoice between
    # our two companies is the seller's sales row and the buyer's purchase row.
    ksef_number: Mapped[str] = mapped_column(String(64))
    invoice_number: Mapped[str] = mapped_column(String(256), default="")
    invoice_type: Mapped[str] = mapped_column(String(20), default="")   # Vat, Kor, Zal, ...
    issue_date: Mapped[str] = mapped_column(String(10), default="")
    seller_nip: Mapped[str] = mapped_column(String(40), default="")
    seller_name: Mapped[str] = mapped_column(String(512), default="")
    buyer_nip: Mapped[str] = mapped_column(String(40), default="")
    buyer_name: Mapped[str] = mapped_column(String(512), default="")
    net: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    vat: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    gross: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="PLN")
    #: base64url SHA-256 of the XML, from the metadata: the QR code's last part
    xml_hash: Mapped[str] = mapped_column(String(64), default="")
    received_at: Mapped[str] = mapped_column(String(40), default="")
    meta: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    xml_key: Mapped[str] = mapped_column(String(300), default="")       # MinIO, once downloaded
    status: Mapped[str] = mapped_column(String(20), default="new")      # new | linked | imported | skipped
    sales_invoice_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str] = mapped_column(String(500), default="")
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_ksef_invoices_company_side", "company_id", "side", "status"),
                      Index("uq_ksef_invoices_company_number", "company_id", "ksef_number", unique=True))


# ---------------------------------------------------- company books (0068)
class CompanyTaxEntry(Base):
    """A tax or contribution for one month, as the accountant computed it
    (decision 0068): VAT, PIT, CIT, ZUS (the health contribution included,
    decision 0081), other. `status` is `estimated` until the accountant's
    figure is `final`, the way a batch has a planned and an actual cost. The
    page sets these beside the platform's own estimate. `interest` is the
    late-payment interest paid on top of `amount` (decision 0081): never a
    cost, never in a tax estimate."""

    __tablename__ = "company_tax_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer)
    period: Mapped[str] = mapped_column(String(7))                       # YYYY-MM
    kind: Mapped[str] = mapped_column(String(20))                        # vat|pit|cit|zus|other
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0)
    interest: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(20), default="final")     # estimated | final
    due_date: Mapped[str] = mapped_column(String(10), default="")
    paid_date: Mapped[str] = mapped_column(String(10), default="")
    note: Mapped[str] = mapped_column(String(500), default="")
    entered_by: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (UniqueConstraint("company_id", "period", "kind", name="uq_company_tax_entry"),)


class CompanyTaxPeriod(Base):
    """The income-tax form a company uses FROM one quarter on, until the next
    row (decision 0078). A company changes its form at the start of a year by
    law (art. 9a ustawy o PIT, by the 20th of the month after its first
    revenue), and the setting is per quarter on the user's request
    (2026-10-06). `rate` overrides the statutory computation with an
    effective rate in percent (of income, or of revenue for `lump`), for a
    year whose return shows what the tax really was (IP BOX, deductions)."""

    __tablename__ = "company_tax_periods"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer)
    from_quarter: Mapped[str] = mapped_column(String(7))                 # YYYY-Qn
    form: Mapped[str] = mapped_column(String(20))
    rate: Mapped[Decimal | None] = mapped_column(Numeric(6, 3), nullable=True)
    note: Mapped[str] = mapped_column(String(500), default="")
    entered_by: Mapped[str] = mapped_column(String(100), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (UniqueConstraint("company_id", "from_quarter", name="uq_company_tax_period"),)


class OverheadCategory(Base):
    """One category of company overhead (decisions 0068, 0091). A position
    with `allocate="overhead"` names it in `run_cost_lines.overhead_category`
    by `key`, so the key never changes once created; the label may.
    `services/overhead.py` owns the rules: an admin adds and removes them, and
    one is removed only when no live position names it."""

    __tablename__ = "overhead_categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(40), unique=True)
    label: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="")


class RecordFile(Base):
    """A file kept as the evidence of a sales invoice or a tax entry (decision
    0077): the PDF a company issued before the platform or KSeF wrote its
    invoices, the accountant's notice of a tax. Bytes live in MinIO under
    `record-files/`, never under a run's prefix. One owner, named by
    `owner_kind` and `owner_id` (a soft pointer); `company_id` is the owner's
    company, so the company gate reads it without the owner."""

    __tablename__ = "record_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(Integer)
    owner_kind: Mapped[str] = mapped_column(String(20))                   # sales_invoice | tax_entry
    owner_id: Mapped[int] = mapped_column(Integer)
    filename: Mapped[str] = mapped_column(String(300))
    content_type: Mapped[str] = mapped_column(String(100), default="application/octet-stream")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    minio_key: Mapped[str] = mapped_column(String(500))
    note: Mapped[str] = mapped_column(String(500), default="")
    uploaded_by: Mapped[str] = mapped_column(String(100), default="")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_record_files_owner", "owner_kind", "owner_id"),)


# ------------------------------------------------------------------ planning
# Decision 0107. A plan owns drafts of real records (a draft sales order, a
# planned batch, a draft purchase order) and dates them with nodes. Everything
# a plan shows is computed on read by `services/planning.py`; these tables hold
# only what a person typed or accepted.


class Plan(Base):
    """One contract's plan: the group its drafts join with `plan_id`, and the
    contract's parameters. `reviewed` is the inputs a person last looked at:
    `{project id: {"snapshot_id": n, "process_version_id": n}}`."""

    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    company_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    customer_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")          # draft|sent|agreed
    sent_on: Mapped[str] = mapped_column(String(10), default="")
    agreed_on: Mapped[str] = mapped_column(String(10), default="")
    currency: Mapped[str] = mapped_column(String(3), default="PLN")
    vat_pct: Mapped[float] = mapped_column(Float, default=23.0)
    advance_pct: Mapped[float] = mapped_column(Float, default=60.0)
    advance_days: Mapped[int] = mapped_column(Integer, default=14)            # advance due = order date + this
    final_days: Mapped[int] = mapped_column(Integer, default=14)              # final due = last delivery + this
    min_lead_months: Mapped[int] = mapped_column(Integer, default=2)          # advance due -> first delivery
    advance_limit_net: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivery_weekday: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 0 = Monday
    build_lead_days: Mapped[int] = mapped_column(Integer, default=7)          # a unit leaves the line this early
    attrition_pct: Mapped[float] = mapped_column(Float, default=2.0)
    reviewed: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="")

    projects: Mapped[list["PlanProject"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", order_by="PlanProject.id")


class PlanProject(Base):
    """Which design a plan builds a project from (decision 0107 item 10): one
    fixed snapshot, or the newest ready snapshot of a branch."""

    __tablename__ = "plan_projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    project_id: Mapped[int] = mapped_column(Integer)
    board: Mapped[str] = mapped_column(String(200), default="")
    variant: Mapped[str] = mapped_column(String(100), default="")
    snapshot_mode: Mapped[str] = mapped_column(String(10), default="fixed")   # fixed|branch
    snapshot_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    branch: Mapped[str] = mapped_column(String(100), default="")
    line_rate_week: Mapped[int | None] = mapped_column(Integer, nullable=True)

    plan: Mapped[Plan] = relationship(back_populates="projects")

    __table_args__ = (UniqueConstraint("plan_id", "project_id", name="uq_plan_project"),)


class PlanNode(Base):
    """One planned date (decision 0107 item 5). `fixed` holds `day`; `after`
    follows the latest of `after` (refs: "n:<node id>", "order:<order id>",
    "advance:<order id>") plus `lag` in `lag_unit`, then snaps forward to
    `snap_weekday`. `done_on` is the fact: once set, the node is that day.
    `amount` is money the node pays out (net, `currency`), for the funding
    check. `subject_id` is the record the node dates, by `kind`."""

    __tablename__ = "plan_nodes"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(20))  # delivery|batch_order|batch_arrival|po_order|po_arrival|lot|milestone|closure
    subject_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    label: Mapped[str] = mapped_column(String(300), default="")
    mode: Mapped[str] = mapped_column(String(10), default="fixed")            # fixed|after
    day: Mapped[str] = mapped_column(String(10), default="")
    after: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    lag: Mapped[int] = mapped_column(Integer, default=0)
    lag_unit: Mapped[str] = mapped_column(String(10), default="days")         # days|workdays|weeks|months
    snap_weekday: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_day: Mapped[str] = mapped_column(String(10), default="")              # a closure's last day
    duration_days: Mapped[int | None] = mapped_column(Integer, nullable=True)  # a milestone that takes time
    source: Mapped[str] = mapped_column(String(20), default="")               # estimate|measured|confirmed
    source_text: Mapped[str] = mapped_column(String(300), default="")
    party: Mapped[str] = mapped_column(String(10), default="ours")            # ours|customer|supplier
    done_on: Mapped[str] = mapped_column(String(10), default="")
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="PLN")
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_plan_nodes_plan", "plan_id"),
                      Index("ix_plan_nodes_subject", "kind", "subject_id"))


class SalesOrderDelivery(Base):
    """One planned delivery of an order line: a quantity on a date node
    (decision 0107 item 3). Shipments are compared with it; nothing ships
    because of it."""

    __tablename__ = "sales_order_deliveries"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_line_id: Mapped[int] = mapped_column(ForeignKey("sales_order_lines.id"))
    qty: Mapped[int] = mapped_column(Integer, default=0)
    node_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)

    __table_args__ = (Index("ix_order_deliveries_line", "order_line_id"),)


class PurchaseOrder(Base):
    """A purchase before its invoice (decision 0107 item 17): `draft` (a person
    accepted a plan's proposal or wrote it), `ordered` (placed with the
    supplier), `received`, `cancelled`. In a plan its dates are the nodes
    `order_node_id` / `arrival_node_id`; outside one, `ordered_on` and
    `expected_on`. `proposal` is the proposal as it was accepted, so a later
    proposal can be compared with it."""

    __tablename__ = "purchase_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supplier_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supplier: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    reference: Mapped[str] = mapped_column(String(200), default="")
    currency: Mapped[str] = mapped_column(String(3), default="PLN")
    order_node_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    arrival_node_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ordered_on: Mapped[str] = mapped_column(String(10), default="")
    expected_on: Mapped[str] = mapped_column(String(10), default="")
    received_on: Mapped[str] = mapped_column(String(10), default="")
    proposal_key: Mapped[str] = mapped_column(String(300), default="")
    proposal: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="")

    lines: Mapped[list["PurchaseOrderLine"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="PurchaseOrderLine.position")

    __table_args__ = (Index("ix_purchase_orders_plan", "plan_id"),)


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    po_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"))
    component_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mpn: Mapped[str] = mapped_column(String(200), default="")
    lcsc: Mapped[str] = mapped_column(String(50), default="")
    name: Mapped[str] = mapped_column(String(300), default="")
    qty: Mapped[float] = mapped_column(Float, default=0.0)
    unit_price: Mapped[float | None] = mapped_column(Float, nullable=True)   # in the order's currency
    position: Mapped[int] = mapped_column(Integer, default=0)

    order: Mapped[PurchaseOrder] = relationship(back_populates="lines")


class PlanLot(Base):
    """A machining lot of a prepared-part recipe (decision 0107 item 13): the
    recipe of the project's current process, a quantity, a start node, and a
    rate in units per working day (else the recipe's `rate_per_day`) or a
    fixed duration in working days."""

    __tablename__ = "plan_lots"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    project_id: Mapped[int] = mapped_column(Integer)
    recipe_key: Mapped[str] = mapped_column(String(80))
    label: Mapped[str] = mapped_column(String(200), default="")
    qty: Mapped[float] = mapped_column(Float, default=0.0)
    rate_per_day: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_node_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlanReservation(Base):
    """Stock set aside for a plan (decision 0107 item 18). It moves no stock and
    no money. `source_line_id` names the purchase position it came from, when
    it came from one (a JLC lot is a position)."""

    __tablename__ = "plan_reservations"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    company_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    component_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mpn: Mapped[str] = mapped_column(String(200), default="")
    lcsc: Mapped[str] = mapped_column(String(50), default="")
    qty: Mapped[float] = mapped_column(Float, default=0.0)
    source_line_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(100), default="")

    __table_args__ = (Index("ix_plan_reservations_plan", "plan_id"),)


class PlanCustomerPart(Base):
    """A part the customer supplies for each unit (the SIM cards of CE 2027):
    the plan computes how many are needed by which day; nothing is drawn."""

    __tablename__ = "plan_customer_parts"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    name: Mapped[str] = mapped_column(String(200))
    per_unit: Mapped[float] = mapped_column(Float, default=1.0)
    received: Mapped[float] = mapped_column(Float, default=0.0)
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(String(500), default="")
