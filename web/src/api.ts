/** Typed client for the Henry platform API.
 *
 * Shapes mirror the FastAPI routers in platform/api/app/routers/
 * (categories.py, components.py, import_station.py).
 */
import { APP_BASE } from "./appbase";
import type { LibSymbol, SchTheme, SheetDrawing } from "./sim/draw/types";
import type { PaletteEntry, SchDoc } from "./sim/edit/doc";

/** Where the API lives, as a prefix for every request path.
 *
 * Defaults to APP_BASE — same origin, same mount point. That is what the
 * deployed images do: nginx serves the SPA and proxies /api, /kicad and /files
 * to the api container (see web/default.conf.template), and the Vite dev
 * server proxies the same paths (see vite.config.ts). Under a prefix the API
 * rides along with the app, so APP_BASE="/lib" gives "/lib/api/…".
 *
 * Set VITE_API_URL only to point a build at an API on another origin — it is
 * inlined at build time, so a value baked into an image would tie that image
 * to one hostname, which is why it is not the default.
 */
export const API_URL: string = import.meta.env.VITE_API_URL ?? APP_BASE;

/** API address for messages the user reads — "" is same-origin. */
export const apiOrigin = (): string =>
  API_URL || (typeof window === "undefined" ? "the same origin" : window.location.origin);

/** The API address as an ABSOLUTE url, the way THIS browser reaches it.
 *
 * The flasher sends it to the engine, which needs an address a DEVICE on WiFi
 * can also fetch from. A relative API_URL resolves against the current page,
 * so a deployment under /lib yields "https://host/lib". A VITE_API_URL that
 * names a loopback port yields that port, and the engine drops it — see
 * `_resolve_base_url` in api/app/services/flasher/engine.py.
 */
export const apiBaseUrl = (): string => {
  if (typeof window === "undefined") return API_URL;
  return new URL(API_URL || "/", window.location.href).href.replace(/\/+$/, "");
};

/** The app's own mount point as an absolute url.
 *
 * The dev server proxies /api (see vite.config.ts) and the deployed image is
 * same-origin, so this address reaches the API in both — including on a dev
 * machine, where API_URL points at a loopback port no device can use. Opening
 * the bench by the machine's LAN address is therefore all the flasher needs.
 */
export const sameOriginBase = (): string => {
  if (typeof window === "undefined") return APP_BASE;
  return new URL(APP_BASE || "/", window.location.href).href.replace(/\/+$/, "");
};

// ---------------------------------------------------------------- categories

export interface CategoryNode {
  id: number;
  name: string;
  parent_id: number | null;
  /** Components whose current version sits directly in this category. */
  component_count: number;
  /** component_count plus everything under descendant categories. */
  total_count: number;
  has_defaults: boolean;
  children: CategoryNode[];
}

// ---------------------------------------------------------------- components

export interface ComponentListItem {
  id: number;
  name: string;
  mfg_pn: string;
  manufacturer: string;
  version_no: number;
  status: string;
  category_id: number | null;
  category_path: string;
  base_component: string;
  description: string;
  value: string;
  footprint: string;
  lcsc: string;
  /** Unit price at the 1000-qty break (or the nearest tier above, per `bulk_qty`). */
  price_bulk: string;
  /** Which ladder tier `price_bulk` was actually sourced from, e.g. "1000", "5000". */
  bulk_qty: string;
  /** Primary datasheet source URL ("" when none). */
  datasheet: string;
  /** Production sign-off state — see SignoffState. */
  signoff: SignoffState;
  /** Effective review state (component + pinned symbol/footprint legs). */
  review: ReviewState;
  review_provenance: ReviewActor | null;
  lifecycle: LifecycleState;
}

export interface ComponentListResponse {
  total: number;
  page: number;
  page_size: number;
  items: ComponentListItem[];
}

/** A drawing a component version PINS. `version_no` is what this component was
 *  generated against; `current_version_no` is what the library serves KiCad
 *  today, so `is_current === false` means the part is drawn on a superseded
 *  symbol or land pattern. `id` is the parent row, for linking. */
export interface PinnedRef {
  id: number;
  name: string;
  version_no: number;
  current_version_no: number | null;
  is_current: boolean;
}

export interface VersionSummary {
  version_no: number;
  status: string;
  created_at: string;
  created_by: string | null;
  approved_by: string | null;
  comment: string | null;
  category_id: number | null;
  category_path: string;
  base_component: string;
  symbol: PinnedRef | null;
  footprint: PinnedRef | null;
}

export interface ComponentDetail {
  id: number;
  name: string;
  in_library: boolean;
  /** False = virtual part (test point, logo, fiducial, mounting hole):
   *  excluded from project BOM totals, orders and stock checks. */
  purchasable: boolean;
  current_version_no: number | null;
  versions: VersionSummary[];
  /** Production sign-off state of the CURRENT version — see SignoffState. */
  signoff: SignoffState;
  lifecycle: LifecycleState;
  /** Effective review state: weakest of the component's own record and its
   *  pinned symbol/footprint records. */
  review: {
    state: ReviewState;
    provenance: ReviewActor | null;
    blockers: string[];
    /** Per-drawing breakdown the aggregate is the WEAKEST of, so the page can
     *  say WHICH of the three is unchecked instead of only "partial". */
    parts: Partial<Record<"component" | "symbol" | "footprint", ReviewPart>>;
  };
}

/** One subject's verification state within `ComponentDetail.review.parts`. */
export interface ReviewPart {
  state: ReviewState;
  provenance: ReviewActor | null;
  answered?: number;
  total?: number;
  skipped?: number;
  failed?: number;
  flagged?: number;
  unanswered?: string[];
}

export interface PropertyRow {
  position: number;
  key: string;
  value: string | null;
  is_null: boolean;
  hide: boolean;
  show_name: boolean;
  layout: Record<string, unknown> | null;
  resolved_value: string;
}

/** Auto-managed LCSC pricing, component-scoped (identical across versions). */
export interface Prices {
  price_1: string | null;
  price_100: string | null;
  price_bulk: string | null;
  bulk_qty: string | null;
  source: string | null;
  updated: string | null;
}

export interface DatasheetVersionInfo {
  version_no: number;
  fetched_at: string;
  size_bytes: number;
  sha256: string;
  text_layer: TextLayer;
  page_count: number | null;
  text_pages: number | null;
  /** Revision label parsed from the document ("Rev. B", "SLVSF14B"), or null. */
  doc_revision: string | null;
}

/** Can this document be searched and read, or are its pages only images?
 *  Decided once at store time by the API — see
 *  api/app/services/datasheet_store.classify_text_layer for the rules.
 *
 *  `text`  searchable — (nearly) every page carries a text layer
 *  `mixed` some pages are text, the rest are images
 *  `scan`  no text at all: unsearchable, and the agent reads blank pages
 *  `none`  not a PDF (an archived web page, a DXF, a STEP file…)
 *  `error` a PDF that would not open, or one locked with a password
 *  `""`    not classified yet (the backfill has not reached it) */
export type TextLayer = "text" | "mixed" | "scan" | "none" | "error" | "";

/** Datasheet row, component-scoped. Position 0 is the KiCad-native one. */
export interface DatasheetRow {
  id: number;
  position: number;
  label: string;
  source_url: string | null;
  has_file: boolean;
  /** Version number of the current local PDF copy (null = none yet). */
  pdf_version_no: number | null;
  filename: string | null;
  content_type: string | null;
  size_bytes: number | null;
  fetched_at: string | null;
  /** Searchability of the CURRENT stored copy. */
  text_layer: TextLayer;
  page_count: number | null;
  text_pages: number | null;
  /** Revision label of the CURRENT stored copy, or null when none parsed. */
  doc_revision: string | null;
  /** Other components whose current copy is the very same stored file. */
  shared_with: string[];
  versions: DatasheetVersionInfo[];
}

/** Which exact PDF content a component version used (version-scoped). */
export interface DatasheetPin {
  datasheet_id: number;
  label: string;
  pdf_version_no: number | null;
}

export interface VersionDetail extends VersionSummary {
  component_id: number;
  component_name: string;
  prices: Prices | null;
  datasheets: DatasheetRow[];
  datasheet_pins: DatasheetPin[];
  removed_properties: string[];
  properties: PropertyRow[];
}

// ------------------------------------------------------------------ editing

export interface SymbolListItem {
  id: number;
  name: string;
  version_no: number | null;
  /** Cache key for templatePreviewUrl — see that function. */
  version_id: number | null;
  pin_count: number | null;
  comment_count: number;
}

export interface FootprintListItem {
  id: number;
  name: string;
  version_no: number | null;
  /** Cache key for templatePreviewUrl — see that function. */
  version_id: number | null;
  pad_count: number | null;
  comment_count: number;
}

export interface PropertyIn {
  key: string;
  value: string | null;
  is_null: boolean;
  hide: boolean;
  show_name: boolean;
  layout: Record<string, unknown> | null;
}

/** Datasheet row sent on save. Include `id` of an existing row to keep its
 *  locally-fetched file (preserved only if the URL is unchanged). */
export interface DatasheetIn {
  id: number | null;
  label: string;
  source_url: string | null;
}

export interface VersionCreate {
  base_component: string;
  category_id: number;
  properties: PropertyIn[];
  removed_properties: string[] | null;
  /** null = leave the datasheet set unchanged; an array REPLACES it. */
  datasheets: DatasheetIn[] | null;
  comment: string | null;
}

export interface VersionCreateResponse extends VersionSummary {
  component_id: number;
  component_name: string;
  mirror: Record<string, number>;
  mirror_warnings: string[];
}

// -------------------------------------------------------------------- import

// -------------------------------------------------------------------- client

export class ApiError extends Error {
  readonly status: number;
  /** The parsed `detail` payload of a structured refusal, when the body
   *  carried one — lets a caller render context (e.g. the production-run
   *  review warning) instead of only the sentence. */
  readonly detail?: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

/** Human-readable message for any error thrown by this client. */
export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return String(err);
}

export function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

/** Called by the auth provider when any request comes back 401.
 *
 * The session cookie can die between page loads (logout in another tab, an
 * admin revoking it, plain expiry). Without this hook the SPA would keep
 * rendering with stale data and one failing panel per screen; instead the
 * provider flips to the login page the moment the server stops recognising us.
 */
let onUnauthorized: (() => void) | null = null;

export function setUnauthorizedHandler(fn: (() => void) | null): void {
  onUnauthorized = fn;
}

// ------------------------------------------------------------ company scope

/** The company the header switcher shows: a company id, or "all" (decision
 *  0063). Kept in the browser; every request carries it as `X-Company`, and
 *  the server never widens it past the companies the user may see. */
const SCOPE_KEY = "company.scope";

export function companyScope(): string {
  try {
    return localStorage.getItem(SCOPE_KEY) || "all";
  } catch {
    return "all";
  }
}

export function setCompanyScope(scope: string): void {
  try {
    localStorage.setItem(SCOPE_KEY, scope);
  } catch {
    // a private window: the switcher still applies until the page reloads
  }
}

function withScope(init?: RequestInit): RequestInit {
  const headers = new Headers(init?.headers ?? undefined);
  if (!headers.has("X-Company")) headers.set("X-Company", companyScope());
  return { ...init, headers };
}

/** A list call that must show every company the user may see, whatever the
 *  header switcher shows. The production benches pass it: a bench browser
 *  left on one company must still find the other company's project and
 *  batch. The server never widens "all" past the user's companies. */
export type ListScope = "header" | "all";

function scopeHeaders(scope: ListScope | undefined): HeadersInit | undefined {
  return scope === "all" ? { "X-Company": "all" } : undefined;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    // `include`, not the `same-origin` default: a dev server aimed at a remote
    // API is cross-origin, and the session lives in a cookie. The API sets
    // allow_credentials with an explicit origin list to match.
    res = await fetch(`${API_URL}${path}`, { credentials: "include", ...withScope(init) });
  } catch (err) {
    if (isAbortError(err)) throw err;
    throw new ApiError(0, `Cannot reach API at ${apiOrigin()} (${errorMessage(err)})`);
  }
  if (!res.ok) {
    let detail = "";
    let detailPayload: unknown;
    try {
      const body = (await res.json()) as { detail?: unknown };
      detailPayload = body.detail;
      if (typeof body.detail === "string") {
        detail = body.detail;
      } else if (
        body.detail &&
        typeof body.detail === "object" &&
        !Array.isArray(body.detail) &&
        typeof (body.detail as { error?: unknown }).error === "string"
      ) {
        // structured refusal: {error, …context}. The context keys stay in the
        // payload for non-browser callers; `error` is the readable sentence.
        detail = (body.detail as { error: string }).error;
      } else if (Array.isArray(body.detail)) {
        // Pydantic validation errors: [{loc, msg, type}, ...]
        detail = body.detail
          .map((d) =>
            d && typeof d === "object" && "msg" in d
              ? String((d as { msg: unknown }).msg)
              : JSON.stringify(d),
          )
          .join("; ");
      }
    } catch {
      // non-JSON error body — fall through to statusText
    }
    // A dead session must bounce to the login page, not surface as one broken
    // panel per screen. `/api/auth/*` is excluded: a wrong password there is a
    // 401 the login form itself must render.
    if (res.status === 401 && !path.startsWith("/api/auth/")) onUnauthorized?.();
    throw new ApiError(res.status, detail || `${res.status} ${res.statusText}`, detailPayload);
  }
  return (await res.json()) as T;
}

export function getCategories(signal?: AbortSignal): Promise<CategoryNode[]> {
  return request("/api/categories", { signal });
}

export function createCategory(name: string, parent_id: number | null): Promise<unknown> {
  return request("/api/categories", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, parent_id }),
  });
}

export function updateCategory(
  id: number,
  body: { name?: string; parent_id?: number | null; position?: number },
): Promise<unknown> {
  return request(`/api/categories/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function deleteCategory(id: number): Promise<{ deleted: number }> {
  return request(`/api/categories/${id}`, { method: "DELETE" });
}

export interface ListComponentsParams {
  q?: string;
  category_id?: number;
  page?: number;
  page_size?: number;
}

export function listComponents(
  params: ListComponentsParams,
  signal?: AbortSignal,
): Promise<ComponentListResponse> {
  const qs = new URLSearchParams();
  if (params.q) qs.set("q", params.q);
  if (params.category_id != null) qs.set("category_id", String(params.category_id));
  if (params.page != null) qs.set("page", String(params.page));
  if (params.page_size != null) qs.set("page_size", String(params.page_size));
  const suffix = qs.toString();
  return request(`/api/components${suffix ? `?${suffix}` : ""}`, { signal });
}

export function getComponent(id: number, signal?: AbortSignal): Promise<ComponentDetail> {
  return request(`/api/components/${id}`, { signal });
}

/** Flag a component as a purchased part or a virtual one (test point, logo,
 *  fiducial, mounting hole) that project BOMs ignore. */
export function setComponentPurchasable(
  id: number,
  purchasable: boolean,
): Promise<{ id: number; purchasable: boolean }> {
  return request(`/api/components/${id}/purchasable`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ purchasable }),
  });
}

/** Flip a component between library part and BOM-only part. Turning a part
 *  back INTO the library requires a pinned symbol (422 otherwise). */
export function setComponentInLibrary(
  id: number,
  inLibrary: boolean,
): Promise<{ id: number; in_library: boolean }> {
  return request(`/api/components/${id}/in-library`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ in_library: inLibrary }),
  });
}

export function getVersion(
  id: number,
  versionNo: number,
  signal?: AbortSignal,
): Promise<VersionDetail> {
  return request(`/api/components/${id}/versions/${versionNo}`, { signal });
}

export function createVersion(id: number, body: VersionCreate): Promise<VersionCreateResponse> {
  return request(`/api/components/${id}/versions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function getSymbols(signal?: AbortSignal): Promise<SymbolListItem[]> {
  return request("/api/symbols", { signal });
}

export function getFootprints(signal?: AbortSignal): Promise<FootprintListItem[]> {
  return request("/api/footprints", { signal });
}

// -------------------------------------------------------- template detail

/** URL path segment for template endpoints and routes. */
export type TemplateKind = "symbols" | "footprints";

export interface TemplateUse {
  id: number;
  name: string;
}

export interface TemplateDetail {
  id: number;
  name: string;
  kind: "symbol" | "footprint";
  version_no: number | null;
  /** Cache key for templatePreviewUrl — see that function. */
  version_id: number | null;
  created_at: string | null;
  created_by: string | null;
  comment: string | null;
  parsed: Record<string, unknown>;
  source_text: string | null;
  /** footprints only */
  models?: string[];
  /**
   * Footprints only. Short package name ("0402", "SOT-23-6") that
   * `{Footprint_Name}` in a ki_description resolves to. Lives on the footprint
   * so components don't each carry a copy; unversioned.
   */
  display_name?: string;
  used_by: TemplateUse[];
}

/**
 * Sets a footprint's short package name. Rebuilds the symbol libraries of every
 * category using it, since the name is baked into generated descriptions.
 */
export function saveFootprintDisplayName(
  id: number,
  displayName: string,
): Promise<{
  id: number;
  name: string;
  display_name: string;
  rebuilt_libraries: string[];
  mirror_warnings: string[];
}> {
  return request(`/api/footprints/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ display_name: displayName }),
  });
}

/** What a rename did: the new name, and every component republished to follow it. */
export interface RenameResult {
  ok: true;
  kind: "footprint" | "symbol";
  id: number;
  old_name: string;
  new_name: string;
  version_no: number;
  components: {
    component: string;
    version_no: number;
    signoff: { carried: boolean; reason?: string } | null;
    review_carry: { carried: boolean; reason?: string } | null;
  }[];
  categories_updated: string[];
  mirror_file_removed: boolean;
  rebuilt_libraries: string[];
  mirror_warnings: string[];
}

/**
 * Renames a footprint or a base symbol and moves every reference with it.
 *
 * NOT a way to correct a drawing: it publishes one version whose only change is
 * the name, and republishes each component that references it. Verification and
 * sign-off carry, because nothing reaching a board changed. A board already laid
 * out keeps the OLD library id until its owner updates the project from the
 * schematic.
 */
export function renameTemplate(
  kind: TemplateKind,
  id: number,
  name: string,
  comment: string,
): Promise<RenameResult> {
  return request(`/api/${kind}/${id}/rename`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, comment }),
  });
}

/** Retire a footprint, all its versions and its mirror file. The server
 *  refuses (409) if ANY component version — including historical ones —
 *  pins it, so history stays reproducible. */
export function deleteFootprint(id: number): Promise<{ deleted: number; name: string }> {
  return request(`/api/footprints/${id}`, { method: "DELETE" });
}

export function getTemplate(
  kind: TemplateKind,
  id: number,
  signal?: AbortSignal,
): Promise<TemplateDetail> {
  return request(`/api/${kind}/${id}`, { signal });
}

/** Preview of a template's CURRENT drawing.
 *
 * Always pass `versionId` when you have it. Without it the URL is identical
 * for every version of the template, so a browser — or an `<img>` already
 * mounted — has no reason to refetch after a push, and the old land pattern
 * stays on screen until a hard reload (reported 2026-08-24: a pushed
 * D_SOD-323 kept showing its pre-edit pads). With it the URL changes per
 * version and the server may cache the response for a year. */
export function templatePreviewUrl(
  kind: TemplateKind,
  id: number,
  versionId?: number | null,
): string {
  const v = versionId ? `?v=${versionId}` : "";
  return `${API_URL}/api/${kind}/${id}/preview.svg${v}`;
}

export interface GeometryProposalResult {
  ok: true;
  proposal_id: number;
  version_no: number;
  /** footprints */
  pad_count?: number | null;
  previous_pad_count?: number | null;
  /** symbols */
  pin_count?: number | null;
  previous_pin_count?: number | null;
  warnings: string[];
  status: string;
}

/** PUBLISH a new version of a symbol/footprint from pasted editor text. The
 *  name is never sent — the server takes it from the row, so a paste cannot
 *  rename the template.
 *
 *  `minorChange === true` is the recheck WAIVER: it carries the production
 *  sign-offs and verification records of every affected component across the
 *  new drawing, with the user's name on the decision. `null` (the default)
 *  means nobody was asked, and the server compares material fingerprints —
 *  silkscreen-only edits carry, a moved pad does not. */
export function proposeTemplateEdit(
  kind: TemplateKind,
  id: number,
  source_text: string,
  comment: string,
  minorChange: boolean | null = null,
): Promise<GeometryProposalResult> {
  return request(`/api/${kind}/${id}/propose`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_text, comment, minor_change: minorChange }),
  });
}

/** Publish the first version of a template that does not exist yet. The name is read out
 *  of the pasted text by the server — a footprint header has to match the row
 *  name anyway, so a separate field could only disagree with it. */
export function proposeNewTemplate(
  kind: TemplateKind,
  source_text: string,
  comment: string,
  name = "",
): Promise<GeometryProposalResult & { footprint?: string; symbol?: string }> {
  return request(`/api/${kind}/propose`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_text, comment, name }),
  });
}

// -------------------------------------------------------- simulation models

export interface SimModelListItem {
  id: number;
  name: string;
  kind: "primitive" | "part" | "composed";
  version_no: number | null;
  ports: string[];
  params: Record<string, string>;
  linked_symbols: number;
}

export interface SimModelDetail extends Omit<SimModelListItem, "linked_symbols"> {
  created_at: string | null;
  created_by: string | null;
  comment: string | null;
  instantiates: string[];
  source_text: string | null;
  linked_symbols: TemplateUse[];
  versions: {
    version_no: number;
    created_at: string;
    created_by: string;
    comment: string | null;
  }[];
}

export interface SimModelProposalResult {
  ok: true;
  model: string;
  version_no: number;
  is_new_model?: boolean;
  kind: string;
  ports: string[];
  params: Record<string, string>;
  status: string;
  mirror_warnings: string[];
}

export function getSimModels(signal?: AbortSignal): Promise<SimModelListItem[]> {
  return request("/api/sim-models", { signal });
}

export function getSimModel(id: number, signal?: AbortSignal): Promise<SimModelDetail> {
  return request(`/api/sim-models/${id}`, { signal });
}

/** PUBLISH a brand-new sim model. The name is read out of the `.subckt` line
 *  by the server — there is no name field, same contract as proposeNewTemplate. */
export function proposeNewSimModel(
  source_text: string,
  comment: string,
  kind: "primitive" | "part" | null = null,
): Promise<SimModelProposalResult> {
  return request("/api/sim-models/propose", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_text, comment, kind }),
  });
}

/** PUBLISH a new version of an existing sim model. A paste that renames the
 *  .subckt is rejected — the name is the reference every link resolves. */
export function proposeSimModelEdit(
  id: number,
  source_text: string,
  comment: string,
): Promise<SimModelProposalResult> {
  return request(`/api/sim-models/${id}/propose`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_text, comment }),
  });
}

// A symbol's sim link: everything the editor needs in one round trip.
export interface SymbolSimPin {
  number: string;
  name: string;
  type: string;
  hide: boolean;
}

/** One instance inside a composed model. `nodes` is {model port: node},
 *  where a node is a symbol PIN NUMBER or an internal net written "@name".
 *  `params` is {model param: binding} — see SimBinding. */
export interface SimBlock {
  ref: string;
  model: string;
  nodes: Record<string, string>;
  params?: Record<string, string>;
}

/** A tie inside a composed model: package copper, or a termination. Two
 *  symbol pins joined by real resistance, never by sharing one port —
 *  the schematic may put them on different nets. */
export interface SimTie {
  ref: string;
  a: string;
  b: string;
  value: string;
}

export interface SimComposition {
  blocks: SimBlock[];
  resistors: SimTie[];
  /** Pins left out ON PURPOSE. The composed form of the "-" sentinel: a pin
   *  that is neither wired nor listed here is an error, not an omission. */
  unmodelled: string[];
  /** Wrapper parameter defaults that differ from the block model's own. */
  defaults: Record<string, string>;
}

export const SIM_SHARED = "$shared";
export const SIM_OWN = "$own";

export interface SimBlockSpec {
  name: string;
  kind: string;
  ports: string[];
  params: Record<string, string>;
}

export interface SymbolSimLinkInfo {
  symbol: { id: number; name: string };
  pins: SymbolSimPin[];
  link: {
    model_id: number;
    model_name: string;
    pin_map: Record<string, string>;
    /** "model" links one hand-written subcircuit; "composed" builds it from
     *  blocks and derives the pin map. */
    mode: string;
    composition: SimComposition | null;
    updated_at: string | null;
    updated_by: string;
    /** Human-readable reasons the stored map may no longer mean what its
     *  author intended. Non-empty = the mirror WITHHOLDS the Sim fields.
     *  In composed mode these are the reasons the design no longer builds. */
    stale: string[];
  } | null;
  models: { id: number; name: string; kind: string; ports: string[];
            params: Record<string, string> }[];
  /** What a composition may use as a block — every model except the generated
   *  wrappers, which belong to one symbol each. */
  blocks: SimBlockSpec[];
  /** The name the generated wrapper takes for this symbol. */
  wrapper_name: string;
  /** The not-connected sentinel a pin can map to ("-"). */
  nc: string;
}

export interface SimCompositionPreview {
  name: string;
  params: Record<string, string>;
  source_text: string;
  ports: string[];
  pin_map: Record<string, string>;
  sim_pins: string;
  errors: string[];
  warnings: string[];
}

export interface SimLinkSaveResult {
  ok: true;
  symbol: string;
  model?: string;
  pin_map?: Record<string, string>;
  heuristic_warnings?: string[];
  status: string;
  mirror_warnings: string[];
}

export function getSymbolSimLink(id: number, signal?: AbortSignal): Promise<SymbolSimLinkInfo> {
  return request(`/api/symbols/${id}/sim-link`, { signal });
}

/** PUBLISHES the link and rebuilds the mirror — Sim fields appear on every
 *  component of the symbol immediately. */
export function saveSymbolSimLink(
  id: number,
  model_name: string,
  pin_map: Record<string, string>,
): Promise<SimLinkSaveResult> {
  return request(`/api/symbols/${id}/sim-link`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model_name, pin_map }),
  });
}

export function removeSymbolSimLink(id: number): Promise<SimLinkSaveResult> {
  return request(`/api/symbols/${id}/sim-link`, { method: "DELETE" });
}

/** The .subckt a composition WOULD publish. Writes nothing — the editor shows
 *  it live, because a generated netlist nobody reads is one nobody checks. */
export function previewSimComposition(
  id: number,
  composition: SimComposition,
  signal?: AbortSignal,
): Promise<SimCompositionPreview> {
  return request(`/api/symbols/${id}/sim-composition/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(composition),
    signal,
  });
}

/** PUBLISH the composition: generates the wrapper, versions it, links it and
 *  rebuilds the mirror. */
export function saveSimComposition(
  id: number,
  composition: SimComposition,
  comment = "",
): Promise<SimLinkSaveResult & { source_text: string; version_no: number }> {
  return request(`/api/symbols/${id}/sim-composition`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...composition, comment }),
  });
}

/** Remove a sim model outright. Refused while any symbol links it or any
 *  other model instantiates it. */
export function deleteSimModel(id: number): Promise<{ ok: true; model: string }> {
  return request(`/api/sim-models/${id}`, { method: "DELETE" });
}

/** Render UNSAVED geometry so the paste box can show it before filing.
 *  Returns an object URL the caller must revoke, and the symbol's unit count.
 *  Writes nothing.
 *
 *  `unit` is 1-based, as KiCad numbers them. A blob: URL carries no response
 *  headers, so the paste box cannot learn the count the way every other
 *  preview does — it has to come back here, and the caller re-POSTs to page. */
export async function renderTemplateSource(
  kind: TemplateKind,
  source_text: string,
  signal?: AbortSignal,
  unit?: number,
): Promise<{ url: string; units: number }> {
  const res = await fetch(`${API_URL}/api/${kind}/preview.svg`, {
    method: "POST",
    // The API is default-deny and a dev server is cross-origin, so the session
    // cookie has to be asked for — see `request()` above.
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_text, unit }),
    signal,
  });
  if (!res.ok) {
    let detail = "";
    try {
      const body = (await res.json()) as { detail?: { error?: string } };
      detail = body.detail?.error ?? "";
    } catch {
      // non-JSON error body — fall through to statusText
    }
    throw new ApiError(res.status, detail || `${res.status} ${res.statusText}`);
  }
  const units = Number(res.headers.get("X-Unit-Count") ?? "1");
  return {
    url: URL.createObjectURL(await res.blob()),
    units: Number.isFinite(units) && units > 0 ? units : 1,
  };
}

// -------------------------------------------------------------- datasheets

export interface DatasheetFetchResult {
  id: number;
  /** "new_version" | "unchanged" | "restamped" (same text, re-signed bytes —
   *  nothing stored) | "skipped_unstable_non_pdf" | "no_url" */
  result: string;
  version_no?: number;
  component_bumped_to?: number | null;
  /** new_version only: the bytes were already held for another component. */
  relinked?: boolean;
  doc_revision?: string | null;
  has_file: boolean;
  filename: string | null;
  content_type: string | null;
  size_bytes: number | null;
  fetched_at: string | null;
  looks_like_pdf?: boolean;
}

export function fetchDatasheet(id: number): Promise<DatasheetFetchResult> {
  return request(`/api/datasheets/${id}/fetch`, { method: "POST" });
}

export function datasheetFileUrl(id: number): string {
  return `${API_URL}/api/datasheets/${id}/file`;
}

// ------------------------------------------------------------ kicad / sync

export interface KicadConfig {
  public_base_url: string;
  httplib_root_url: string;
  mirror_url: string;
  /** PCM repository URL — add in KiCad's Plugin and Content Manager.
   *  Carries `?t=<token>` when the caller is signed in, which is what makes
   *  the installed sync plugin come with that token already baked in. */
  pcm_repo_url: string;
  /** `.kicad_httplib` download, carrying the same token. */
  httplib_url: string;
  /** True when the two URLs above are personal rather than shared. */
  personalised: boolean;
  token_hint: string;
}

// --------------------------------------------------------------------- auth

export interface AuthUser {
  id: number;
  username: string;
  display_name: string;
  role: string;
  is_admin: boolean;
  /** "system" | "light" | "dark" — see `theme.ts`. Carried here, and not on
   *  `/api/account`, because the gate's fetch is the only one that has
   *  happened by the time the theme must be on the page. */
  theme: string;
}

/** A company as lists label it (decision 0063). */
export interface CompanyRef {
  id: number;
  key: string;
  name: string;
  nip: string;
  /** whether the platform issues this company's sales invoices (decision 0066) */
  issues_invoices?: boolean;
}

/** A company with its seller data, for an admin. */
export interface CompanyDetail extends CompanyRef {
  legal_name: string;
  address_l1: string;
  address_l2: string;
  country: string;
  email: string;
  place_of_issue: string;
  issuer_name: string;
  bank_name: string;
  bank_account: string;
  swift: string;
  payment_terms_days: number;
  started_on: string;
  issues_invoices?: boolean;
  /** how the company page estimates income tax (decision 0068) */
  tax_form?: string;
  lump_rate?: number;
  /** what the company IS: `sole_trader` pays PIT, `company` (sp. z o.o.) pays CIT */
  legal_form?: string;
}

export interface AuthState {
  /** False on a dev box with AUTH_ENABLED=0 — the SPA then skips the gate. */
  auth_enabled: boolean;
  user: AuthUser | null;
  /** The companies this user may see; the header switcher lists them. */
  companies: CompanyRef[];
}

export function listCompanies(signal?: AbortSignal): Promise<CompanyDetail[]> {
  return request("/api/companies", { signal });
}

export function updateCompany(id: number, patch: Partial<CompanyDetail>): Promise<CompanyDetail> {
  return request(`/api/companies/${id}`, jsonBody("PATCH", patch));
}

export interface OwnershipPeriod {
  id: number;
  company_id: number;
  company: string | null;
  from_date: string;
  to_date: string | null;
  note: string;
  created_by: string;
}

export function moveProject(projectId: number, body: { company_id: number; from_date: string; note: string }):
  Promise<OwnershipPeriod[]> {
  return request(`/api/projects/${projectId}/ownership`, jsonBody("POST", body));
}

// ------------------------------------------------- stock per company (0064)

/** One in-house transfer: stock one company bought, moved to the other. */
export interface TransferRow {
  id: number;
  doc_number: string;
  date: string;
  sender_id: number;
  sender: string;
  receiver_id: number;
  receiver: string;
  run_id: number | null;
  reversed: boolean;
  value_usd: number;
  lines: { id: number; component_id: number | null; mpn: string; lcsc: string; label: string;
           qty: number; unit_cost_usd: number; price: string }[];
  notes: string;
}

export interface TransferLineIn {
  component_id?: number | null;
  mpn?: string;
  lcsc?: string;
  qty: number;
  unit_cost_usd?: number | null;
  label?: string;
}

export interface TransferPlan {
  sender: string;
  receiver: string;
  date: string;
  lines: (TransferLineIn & { unit_cost_usd: number; value_usd: number; price_source: string })[];
  value_usd: number;
  shortages: { label: string; mpn: string; needed: number; on_hand: number; short: number }[];
  problems: { line: number; problem: string }[];
  document_id?: number;
  doc_number?: string;
}

export function listTransfers(signal?: AbortSignal): Promise<TransferRow[]> {
  return request("/api/transfers", { signal });
}

export function createTransfer(body: {
  sender_id: number; receiver_id: number; date: string; lines: TransferLineIn[];
  run_id?: number | null; note?: string; dry_run: boolean;
}): Promise<TransferPlan> {
  return request("/api/transfers", jsonBody("POST", body));
}

export function reverseTransfer(id: number, reason: string, dryRun: boolean): Promise<{
  shortages: unknown[]; used_by_draws: number[];
}> {
  return request(`/api/transfers/${id}/reverse`, jsonBody("POST", { reason, dry_run: dryRun }));
}

export interface HistoryTransfer {
  sender: string; receiver: string; date: string; batch: string | null;
  evidence: "lot" | "balance"; value_usd: number; lines: { qty: number; label: string }[];
}

export interface HistoryPlan {
  transfers: HistoryTransfer[];
  unexplained: { company: string; batch: string | null; date: string; part: string | number;
                 short: number; other_company_held: number }[];
  totals: { transfers: number; lines: number; from_lots: number; value_usd: number;
            by_direction: Record<string, number>; unexplained: number };
  written?: { document_id: number; doc_number: string; batch: string | null; value_usd: number }[];
  refused?: { batch: string | null; date: string; why: unknown }[];
}

export function applyHistory(dryRun: boolean): Promise<HistoryPlan> {
  return request("/api/transfers/history", jsonBody("POST", { dry_run: dryRun }));
}

export interface StockBackfillResult {
  dry_run: boolean;
  totals: { documents: number; unresolved_documents: number; draws: number;
            unresolved_draws: number; adjustments: number; unresolved_adjustments: number;
            by_source: Record<string, number> };
  unresolved_documents: { document_id: number; supplier: string; doc_number: string;
                          doc_date: string; has_text: boolean; source: string;
                          evidence: Record<string, string> }[];
  unresolved_draws: { id: number; mpn: string; lcsc: string; qty: number; date: string; note: string }[];
  still_without_company: Record<string, number>;
}

/** Name whose stock an uncharged draw took (decision 0064). With stock per
 *  company, units of the other company's lots move by in-house transfer. */
export function setDrawCompany(consId: number, companyId: number, dryRun = true): Promise<{
  dry_run: boolean; receiver: string; shortages: unknown[];
  transfers: unknown[]; written?: { document_id: number; doc_number: string; value_usd: number }[];
}> {
  return request(`/api/consumption/${consId}/company`,
                 jsonBody("PATCH", { company_id: companyId, dry_run: dryRun }));
}

/** What the one-time company backfill gives a company (decision 0063). */
export interface CompanyBackfillResult {
  dry_run: boolean;
  ownership: { project: string; company: string; from: string }[];
  runs: { run_id: number; run: string; date: string | null; company: string; evidence: string }[];
  orders: { order_id: number; ref: string; company: string; evidence: string }[];
  memberships: { user: string; companies: string[] }[];
  unresolved: { run?: string; order_id?: number; why: string }[];
}

export function companyBackfill(dryRun: boolean): Promise<CompanyBackfillResult> {
  return request("/api/companies/backfill", jsonBody("POST", { dry_run: dryRun }));
}

/** The material ledger's size (decisions 0097, 0098). Admin only. */
export interface MaterialLedgerSummary {
  /** row count per table */
  rows: Record<string, number>;
  /** items per tracking level */
  tracking: Record<string, number>;
}

export function getMaterialLedgerSummary(signal?: AbortSignal): Promise<MaterialLedgerSummary> {
  return request("/api/material-ledger/summary", { signal });
}

/** A person's statement that an internal part is a state of another item. */
export interface MaterialStateMapRow {
  component_id: number;
  component: string | null;
  item_component_id: number;
  item: string | null;
  properties: Record<string, unknown>;
  note: string;
  decided_by: string;
  created_at: string | null;
}

export function getMaterialStateMaps(signal?: AbortSignal): Promise<MaterialStateMapRow[]> {
  return request("/api/material-ledger/state-maps", { signal });
}

/** One map per internal part: a second PUT for a part replaces its map. */
export function putMaterialStateMap(body: {
  component_id: number;
  item_component_id: number;
  properties: Record<string, unknown>;
  note: string;
}): Promise<{ component_id: number; item_component_id: number; properties: Record<string, unknown> }> {
  return request("/api/material-ledger/state-maps", jsonBody("PUT", body));
}

export function deleteMaterialStateMap(componentId: number): Promise<{ deleted: number }> {
  return request(`/api/material-ledger/state-maps/${componentId}`, { method: "DELETE" });
}

export function stockBackfill(dryRun: boolean, fetchJlc: boolean): Promise<StockBackfillResult> {
  return request("/api/companies/stock-backfill",
                 jsonBody("POST", { dry_run: dryRun, fetch_jlc: fetchJlc }));
}

/** What binding the history to its lots does (decision 0073): each batch's
 *  cost change, and the draws no lot covers, which keep their price. */

export function getAuthState(signal?: AbortSignal): Promise<AuthState> {
  return request("/api/auth/me", { signal });
}

export function login(username: string, password: string): Promise<AuthUser> {
  return request("/api/auth/login", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ username, password }),
  });
}

export function logout(): Promise<{ ok: boolean }> {
  return request("/api/auth/logout", { method: "POST" });
}

/** Save the signed-in user's light/dark choice. `theme.ts` owns the rest. */
export function setOwnTheme(theme: string): Promise<{ theme: string }> {
  return request("/api/account/theme", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ theme }),
  });
}

export function changeOwnPassword(
  current_password: string,
  new_password: string,
): Promise<{ ok: boolean }> {
  return request("/api/auth/password", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ current_password, new_password }),
  });
}

// -------------------------------------------------------------------- users

export interface ApiTokenRow {
  id: number;
  label: string;
  prefix: string;
  /** Full value — only present on single-user reads, never in the list. */
  token: string;
  created_at: string | null;
  last_used_at: string | null;
}

export interface PlatformUser {
  id: number;
  username: string;
  display_name: string;
  /** The Google account a remote MCP sign-in must come from (decision 0111). "" = none. */
  email: string;
  /** The home LDAP uid whose password also signs this user in (decision 0114). "" = none. */
  ldap_uid: string;
  role: string;
  active: boolean;
  created_at: string | null;
  last_login_at: string | null;
  session_count: number;
  tokens: ApiTokenRow[];
  /** Personal PCM repository URL — empty unless the response revealed tokens. */
  repository_url: string;
  /** Personal `.kicad_httplib` download URL. */
  httplib_url: string;
  /** The companies this user may see (decision 0063). An admin sees all. */
  company_ids: number[];
}

// ------------------------------------------------------- own account

/** The signed-in user's own record, tokens revealed. `PlatformUser` already
 *  describes the shape — this is the same payload the admin endpoints return,
 *  for one's own row. */
export function getAccount(signal?: AbortSignal): Promise<PlatformUser> {
  return request<PlatformUser>("/api/account", { signal });
}

export function addOwnToken(label = ""): Promise<PlatformUser> {
  return request<PlatformUser>("/api/account/tokens", {
    method: "POST",
    body: JSON.stringify({ label }),
  });
}

export function revokeOwnToken(tokenId: number): Promise<PlatformUser> {
  return request<PlatformUser>(`/api/account/tokens/${tokenId}`, { method: "DELETE" });
}

export function getUsers(signal?: AbortSignal): Promise<PlatformUser[]> {
  return request("/api/users", { signal });
}

export function getUser(id: number, signal?: AbortSignal): Promise<PlatformUser> {
  return request(`/api/users/${id}`, { signal });
}

export function createUser(body: {
  username: string;
  password: string;
  display_name?: string;
  email?: string;
  role?: string;
}): Promise<PlatformUser> {
  return request("/api/users", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function updateUser(
  id: number,
  body: {
    username?: string;
    display_name?: string;
    email?: string;
    ldap_uid?: string;
    role?: string;
    active?: boolean;
    password?: string;
    company_ids?: number[];
  },
): Promise<PlatformUser> {
  return request(`/api/users/${id}`, {
    method: "PATCH",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function deleteUser(id: number): Promise<{ ok: boolean }> {
  return request(`/api/users/${id}`, { method: "DELETE" });
}

export function revokeUserSessions(id: number): Promise<{ ok: boolean; revoked: number }> {
  return request(`/api/users/${id}/sessions/revoke`, { method: "POST" });
}

export function addUserToken(id: number, label: string): Promise<PlatformUser> {
  return request(`/api/users/${id}/tokens`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ label }),
  });
}

export function revokeUserToken(userId: number, tokenId: number): Promise<PlatformUser> {
  return request(`/api/users/${userId}/tokens/${tokenId}`, { method: "DELETE" });
}

// ------------------------------------------------------------------ settings

/** One editable runtime setting. `value` is always null for a secret — the API
 *  has no read-back path for those, only `is_set`. */
export interface SettingItem {
  key: string;
  group: string;
  label: string;
  help: string;
  kind: "str" | "int" | "bool";
  secret: boolean;
  /** Only read when the app starts, so a change needs a restart to take hold. */
  restart: boolean;
  choices: string[];
  source: "database" | "environment";
  updated_at: string | null;
  value: string | number | boolean | null;
  is_set: boolean;
}

export interface SettingGroup {
  group: string;
  items: SettingItem[];
}

export function getSettings(signal?: AbortSignal): Promise<{ groups: SettingGroup[] }> {
  return request("/api/settings", { signal });
}

export function setSetting(key: string, value: string): Promise<{ ok: boolean; restart_required: boolean }> {
  return request(`/api/settings/${encodeURIComponent(key)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ value }),
  });
}

/** Drop the override; the environment or code default applies again. */
export function revertSetting(key: string): Promise<{ ok: boolean; restart_required: boolean }> {
  return request(`/api/settings/${encodeURIComponent(key)}`, { method: "DELETE" });
}

export interface DatasheetFetchStatus {
  running: boolean;
  mode: string | null;
  done: number;
  total: number;
  new_versions: number;
  unchanged: number;
  errors: number;
  /** Of `unchanged`, how many the supplier settled with a 304 (no download). */
  not_modified: number;
  /** Re-signed PDFs with identical text: nothing stored. */
  restamped: number;
  /** New versions that reused bytes already held for another component. */
  relinked: number;
  started_at: string | null;
  finished_at: string | null;
  last_error: string | null;
  /** What kicked the current/last run: "startup" | "nightly" | "manual". */
  trigger: string | null;
  /** ISO time of the next scheduled nightly re-check (null = disabled). */
  next_nightly_at: string | null;
  last_nightly_at: string | null;
  /** Every figure below counts ONE set: the datasheet rows a component still
   *  lists, uploads with no URL included. */
  datasheets_total: number;
  datasheets_with_local_copy: number;
  /** Of the stored ones: KiCad opens the archived copy (a PDF, or an upload). */
  datasheets_kicad_local: number;
  /** Of the stored ones: a web page, so KiCad opens the live link instead. */
  datasheets_kicad_live: number;
  datasheets_without_url: number;
  storage: {
    documents: number;
    document_bytes: number;
    versions: number;
    documents_shared_by_several_datasheets: number;
    hosts_learned: number;
  };
}

export function getKicadConfig(signal?: AbortSignal): Promise<KicadConfig> {
  return request("/api/kicad/config", { signal });
}

export const httplibFileUrl = `${API_URL}/api/kicad/httplib-file`;
export const syncScriptUrl = `${API_URL}/api/kicad/sync-script`;

export function getDatasheetFetchStatus(signal?: AbortSignal): Promise<DatasheetFetchStatus> {
  return request("/api/datasheets/fetch-status", { signal });
}

export function startDatasheetFetchAll(mode: "missing" | "all"): Promise<{ status: string }> {
  return request("/api/datasheets/fetch-all", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode }),
  });
}

export function symbolSvgUrl(id: number, versionNo: number): string {
  return `${API_URL}/api/components/${id}/versions/${versionNo}/symbol.svg`;
}

export function footprintSvgUrl(id: number, versionNo: number): string {
  return `${API_URL}/api/components/${id}/versions/${versionNo}/footprint.svg`;
}

/** Binary GLB board view: footprint with copper/mask/silk on a board slab
 *  plus the placed 3D model. 404 = no pinned footprint. */
/** The 3D board view of a FOOTPRINT TEMPLATE, addressed by the drawing rather
 *  than by a component version that pins it — what the template page's 3D tab
 *  shows. Version-addressed, so the URL moves when the drawing does and the
 *  server can answer `immutable`. */
export function footprintTemplateGlbUrl(id: number, versionNo: number): string {
  return `${API_URL}/api/footprints/${id}/versions/${versionNo}/preview.glb`;
}

export function footprintGlbUrl(id: number, versionNo: number): string {
  return `${API_URL}/api/components/${id}/versions/${versionNo}/footprint.glb`;
}

export interface ComponentCreate extends VersionCreate {
  name: string;
}

/** Creates a new component with a published v1. 409 on duplicate name. */
export function createComponent(body: ComponentCreate): Promise<VersionCreateResponse> {
  return request("/api/components", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}


// ---------------------------------------------------------------- comments

/** Which entity family a comment hangs off — matches the URL path segment. */
export type CommentTargetKind = "components" | "symbols" | "footprints";

/** Free-form note on any entity (not versioned). */
export interface Comment {
  id: number;
  target_type: string; // "component" | "symbol" | "footprint"
  target_id: number;
  author: string;
  body: string;
  created_at: string;
}

export function getComments(
  kind: CommentTargetKind,
  id: number,
  signal?: AbortSignal,
): Promise<Comment[]> {
  return request(`/api/${kind}/${id}/comments`, { signal });
}

export function addComment(kind: CommentTargetKind, id: number, body: string): Promise<Comment> {
  return request(`/api/${kind}/${id}/comments`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ body }),
  });
}

export function deleteComment(commentId: number): Promise<{ deleted: number }> {
  return request(`/api/comments/${commentId}`, { method: "DELETE" });
}

// ------------------------------------------------------------------ skills

export interface SkillListItem {
  id: number;
  name: string;
  /** When-to-use one-liner. Unversioned — see SkillDetail.description. */
  description: string;
  current_version_no: number | null;
  updated_at: string | null;
  size: number;
}

export interface SkillVersionInfo {
  version_no: number;
  created_at: string;
  created_by: string | null;
  status: string; // "published" | "draft" | "rejected"
  comment: string | null;
  size: number;
}

export interface SkillDetail {
  id: number;
  name: string;
  /**
   * When-to-use one-liner: what an agent reads to decide whether the document
   * is relevant. NOT versioned (it labels the skill, not a revision), so it is
   * saved through `saveSkillDescription`, independently of the editor text.
   */
  description: string;
  current_version_no: number | null;
  /** Content of the CURRENT version. */
  content: string;
  versions: SkillVersionInfo[];
}

export interface SkillVersionDetail {
  skill_id: number;
  name: string;
  version_no: number;
  created_at: string;
  created_by: string | null;
  status: string; // "published" | "draft" | "rejected"
  comment: string | null;
  content: string;
}

export interface SkillSaveResponse {
  id: number;
  name: string;
  current_version_no: number;
}

export function getSkills(signal?: AbortSignal): Promise<SkillListItem[]> {
  return request("/api/skills", { signal });
}

export function getSkill(id: number, signal?: AbortSignal): Promise<SkillDetail> {
  return request(`/api/skills/${id}`, { signal });
}

export function getSkillVersion(
  id: number,
  versionNo: number,
  signal?: AbortSignal,
): Promise<SkillVersionDetail> {
  return request(`/api/skills/${id}/versions/${versionNo}`, { signal });
}

/** Saves an edit (or restores an old version's content) as the new current version. */
export function saveSkill(id: number, content: string): Promise<SkillSaveResponse> {
  return request(`/api/skills/${id}/versions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
  });
}

/**
 * Saves the when-to-use description. Unversioned, so this never mints a new
 * content version — the Skills page calls it alongside (or instead of)
 * `saveSkill` depending on what the user actually changed.
 */
export function saveSkillDescription(
  id: number,
  description: string,
): Promise<{ id: number; name: string; description: string }> {
  return request(`/api/skills/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ description }),
  });
}

/** Permanently deletes a skill and all its versions. */
export function deleteSkill(
  id: number,
): Promise<{ deleted: number; name: string; versions_removed: number }> {
  return request(`/api/skills/${id}`, { method: "DELETE" });
}

/** Creates a new skill (409 on duplicate name). */
export function createSkill(
  name: string,
  content: string,
  description = "",
): Promise<SkillSaveResponse> {
  return request("/api/skills", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, content, description }),
  });
}

// ------------------------------------------------------- production sign-off

/** Has a human checked this part before boards were built?
 *
 * NOT the same as a version being published — approval only means the edit was
 * let into the library. See `api/app/services/signoff.py`.
 *
 * - `signed`   — the current version was checked.
 * - `stale`    — an older version was checked and something material changed.
 * - `revoked`  — a sign-off on the current version was taken back.
 * - `unsigned` — never checked. */
export type SignoffState = "signed" | "stale" | "revoked" | "unsigned";

export interface SignoffRow {
  id: number;
  component_version_id: number;
  /** `checked` = a human looked. `auto-carried` = the drawing's fingerprint was
   *  identical, so nothing reaching the board changed. `carried` = a human
   *  waived the re-check on a drawing that DID change. */
  kind: "checked" | "carried" | "auto-carried";
  carried_from_id: number | null;
  signed_by: string;
  signed_at: string | null;
  note: string | null;
  revoked_at: string | null;
  revoked_by: string | null;
  revoke_reason: string | null;
}

/** The drawings a component version pins, named for a human. `id` is the
 *  parent symbol/footprint row, so the label can be a link. */
export interface GeometryLabel {
  symbol: { id: number; name: string; version_no: number } | null;
  footprint: { id: number; name: string; version_no: number } | null;
}

export interface SignoffDetail {
  component_id: number;
  component_name: string;
  state: SignoffState;
  signoff: SignoffRow | null;
  current_version_no: number | null;
  current: GeometryLabel;
  signed_version_no: number | null;
  signed: GeometryLabel;
  /** Why the sign-off did not follow the component forward — one sentence per
   *  leg that changed. Empty unless the state is `stale`. */
  blockers: string[];
  last_revoked?: SignoffRow;
  history: SignoffRow[];
}

export function getSignoff(comp_id: number, signal?: AbortSignal): Promise<SignoffDetail> {
  return request(`/api/components/${comp_id}/signoff`, { signal });
}

export function addSignoff(comp_id: number, note?: string): Promise<SignoffDetail> {
  return request(`/api/components/${comp_id}/signoff`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ note: note ?? null }),
  });
}

export function revokeSignoff(comp_id: number, reason: string): Promise<SignoffDetail> {
  return request(`/api/components/${comp_id}/signoff/revoke`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason }),
  });
}

export interface BulkSignoffResult {
  signed: string[];
  skipped: { component_id: number; component?: string; reason: string }[];
  total: number;
}

export function bulkSignoff(
  component_ids: number[],
  note?: string,
): Promise<BulkSignoffResult> {
  return request("/api/signoffs/bulk", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ component_ids, note: note ?? null }),
  });
}

// ------------------------------------------------------------- file viewer

export interface ViewerCapabilities {
  dwg_convert: boolean;
}

export function getViewerCapabilities(signal?: AbortSignal): Promise<ViewerCapabilities> {
  return request("/api/view/capabilities", { signal });
}

/** Server-side DWG→DXF conversion (LibreDWG). `srcPath` is a same-origin
 *  path like /api/datasheets/3/file or /files/3DModels/x.dwg. */
export function dwgToDxfUrl(srcPath: string): string {
  return `${API_URL}/api/view/dwg2dxf?src=${encodeURIComponent(srcPath)}`;
}

export interface Model3DFile {
  name: string;
  /** Same-origin path into the file mirror (/files/3DModels/...). */
  url: string;
  size_bytes: number;
}

export function getModels3d(
  compId: number,
  versionNo: number,
  signal?: AbortSignal,
): Promise<Model3DFile[]> {
  return request(`/api/components/${compId}/versions/${versionNo}/models3d`, { signal });
}

/** One file in the 3D model store. A footprint's `(model ...)` names it by
 *  `rel_path`. */
export interface Model3DRow {
  rel_path: string;
  size_bytes: number;
  sha256: string;
}

/** The route caps `limit` at 300 and has no offset, so a search narrows it. */
export function listModels3d(
  query: string,
  limit: number,
  signal?: AbortSignal,
): Promise<{ total_matching: number; models: Model3DRow[] }> {
  const qs = new URLSearchParams({ limit: String(limit) });
  if (query) qs.set("query", query);
  return request(`/api/models3d?${qs.toString()}`, { signal });
}

/** Same-origin path into the file mirror, for `viewkind.fileHref`. */
export function model3dPath(relPath: string): string {
  return `/files/3DModels/${relPath.split("/").map(encodeURIComponent).join("/")}`;
}

/** Creates the file, or REPLACES the content of a path that exists. Live at once. */
export function uploadModel3d(relPath: string, file: File): Promise<Model3DRow & { ok: boolean }> {
  const fd = new FormData();
  fd.append("file", file);
  return request(`/api/models3d/upload?rel_path=${encodeURIComponent(relPath)}`, { method: "POST", body: fd });
}

/** Upload a local file as this row's stored copy (versioned; non-PDF too). */
export function uploadDatasheetFile(id: number, file: File): Promise<DatasheetFetchResult> {
  const fd = new FormData();
  fd.append("file", file);
  return request(`/api/datasheets/${id}/upload`, { method: "POST", body: fd });
}

export interface AddComponentFileResult {
  id: number;
  result: string;
  version_no: number;
  component_bumped_to: number | null;
  datasheets: DatasheetRow[];
}

/** Attach an uploaded file to a component as a new datasheet-style row
 *  (bumps the component version so the file is pinned from there on). */
export function addComponentFile(
  compId: number,
  label: string,
  file: File,
): Promise<AddComponentFileResult> {
  const fd = new FormData();
  fd.append("label", label);
  fd.append("file", file);
  return request(`/api/components/${compId}/files`, { method: "POST", body: fd });
}

// ---------------------------------------------------------------- projects

export interface SnapshotBoard {
  name: string;
  dir: string;
  pro: string;
  sch: string | null;
  pcb: string | null;
  /** `board` is a design; `harness` is a simulation project — a root sheet
   *  carrying SPICE directives, classified at ingest. A snapshot from before
   *  2026-09-11 is classified on first read, so treat a missing value as a
   *  board. */
  kind?: "board" | "harness";
  directives?: number;
  variants: { name: string; description: string }[];
  layers: { name: string; type: string; user_name: string }[];
}

/** The design boards of a snapshot — what the project view, the BOM and a
 *  production run mean by "board". Simulation harnesses live under the
 *  Simulator, which lists them itself. */
export function designBoards(s: { boards: SnapshotBoard[] } | null | undefined): SnapshotBoard[] {
  return (s?.boards ?? []).filter((b) => b.kind !== "harness");
}

export interface SnapshotInfo {
  id: number;
  project_id: number;
  sha: string;
  ref_name: string;
  is_tag: boolean;
  commit_message: string;
  committed_at: string | null;
  status: string; // pending | ingesting | ready | error
  stage: string | null;
  error: string | null;
  boards: SnapshotBoard[];
  report: {
    boards?: number;
    bom_lines?: number;
    matched_lines?: number;
    warnings?: string[];
  } | null;
  created_at: string;
}

// ------------------------------------------------------- git credentials

/** A named git ACCOUNT, assignable to any number of projects. The token is
 *  never returned — only whether one is stored and what the last check said. */
export interface GitCredential {
  id: number;
  name: string;
  host: string;
  username: string;
  description: string;
  has_token: boolean;
  checked_at: string | null;
  /** null = never checked, or checked while no project used it. */
  check_ok: boolean | null;
  check_detail: string;
  created_at: string;
  created_by: string;
  projects: { id: number; name: string }[];
}

export interface GitCredentialCheck extends GitCredential {
  results: { project: string; project_id: number; ok: boolean; detail: string }[];
}

export function getGitCredentials(signal?: AbortSignal): Promise<GitCredential[]> {
  return request<GitCredential[]>("/api/git-credentials", { signal });
}

export function createGitCredential(body: {
  name: string; token: string; host?: string; username?: string; description?: string;
}): Promise<GitCredential> {
  return request<GitCredential>("/api/git-credentials", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateGitCredential(
  id: number,
  body: { name?: string; token?: string; host?: string; username?: string; description?: string },
): Promise<GitCredential> {
  return request<GitCredential>(`/api/git-credentials/${id}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deleteGitCredential(id: number): Promise<{ deleted: number }> {
  return request<{ deleted: number }>(`/api/git-credentials/${id}`, { method: "DELETE" });
}

export function checkGitCredential(id: number): Promise<GitCredentialCheck> {
  return request<GitCredentialCheck>(`/api/git-credentials/${id}/check`, { method: "POST" });
}

export interface ProjectInfo {
  id: number;
  name: string;
  git_url: string;
  has_token: boolean;
  /** Which secret is in force: a named account, this project's own, or none. */
  token_source: "credential" | "project" | "none";
  git_credential_id: number | null;
  git_credential: { id: number; name: string } | null;
  default_branch: string;
  effective_currency: string;
  description: string;
  created_at: string;
  has_mirror: boolean;
  latest_snapshot: SnapshotInfo | null;
  run_count: number;
  /** The owner today, and every ownership period (decision 0063). */
  company_id: number | null;
  company: string | null;
  ownership: OwnershipPeriod[];
}

export interface ProjectCreate {
  name: string;
  git_url: string;
  company_id?: number | null;
  git_credential_id?: number | null;
  git_token?: string | null;
  default_branch?: string;
  description?: string;
}

export interface ProjectPatchBody {
  name?: string;
  git_url?: string;
  /** "" clears the stored token; omit to leave unchanged. */
  /** 0 unassigns; omit to leave unchanged. */
  git_credential_id?: number | null;
  git_token?: string;
  default_branch?: string;
  description?: string;
}

export function getProjects(signal?: AbortSignal, scope?: ListScope): Promise<ProjectInfo[]> {
  return request("/api/projects", { signal, headers: scopeHeaders(scope) });
}

export function createProject(body: ProjectCreate): Promise<ProjectInfo> {
  return request("/api/projects", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function getProject(id: number, signal?: AbortSignal): Promise<ProjectInfo> {
  return request(`/api/projects/${id}`, { signal });
}

export function updateProject(id: number, body: ProjectPatchBody): Promise<ProjectInfo> {
  return request(`/api/projects/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function deleteProject(id: number): Promise<{ deleted: number }> {
  return request(`/api/projects/${id}`, { method: "DELETE" });
}

export interface FetchResult {
  fetched: boolean;
  queued: { sha: string; ref: string; tag: boolean }[];
}

export function fetchProject(id: number): Promise<FetchResult> {
  return request(`/api/projects/${id}/fetch`, { method: "POST" });
}

export interface HistoryCommit {
  sha: string;
  author: string;
  date: string;
  message: string;
  refs: string[];
  snapshot: { id: number; status: string } | null;
}

export interface ProjectHistory {
  branch: string;
  branches: { name: string; sha: string }[];
  tags: { name: string; sha: string; date: string }[];
  commits: HistoryCommit[];
}

/** One file of a commit. `size` is null for a submodule, which holds no file. */
export interface ProjectFileRow {
  path: string;
  size: number | null;
}

export function getProjectFiles(id: number, sha: string, signal?: AbortSignal): Promise<ProjectFileRow[]> {
  return request(`/api/projects/${id}/files?sha=${encodeURIComponent(sha)}`, { signal });
}

/** Same-origin path of one file at one commit, for `viewkind.fileHref`. */
export function projectFilePath(id: number, sha: string, path: string): string {
  return `/api/projects/${id}/file?sha=${encodeURIComponent(sha)}&path=${encodeURIComponent(path)}`;
}

export function getProjectHistory(
  id: number,
  ref?: string,
  signal?: AbortSignal,
): Promise<ProjectHistory> {
  const qs = ref ? `?ref=${encodeURIComponent(ref)}` : "";
  return request(`/api/projects/${id}/history${qs}`, { signal });
}

export function getSnapshots(projectId: number, signal?: AbortSignal): Promise<SnapshotInfo[]> {
  return request(`/api/projects/${projectId}/snapshots`, { signal });
}

export function ingestSnapshot(projectId: number, ref: string): Promise<{ status: string; sha: string }> {
  return request(`/api/projects/${projectId}/snapshots`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ref }),
  });
}

export function deleteSnapshot(id: number): Promise<{ deleted: number }> {
  return request(`/api/snapshots/${id}`, { method: "DELETE" });
}

// ----------------------------------------------------------- BOM & pricing

export interface BomLine {
  key: string;
  /** The ladder price in USD: a part prints in USD, a total in PLN (decision 0103). */
  unit_usd?: number | null;
  refs: string;
  qty_per: number;
  qty_total: number;
  value: string;
  footprint: string;
  lcsc: string;
  mpn: string;
  manufacturer: string;
  symbol_name: string;
  component_id: number | null;
  component_name: string | null;
  dnp: boolean;
  exclude_from_bom: boolean;
  exclude_from_board: boolean;
  /** Matched component is flagged virtual (test point, logo, fiducial). */
  not_purchasable: boolean;
  /** Decision 0090: the process steps that count this line instead of the
   *  BOM; [] = off the board and no step draws it; null = an ordinary line. */
  process_steps?: string[] | null;
  excluded: boolean;
  unit_price: number | null;
  unit_price_src: number | null;
  price_currency: string | null;
  price_qty_from: number | null;
  price_source: string | null;
  price_updated: string | null;
  line_total: number | null;
  rate_known: boolean;
  moq: number | null;
  /** LCSC retail stock (lcsc.com webshop). */
  stock: number | null;
  /** JLCPCB assembly-parts stock (jlcpcb.com/parts) — a separate pool. */
  jlc_stock: number | null;
  stock_ok?: boolean;
  order_qty: number;
  order_excess: number;
  order_total: number | null;
}

export interface ExtraBomLine extends Partial<BomLine> {
  key: string;
  id: number;
  label: string;
  qty_per: number;
  qty_total: number;
  notes: string;
}

export interface CostLine {
  key: string;
  id: number;
  label: string;
  basis: string; // per_device | per_run
  price_src: number;
  currency: string;
  price: number | null;
  per_device: number | null;
  company: string;
  mpn: string;
  notes: string;
  rate_known: boolean;
}

export interface BomTotals {
  bom_per_device: number | null;
  extra_per_device: number | null;
  cost_per_device: number | null;
  per_run_fixed: number | null;
  device_total: number | null;
  run_total: number | null;
  order_parts_total: number | null;
  unpriced_lines: number;
  unknown_rates: string[];
}

export interface PricedBom {
  snapshot_id: number;
  sha: string;
  board: string;
  variant: string;
  volume: number;
  currency: string;
  lines: BomLine[];
  extra: ExtraBomLine[];
  costs: CostLine[];
  /** Where the board BOM and the process steps disagree (decision 0090). */
  process_warnings?: string[];
  totals: BomTotals;
}

export function getBom(
  snapshotId: number,
  board: string,
  variant: string,
  volume: number,
  currency?: string,
  signal?: AbortSignal,
): Promise<PricedBom> {
  const qs = new URLSearchParams({ board, variant, volume: String(volume) });
  if (currency) qs.set("currency", currency);
  return request(`/api/snapshots/${snapshotId}/bom?${qs}`, { signal });
}

export interface CurvePoint {
  volume: number;
  device_total: number | null;
  bom_per_device: number | null;
  extra_per_device: number | null;
  cost_per_device: number | null;
  run_total: number | null;
  unpriced_lines: number;
}

export function getBomCurve(
  snapshotId: number,
  board: string,
  variant: string,
  volumes: number[],
  currency?: string,
  signal?: AbortSignal,
): Promise<CurvePoint[]> {
  const qs = new URLSearchParams({ board, variant, volumes: volumes.join(",") });
  if (currency) qs.set("currency", currency);
  return request(`/api/snapshots/${snapshotId}/bom/curve?${qs}`, { signal });
}

export interface BomDiffLine {
  refs: string;
  qty: number;
  value: string;
  footprint: string;
  lcsc: string;
  symbol_name: string;
  component_id: number | null;
  dnp: boolean;
}

export interface BomDiff {
  from: { snapshot_id: number; sha: string; ref: string };
  to: { snapshot_id: number; sha: string; ref: string };
  board: string;
  variant: string;
  added: BomDiffLine[];
  removed: BomDiffLine[];
  changed: { from: BomDiffLine; to: BomDiffLine }[];
}

export function getBomDiff(
  projectId: number,
  fromSnapshot: number,
  toSnapshot: number,
  board: string,
  variant: string,
  signal?: AbortSignal,
): Promise<BomDiff> {
  const qs = new URLSearchParams({
    from_snapshot: String(fromSnapshot),
    to_snapshot: String(toSnapshot),
    board,
    variant,
  });
  return request(`/api/projects/${projectId}/bom-diff?${qs}`, { signal });
}

export interface StockCheckLine {
  refs: string;
  value: string;
  lcsc: string;
  component_id: number | null;
  needed: number;
  /** Quantity held in the user's private JLC parts library. */
  private_stock: number;
  private_ok: boolean;
  /** Still to buy after consuming private stock. */
  to_buy: number;
  order_qty: number;
  /** LCSC retail stock. */
  stock: number | null;
  /** JLCPCB assembly-parts stock. */
  jlc_stock: number | null;
  moq: number | null;
  ok: boolean | null;
}

export interface StockCheck {
  volume: number;
  lines: StockCheckLine[];
  shortages: number;
  covered_by_private: number;
  private_inventory: number;
  unknown: number;
}

export function runStockCheck(
  snapshotId: number,
  board: string,
  variant: string,
  volume: number,
): Promise<StockCheck> {
  const qs = new URLSearchParams({ board, variant, volume: String(volume) });
  return request(`/api/snapshots/${snapshotId}/stock-check?${qs}`, { method: "POST" });
}

// ------------------------------------------------------------- render URLs

export function boardLayerSvgUrl(snapshotId: number, board: string, layer: string): string {
  return `${API_URL}/api/snapshots/${snapshotId}/boards/${encodeURIComponent(board)}/layer.svg?layer=${encodeURIComponent(layer)}`;
}

export function boardGlbUrl(snapshotId: number, board: string): string {
  return `${API_URL}/api/snapshots/${snapshotId}/boards/${encodeURIComponent(board)}/board.glb`;
}

export function boardStepUrl(snapshotId: number, board: string): string {
  return `${API_URL}/api/snapshots/${snapshotId}/boards/${encodeURIComponent(board)}/board.step`;
}

export function fabZipUrl(snapshotId: number, board: string): string {
  return `${API_URL}/api/snapshots/${snapshotId}/boards/${encodeURIComponent(board)}/fab.zip`;
}

export interface BoardChecks {
  erc: Record<string, unknown> | null;
  drc: Record<string, unknown> | null;
}

export function getBoardChecks(
  snapshotId: number,
  board: string,
  signal?: AbortSignal,
): Promise<BoardChecks> {
  return request(`/api/snapshots/${snapshotId}/boards/${encodeURIComponent(board)}/checks`, {
    signal,
  });
}

// ------------------------------------------------- extra items / cost items

export interface ExtraItem {
  id: number;
  project_id: number;
  position: number;
  label: string;
  qty: number;
  component_id: number | null;
  manufacturer: string;
  mpn: string;
  unit_price: number | null;
  currency: string;
  notes: string;
}

export interface ExtraItemIn {
  label: string;
  qty: number;
  component_id: number | null;
  manufacturer: string;
  mpn: string;
  unit_price: number | null;
  currency: string;
  notes: string;
  position: number;
}

/** Which commit-anchored revision of the manual cost list is in effect.
 *  anchor_sha "" = "since the beginning" (pre-versioning data). */
export interface CostRevisionInfo {
  id: number;
  anchor_sha: string;
  anchor_ref: string;
  anchor_committed_at: string | null;
}

function snapQuery(snapshotId?: number | null): string {
  return snapshotId != null ? `?snapshot_id=${snapshotId}` : "";
}

/** A material one device uses, read off the project's process (decision 0060). */
export interface ProcessMaterial {
  key: string;
  step: string;
  label: string;
  qty: number;
  component_id: number | null;
  mpn: string;
  unit_price_usd: number | null;
  notes: string;
}

export function getExtraItems(
  projectId: number,
  snapshotId?: number | null,
  signal?: AbortSignal,
): Promise<{ items: ExtraItem[]; revision: CostRevisionInfo | null; from_process: boolean;
             process_materials: ProcessMaterial[] }> {
  return request(`/api/projects/${projectId}/extra-items${snapQuery(snapshotId)}`, { signal });
}

export function addExtraItem(
  projectId: number,
  body: ExtraItemIn,
  snapshotId?: number | null,
): Promise<ExtraItem> {
  return request(`/api/projects/${projectId}/extra-items${snapQuery(snapshotId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function updateExtraItem(
  id: number,
  body: ExtraItemIn,
  snapshotId?: number | null,
): Promise<ExtraItem> {
  return request(`/api/extra-items/${id}${snapQuery(snapshotId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function deleteExtraItem(
  id: number,
  snapshotId?: number | null,
): Promise<{ deleted: number }> {
  return request(`/api/extra-items/${id}${snapQuery(snapshotId)}`, { method: "DELETE" });
}

/** Quantity break for a cost item — the step with the largest qty_from <=
 *  run volume overrides the base price (which is the qty-1 tier). */
export interface CostStep {
  qty_from: number;
  price: number;
}

export interface CostItem {
  id: number;
  project_id: number;
  position: number;
  label: string;
  basis: string;
  price: number;
  steps: CostStep[];
  currency: string;
  company: string;
  mpn: string;
  /** production-step identity ("pcba:setup"); "" = free-form item */
  step_key: string;
  notes: string;
}

export interface CostItemIn {
  label: string;
  basis: string;
  price: number;
  steps: CostStep[];
  currency: string;
  company: string;
  mpn: string;
  step_key?: string;
  notes: string;
  position: number;
}

export function getCostItems(
  projectId: number,
  snapshotId?: number | null,
  signal?: AbortSignal,
): Promise<{ items: CostItem[]; revision: CostRevisionInfo | null }> {
  return request(`/api/projects/${projectId}/cost-items${snapQuery(snapshotId)}`, { signal });
}

export function addCostItem(
  projectId: number,
  body: CostItemIn,
  snapshotId?: number | null,
): Promise<CostItem> {
  return request(`/api/projects/${projectId}/cost-items${snapQuery(snapshotId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function updateCostItem(
  id: number,
  body: CostItemIn,
  snapshotId?: number | null,
): Promise<CostItem> {
  return request(`/api/cost-items/${id}${snapQuery(snapshotId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function deleteCostItem(id: number, snapshotId?: number | null): Promise<{ deleted: number }> {
  return request(`/api/cost-items/${id}${snapQuery(snapshotId)}`, { method: "DELETE" });
}

// ------------------------------------------------------------ project notes

export interface ProjectNoteRow {
  id: number;
  author: string;
  body: string;
  /** Commit context the note was written against ("" = none). */
  sha: string;
  ref_name: string;
  created_at: string;
}

export function getProjectNotes(projectId: number, signal?: AbortSignal): Promise<ProjectNoteRow[]> {
  return request(`/api/projects/${projectId}/notes`, { signal });
}

export function addProjectNote(
  projectId: number,
  body: string,
  snapshotId?: number | null,
): Promise<ProjectNoteRow> {
  return request(`/api/projects/${projectId}/notes`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ body, snapshot_id: snapshotId ?? null }),
  });
}

export function deleteProjectNote(noteId: number): Promise<{ deleted: number }> {
  return request(`/api/project-notes/${noteId}`, { method: "DELETE" });
}

// --------------------------------------------------------- production runs

export interface RunEffectiveLine {
  key: string;
  refs?: string;
  label?: string;
  value?: string;
  qty_total: number;
  unit_price: number | null;
  /** unit_price converted to USD at the run date — the Materials table compares
   *  these planned lines against pool draws, which are USD-denominated.
   *  null when the FX rate is unknown (never a silent 1:1). */
  unit_usd?: number | null;
  line_total: number | null;
  excluded?: boolean;
  dnp?: boolean;
  overridden: boolean;
  dropped?: boolean;
  override_note?: string;
  lcsc?: string;
  component_name?: string | null;
}

export interface RunEffective {
  /** The instant prices were resolved at (run date; recomputed on every read). */
  priced_at: string | null;
  currency: string | null;
  cost_revision?: CostRevisionInfo | null;
  /** Where the board BOM and the process steps disagree (decision 0090). */
  process_warnings?: string[];
  qty: number;
  lines: RunEffectiveLine[];
  costs: (CostLine & { overridden: boolean; dropped?: boolean; run_cost?: number | null })[];
  added: { key: string; label: string; qty_total: number; unit_price: number; line_total: number | null; note: string }[];
  totals: {
    parts_total: number | null;
    costs_total: number | null;
    run_total: number | null;
    per_device: number | null;
  };
}

export interface RunAttachmentRow {
  id: number;
  filename: string;
  content_type: string;
  size_bytes: number;
  uploaded_at: string;
}

export interface RunDeviceRow {
  id: number;
  serial: string;
  note: string;
  created_at: string;
}

export interface RunInfo {
  id: number;
  /** PLN per USD at the batch's date: its USD figures print in PLN at this rate,
   *  so they do not move later (decision 0103). */
  pln_per_usd?: number | null;
  project_id: number;
  /** The company that made the batch (decision 0063). */
  company_id: number | null;
  label: string;
  snapshot_id: number | null;
  board: string;
  variant: string;
  qty: number;
  status: string;
  run_date: string;
  notes: string;
  qty_good?: number | null;
  /** must its units pass the project's test? */
  requires_test?: boolean;
  /** Decision 0058: the process version this batch resolved at creation, and
   *  the lot of the programmable form it programs from (null = fresh boards). */
  process_version_id?: number | null;
  /** the board of a batch in work; absent on a finished batch or one with no
   *  process. `board` is the PCB's name (decision 0103) */
  process_board?: BoardStep[];
  /** the stack the programming bench names twins from (decision 0059) */
  bench_stack?: string | null;
  /** the sale side: price PER DEVICE, units billed, and the customer order */
  qty_sold?: number | null;
  sale_unit_price?: number | null;
  /** empty inherits the project's display currency */
  sale_currency?: string;
  customer?: string;
  order_ref?: string;
  order_date?: string;
  created_at: string;
  /** the project's NAME, on the list endpoints only */
  project?: string;
  /** THE BOOKS (decision 0044). Set means this batch's cost is settled: every
   *  supplier document charging it, written before this moment, is read-only,
   *  and the only way to move the figure is a dated correction document.
   *  `closed_cost_usd` / `closed_units` are what it cost at that moment, so a
   *  later correction shows as a variance instead of as the figure it always
   *  was. */
  closed_at?: string | null;
  closed_by?: string;
  closed_cost_usd?: number | null;
  closed_units?: number | null;
  attachment_count: number;
  /** Devices this batch MADE (`DeviceUnit.production_run_id`), not the retired
   *  `run_devices` registry. */
  device_count: number;
  effective?: RunEffective | null;
  overrides?: Record<string, unknown>;
  attachments?: RunAttachmentRow[];
  devices?: RunDeviceRow[];
  /** decision 0003: where this batch's units went, and what is still on the shelf */
  sales?: RunSales;
}

export interface RunSales {
  qty_sold_derived: number;
  orders: {
    order_id: number;
    order_ref: string;
    customer: string;
    order_line_id: number;
    product: string;
    qty_from_run: number;
  }[];
  stock: FinishedStockRow | null;
}

export interface RunCreate {
  label: string;
  snapshot_id: number | null;
  board: string;
  variant: string;
  qty: number;
  status?: string;
  run_date?: string;
  notes?: string;
  /** Explicit confirmation of the design-review warning. Without it a
   *  snapshot with unsigned/not verified/deprecated components (or one whose
   *  review was never completed) answers 409 with a ReviewWarningDetail. */
  ack_review?: boolean;
}

/** The 409 payload of the run-creation review gate (`ApiError.detail`). */
export interface ReviewWarningDetail {
  review_warning: true;
  unsigned: string[];
  /** Every review state except `checked`, `partial` included. */
  not_verified: string[];
  /** The `partial` part of `not_verified`: started, items still open. */
  partial: string[];
  deprecated: string[];
  changed_since_review: string[];
  review_completed: boolean;
}

export function reviewWarningOf(err: unknown): ReviewWarningDetail | null {
  if (err instanceof ApiError && err.status === 409 && err.detail &&
      typeof err.detail === "object" && (err.detail as { review_warning?: unknown }).review_warning === true) {
    return err.detail as ReviewWarningDetail;
  }
  return null;
}

export interface RunPatchBody {
  label?: string;
  qty?: number;
  status?: string;
  run_date?: string;
  notes?: string;
  overrides?: Record<string, unknown>;
  /** attach, re-point or detach the snapshot the run's planned BOM comes from;
   *  it must belong to the same project, be `ready`, and build the run's board.
   *  The server refuses (409) while `b<id>` overrides are keyed to the old
   *  snapshot's BOM lines. `null` DETACHES — omit to leave it alone. */
  snapshot_id?: number | null;
  /** sale side. Only fields actually present are applied, so patching a label
   *  can never blank a price. `null` clears one deliberately. */
  sale_unit_price?: number | null;
  sale_currency?: string;
  qty_sold?: number | null;
  qty_good?: number | null;
  customer?: string;
  order_ref?: string;
  order_date?: string;
  /** must a unit of this batch pass the project's test to count as
   *  programmed? Only runs made AFTER the change see it — every programming
   *  run keeps its own copy of the answer. */
  requires_test?: boolean;
  /** The company that made the batch (decision 0063). Refused on a closed batch. */
  company_id?: number;
}

export function getRuns(projectId: number, signal?: AbortSignal, scope?: ListScope): Promise<RunInfo[]> {
  return request(`/api/projects/${projectId}/runs`, { signal, headers: scopeHeaders(scope) });
}

/** Every batch, across every project, newest run date first. The project tab
 *  answers "what has this product built"; this answers "what is in production
 *  anywhere", which had no home — the only cross-project list was the invoice
 *  register's, so a batch nobody had billed yet was invisible. */
export function getAllRuns(signal?: AbortSignal): Promise<RunInfo[]> {
  return request("/api/runs", { signal });
}

export function createRun(projectId: number, body: RunCreate): Promise<RunInfo> {
  return request(`/api/projects/${projectId}/runs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function getRun(runId: number, signal?: AbortSignal): Promise<RunInfo> {
  return request(`/api/runs/${runId}`, { signal });
}

export function updateRun(runId: number, body: RunPatchBody): Promise<RunInfo> {
  return request(`/api/runs/${runId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** Close the books on a batch (decision 0044) — its documents become read-only
 *  and its cost is snapshotted, so a later correction reads as a variance. */
export function closeRun(runId: number, body: { reason?: string } = {}):
  Promise<RunInfo> {
  return request(`/api/runs/${runId}/close`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** Reopen a closed batch, making its documents editable again. The snapshot
 *  taken at close is cleared: a batch closed twice has a new "what it cost when
 *  the books closed", and the audit row keeps both. */
export function reopenRun(runId: number, body: { reason?: string } = {}):
  Promise<RunInfo> {
  return request(`/api/runs/${runId}/reopen`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function deleteRun(runId: number): Promise<{ deleted: number }> {
  return request(`/api/runs/${runId}`, { method: "DELETE" });
}

export async function uploadRunAttachment(
  runId: number,
  file: File,
): Promise<{ id: number; filename: string; size_bytes: number }> {
  const form = new FormData();
  form.append("file", file);
  return request(`/api/runs/${runId}/attachments`, { method: "POST", body: form });
}

export function deleteRunAttachment(attachmentId: number): Promise<{ deleted: number }> {
  return request(`/api/run-attachments/${attachmentId}`, { method: "DELETE" });
}

// ------------------------------------------- post-factum production costs
// Supplier documents entered AFTER a run. A position on a STOCK step
// (`parts:pool`, `parts:prepaid`, `parts:attrition`, `pcba:parts`) with no run
// feeds the component cost pool; runs draw from it (consumption) at a moving
// average. Attrition is recorded as a stock adjustment, optionally charged to a
// run.

/** The coarse money bucket. DERIVED on the server from the position's step
 *  (`cost_steps.kind_of`) since decision 0047 — it is not a field any more and
 *  cannot be sent. Read it to label a row; never write it. */
export type CostLineKind =
  | "part" | "fab" | "assembly" | "tooling" | "freight"
  | "duty" | "tax" | "rework" | "packaging" | "service" | "other";

export interface RunCostLineRow {
  id: number;
  document_id: number;
  run_id: number | null;
  /** a share destined for a project but not yet for a specific run */
  project_id?: number | null;
  /** decision 0058 §4: a conversion cost, aimed at one process transformation */
  transformation_id?: number | null;
  /** set on a share of a split position; children live on the parent's document */
  parent_line_id?: number | null;
  /** true when the line has live children — it is a header worth zero, they carry the money */
  is_header?: boolean;
  children_total?: number | null;
  /** header only: amount not yet allocated to a child */
  residual?: number | null;
  position: number;
  /** derived from `plan_key` on the server — read-only (decision 0047) */
  kind: CostLineKind;
  /** an explicit link to one planned cost item. Its own field since decision
   *  0047: it used to be written into `plan_key`, which now says what the
   *  position IS, so linking a part line to a cost item dropped it out of the
   *  pool. */
  plan_item_id?: number | null;
  basis: "per_device" | "per_run";
  label: string;
  qty: number;
  /** qty x run units for a per_device line — what the money is charged on */
  qty_effective?: number;
  unit_price: number;
  line_total: number | null;
  currency: string;
  /** "none" | "pooled" | "by_value" | "by_qty" | "excluded" — the HOW axis for a
   *  position that goes to stock, and the marker for one charged to nobody
   *  (decision 0045) */
  allocate: string;
  /** why a position is charged to nobody, "" otherwise */
  exclude_reason?: string;
  /** with allocate="overhead": the kind of company cost (decision 0068) */
  overhead_category?: string;
  component_id: number | null;
  /** the linked library part's name, "" when the line is not linked */
  component_name?: string;
  mpn: string;
  lcsc: string;
  description: string;
  plan_key: string;
  plan_kind: string;
  plan_ref?: string;
  notes: string;
  ocr_confidence: number | null;
  voided: boolean;
}

/** Where a document's money went, leaves only. `unassigned` + `residual` is the
 *  amount no run and no project is paying for. */
export interface DocumentAssignment {
  run: number | null;
  project: number | null;
  pool: number | null;
  /** conversion costs, carried in the lots of production stages (decision 0058) */
  transformation?: number | null;
  /** recorded so the document reconciles, charged to nobody on purpose */
  excluded: number | null;
  /** company costs of no product, by category (decision 0068) */
  overhead?: number | null;
  unassigned: number | null;
  residual: number | null;
  by_run: Record<string, number | null>;
  by_project: Record<string, number | null>;
  fully_assigned: boolean;
}

export interface DocumentLock {
  run_id: number;
  label: string;
  closed_at: string | null;
  closed_by: string;
}

export interface RunCostDocumentRow {
  id: number;
  project_id: number | null;
  run_id: number | null;
  doc_type: string;
  supplier: string;
  doc_number: string;
  external_id: string;
  doc_date: string;
  paid_at: string;
  currency: string;
  fx_rate_usd: number | null;
  display_amount: number | null;
  total_amount: number | null;
  tax_amount: number | null;
  /** Decision 0084: the invoice's tax data. "" = the issue date. */
  sale_date?: string;
  due_date?: string;
  /** the day it was received; for a KSeF invoice, the day KSeF numbered it */
  received_date?: string;
  /** the VAT in PLN of a document in another currency, as text */
  tax_amount_pln?: string | null;
  /** Decision 0087: what the paper is in law ("" = not decided) and a VAT
   *  limit on what was bought (`car_mixed`, `accommodation_catering`). */
  kind?: string;
  kind_label?: string;
  vat_rule?: string;
  /** the share of the VAT the books deduct, "0" to "1", as text */
  vat_deductible_share?: string;
  /** the invoice as printed (full view only); null when nothing read it */
  body?: (SalesInvoiceBody & { source?: PrintedSource }) | null;
  notes: string;
  attachment_id: number | null;
  /** The company that was BILLED (decision 0064), and how that was found:
   *  jlc_billing, jlc_web, pdf_nip, pdf_billto, pdf_name, date, manual, transfer. */
  company_id?: number | null;
  company_source?: string;
  /** On an in-house transfer: the company that SENT the stock. */
  counterparty_company_id?: number | null;
  /** how many originals are filed with this document */
  attachment_count?: number;
  /** Decision 0079: whether the accountant has this document. */
  accountant?: AccountantState;
  /** Batches whose books are CLOSED that this document charges (decision 0044).
   *  Non-empty means every write path refuses it and the way to change what it
   *  says is a correction document. Computed server-side on every read, so
   *  reopening a batch simply empties it. */
  locked?: DocumentLock[];
  /** this document CORRECTS that one */
  corrects_document_id?: number | null;
  /** documents that correct THIS one (full view only) */
  corrected_by?: { id: number; doc_number: string; doc_date: string }[];
  created_at: string | null;
  line_count: number;
  lines_total: number | null;
  /** false when the entered total does not match the sum of its lines */
  reconciled: boolean;
  assignment: DocumentAssignment;
  lines?: RunCostLineRow[];
  /** register only */
  total_usd?: number | null;
  lines_total_usd?: number | null;
  assignment_usd?: Record<string, number | null>;
  project_name?: string;
  run_label?: string;
}

// ----------------------------------------------------------- invoice register

export interface InvoiceRegister {
  documents: RunCostDocumentRow[];
  projects: Record<string, string>;
  runs: Record<string, {
    /** `qty` is the devices that passed, the typed quantity when none is recorded */
    label: string; project_id: number; run_date: string; qty: number;
    /** the boards ordered: the typed quantity (decision 0035) */
    qty_ordered: number;
    qty_sold: number | null; sale_unit_price: number | null; sale_currency: string;
    customer: string; order_ref: string; order_date: string;
    /** set = this batch's books are closed (decision 0044) */
    closed_at: string | null;
    /** PLN per USD at the batch's date (decision 0103). */
    pln_per_usd: number | null;
  }>;
  summary: {
    document_count: number;
    total_usd: number | null;
    to_runs_usd: number | null;
    to_projects_usd: number | null;
    to_pool_usd: number | null;
    /** conversion costs in the lots of production stages (decision 0058) */
    to_transformations_usd?: number | null;
    excluded_usd: number | null;
    /** company costs of no product (decision 0068) — a bucket of the identity */
    to_overhead_usd?: number | null;
    unassigned_usd: number | null;
    residual_usd: number | null;
    /** children claiming MORE than the header they split; sub-cent by
     *  construction, but it has to be in the identity or it cannot close */
    overallocated_usd?: number | null;
    /** what our lines add up to, against `total_usd` which is what was printed */
    lines_total_usd?: number | null;
    /** THE INVARIANT: lines minus every bucket. Non-zero means a bug in
     *  `run_actuals`, and it is now exactly 0 (decision 0048). */
    gap_usd: number | null;
    /** `printed - lines`: money that left the company and is on no line. Real,
     *  small, and NOT fixable by editing a line — suppliers print rounded
     *  totals. `issues.untranscribed` names every document. */
    untranscribed_usd?: number | null;
    /** why the excluded money is excluded */
    excluded_by_reason_usd?: Record<string, number | null>;
    /** how much of it says nothing — `legacy_unstated` is "never given" */
    excluded_unstated_usd?: number | null;
    unknown_rates: string[];
    by_supplier_usd: Record<string, number | null>;
  };
  by_project_usd: Record<string, number | null>;
  by_run_usd: Record<string, {
    direct_usd: number | null;
    components_usd: number | null;
    total_usd: number | null;
    /** devices recorded as produced on the batch */
    produced: number;
    /** what ONE of them cost — the figure a shipped unit carries onto its
     *  order. Null until the batch has device records. A batch has no revenue
     *  and no margin (decision 0043). */
    unit_cost_usd: number | null;
  }>;
  pool: {
    purchased_usd: number | null;
    adjustments_usd: number | null;
    drawn_usd: number | null;
    on_hand_usd: number | null;
    balanced: boolean;
    part_count: number;
  };
  issues: {
    unreconciled: {
      id: number; supplier: string; doc_number: string; doc_date: string;
      total_amount: number | null; lines_total: number | null; currency: string;
    }[];
    unassigned: {
      id: number; supplier: string; doc_number: string; doc_date: string;
      amount_usd: number | null; residual_usd: number | null;
    }[];
    /** stock that went below zero at some point in the replay — each one is a
     *  missing purchase document, an unrecorded loss, or a shipped-without */
    negative_stock: {
      key: string; component_id: number | null; component_name: string;
      mpn: string; lcsc: string; first_short: string | null;
      min_qty: number | null; remaining_qty: number | null;
    }[];
    /** freight/duty on a parts document that is not spread into part prices */
    unspread_transport: {
      document_id: number; line_id: number; label: string; supplier: string;
      doc_number: string; doc_date: string; amount: number | null; currency: string;
    }[];
  };
}

/** The vendor-neutral production-step catalog (fab / pcba / final). A step key
 *  travels in a line's `plan_key` and a planned cost item's `step_key`; the
 *  plan-vs-actual match is on the key, never on printed labels. */
export interface CostStepCatalog {
  stages: Record<string, string>;
  steps: { key: string; label: string; default_kind: string;
           default_basis: string | null; stage: string }[];
  vendor_aliases: Record<string, [string, string][]>;
  templates: Record<string, { label: string; step: string }[]>;
}

export function getCostSteps(signal?: AbortSignal): Promise<CostStepCatalog> {
  return request("/api/cost-steps", { signal });
}

/** One share of a split position. Amounts are ABSOLUTE — a percentage entry is
 *  converted in the browser before it is sent, so nothing has to be re-derived. */
export interface SplitChild {
  /** An existing child to update in place; omitted for a new share. */
  id?: number | null;
  label?: string;
  basis?: "per_device" | "per_run";
  amount?: number;
  qty?: number;
  unit_price?: number;
  run_id?: number | null;
  project_id?: number | null;
  transformation_id?: number | null;
  /** "excluded" records the share without charging it to anyone */
  allocate?: string;
  /** ...and WHY. The API refuses `allocate: "excluded"` without one. */
  exclude_reason?: string;
  /** with `allocate: "overhead"`, the kind of company cost (decision 0068) */
  overhead_category?: string;
  mpn?: string;
  lcsc?: string;
  /** the library part this share bought, when it bought one */
  component_id?: number | null;
  component_name?: string;
  notes?: string;
  plan_key?: string;
  plan_kind?: string;
  plan_ref?: string;
}

export function getInvoiceRegister(signal?: AbortSignal): Promise<InvoiceRegister> {
  return request("/api/invoices", { signal });
}

/** One document with its full line tree — what an expanded invoice row shows. */
export function getDocument(docId: number, signal?: AbortSignal): Promise<RunCostDocumentRow> {
  return request(`/api/run-documents/${docId}`, { signal });
}

export interface DocumentAttachment {
  id: number;
  filename: string;
  content_type: string;
  size_bytes: number;
  uploaded_at: string | null;
}

/** The supplier's original, filed with the money it evidences. Stored under a
 *  `documents/` prefix, so it outlives a deleted run. */
export function getDocumentAttachments(
  docId: number, signal?: AbortSignal,
): Promise<DocumentAttachment[]> {
  return request(`/api/run-documents/${docId}/attachments`, { signal });
}

export function uploadDocumentAttachment(
  docId: number, file: File,
): Promise<{ id: number; document_id: number; filename: string; size_bytes: number }> {
  const fd = new FormData();
  fd.append("file", file);
  return request(`/api/run-documents/${docId}/attachment`, { method: "POST", body: fd });
}

/** A transcription of one of the document's own files (decision 0085). */
export interface PrintedInvoiceIn {
  attachment_id: number;
  number: string;
  issue_date: string;
  sale_date: string;
  currency: string;
  /** the page, in the shape of `SalesInvoice.body` */
  body: unknown;
  /** required when the page disagrees with itself or with the document */
  reason: string;
}

export function putPrintedInvoice(docId: number, body: PrintedInvoiceIn): Promise<{
  changed: string[]; problems: { code: string; text: string }[];
}> {
  return request(`/api/run-documents/${docId}/printed-invoice`, jsonBody("PUT", body));
}

/** Decision 0087: the legal kinds of a supplier document and the VAT limits. */
export interface DocumentKinds {
  kinds: { value: string; label: string; deductible: boolean }[];
  vat_rules: { value: string; label: string; share: string }[];
}

export function getDocumentKinds(signal?: AbortSignal): Promise<DocumentKinds> {
  return request("/api/document-kinds", { signal });
}

/** Writes the kind and the VAT limit alone. It moves no money, so it works on
 *  the document of a closed batch too. */
export function setDocumentKind(docId: number, kind: string, vat_rule: string): Promise<RunCostDocumentRow> {
  return request(`/api/run-documents/${docId}/kind`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind, vat_rule }),
  });
}

/** Files a certified customs declaration (the courier's ZC299, ZC299H7 or
 *  ZC429 XML) as the document that gives its import VAT. The same MRN twice
 *  answers `exists` with the first document. */
export function uploadCustomsDocument(
  file: File, receivedDate: string,
): Promise<{ status: "created" | "exists"; document: RunCostDocumentRow }> {
  const fd = new FormData();
  fd.append("file", file);
  fd.append("received_date", receivedDate);
  return request("/api/customs-documents", { method: "POST", body: fd });
}

/** Same-origin PATH to an attachment (not an absolute URL) so it can be fed to
 *  `viewkind.fileHref`, which routes PDFs to the browser viewer and CAD/mesh
 *  files to the /view page. `inline` asks the API to display rather than download. */
export function attachmentPath(attachmentId: number, inline = true): string {
  return `/api/run-attachments/${attachmentId}${inline ? "?inline=true" : ""}`;
}

export function createSharedDocument(body: DocumentCreate): Promise<RunCostDocumentRow> {
  return request("/api/documents", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function splitCostLine(
  lineId: number,
  children: SplitChild[],
  opts: { allow_parts?: boolean; replace?: boolean } = {},
): Promise<{ parent_id: number; created: number; residual: number; document: RunCostDocumentRow }> {
  return request(`/api/run-cost-lines/${lineId}/split`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ children, ...opts }),
  });
}

export function updateCostLine(
  lineId: number,
  // `kind` is NOT writable — it is derived from `plan_key` on the server
  // (decision 0047).
  body: Partial<Pick<RunCostLineRow,
    "run_id" | "project_id" | "label" | "basis" | "qty" | "unit_price" |
    "allocate" | "exclude_reason" | "notes" |
    "plan_key" | "plan_kind" | "plan_ref" | "plan_item_id" |
    "component_id" | "mpn" | "lcsc">>,
): Promise<RunCostLineRow> {
  return request(`/api/run-cost-lines/${lineId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** Apply every staged line edit on a document as ONE transaction.
 *
 *  A per-field save cannot express a SWAP: moving the component mapping of
 *  position A onto B and B's onto A is legal, but either half alone strands the
 *  draws priced against it. The server guards the batch's NET effect and writes
 *  all of it or none (decision 0040).
 */
export function editDocumentLines(
  docId: number,
  body: {
    /** the header fields, changed in the same transaction as the positions */
    document?: Partial<Pick<RunCostDocumentRow,
      "supplier" | "doc_number" | "external_id" | "doc_date" | "currency" |
      "total_amount" | "doc_type" | "notes" | "paid_at" | "fx_rate_usd" | "company_id" |
      "tax_amount" | "sale_date" | "due_date" | "received_date" | "tax_amount_pln" | "kind" | "vat_rule">>;
    updates?: (Partial<RunCostLineRow> & { id: number })[];
    creates?: Record<string, unknown>[];
    deletes?: number[];
  },
): Promise<{ updated: number; voided: number; created: number; document: RunCostDocumentRow }> {
  return request(`/api/run-documents/${docId}/lines`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** Write a CORRECTION of a document (decision 0044).
 *
 *  The only way to change what a CLOSED batch cost. The original is never
 *  touched — it keeps the figures it was printed with — and the correction
 *  stands beside it, dated today, carrying what actually changed. A credit is a
 *  negative line. It is an ordinary document in every other respect.
 */
export function createCorrection(
  docId: number,
  body: {
    doc_date?: string;
    doc_number?: string;
    notes?: string;
    total_amount?: number | null;
    /** resolve FX at the correction's own date instead of inheriting the
     *  original's pinned rate. Off by default: a correction to a EUR invoice is
     *  the same purchase transcribed better, so it must convert at the rate that
     *  invoice was pinned at. */
    own_fx?: boolean;
    lines?: Record<string, unknown>[];
  } = {},
): Promise<RunCostDocumentRow> {
  return request(`/api/run-documents/${docId}/correction`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export interface SupplyCoverageRow {
  lcsc: string;
  mpn: string;
  sources: string[];
  orders: string[];
  /** what the supplier says came out of OUR stock, so what we must have drawn */
  expected_from_pool: number;
  /** what the supplier supplied itself, billed inside the assembly fee */
  from_supplier: number;
  total: number;
  drawn: number;
  delta: number;
  supplier_mismatch: boolean;
  /** pieces this batch bought directly, outside the pool */
  bought_for_batch?: number;
  verdict:
    | "ok"
    | "no_draw"
    | "over_drawn"
    | "short"
    | "drawn_but_supplier_supplied"
    | "bought_for_batch_and_drawn"
    | "supplier_numbers_disagree";
}

export interface SupplyCoverage {
  run_id: number;
  /** false when no linked order has a cached supplier BOM — no verdict is made up */
  known: boolean;
  /** the double-supply half needs no supplier BOM and still ran */
  checked_without_bom: boolean;
  orders: string[];
  orders_without_bom: string[];
  rows: SupplyCoverageRow[];
  unexpected_draws: { lcsc: string; drawn: number }[];
  counts: Record<string, number>;
}

export interface BatchSupplyRow {
  key: string;
  lcsc: string;
  mpn: string;
  component_id: number | null;
  qty: number;
  amount: number;
  amount_usd: number;
  unit_usd: number | null;
  currency: string;
  suppliers: string[];
  lines: number[];
}

/** Parts bought straight for this batch, which never entered the shared pool. */
export function getBatchSupply(
  runId: number, signal?: AbortSignal,
): Promise<{ rows: BatchSupplyRow[] }> {
  return request(`/api/runs/${runId}/batch-supply`, { signal });
}

/** Is every part this batch used accounted for exactly once? The supplier's own
 *  BOM is the expectation (decision 0041). */
export function getSupplyCoverage(runId: number, signal?: AbortSignal): Promise<SupplyCoverage> {
  return request(`/api/runs/${runId}/supply-coverage`, { signal });
}

export interface SupplierBreakdown {
  ok: boolean;
  reason?: string;
  smt_order_code?: string;
  children: {
    lcsc: string; mpn: string; designator: string; source: string;
    qty_supplied: number; unit_price: number; amount: number;
    qty_from_pool: number; qty_total: number; loss: number;
    supplier_mismatch: boolean; price_checks: boolean;
  }[];
  parts_total?: number;
  printed_total?: number;
  residual?: number;
  reconciles?: boolean;
  mismatched_rows?: string[];
  price_check_failed?: string[];
}

/** What the supplier's own BOM says a parts lump bought. Reads only. */
export function getSupplierBreakdown(
  lineId: number, signal?: AbortSignal,
): Promise<SupplierBreakdown> {
  return request(`/api/run-cost-lines/${lineId}/supplier-breakdown`, { signal });
}

export function resolveDocumentParts(
  docId: number,
): Promise<{ resolved: number; unresolved: string[]; checked: number }> {
  return request(`/api/run-documents/${docId}/resolve-parts`, { method: "POST" });
}

/** Same matching pass across EVERY unresolved part line — after a library
 *  import, or when unmatched lines have piled up across documents. */
export function resolveAllParts(): Promise<{
  resolved: number;
  unresolved: string[];
  checked: number;
}> {
  return request("/api/cost-lines/resolve-parts", { method: "POST" });
}

/** NBP table-A rate for a currency at a document date (invoice-date
 *  convention). `effective_date` is the publication date actually used —
 *  NBP publishes nothing on weekends or holidays. */
export interface NbpRate {
  currency: string;
  requested_date: string;
  effective_date: string;
  rate_usd: number;
  detail: string;
  requested_date_used: boolean;
}

export function getNbpRate(
  currency: string,
  date: string,
  signal?: AbortSignal,
): Promise<NbpRate> {
  const qs = new URLSearchParams({ currency, date });
  return request(`/api/fx/nbp?${qs}`, { signal });
}

/** Historical rates (currency -> USD per unit) as of an ISO date — the same
 *  `fx.rates_at` resolution the server's money views use, so a client-side
 *  preview can match the stored figures. Empty date = live rates. */
export function getFxAt(
  date: string,
  signal?: AbortSignal,
): Promise<{ date: string; rates: Record<string, number> }> {
  const qs = new URLSearchParams({ date });
  return request(`/api/fx/at?${qs}`, { signal });
}

export interface RunActuals {
  /** PLN per USD at the batch's date (decision 0103). */
  pln_per_usd: number | null;
  currency: string;
  /** the actual total in USD. The `total` beside it is in the project's DISPLAY
   *  currency, which is editable, so only this one can be compared against a
   *  batch's `closed_cost_usd` (decision 0044). */
  total_usd?: number | null;
  /** planned-vs-billed per production step (USD); "~<kind>" keys are
   *  unclassified actuals from lines without a step */
  steps?: {
    key: string; label: string; stage: string | null;
    planned_usd: number | null; actual_usd: number | null; delta_usd: number | null;
    /** which documents billed this step on this run */
    sources: { document_id: number; doc_number: string; supplier: string;
               doc_date: string; amount_usd: number | null }[];
  }[];
  qty_planned: number;
  /** units that PASSED, derived from the device records when the batch has any
   *  (decision 0030) — the denominator of every per-device figure */
  qty_good: number | null;
  /** "devices" = counted from `produced` events; "typed" = the legacy field,
   *  or the boards ordered from JLC when that is empty too */
  qty_good_source?: "devices" | "typed";
  /** what is still stored on the run, for the legacy editor only */
  qty_good_typed?: number | null;
  /** What ONE device of this batch cost, over the devices recorded as produced.
   *  Null until it has device records — a cost divided by a PLANNED quantity is
   *  an estimate, and this figure is carried onto real orders.
   *
   *  It is the ONLY thing a batch contributes to a sale. Revenue and margin
   *  belong to the order; the two meet per unit (decision 0043). */
  per_device_cost: number | null;
  components: number | null;
  components_by_basis: Record<string, number | null>;
  direct: number | null;
  by_kind: Record<string, number | null>;
  attrition: number | null;
  total: number | null;
  per_device: number | null;
  planned_total: number | null;
  delta: number | null;
  /** null when nothing was planned — a late position has no percentage */
  delta_pct: number | null;
  document_count: number;
  consumption_count: number;
  unknown_rates: string[];
}

/** One slice of a draw, bound to the specific purchase lot it came from. */
export interface ConsumptionLot {
  id: number;
  qty: number;
  /** The LOT's landed unit cost, snapshotted when the draw was bound. */
  unit_cost_usd: number;
  total_usd: number;
  /** reported = the supplier said so; fifo/manual/unallocated = inferred. */
  source: string;
  ext_ref: string;
  lot_line_id: number | null;
  purchase_order: string;
}

export interface ConsumptionRow {
  id: number;
  component_id: number | null;
  mpn: string;
  lcsc: string;
  qty: number;
  /** Quantity-weighted average of `lots`, so both views total the same. */
  unit_cost_usd: number;
  basis: string;
  consumed_at: string;
  note: string;
  total_usd: number;
  /** a process step's draw (decision 0059): it goes with its step */
  step_run_id?: number | null;
  /** an input of a prepared part (decision 0058) */
  transformation_id?: number | null;
  lots: ConsumptionLot[];
}

export interface DocumentCreate {
  run_id?: number | null;
  doc_type?: string;
  supplier?: string;
  doc_number?: string;
  external_id?: string;
  doc_date?: string;
  currency?: string;
  fx_rate_usd?: number | null;
  total_amount?: number | null;
  tax_amount?: number | null;
  sale_date?: string;
  due_date?: string;
  received_date?: string;
  tax_amount_pln?: string | null;
  kind?: string;
  vat_rule?: string;
  notes?: string;
  /** the company that was billed (decision 0064) */
  company_id?: number | null;
  lines?: Partial<RunCostLineRow>[];
}

export function getRunDocuments(runId: number, signal?: AbortSignal): Promise<RunCostDocumentRow[]> {
  return request(`/api/runs/${runId}/documents`, { signal });
}

export function createDocument(projectId: number, body: DocumentCreate): Promise<RunCostDocumentRow> {
  return request(`/api/projects/${projectId}/documents`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function deleteDocument(docId: number, force = false): Promise<{ deleted: number }> {
  return request(`/api/run-documents/${docId}${force ? "?force=true" : ""}`, { method: "DELETE" });
}

export function addDocumentLine(
  docId: number, body: Partial<RunCostLineRow>,
): Promise<RunCostLineRow> {
  return request(`/api/run-documents/${docId}/lines`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function voidCostLine(lineId: number): Promise<{ voided: number }> {
  return request(`/api/run-cost-lines/${lineId}`, { method: "DELETE" });
}

export function getRunActuals(runId: number, signal?: AbortSignal): Promise<RunActuals> {
  return request(`/api/runs/${runId}/actuals`, { signal });
}

export function getRunConsumption(runId: number, signal?: AbortSignal): Promise<ConsumptionRow[]> {
  return request(`/api/runs/${runId}/consumption`, { signal });
}

export function addRunConsumption(
  runId: number,
  body: { component_id?: number | null; mpn?: string; lcsc?: string; qty: number;
          unit_cost_usd?: number | null; basis?: string; consumed_at?: string; note?: string },
): Promise<{ id: number; unit_cost_usd: number; basis: string }> {
  return request(`/api/runs/${runId}/consumption`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** A part FITTED on a batch where the design specifies another one.
 *
 *  Per batch and per designator. The design is never rewritten — the snapshot
 *  records what was specified, this records what went on the board. */
export interface RunSubstitution {
  /** what a READER should see: the library's manufacturer part number when the
   *  part is in the library, else exactly the string that was entered */
  specified_name?: string;
  fitted_name?: string;
  /** true when `*_name` came from the LIBRARY, so nothing may override it */
  specified_in_library?: boolean;
  fitted_in_library?: boolean;
  id: number;
  run_id: number;
  board: string;
  variant: string;
  designator: string;
  /** the supplier's own reference for the same position, when it differs */
  supplier_designator: string;
  specified_lcsc: string;
  specified_mpn: string;
  specified_component_id: number | null;
  fitted_lcsc: string;
  fitted_mpn: string;
  fitted_component_id: number | null;
  qty_per_device: number;
  /** WHO DECIDED: "supplier" — the factory changed it; "us" — we asked for it */
  source: string;
  /** WHO SUPPLIED it: "supplier" (their own shelf, billed inside the assembly
   *  fee, so no pool draw exists), "pool" (our consigned stock), or "both".
   *  Stored, never inferred from a missing draw — a part we supplied and never
   *  drew is a missing draw, and reading it the other way would hide it. */
  supplied_by: string;
  /** JLC's own word: "shop" | "preSale" | "preSaleAndShop" */
  supplier_source: string;
  evidence: string;
  note: string;
  /** false while the schematic still specifies the superseded part */
  design_updated: boolean;
  decided_by: string;
  decided_at: string | null;
}

/** A position the supplier's own BOM says changed, not yet recorded. */
export interface SubstitutionCandidate {
  run_id: number;
  run_label: string;
  project_id: number;
  order: string;
  batch: string;
  when: string;
  /** the supplier's reference — their stored BOM may use the board's older numbering */
  supplier_designator: string;
  /** the DESIGN's reference, recovered through the part the design still names */
  designator: string;
  specified_lcsc: string;
  specified_mpn: string;
  specified_component_id: number | null;
  fitted_lcsc: string;
  fitted_mpn: string;
  fitted_describe: string;
  qty_per_device: number;
  board: string;
  variant: string;
  /** JLC's own word: "update" means a human changed the line, "auto" means their
   *  matcher resolved the code we uploaded */
  match_type: string;
  supplier_source: string;
  /** "supplier" | "pool" | "both", derived from `supplier_source` */
  supplied_by: string;
  /** the superseded part is still in the latest snapshot — the actionable ones */
  still_in_design: boolean;
  evidence: string;
}

/** A recorded substitution whose design has not caught up — the standing
 *  finding that stops the superseded part being bought again. */
export interface SubstitutionDrift {
  substitution_id: number;
  run_id: number;
  run_label: string;
  project_id: number;
  designator: string;
  specified_lcsc: string;
  specified_mpn: string;
  fitted_lcsc: string;
  fitted_mpn: string;
  specified_still_held: number;
}

/** A design position this batch shows no sign of fitting: absent from the
 *  supplier's own BOM for the batch and from every draw. */
export interface UnusedPosition {
  lcsc: string;
  mpn: string;
  refs: string;
  qty_per_device: number;
}

export function getRunSubstitutions(
  runId: number,
  signal?: AbortSignal,
): Promise<{
  substitutions: RunSubstitution[];
  /** false when no supplier BOM is cached for the batch — then the absence of
   *  a part means nothing and `unused` is empty by construction */
  has_supplier_bom: boolean;
  unused: UnusedPosition[];
}> {
  return request(`/api/runs/${runId}/substitutions`, { signal });
}

export function addRunSubstitution(
  runId: number,
  body: {
    designator: string;
    fitted_lcsc?: string;
    fitted_mpn?: string;
    fitted_component_id?: number | null;
    specified_lcsc?: string;
    specified_mpn?: string;
    specified_component_id?: number | null;
    qty_per_device?: number;
    source?: string;
    supplied_by?: string;
    supplier_source?: string;
    supplier_designator?: string;
    evidence?: string;
    note?: string;
    design_updated?: boolean;
  },
): Promise<RunSubstitution & { batch_id: number }> {
  return request(`/api/runs/${runId}/substitutions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function updateRunSubstitution(
  subId: number,
  q: { design_updated?: boolean; note?: string },
): Promise<RunSubstitution> {
  const p = new URLSearchParams();
  if (q.design_updated !== undefined) p.set("design_updated", String(q.design_updated));
  if (q.note !== undefined) p.set("note", q.note);
  return request(`/api/substitutions/${subId}?${p.toString()}`, { method: "PUT" });
}

export function deleteRunSubstitution(subId: number): Promise<{ status: string }> {
  return request(`/api/substitutions/${subId}`, { method: "DELETE" });
}

export function getDetectedSubstitutions(
  signal?: AbortSignal,
): Promise<{ candidates: SubstitutionCandidate[]; drift: SubstitutionDrift[] }> {
  return request("/api/substitutions/detected", { signal });
}

/** Set how much of ONE part a batch used, as an ABSOLUTE figure — the
 *  end-of-production workflow. Idempotent: sending the same number twice
 *  changes nothing, and correcting it later is the same call, so a mistake
 *  never needs a compensating adjustment. Refuses a part JLC reported itself. */
export function setUsedQty(
  runId: number,
  body: { component_id?: number | null; mpn?: string; lcsc?: string; qty: number;
          consumed_at?: string; note?: string },
): Promise<{ status: "created" | "updated" | "removed" | "unchanged"; id?: number;
             qty: number; was?: number; unit_cost_usd?: number; basis?: string }> {
  return request(`/api/runs/${runId}/consumption/for-part`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function consumeFromBom(
  runId: number,
): Promise<{ created: number; unpriced: string[]; volume: number }> {
  return request(`/api/runs/${runId}/consumption/from-bom`, { method: "POST" });
}

export function deleteConsumption(consId: number): Promise<{ deleted: number }> {
  return request(`/api/consumption/${consId}`, { method: "DELETE" });
}

export function addStockAdjustment(
  projectId: number,
  body: { component_id?: number | null; mpn?: string; lcsc?: string; qty_delta: number;
          unit_cost_usd?: number | null; reason?: string; charge_run_id?: number | null;
          adjusted_at?: string; note?: string },
): Promise<{ id: number }> {
  return request(`/api/projects/${projectId}/stock-adjustments`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

// -------------------------------------------------------- where-used & FX

export interface WhereUsedRow {
  project_id: number;
  project_name: string;
  snapshot_id: number;
  ref: string;
  sha: string;
  usages: { board: string; variant: string; refs: string; qty: number; dnp: boolean }[];
}

export function getWhereUsed(componentId: number, signal?: AbortSignal): Promise<WhereUsedRow[]> {
  return request(`/api/components/${componentId}/where-used`, { signal });
}

export interface FxRate {
  currency: string;
  rate_usd: number;
  source: string;
  updated_at: string;
}

export function getFxRates(signal?: AbortSignal): Promise<FxRate[]> {
  return request("/api/fx", { signal });
}

export function refreshFxRates(): Promise<{ updated: number; currencies: number }> {
  return request("/api/fx/refresh", { method: "POST" });
}

export function setFxRate(currency: string, rate_usd: number, source = "manual"): Promise<FxRate> {
  return request("/api/fx", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ currency, rate_usd, source }),
  });
}

// ------------------------------------------------------------ price points

export interface PricePoint {
  id: number;
  /** A supplier name, or a legacy label ("Manual") that names no supplier. */
  source: string;
  qty_from: number;
  unit_price: number;
  currency: string;
  updated_at: string;
  /** Place of `source` in this part's supplier order; lowest prices the part. */
  rank: number;
}

/** One place a component is bought — decision 0055. */
export interface SupplierLink {
  id: number;
  supplier_id: number;
  supplier: string;
  /** "jlcpcb" / "lcsc" when the platform refreshes it; "" when prices are typed. */
  connector: string;
  part_number: string;
  url: string;
  note: string;
  /** Position in the part's OWN order; null follows the library order. */
  position: number | null;
  origin: string;
  has_prices: boolean;
  /** Decision 0107 item 15: how long the source takes, and how many it sends at once.
   *  `qty_at_once` arrives `at_once_days` after the order; more than that takes `lead_days`. */
  lead_days?: number | null;
  qty_at_once?: number | null;
  at_once_days?: number | null;
  lead_source?: string;
  lead_as_of?: string;
}

export interface PricePointsResponse {
  points: PricePoint[];
  /** Sources with prices that name no supplier — attributable to a link. */
  legacy_sources: string[];
  /** A price that lives only in the legacy summary row (no ladder at all). */
  legacy_summary: { source: string; qty_from: number; unit_price: number; currency: string }[];
  /** The source that prices this part in a BOM. */
  effective_source: string | null;
  /** True when the part sets its own supplier order. */
  own_order: boolean;
  /** The part's supplier links, in the order that picks its price. */
  suppliers: SupplierLink[];
  supply: {
    /** LCSC retail stock (lcsc.com webshop). */
    stock: number | null;
    /** JLCPCB assembly-parts stock (jlcpcb.com/parts) — a separate pool. */
    jlc_stock: number | null;
    moq: number | null;
    order_multiple: number | null;
    checked_at: string | null;
  } | null;
  /** Quantity held in the user's private JLC parts library. */
  private_qty: number;
}

export function getPricePoints(componentId: number, signal?: AbortSignal): Promise<PricePointsResponse> {
  return request(`/api/components/${componentId}/price-points`, { signal });
}

export function refreshPricePoints(componentId: number): Promise<PricePointsResponse> {
  return request(`/api/components/${componentId}/price-points/refresh`, { method: "POST" });
}

export interface PriceTier {
  qty_from: number;
  unit_price: number;
  currency: string;
}

export function addSupplierLink(
  componentId: number,
  body: { supplier_id: number; part_number?: string; url?: string; note?: string },
): Promise<PricePointsResponse> {
  return request(`/api/components/${componentId}/suppliers`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function updateSupplierLink(
  componentId: number,
  linkId: number,
  body: { part_number?: string; url?: string; note?: string; lead_days?: number | null; qty_at_once?: number | null;
    at_once_days?: number | null; lead_source?: string; lead_as_of?: string; clear_lead?: boolean },
): Promise<PricePointsResponse> {
  return request(`/api/components/${componentId}/suppliers/${linkId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function deleteSupplierLink(componentId: number, linkId: number): Promise<PricePointsResponse> {
  return request(`/api/components/${componentId}/suppliers/${linkId}`, { method: "DELETE" });
}

/** Replace the prices typed against one link. The first prices a link gets
 *  move it to the top of the part's supplier order. */
export function setSupplierLinkPrices(
  componentId: number,
  linkId: number,
  tiers: PriceTier[],
): Promise<PricePointsResponse> {
  return request(`/api/components/${componentId}/suppliers/${linkId}/prices`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(tiers),
  });
}

/** The part's own supplier order; `null` returns it to the library order. */
export function setComponentSupplierOrder(
  componentId: number,
  linkIds: number[] | null,
): Promise<PricePointsResponse> {
  return request(`/api/components/${componentId}/supplier-order`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ link_ids: linkIds }),
  });
}

/** Move a price that names no supplier ("Manual") onto a supplier link. */
export function attributeLegacyPrice(
  componentId: number,
  source: string,
  linkId: number,
): Promise<PricePointsResponse> {
  return request(`/api/components/${componentId}/price-points/attribute`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source, link_id: linkId }),
  });
}

// --------------------------------------------------------------- suppliers

/** A supplier in the register. The register's order is the LIBRARY order. */
export interface Supplier {
  id: number;
  name: string;
  website: string;
  notes: string;
  connector: string;
  position: number;
  linked_components: number;
}

export function getSuppliers(signal?: AbortSignal): Promise<Supplier[]> {
  return request(`/api/suppliers`, { signal });
}

export function createSupplier(body: { name: string; website?: string; notes?: string }): Promise<Supplier> {
  return request(`/api/suppliers`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function updateSupplier(id: number, body: { website?: string; notes?: string }): Promise<Supplier> {
  return request(`/api/suppliers/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function deleteSupplier(id: number): Promise<{ ok: boolean }> {
  return request(`/api/suppliers/${id}`, { method: "DELETE" });
}

/** Reorder the register (admin). Every priced part gets a price-history
 *  snapshot, so a run already priced keeps the order of its own date. */
export function setSupplierOrder(ids: number[]): Promise<Supplier[]> {
  return request(`/api/suppliers/order`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });
}

// --------------------------------------------------------- production files

export interface ProductionFileRow {
  id: number;
  filename: string;
  kind: string; // jlc_bom | jlc_cpl | gerber_zip | gerber | drill | other
  extracted: boolean;
  size_bytes: number;
}

export interface ProductionSet {
  id: number;
  version_no: number;
  source: string; // repo | upload | generated
  comment: string;
  created_at: string;
  files: ProductionFileRow[];
}

export interface JlcBomRow {
  comment: string;
  designators: string[];
  footprint: string;
  lcsc: string;
}

export interface ProductionInfo {
  sets: ProductionSet[];
  current_set_id: number | null;
  repo_available: boolean;
  jlc_bom: { rows: JlcBomRow[]; designators: string[] } | null;
  jlc_designators: string[];
  /** The CPL of the current set against the per-part JLC rotation (decision 0110). */
  cpl_check: CplCheck | null;
}

export interface CplMismatch {
  ref: string;
  file: number;
  expected: number;
  lcsc: string;
  component_id: number | null;
}

export interface CplCheck {
  file: string;
  checked: number;
  mismatches: CplMismatch[];
  no_offset: string[];
  error?: string;
}

export function getRunProduction(runId: number, signal?: AbortSignal): Promise<ProductionInfo> {
  return request(`/api/runs/${runId}/production`, { signal });
}

export function importProductionFromRepo(runId: number): Promise<ProductionSet> {
  return request(`/api/runs/${runId}/production/import-repo`, { method: "POST" });
}

export async function uploadProductionFiles(runId: number, files: File[]): Promise<ProductionSet> {
  const form = new FormData();
  for (const f of files) form.append("files", f);
  return request(`/api/runs/${runId}/production/upload`, { method: "POST", body: form });
}

export function generateProductionFab(runId: number): Promise<ProductionSet> {
  return request(`/api/runs/${runId}/production/generate`, { method: "POST" });
}

export function productionFileUrl(fileId: number): string {
  return `${API_URL}/api/production-files/${fileId}`;
}

export function deleteProductionSet(setId: number): Promise<{ deleted: number }> {
  return request(`/api/production-sets/${setId}`, { method: "DELETE" });
}

/** Composite SVG of selected gerber layers — returns an object URL. */
export async function renderGerbers(
  setId: number,
  files: { file: string; color: string }[],
): Promise<string> {
  const res = await fetch(`${API_URL}/api/production-sets/${setId}/render`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ files }),
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      detail = ((await res.json()) as { detail?: string }).detail ?? detail;
    } catch {
      // keep status text
    }
    throw new ApiError(res.status, detail);
  }
  return URL.createObjectURL(await res.blob());
}

// ------------------------------------------------------------- click maps

export interface MapBomInfo {
  component_id: number | null;
  component_name: string | null;
  lcsc: string;
  value: string;
  footprint: string;
  mpn: string;
  dnp: boolean;
}

export interface MapSymbol {
  ref: string;
  value: string;
  lib_id?: string;
  at: number[];
  bbox: number[]; // [x1,y1,x2,y2] mm in page/board coords
  side?: string;
  bom?: MapBomInfo;
}

export interface MapSubsheet {
  name: string;
  file: string;
  at: number[];
  size: number[];
  target_svg: string;
}

export interface MapSheet {
  size: number[]; // page [w,h] mm
  symbols: MapSymbol[];
  subsheets: MapSubsheet[];
}

export interface BoardMap {
  pcb: {
    origin: number[];
    size: number[];
    footprints: MapSymbol[];
  } | null;
  sheets: Record<string, MapSheet>;
}

export function getBoardMap(
  snapshotId: number,
  board: string,
  signal?: AbortSignal,
): Promise<BoardMap> {
  return request(`/api/snapshots/${snapshotId}/boards/${encodeURIComponent(board)}/map`, {
    signal,
  });
}

// ----------------------------------------------------- JLC private stock

export interface JlcStockRow {
  id: number;
  lcsc: string;
  description: string;
  mpn: string;
  manufacturer: string;
  package: string;
  qty: number;
  unit_price_usd: number | null;
  /** qty × unit price, converted to the response currency. */
  value: number | null;
  component_id: number | null;
  component_name: string | null;
}

export interface JlcStock {
  available: boolean;
  items: JlcStockRow[];
  currency: string;
  totals: {
    parts: number;
    quantity: number;
    value: number;
    value_usd: number;
    unvalued_parts: number;
  };
  last_sync: string | null;
}

export function getJlcStock(currency?: string, signal?: AbortSignal): Promise<JlcStock> {
  const qs = currency ? `?currency=${encodeURIComponent(currency)}` : "";
  return request(`/api/jlc/stock${qs}`, { signal });
}

export function syncJlcStock(): Promise<{
  items: number;
  valued: number;
  synced_at: string;
  /** JLC's per-part movement ledger, fetched with the balance. */
  ledger?: JlcLedgerSync | { error: string };
}> {
  return request("/api/jlc/stock/sync", { method: "POST" });
}

export interface JlcLedgerSync {
  parts: number;
  rows_added: number;
  replays_to_balance: number;
  does_not_replay: string[];
  synced_at: string;
}

/** One movement in JLCPCB's OWN ledger for a consigned part. */
export interface JlcLedgerRow {
  changed_at: string;
  change_qty: number;
  qty_before: number;
  qty_after: number;
  paid_usd: number;
  business_code: string;
  business_type: number;
  /** JLC cancelled this movement — it states a quantity but nothing moved. */
  void: boolean;
  remark: string;
}

export interface JlcPartLedger {
  lcsc: string;
  mpn: string;
  rows: JlcLedgerRow[];
  balance: number;
}

/** A movement JLC recorded that the platform has no event for. */
export interface JlcUnexplainedRow {
  lcsc: string;
  mpn: string;
  changed_at: string;
  change_qty: number;
  qty_after: number;
  business_code: string;
  kind: "smt_order" | "parts_order" | "warehouse" | "other";
  paid_usd: number;
  remark: string;
}

/** A purchase WE booked that JLC's ledger never received — a cancelled lot. */
export interface JlcUnconfirmedLine {
  lcsc: string;
  parts_order: string;
  line_ids: number[];
  booked_qty: number;
  ledger_receipt_qty: number;
  missing_qty: number;
  usd: number;
}

export interface JlcLedgerBookable {
  change_key_id: number;
  lcsc: string;
  mpn: string;
  qty: number;
  date: string;
  business_code: string;
  remark: string;
}

export interface JlcLedgerReport {
  jlc_rows_we_cannot_explain: JlcUnexplainedRow[];
  our_lines_jlc_never_received: JlcUnconfirmedLine[];
  /** parts we listed for resale on JLC, by listing; not a disagreement */
  listed_for_resale: { lcsc: string; mpn: string; business_code: string; listed_at: string; qty: number }[];
  bookable: JlcLedgerBookable[];
  totals: {
    listed_for_resale_parts: number;
    listed_for_resale_qty: number;
    parts: number;
    ledger_rows: number;
    unexplained_rows: number;
    netted_out_rows: number;
    unconfirmed_lines: number;
    unconfirmed_qty: number;
  };
}

export function getJlcLedgerReport(signal?: AbortSignal): Promise<JlcLedgerReport> {
  return request("/api/jlc/stock/ledger", { signal });
}

/** Copy new rows of JLC's own ledger. It needs the browser session and moves no
 *  stock. `only` is a list of LCSC codes; empty means every library part. */
export function syncJlcLedger(only: string[] = []): Promise<JlcLedgerSync> {
  const qs = only.length ? `?only=${encodeURIComponent(only.join(","))}` : "";
  return request(`/api/jlc/stock/ledger/sync${qs}`, { method: "POST" });
}

/** JLC's untouched payload for one stock item. */
export function getJlcStockItemRaw(itemId: number, signal?: AbortSignal): Promise<unknown> {
  return request(`/api/jlc/stock/item/${itemId}/raw`, { signal });
}

export function getJlcPartLedger(lcsc: string, signal?: AbortSignal): Promise<JlcPartLedger> {
  return request(`/api/jlc/stock/ledger/${encodeURIComponent(lcsc)}`, { signal });
}

/** Write chosen ledger movements as uncharged draws. Dry run unless told. */
export function bookJlcLedgerRows(
  ids: number[],
  dryRun = true,
  companyId: number | null = null,
): Promise<{
  dry_run: boolean;
  written: (JlcLedgerBookable & { unit_cost_usd: number; usd: number })[];
  refused: (JlcLedgerBookable & { why: string })[];
  totals: { rows: number; qty: number; usd: number };
  batch_id?: number;
}> {
  const p = new URLSearchParams({ dry_run: String(dryRun) });
  if (ids.length) p.set("change_key_ids", ids.join(","));
  // Whose stock the picks came from (decision 0064): JLC keeps one shelf.
  if (companyId != null) p.set("company_id", String(companyId));
  return request(`/api/jlc/stock/ledger/book?${p.toString()}`, { method: "POST" });
}


// ------------------------------------------------------------- parts stock
// The same parts measured two ways: what JLC physically HOLDS at market price,
// and what the cost pool says was PAID for the unconsumed remainder. The gap
// between them is the point — see `run_actuals.parts_stock`.

export interface PartsStockRow {
  key: string;
  /** the JLC stock items behind this row; two LCSC codes are two items */
  jlc_item_ids?: number[];
  component_id: number | null;
  component_name: string | null;
  mpn: string;
  lcsc: string;
  description: string;
  /** money side: pool quantities. A row adds up:
   *  bought + added + made + corrected − drawn − lost − external = remaining_qty */
  bought: number;
  /** pieces a count found, and opening balances */
  added: number;
  /** the output of a transformation (decision 0058) */
  made: number;
  /** `correction` adjustments, signed: pieces moved from or to another part */
  corrected: number;
  drawn: number;
  /** written off — genuine attrition, and a defect signal */
  lost: number;
  /** consumed by ANOTHER project's assembly order. Not a loss, so it is kept off
   *  `lost`: counting the two together reported 1,094 written-off pieces when
   *  the real attrition was zero. */
  external: number;
  remaining_qty: number;
  /** what the pool said we had at the MOMENT JLC counted — `delta_qty` compares
   *  this against `held_qty`, because comparing today's pool against a snapshot
   *  measures elapsed time rather than disagreement */
  remaining_at_sync_qty: number;
  /** what the office organizers hold today (decision 0104) */
  house_qty: number;
  house_boxes: { code: string; qty: number }[];
  /** the pool at JLC's count, less what the boxes held then: what `delta_qty`
   *  compares with JLC's count */
  expected_at_jlc_qty: number;
  paid_unit_usd: number | null;
  paid_value_usd: number;
  /** physical side: JLC consignment */
  held_qty: number;
  /** of held_qty, the pieces listed for resale on JLC ("Sell this Part"); still ours */
  listed_for_sale_qty: number;
  market_unit_usd: number | null;
  market_value_usd: number | null;
  /** the pool remainder priced at today's market — like-for-like with paid_value_usd */
  remaining_at_market_usd: number | null;
  delta_qty: number | null;
  delta_value_usd: number | null;
  /** both = measured twice; pool_only = paid for, JLC doesn't hold it;
   *  jlc_only = JLC holds it and we have NO purchase — a missing invoice */
  state: "both" | "pool_only" | "jlc_only";
  unknown_rate: boolean;
  /** Where the part is used, from each project's latest READY snapshot — one
   *  entry per project AND board, since a component appears on several boards of
   *  one project under different reference designators. */
  projects: PartUsage[];
  project_count: number;
  /** Summed over the boards that use it: what ONE device of everything costs. */
  qty_per_device: number;
  /** How many devices the stock on hand covers — JLC's count for a consigned
   *  part, our own remainder for one JLC never sees. NULL when nothing uses it. */
  devices_coverable: number | null;
}

export interface PartUsage {
  project_id: number;
  project_name: string;
  board: string;
  refs: string;
  qty_per_device: number;
}

export interface PartsStock {
  parts: PartsStockRow[];
  totals: {
    parts: number;
    spent_usd: number | null;
    /** every draw's value; `drawn_by_usd` says who carries it */
    drawn_usd: number | null;
    drawn_by_usd: {
      batch: number | null;
      /** inputs of a transformation: the value is in the prepared part's lot */
      into_prepared: number | null;
      /** sent to the other company by an in-house transfer */
      transferred_out: number | null;
      /** used for R&D: a cost of no batch */
      research: number | null;
      /** left stock, and no batch is charged yet */
      uncharged: number | null;
    };
    adjusted_usd: number | null;
    remaining_at_cost_usd: number | null;
    comparable_cost_usd: number | null;
    comparable_market_usd: number | null;
    jlc_held_value_usd: number | null;
    jlc_held_qty: number;
    over_pool_parts: number;
    missing_invoice_parts: number;
    missing_invoice_value_usd: number | null;
    pool_only_parts: number;
    unvalued_parts: number;
    /** the date every quantity comparison is made AS OF, in JLC's calendar */
    compared_as_of: string | null;
    /** stock events recorded after the snapshot — the count is that far behind */
    events_since_sync: number;
  };
  last_sync: string | null;
}

export function getPartsStock(signal?: AbortSignal): Promise<PartsStock> {
  return request("/api/parts-stock", { signal });
}

/** One event in a part's stock ledger — a purchase, a run draw, or an adjustment. */
export interface PartLedgerEvent {
  date: string;
  kind: "buy" | "use" | "adj";
  ref: string;
  detail: string;
  qty_delta: number | null;
  unit_usd: number | null;
  value_delta_usd: number | null;
  balance_after: number | null;
  avg_usd_after: number | null;
  run_id: number | null;
  document_id: number | null;
  short: boolean;
}

export interface PartLedger {
  component_id: number | null;
  mpn: string;
  lcsc: string;
  events: PartLedgerEvent[];
  balance: number | null;
  value_usd: number | null;
  avg_usd: number | null;
  first_short: string | null;
}

/** Full event timeline for one part — stock over time, verifiable at any date. */
export function getPartsLedger(
  q: { component_id?: number | null; mpn?: string; lcsc?: string },
  signal?: AbortSignal,
): Promise<PartLedger> {
  const p = new URLSearchParams();
  if (q.component_id != null) p.set("component_id", String(q.component_id));
  if (q.mpn) p.set("mpn", q.mpn);
  if (q.lcsc) p.set("lcsc", q.lcsc);
  return request(`/api/parts-ledger?${p.toString()}`, { signal });
}

// ------------------------------------------------- JLC import decision queue
// One row per JLC ASSEMBLY ORDER, which is the unit that maps to a production
// run — never per invoice. A single JLC batch bills several assembly orders for
// different boards, so a per-document link cannot express the relationship.
export interface JlcQueueCandidate {
  run_id: number;
  run_label: string;
  run_qty: number | null;
  panel_factor: number;
  agree: number;
  voted: number;
  share: number;
  mean_frac: number | null;
  implied_devices: number;
  qty_matches: boolean;
  qty_delta: number | null;
  date_gap_days: number | null;
}

export interface JlcQueuePerDevice {
  lcsc: string;
  mpn: string;
  qty: number;
  money: number;
  /** null when no device count is known — then `qty` is the raw total. */
  per_device: number | null;
}

export interface JlcQueueOrder {
  smt_order_code: string;
  batch_num: string;
  invoice_no: string;
  invoice_date: string;
  board_codes: string[];
  /** What the INVOICE bills — PANELS when the order was panelised, never
   *  devices. Never multiply this by `panel_factor` and call the answer
   *  `implied_devices`: that is not where the backend gets it from. */
  jlc_number: number | null;
  /** Boards JLC ASSEMBLED (`allPatchNum`), in panels when panelised — what
   *  `implied_devices` is computed from. It equals the billed `jlc_number` on
   *  every order checked (46 of 46, 2026-09-24). */
  panels_assembled: number | null;
  /** Boards JLC FABRICATED for the order (`pasteNumber`). Larger than
   *  `panels_assembled` when only part of them was populated. */
  panels_fabricated: number | null;
  /** `allPatchNum`, or `pasteNumber` on a count cached before 2026-09-24 that
   *  the next sync has not re-read yet. */
  panels_source: string;
  panel_factor: number | null;
  /** Where `panel_factor` came from: JLC's own panelisation, our BOM vote, or
   *  a person's decision. "derived from the BOM" is true for ONE of the three. */
  panel_source: string;
  implied_devices: number | null;
  money_usd: number | null;
  presale_usd: number | null;
  consumed_value_usd: number | null;
  lot_count: number | null;
  part_count: number;
  proposed_outcome: "link_run" | "external" | "needs_human";
  /** "decided" once a decision is recorded — the proposal then restates it. */
  confidence: string;
  decided: boolean;
  /** A decision that was never applied has written NOTHING — no draw, no charge.
   *  Treating it as settled is what hid 441 consigned pieces for three weeks. */
  applied: boolean;
  /** JLC's own BOM is cached, so `componentSource` (who supplied each part) is known. */
  bom_fetched: boolean;
  /** What JLC itself reported, kept when a decision overrides `panel_factor`. */
  jlc_panel_factor: number | null;
  /** Parts JLC sourced from its own stock — not itemised, so the BOM vote is a floor. */
  jlc_sourced_usd: number | null;
  proposed_run_id: number | null;
  proposed_run_label: string;
  reason: string;
  collision_note: string;
  candidates: JlcQueueCandidate[];
  per_device: JlcQueuePerDevice[];
  decision: {
    outcome: string;
    run_id: number | null;
    panel_factor: number | null;
    decided_by: string;
    note: string;
    applied_at: string | null;
  } | null;
}

export interface JlcQueue {
  orders: JlcQueueOrder[];
  counts: {
    total: number;
    pending: number;
    decided: number;
    /** Invoiced value awaiting a decision — NOT the register's `unassigned`. */
    pending_invoiced_usd: number;
    /** What booking every pending order as external would remove from run costing. */
    pending_stock_value_usd: number;
    /** Decided but never applied — nothing written, and NOT a kind of "decided". */
    stranded: number;
    stranded_stock_value_usd: number;
    /** Orders whose JLC BOM was never fetched, so who supplied each part is unknown. */
    no_bom: number;
    no_bom_invoiced_usd: number;
  };
}

export function getJlcQueue(signal?: AbortSignal): Promise<JlcQueue> {
  return request("/api/jlc/import/queue", { signal });
}

export function syncJlcImport(): Promise<{
  batches_visible: number;
  fetched: number;
  already_staged: number;
  failed: number;
  /** Batches JLC reports as cancelled — skipped, never invoiced, not an error. */
  cancelled: number;
  fee_info_fetched: number;
  /** Assembly-order BOMs cached this sync — evidence only, no money moves. */
  boms_fetched: number;
  /** Batches whose cached device count was re-read from `allPatchNum`. */
  panels_refreshed: number;
}> {
  return request("/api/jlc/import/sync", { method: "POST" });
}

export function setJlcDecision(
  smtOrderCode: string,
  body: { outcome: "link_run" | "external" | "pending"; run_id?: number | null; panel_factor?: number | null; note?: string },
): Promise<{ smt_order_code: string; outcome: string; run_id: number | null }> {
  return request(`/api/jlc/import/decision/${encodeURIComponent(smtOrderCode)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function clearJlcDecision(smtOrderCode: string): Promise<{ cleared: string }> {
  return request(`/api/jlc/import/decision/${encodeURIComponent(smtOrderCode)}`, {
    method: "DELETE",
  });
}

// ---------------------------------------------------------- JLC apply + undo
// The endpoints that MOVE MONEY. Before these existed, importing a JLC month
// meant running Python inside the api container: `import_all.py`, `draws_apply.py`,
// `fix_alloc.py`, `mark_external.py` and seven more, plus raw SQL. Every one of
// them is replaced by a call below, and — unlike the scripts — every one is
// previewable with `dry_run` and reversible through the ledger.

/** What a document import or a decision would do. Produced by the REAL write
 *  path with `dry_run=true`, so the numbers shown are the numbers a real apply
 *  produces — not a second implementation that could disagree. */
export interface JlcApplyPreview {
  dry_run: true;
  plan?: Record<string, unknown>;
  lines?: unknown[];
  result?: Record<string, unknown>;
}

export interface JlcLineReclass {
  lines_seen: number;
  /** Lines whose BUCKET changed (`allocate` or `run_id`) — money actually moved. */
  rebucketed_count: number;
  rebucketed_value_usd: number;
  /** Lines where only `exclude_reason` was filled in. No money moved. Kept
   *  separate on purpose: one combined figure would claim a move that never
   *  happened. */
  reason_only_count: number;
  changes: {
    line_id: number;
    label: string;
    external_line_id: string;
    amount_usd: number;
    from: { allocate: string; exclude_reason: string; run_id: number | null };
    to: { allocate: string; exclude_reason: string; run_id: number | null };
  }[];
}

export interface JlcDecisionApplyResult {
  smt_order_code: string;
  outcome: string;
  run_id: number | null;
  dry_run: boolean;
  lines: JlcLineReclass;
  draws?: Record<string, unknown>;
  movements?: Record<string, unknown>;
  batch_id?: number;
  reversible?: boolean;
}

/** One assembly order's share of the stock leg (`draw_stock_for_invoice`).
 *  A dry run reports `would_*`; a real import reports `draws` and
 *  `lot_bindings`; an order whose lots are not all known is `deferred`. */
export interface JlcStockOrderLeg {
  smt_order_code: string;
  status: "dry_run" | "applied" | "deferred" | "nothing_to_draw" | string;
  would_write_draws?: number;
  would_bind_lots?: number;
  already_present?: number;
  unresolved_components?: number;
  reported_bindings?: number;
  draws?: number;
  lot_bindings?: number;
  voided_forecasts?: number;
  unresolved_lots?: number;
  hint?: string;
}

/** The consigned stock an invoice's assembly orders used. Importing the
 *  document moves it out of the pool, charged to nobody until each order is
 *  linked to a batch (decision 0034). */
export interface JlcStockLeg {
  orders_written: number;
  orders_deferred: number;
  orders_without_consumption: number;
  orders: JlcStockOrderLeg[];
}

/** Import one staged assembly batch as a cost document. */
export function applyJlcDocument(
  externalId: string,
  dryRun = true,
): Promise<JlcApplyPreview & { stock?: JlcStockLeg; batch_id?: number; document_id?: number }> {
  return request(
    `/api/jlc/import/documents/${encodeURIComponent(externalId)}/apply?dry_run=${dryRun}`,
    { method: "POST" },
  );
}

/** Import one JLC parts order (POB…) — the purchase whose lines ARE the lots. */
export function applyJlcParts(
  pob: string,
  dryRun = true,
): Promise<JlcApplyPreview & { batch_id?: number; document_id?: number }> {
  return request(`/api/jlc/import/parts/${encodeURIComponent(pob)}/apply?dry_run=${dryRun}`, {
    method: "POST",
  });
}

/** Re-state an imported parts order from what JLC says today — how a lot that
 *  was awaiting delivery becomes stock once it arrives. */
export function refreshJlcParts(
  pob: string,
  dryRun = true,
): Promise<{
  status: "dry_run" | "refreshed" | "unchanged" | "refused" | "not_imported";
  document_id: number | null;
  changes?: { line_id: number; lot_ref: string; was: Record<string, unknown>; now: Record<string, unknown> }[];
  /** Draws bound to a lot whose price changed, moved with it. */
  repriced_draws?: { consumption_id: number; run_id: number | null; lcsc: string; qty: number;
    lot_unit_was: number; lot_unit_now: number; delta_usd: number }[];
  blockers?: string[];
  batch_id?: number;
}> {
  return request(`/api/jlc/import/parts/${encodeURIComponent(pob)}/refresh?dry_run=${dryRun}`, {
    method: "POST",
  });
}

/** Move the money a decision implies: link the lines to the run and write
 *  lot-bound draws, or exclude them and book the stock out to nobody. */
export function applyJlcDecision(
  smtOrderCode: string,
  dryRun = true,
): Promise<JlcDecisionApplyResult> {
  return request(
    `/api/jlc/import/decision/${encodeURIComponent(smtOrderCode)}/apply?dry_run=${dryRun}`,
    { method: "POST" },
  );
}

/** Cache JLC's OWN BOM for one assembly order — the only source of
 *  `componentSource`, i.e. who actually supplied each part. Evidence, not
 *  money: without it, parts JLC supplied itself (`shop`) get charged to the
 *  pool a second time. */
export function fetchJlcOrderBom(smtOrderCode: string): Promise<{
  smt_order_code: string;
  batch: string;
  rows: number;
  by_component_source: Record<string, number>;
  shop_parts: { lcsc: string; mpn: string; qty: number; source: string }[];
}> {
  return request(
    `/api/jlc/import/orders/${encodeURIComponent(smtOrderCode)}/fetch-bom`,
    { method: "POST" },
  );
}

/** Void draws for parts JLC supplied ITSELF (`componentSource='shop'`), so
 *  they are not paid for twice. Needs the order's BOM fetched first. */
export function voidJlcShopDraws(
  smtOrderCode: string,
  dryRun = true,
): Promise<{
  smt_order_code: string;
  status: string;
  run_id?: number;
  shop_parts?: string[];
  would_void?: { consumption_id: number; lcsc: string; mpn: string; qty: number; value_usd: number }[];
  value_usd?: number;
  batch_id?: number;
  note?: string;
}> {
  return request(
    `/api/jlc/import/decision/${encodeURIComponent(smtOrderCode)}/void-shop-draws?dry_run=${dryRun}`,
    { method: "POST" },
  );
}

// ------------------------------------------------------------- write journal

export interface WriteBatch {
  id: number;
  kind: string;
  source_ref: string;
  /** The signed-in person who ran it (decision 0050); older batches may say "user". */
  actor: string;
  user_id: number | null;
  /** Joins the batch to its rows in History → Everyone. Null before 2026-09-24. */
  request_id: string | null;
  summary: Record<string, unknown>;
  identity_before: Record<string, number | boolean> | null;
  identity_after: Record<string, number | boolean> | null;
  created_at: string | null;
  reversed_at: string | null;
  reversed_by_batch_id: number | null;
  row_count: number;
  by_op: Record<string, number>;
  reversible?: boolean;
}

export function getWriteBatches(
  opts: { kind?: string; limit?: number } = {},
  signal?: AbortSignal,
): Promise<{ batches: WriteBatch[]; total: number }> {
  const qs = new URLSearchParams();
  if (opts.kind) qs.set("kind", opts.kind);
  if (opts.limit) qs.set("limit", String(opts.limit));
  const q = qs.toString();
  return request(`/api/ledger/batches${q ? `?${q}` : ""}`, { signal });
}

export interface WriteBatchRow {
  id: number;
  table: string;
  row_id: number;
  op: string;
  before: Record<string, unknown> | null;
  after_hash: string | null;
}

/** One batch with its journalled rows and the current reversibility check. */
export function getWriteBatch(
  batchId: number,
  signal?: AbortSignal,
): Promise<WriteBatch & { rows: WriteBatchRow[]; check: { blockers: string[] } }> {
  return request(`/api/ledger/batches/${batchId}`, { signal });
}

/** Undo one batch. `dryRun` reports what it would do and every reason it might
 *  refuse. A refusal is a 409 — it names the rows edited since, or the later
 *  batch that has to be reversed first. */
export function reverseWriteBatch(
  batchId: number,
  dryRun = true,
): Promise<{
  status: "would_reverse" | "reversed" | "refused";
  batch_id: number;
  kind: string;
  source_ref: string;
  would: { delete: number; restore: number; reinsert: number };
  reverse_batch_id?: number;
  blockers: string[];
  blocking_batches: number[];
}> {
  return request(`/api/ledger/batches/${batchId}/reverse?dry_run=${dryRun}`, {
    method: "POST",
  });
}

// ------------------------------------------------------- JLC browser session
// Routed since the first day of the JLC work and never called from the browser,
// which is why "Sync from JLCPCB" could only fail into a bare error banner: the
// one thing a human must do — paste the cookies — had no control.

export interface JlcSessionState {
  /** Cookies are STORED. Says nothing about whether they still work — JLC
   *  answers 460 once the session is dead. Use `checkJlcSession` for liveness. */
  configured: boolean;
  label?: string;
  updated_at?: string | null;
  /** Last time a real JLC call succeeded on these cookies. */
  last_ok_at: string | null;
  /** When the session was first seen DEAD, and what JLC said. */
  died_at?: string | null;
  last_error?: string;
  /** Successful keep-alive touches on the current session. Evidence that a
   *  periodic touch is holding it open, rather than an assumption. */
  keepalive_count?: number;
  age_hours?: number | null;
  /** Worked, and not seen dead since. `checkJlcSession` is the authority. */
  alive?: boolean;
}

export function getJlcSession(signal?: AbortSignal): Promise<JlcSessionState> {
  return request("/api/jlc/web/session", { signal });
}

/** Send what a person copied from DevTools in a logged-in jlcpcb.com tab: a
 *  "Copy as cURL" command, a `Cookie:` header or the value of `JLCPCB_SESSION_ID`.
 *  `document.cookie` cannot help: that cookie is httpOnly and therefore invisible
 *  to page script. The server tests it against JLC and answers 409, with the stored
 *  session kept, if JLC refuses it. Stored Fernet-encrypted and never returned by
 *  any endpoint. */
export function putJlcSession(
  copied: string,
  label = "",
): Promise<JlcSessionState & { cookie_names?: string[] }> {
  return request("/api/jlc/web/session", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cookies: copied, label }),
  });
}

export function clearJlcSession(): Promise<JlcSessionState> {
  return request("/api/jlc/web/session", { method: "DELETE" });
}

/** JLC's order centre, read live through the browser session. The payloads stay
 *  close to raw (docs/jlcpcb-web-api.md §3.1, §3.4), so only the fields a list
 *  prints are named here. A dead session answers 409 with the server's sentence. */
export interface JlcWebBatch {
  batchNum?: string;
  batchCreateTime?: string | number;
  batchStatus?: string;
  payUnionSecondVO?: { totalFee?: number; orderInfoVOList?: unknown[] | null } | null;
  [key: string]: unknown;
}

export interface JlcWebPartsSubOrder {
  orderStatus?: number;
  presaleGoodsRecords?: unknown[] | null;
  [key: string]: unknown;
}

export interface JlcWebPartsOrder {
  orderBatchNo?: string;
  stockList?: JlcWebPartsSubOrder[] | null;
  buyList?: JlcWebPartsSubOrder[] | null;
  overseasShopList?: JlcWebPartsSubOrder[] | null;
  idleOrderList?: JlcWebPartsSubOrder[] | null;
  [key: string]: unknown;
}

export interface JlcWebListParams {
  page: number;
  page_size: number;
  status?: string;
  search?: string;
}

function jlcWebListQuery(p: JlcWebListParams): string {
  const qs = new URLSearchParams({ page: String(p.page), page_size: String(p.page_size) });
  if (p.status) qs.set("status", p.status);
  if (p.search) qs.set("search", p.search);
  return qs.toString();
}

export function getJlcWebOrders(
  params: JlcWebListParams,
  signal?: AbortSignal,
): Promise<{ list?: JlcWebBatch[] | null; [key: string]: unknown }> {
  return request(`/api/jlc/web/orders?${jlcWebListQuery(params)}`, { signal });
}

export function getJlcWebOrderDetail(batchNum: string, signal?: AbortSignal): Promise<unknown> {
  return request(`/api/jlc/web/orders/${encodeURIComponent(batchNum)}`, { signal });
}

export function getJlcWebOrderInvoice(batchNum: string, signal?: AbortSignal): Promise<unknown> {
  return request(`/api/jlc/web/orders/${encodeURIComponent(batchNum)}/invoice`, { signal });
}

export function getJlcWebPartsOrders(
  params: JlcWebListParams,
  signal?: AbortSignal,
): Promise<{ list?: JlcWebPartsOrder[] | null; [key: string]: unknown }> {
  return request(`/api/jlc/web/parts-orders?${jlcWebListQuery(params)}`, { signal });
}

export function getJlcWebPartsInvoice(orderBatchNo: string, signal?: AbortSignal): Promise<unknown> {
  return request(`/api/jlc/web/parts-orders/${encodeURIComponent(orderBatchNo)}/invoice`, { signal });
}

/** One document's answer from the invoice draw (decisions 0082, 0086). */
export interface JlcInvoicePdfResult {
  document_id: number;
  status: string;
  attachment_id?: number;
  filename?: string;
  proforma?: boolean;
  warnings?: string[];
  reason?: string;
  error?: string;
}

/** Draws each document's invoice from JLC's data and files the PDF with it. No
 *  dry run. A dead session stops the run with 409 and `detail.results` holds what
 *  was done before it. At most 200 documents. */
export function drawJlcInvoicePdfs(
  documentIds: number[],
  force: boolean,
): Promise<{ results: JlcInvoicePdfResult[] }> {
  return request("/api/jlc/web/invoice-pdfs", jsonBody("POST", { document_ids: documentIds, force }));
}

/** Store JLC's fee breakdown for staged batches that miss it. Evidence only. */
export function refreshJlcFees(force: boolean): Promise<{ fetched: number; skipped: number; failed: number }> {
  return request(`/api/jlc/import/fees/refresh?force=${force}`, { method: "POST" });
}

export interface JlcFeeBackfillResult {
  dry_run: boolean;
  summary: {
    documents_seen: number;
    applied: number;
    children_created: number;
    value_split_usd: number;
    by_status: Record<string, number>;
  };
  documents: { external_id: string; status: string; error?: string; would_create_children?: number }[];
}

/** Split imported batch documents into JLC's fee itemization. One batch, or every one. */
export function backfillJlcFees(externalId: string, dryRun: boolean): Promise<JlcFeeBackfillResult> {
  const qs = new URLSearchParams({ dry_run: String(dryRun) });
  if (externalId) qs.set("external_id", externalId);
  return request(`/api/jlc/import/fees/backfill?${qs.toString()}`, { method: "POST" });
}

export interface JlcToDrawsResult {
  status: "nothing_to_migrate" | "dry_run" | "migrated";
  adjustments?: number;
  adjustments_removed?: number;
  orders?: { smt_order_code: string; batch_num?: string; adjustments?: number; qty?: number; value_usd?: number }[];
  batch_id?: number;
}

/** Rewrite the pre-0034 external-project adjustments as draws charged to nobody.
 *  A 409 carries `detail.problems`: the orders that do not reproduce. */
export function jlcAdjustmentsToDraws(dryRun: boolean): Promise<JlcToDrawsResult> {
  return request(`/api/jlc/import/adjustments/to-draws?dry_run=${dryRun}`, { method: "POST" });
}

export function checkJlcSession(): Promise<{
  ok: boolean;
  expired?: boolean;
  error?: string;
}> {
  return request("/api/jlc/web/session/check", { method: "POST" });
}

/** Which additive startup DDL landed. A half-applied schema is otherwise silent,
 *  and a feature depending on a missing column fails far from the cause. */
export function getSchemaHealth(signal?: AbortSignal): Promise<{
  ok: boolean;
  statements: Record<string, string>;
  failed: Record<string, string>;
  note: string;
}> {
  return request("/api/health/schema", { signal });
}

// --------------------------------------------------------- stock adjustments
// `addRunConsumption` already covers the manual draw (RunCostsPanel's "Draw from
// pool"). Adjustments were write-only: one could be added and then never seen or
// removed, which is how five phantom rows survived.

export interface StockAdjustment {
  id: number;
  project_id: number | null;
  component_id: number | null;
  mpn: string;
  lcsc: string;
  qty_delta: number;
  unit_cost_usd: number | null;
  reason: string;
  charge_run_id: number | null;
  adjusted_at: string;
  import_ref: string;
  actor: string;
  note: string;
}

/** EVERY adjustment, including those belonging to no project — which the
 *  per-project listing cannot show, and which is exactly what a reconciliation
 *  pass writes. Five such rows once invented 6,368 units of stock and stayed
 *  invisible because nothing listed them. */
export function getAllStockAdjustments(
  reason = "",
  signal?: AbortSignal,
): Promise<{
  adjustments: StockAdjustment[];
  totals: {
    count: number;
    qty_added: number;
    qty_removed: number;
    by_reason: Record<string, number>;
    /** Positive quantity with no cost attached: stock conjured from nothing.
     *  Legitimate for a genuine opening balance, invisible to every value
     *  identity, and the signature of the defect above. */
    zero_cost_positive: number;
    /** zero-cost additions written by a count in an organizer box (decision 0104) */
    zero_cost_from_boxes: number;
  };
}> {
  const qs = reason ? `?reason=${encodeURIComponent(reason)}` : "";
  return request(`/api/stock-adjustments${qs}`, { signal });
}

export function deleteStockAdjustment(adjId: number): Promise<{ deleted: number }> {
  return request(`/api/stock-adjustments/${adjId}`, { method: "DELETE" });
}

export interface JlcStagedRow {
  id: number;
  kind: string;
  external_id: string;
  invoice_no: string;
  doc_date: string;
  total_amount: number | null;
  presale_amount: number | null;
  /** OUR lifecycle: `staged` until an apply stamps it `imported`. Left
   *  un-stamped by the 2026-07 backfill, which is why 37 rows read `staged`
   *  against 24 documents actually imported. */
  status: string;
  /** JLC's OWN status for the batch, from the order listing:
   *  `shipped` | `inProduction` | `cancelled` | `waitPay` | `waitReview`.
   *  Empty on a row synced before this was captured. */
  jlc_status: string;
  document_id: number | null;
  has_payload: boolean;
  /** The fetch SUCCEEDED and JLC returned nothing — no invoice issued for this
   *  batch yet. A failed fetch leaves `payload` NULL instead, and only that one
   *  is worth re-syncing. */
  payload_empty: boolean;
  fetched_at: string | null;
}

export function getJlcStaged(signal?: AbortSignal): Promise<JlcStagedRow[]> {
  return request("/api/jlc/import/staged", { signal });
}

// ------------------------------------------------------- JLC parts orders (lots)
// Live rather than staged: `sync` stages assembly batches only. These are the
// purchases whose lines ARE the lots every later draw binds to.

export interface JlcPartsOrder {
  pob: string;
  lots: number;
  cancelled_lots: number;
  /** Paid lots JLC is still sourcing. They import as money awaiting delivery,
   *  never as stock, until a refresh sees them completed. */
  awaiting_lots: number;
  awaiting_usd: number;
  /** Lines on the imported document still marked awaiting delivery. */
  awaiting_on_document: number;
  /** The document is behind JLC: a lot it holds as awaiting has arrived, or
   *  JLC re-settled a lot's price (refund or supplement) since the import. */
  refresh_due: boolean;
  paid_usd: number;
  document_id: number | null;
  /** A fuzzy reference match, REPORTED and never acted on: POB0202510222305546
   *  exists in this database as POB00202510222305546, and trusting exact match
   *  alone once created a second document for a purchase already recorded. */
  near_duplicate_document_id: number | null;
  near_duplicate_ref: string;
}

export function getJlcPartsOrders(signal?: AbortSignal): Promise<{
  orders: JlcPartsOrder[];
  totals: { orders: number; lots: number; imported: number; not_imported_usd: number };
}> {
  return request("/api/jlc/import/parts", { signal });
}

// ----------------------------------------------------------------- flasher
// Vocabulary (docs/flasher/design.md §13): a RELEASE is only the flash
// (firmware images at offsets); a DEPLOYMENT SCRIPT is the versioned
// config/test scenario that pins one release version + device file versions.

export interface FirmwareAssetRow {
  id: number;
  flashable?: boolean;
  /** recommended offset for this chip+kind ("" when the layout decides) */
  default_address?: string;
  /** deployment versions pinning it — the delete guard's answer */
  used_by?: number;
  filename: string;
  sha256: string;
  size_bytes: number;
  chip: string;
  kind: string;
  build_label: string;
  notes: string;
  /** the commit the image was built from, as the uploader stated it; "" = none */
  git_commit: string;
  uploaded_by: string;
  uploaded_at: string | null;
}

export interface DeploymentImageRow {
  firmware_asset_id: number;
  address: string;
  filename: string;
  kind: string;
  chip: string;
  size_bytes: number;
  sha256: string;
  build_label: string;
  git_commit: string;
}

/** The short form a version carries for a pinned set: enough to label a
 *  pill and link to the release. */
export interface FileSetRef {
  id: number;
  kind: string;
  label: string;
  fingerprint: string;
  file_count: number;
}

/** One file of a set, or one file a version pins — the same row either way.
 *  `set_id` is what the device URL names; there is no per-file version. */
export interface VersionFileRow {
  set_id: number;
  filename: string;
  kind: string;
  position: number;
  size_bytes: number;
  sha256: string;
  binary: boolean;
  blob_id: number;
  /** on a set's own listing: the newest older set of the same kind that
   *  carried this name, and whether the content is the same */
  previous?: { set_id: number; label: string; same: boolean } | null;
  /** on the entry endpoint: the text, or "" for a binary */
  content?: string;
}

/** A RELEASE: an immutable manifest of files, platform wide, identified by
 *  its fingerprint. `berryware` is what the device downloads; `artwork` is
 *  what the laser engraves (one drawing per set). Decision 0029. */
export interface FileSetRow {
  id: number;
  kind: string;
  label: string;
  fingerprint: string;
  comment: string;
  created_by: string;
  created_at: string | null;
  file_count: number;
  size_bytes: number;
  /** the manifest's names, in download order — an artwork set has one */
  filenames: string[];
  /** deployment versions pinning it — draft or published, current or not */
  used_by: number;
  /** deep form only */
  users?: FileSetUser[];
  files?: VersionFileRow[];
}

export interface FileSetUser {
  version_id: number;
  version_no: number;
  status: string;
  deployment: string;
  deployment_id: number;
  project: string;
  project_id: number;
}

/** What moved between two versions — drives the timeline and the publish diff. */
export interface VersionChanges {
  firmware: string;
  files: string;
  procedure: string;
  params: string;
  summary: string;
  changed_files?: string[];
  added_files?: string[];
  removed_files?: string[];
}

export interface ValidationResult {
  ok: boolean;
  errors: string[];
  warnings: string[];
}

/** THE revision: firmware + berryware + procedure + parameters in one row. */
export interface DeploymentVersionRow {
  id: number;
  deployment_id: number;
  version_no: number;
  status: string;
  comment: string;
  created_by: string;
  approved_by: string | null;
  transport_profile: string;
  monitor_baud: number;
  flash_config: Record<string, string> | null;
  param_set_id: number | null;
  param_defaults: Record<string, unknown> | null;
  firmware_fingerprint: string;
  /** the berryware release and the artwork drawing this version pins */
  file_set: FileSetRef | null;
  artwork_set: FileSetRef | null;
  created_at: string | null;
  image_count: number;
  file_count: number;
  /** what the pinned files are, as one word for a label: "berryware",
   *  "artwork", "mixed" or "" when nothing is pinned */
  files_kind: string;
  step_count: number;
  /** true when the procedure has an `lte_sim_pin` step — the bench shows its
   *  SIM PIN box only then. */
  needs_sim_pin: boolean;
  /** present on the deep payloads */
  images?: DeploymentImageRow[];
  files?: VersionFileRow[];
  steps?: Record<string, unknown>[];
  param_set_name?: string | null;
  changes?: VersionChanges;
}

export interface DeploymentChannelRow {
  name: string;
  deployment_version_id: number | null;
  version_no: number | null;
  status: string | null;
  updated_by: string;
  updated_at: string | null;
}

export interface DeploymentRow {
  id: number;
  name: string;
  description: string;
  chip: string;
  /** What this procedure is: "flash" | "test" | "mark". Decides which button
   *  the bench offers, so a rename cannot take the Test button away. */
  kind: string;
  /** On a TEST deployment: the DEFAULT for a NEW batch of this project. The
   *  rule itself lives on the batch and is copied onto every programming run,
   *  so changing this never re-judges devices already made. */
  active: boolean;
  /** The parameter set this deployment WORKS AGAINST — the default its next
   *  version inherits. It is not the authority for a run: each version pins its
   *  own set at creation and keeps it, so changing this never rewrites what a
   *  published version used. `-1` on a PATCH clears it; omitting it leaves it. */
  param_set_id: number | null;
  param_set_name: string | null;
  project_id: number;
  current_version_id: number | null;
  created_at: string | null;
  channels: DeploymentChannelRow[];
  versions: DeploymentVersionRow[];
  current?: DeploymentVersionRow;
}

export interface DeploymentVersionDetail extends DeploymentVersionRow {
  deployment: {
    id: number; name: string; chip: string; project_id: number;
    /** "flash" | "test" | "mark" — what an empty files card says is missing */
    kind: string;
    /** The deployment's CURRENT default set. A published version keeps the one
     *  it was made with, so these can differ and the card says when they do. */
    param_set_id: number | null;
  };
  changes: VersionChanges;
  validation: ValidationResult;
  where_used: {
    runs: number;
    devices: number;
    batches: { id: number; label: string }[];
    channels: string[];
  };
}

export interface DiffSide<T> {
  before: T | null;
  after: T | null;
  state: "unchanged" | "changed" | "added" | "removed";
}

export interface DeploymentDiff {
  from: { id: number; version_no: number } | null;
  to: { id: number; version_no: number };
  images: (DiffSide<DeploymentImageRow> & { address: string })[];
  files: (DiffSide<VersionFileRow> & { filename: string })[];
  file_set_before?: FileSetRef | null;
  file_set_after?: FileSetRef | null;
  artwork_set_before?: FileSetRef | null;
  artwork_set_after?: FileSetRef | null;
  steps_changed: boolean;
  steps_before?: Record<string, unknown>[];
  steps_after?: Record<string, unknown>[];
  params_before?: { param_set_id: number | null; defaults: Record<string, unknown> | null };
  params_after?: { param_set_id: number | null; defaults: Record<string, unknown> | null };
  transport_before?: { profile: string; baud: number };
  transport_after?: { profile: string; baud: number };
  changes: VersionChanges;
}

/** Compose a draft. Every section left undefined is INHERITED from
 *  `from_version_id` — "bump the firmware" is a two-field request. */
export interface ComposeBody {
  from_version_id?: number | null;
  comment?: string;
  images?: { firmware_asset_id: number; address: string }[];
  /** the sets to pin; null clears, undefined inherits (on compose) or leaves alone (on patch) */
  file_set_id?: number | null;
  artwork_set_id?: number | null;
  steps?: Record<string, unknown>[];
  param_set_id?: number | null;
  param_defaults?: Record<string, unknown> | null;
  transport_profile?: string;
  monitor_baud?: number;
  flash_config?: Record<string, string> | null;
}

/** One published version that needs a key from this set. */
export interface ParamUse {
  deployment: string;
  deployment_id: number;
  version_id: number;
  version_no: number;
}

export interface ParamSetRow {
  id: number;
  name: string;
  keys: string[];
  /** key -> the PUBLISHED versions that declare it. Removing a key listed here
   *  is refused by the server, which names the versions (decision 0024). */
  used_by: Record<string, ParamUse[]>;
  /** 0 = never edited since the revision log existed, not "revision zero". */
  revision_no: number;
  updated_by: string;
  updated_at: string | null;
}

/** One recorded edit. `changed` names the keys whose VALUE moved and stops
 *  there — a rotated secret must not outlive its rotation in a log. */
export interface ParamRevisionRow {
  id: number;
  revision_no: number;
  keys_added: string[];
  keys_removed: string[];
  changed: string[];
  values_public: Record<string, string>;
  /** False for a revision recorded before the values were kept — there is
   *  nothing to restore, and the page must not offer a button that would put
   *  an empty set over every parameter in the project. */
  restorable: boolean;
  note: string;
  updated_by: string;
  created_at: string | null;
}

export interface FlasherMeta {
  ops: string[];
  transport_profiles: string[];
  firmware_kinds: string[];
  /** the only parts in production */
  chips: string[];
  /** recommended flash offset per chip -> kind, from the partition maps */
  default_offsets: Record<string, Record<string, string>>;
  /** the functional-check vocabulary a step may claim with `check` */
  checks: { name: string; label: string; category: string; position: number }[];
  check_categories: string[];
  /** The transport profiles in full — baud, reset style, monitor signals. The
   *  bench keeps NO copy of these: a setting that decides what happens to a
   *  device lives on the platform, and a step's `baud` overrides the profile
   *  (decision 2026-09-17). */
  transports: Record<string, {
    label: string;
    before: "default_reset" | "usb_reset";
    flash_baud: number;
    monitor_signals: { dataTerminalReady: boolean; requestToSend: boolean } | null;
    reenumerates_on_reset: boolean;
  }>;
  /** Bauds a step may name. Anything else corrupts the transfer after the erase. */
  flash_bauds: number[];
  /** What a marking template says where the serial goes, when a step names
   *  nothing. */
  mark_placeholders: string[];
  /** The bounds the engine enforces on anything that goes ON a part. */
  serial_len: { min: number; max: number };
}

/** One named functionality, proven or disproven by one run. Derived from the
 *  run's own steps and results — see `services/flasher/checks.py`. */
export interface RunCheckRow {
  name: string;
  label: string;
  category: string;
  status: string; // pass | fail | unknown
  detail: string;
  value: Record<string, unknown> | null;
  position: number;
  /** device grid only: which run decided this, and how the attempts went */
  run_id?: number;
  at?: string | null;
  attempts?: Record<string, number>;
}

export interface DeviceListRow {
  id: number;
  mac: string;
  serial: string;
  chip: string;
  tasmota_id: string;
  imei: string;
  iccid: string;
  imsi: string;
  modem_model: string;
  project: { id: number; name: string };
  batch: { id: number; label: string } | null;
  /** Decision 0003: in_stock / shipped / returned / disposed, or "" for a device no batch has claimed. */
  state: string;
  last_status: string;
  runs: number;
  /** newest outcome per check name, tallied */
  checks: { pass: number; fail: number; unknown: number };
  first_seen: string | null;
  last_seen: string | null;
  notes: string;
}

export interface ProgrammingRunSummary {
  id: number;
  status: string;
  operator: string;
  station: string;
  attempt_no: number;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  draft_run?: boolean;
  production_run: { id: number; label: string } | null;
  deployment: {
    version_id: number;
    name: string;
    deployment_id: number;
    version_no: number;
    status: string;
  } | null;
}

export interface DeviceConfigRow {
  key: string;
  value: string;
  is_secret: boolean;
  current: boolean;
  set_by_run_id: number | null;
  set_at: string | null;
}

export interface DeviceRunBrief {
  id: number;
  status: string;
  /** flash | test | mark | erase */
  act: string;
  attempt_no: number;
  deployment: string | null;
  at: string | null;
}

export interface DeviceDetailPayload extends Omit<DeviceListRow, "batch" | "runs" | "checks"> {
  modem_fw: string;
  /** THE identity rows to draw, in order, label included. The page renders
   *  what it is given and hardcodes no field names: which rows exist depends on
   *  the PRODUCT (a Dongle_V2 has no modem), and the server decides from the
   *  project's procedures and its devices. */
  identity: { key: string; label: string; value: string }[];
  /** ONLY the values the last run to configure the device wrote. */
  configs: DeviceConfigRow[];
  config_run_id: number | null;
  /** how many earlier values exist and are not in `configs` */
  config_superseded: number;
  checks: RunCheckRow[];
  /** which run the grid above came from — the newest one, whatever its status */
  checks_run: {
    id: number;
    status: string;
    /** what that run WAS: flash (the config procedure) | test */
    act: string;
    attempt_no: number;
    started_at: string | null;
  } | null;
  /** Is this device programmed: the newest config run passed, an ACTIVE test
   *  passed after it, and nothing erased it since. Marking is never part of
   *  the answer. `reason` is a sentence, already written for the reader. */
  verdict: {
    programmed: boolean;
    requires_test: boolean;
    reason: string;
    config_run: DeviceRunBrief | null;
    test_run: DeviceRunBrief | null;
    erased_after: DeviceRunBrief | null;
  };
  /** What the MQTT broker says about this device RIGHT NOW — a different axis
   *  from `checks`, which is history the bench proved and cannot change.
   *  `null` means the broker has never been heard to mention this device: it
   *  may never have been deployed, or the monitor may be off. That is NOT the
   *  same as `online: false`, which is the broker saying the device is gone. */
  presence: DevicePresence | null;
  runs: ProgrammingRunSummary[];
}

/** One device as the fleet MQTT broker sees it. Every field is a cache of the
 *  newest message on that device's topic — see api/app/services/mqtt_monitor.py. */
export interface DevicePresence {
  topic: string;
  /** true = Online, false = Offline, null = an LWT we could not read. */
  online: boolean | null;
  lwt: string;
  /** The newest LIVE message from the device. A retained message the broker
   *  replays on reconnect does not move it, so null means no live message is
   *  on record (decision 0056). */
  last_seen_at: string | null;
  last_online_at: string | null;
  last_offline_at: string | null;
  first_seen_at: string | null;
  temperature_c: number | null;
  temperature_at: string | null;
  wifi_ping_ms: number | null;
  inverter: string;
  inverter_sn: string;
  dongle_version: string;
  persist: Record<string, unknown> | null;
  persist_at: string | null;
  updated_at: string | null;
  /** The MAC the topic encodes, when it encodes one ("" for the 6-hex V2-era
   *  topics, which carry only the last three bytes). Shown so a mismatch
   *  against the programmed MAC is visible rather than silent. */
  mac_from_topic: string;
  /** The MAC the DEVICE ITSELF reported (stat/<id>/STATUS5 -> StatusNET.Mac).
   *  Stronger evidence than the topic, and empty until something asks a device
   *  for its status — the platform never asks. */
  reported_mac: string;
  /** Where in the payload it was found, e.g. "StatusNET.Mac". */
  reported_mac_field: string;
  reported_mac_at: string | null;
  /** True when this topic is the name the unit was PROGRAMMED with. */
  current_name: boolean;
  /** The unit's other topics. A bench reflash renames a device and the broker
   *  keeps the old name, so one unit can own several (decision 0056). The
   *  fields above describe the main one: online first, then the newest. */
  other_topics: DevicePresenceTopic[];
}

export interface DevicePresenceTopic {
  topic: string;
  online: boolean | null;
  last_seen_at: string | null;
  last_online_at: string | null;
  current_name: boolean;
}

/** A device of one project, with the broker's view attached. */
export interface ProjectDeviceRow {
  id: number;
  tasmota_id: string;
  mac: string;
  serial: string;
  state: string;
  /** WHAT the device is, beside WHERE `state` says it is: ok | faulty |
   *  prototype | unidentified. Only `ok` may ship. */
  condition: string;
  last_status: string;
  production_run_id: number | null;
  /** {status: count} over every programming attempt on this device. */
  attempts: Record<string, number>;
  presence: {
    online: boolean | null;
    last_seen_at: string | null;
    last_online_at: string | null;
    temperature_c: number | null;
    wifi_ping_ms: number | null;
    inverter: string;
    inverter_sn: string;
    dongle_version: string;
  } | null;
}

export interface ProjectDevicesPayload {
  items: ProjectDeviceRow[];
  /** Counted over the WHOLE project, never over the filtered page. */
  summary: { total: number; online: number; offline: number; unknown: number };
  truncated: boolean;
}

/** With `runId` this is the BATCH's device list, and `summary` is scoped to it.
 *  A batch's devices are found by `DeviceUnit.production_run_id`, never by
 *  `programming_runs.production_run_id` — the run holds a copy of the same
 *  choice, and the copy is NULL on 6,139 of 6,443 rows. */
export function getProjectDevices(
  projectId: number,
  opts: { state?: string; condition?: string; runId?: number; presence?: string; q?: string; limit?: number } = {},
  signal?: AbortSignal,
): Promise<ProjectDevicesPayload> {
  const qs = new URLSearchParams();
  if (opts.state) qs.set("state", opts.state);
  if (opts.condition) qs.set("condition", opts.condition);
  if (opts.runId != null) qs.set("run_id", String(opts.runId));
  if (opts.presence) qs.set("presence", opts.presence);
  if (opts.q) qs.set("q", opts.q);
  if (opts.limit) qs.set("limit", String(opts.limit));
  const tail = qs.toString();
  return request(`/api/projects/${projectId}/devices${tail ? `?${tail}` : ""}`, { signal });
}

// ------------------------------------------------------------------ MQTT
// ADMIN ONLY. Every route below answers 403 to a non-admin. The broker
// password is never returned by the API — `password_set` is all there is, and
// an omitted `password` on save keeps the stored one (send "" to clear it).

export interface MqttConfigPayload {
  enabled: boolean;
  host: string;
  port: number;
  tls: boolean;
  username: string;
  password_set: boolean;
  flush_s: number;
  keepalive_s: number;
  client_id: string;
  updated_by: string;
  updated_at: string | null;
}

export interface MqttStatusPayload {
  monitor: {
    enabled: boolean;
    connected: boolean;
    host: string;
    started_at: string | null;
    connected_at: string | null;
    last_message_at: string | null;
    last_flush_at: string | null;
    messages: number;
    flushed: number;
    errors: number;
    last_error: string;
    subscriptions: string[];
  };
  configured: MqttConfigPayload;
  topics: number;
  online: number;
  offline: number;
  unlinked: number;
  /** Devices whose programmed MAC disagrees with the broker's. Never repaired
   *  automatically — a disagreement needs a person. */
  mac_mismatches: number;
}

export interface MacMismatchRow {
  device_id: number;
  topic: string;
  programmed_mac: string;
  broker_mac: string;
  /** "device_report" (the device answered a status query) or "mqtt_topic". */
  source: string;
  reported_mac_field: string;
  online: boolean | null;
  last_seen_at: string | null;
}

export function getMacMismatches(signal?: AbortSignal): Promise<{ items: MacMismatchRow[] }> {
  return request("/api/mqtt/mac-mismatches", { signal });
}

export interface MqttUnlinkedRow {
  topic: string;
  online: boolean | null;
  last_seen_at: string | null;
  first_seen_at: string | null;
  inverter: string;
  inverter_sn: string;
  dongle_version: string;
  mac_from_topic: string;
  hw_model: string;
  reported_mac: string;
  /** Every link rule that matched. A row that has candidates and is still
   *  unlinked is a conflict: its rules name different units. */
  candidates: { rule: string; device_id: number }[];
}

export function getMqttStatus(signal?: AbortSignal): Promise<MqttStatusPayload> {
  return request("/api/mqtt/status", { signal });
}

/** Omit `password` to keep the stored one; pass "" to clear it. */
export function saveMqttConfig(
  body: Partial<Omit<MqttConfigPayload, "password_set" | "updated_by" | "updated_at">> & {
    password?: string;
  },
): Promise<MqttConfigPayload & { restart_required: boolean; running: boolean }> {
  return request("/api/mqtt/config", {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function getMqttUnlinked(signal?: AbortSignal): Promise<{ items: MqttUnlinkedRow[] }> {
  return request("/api/mqtt/unlinked", { signal });
}

/** Re-link presence rows AND fill missing device MACs. Never overwrites one. */
export function linkMqttDevices(): Promise<{ linked: number; macs_filled: number }> {
  return request("/api/mqtt/link", { method: "POST" });
}

export interface ProgrammingStepRow {
  idx: number;
  op: string;
  label: string;
  status: string;
  started_at: string | null;
  duration_ms: number | null;
  error: string | null;
  response: unknown;
  /** the functionality this step claims, if any */
  check?: string;
}

export interface ProgrammingRunDetail extends ProgrammingRunSummary {
  device: { id: number; mac: string; serial: string; tasmota_id: string } | null;
  mac_read: string;
  chip_read: string;
  firmware_fingerprint: string;
  files_fingerprint: string;
  release_override_reason: string;
  results: Record<string, unknown> | null;
  params_snapshot: Record<string, unknown> | null;
  client_info: Record<string, unknown> | null;
  checks: RunCheckRow[];
  steps: ProgrammingStepRow[];
}

export interface ProgrammingLogRow {
  seq: number;
  ts: string | null;
  device_ts: string;
  dir: string;
  text: string;
}

const JSON_HEADERS = { "Content-Type": "application/json" };

export function listFirmware(projectId: number, signal?: AbortSignal): Promise<FirmwareAssetRow[]> {
  return request(`/api/flasher/projects/${projectId}/firmware`, { signal });
}

export function uploadFirmware(
  projectId: number,
  file: File,
  meta: { kind: string; chip?: string; build_label?: string; notes?: string; git_commit?: string },
): Promise<FirmwareAssetRow & { existing: boolean; chip_detected: string }> {
  const form = new FormData();
  form.append("file", file);
  form.append("kind", meta.kind);
  if (meta.chip) form.append("chip", meta.chip);
  if (meta.build_label) form.append("build_label", meta.build_label);
  if (meta.notes) form.append("notes", meta.notes);
  if (meta.git_commit) form.append("git_commit", meta.git_commit);
  return request(`/api/flasher/projects/${projectId}/firmware`, { method: "POST", body: form });
}

export function firmwareBinPath(assetId: number): string {
  return `${API_URL}/api/flasher/firmware/${assetId}/bin`;
}

export function listDeployments(projectId: number, signal?: AbortSignal): Promise<DeploymentRow[]> {
  return request(`/api/flasher/projects/${projectId}/deployments`, { signal });
}

export function createDeployment(
  projectId: number,
  body: { name: string; description?: string; chip?: string; param_set_id?: number },
): Promise<{ id: number }> {
  return request(`/api/flasher/projects/${projectId}/deployments`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function updateDeployment(
  id: number,
  body: {
    name: string; description?: string; chip?: string; kind?: string;
    active?: boolean; param_set_id?: number;
  },
): Promise<DeploymentRow> {
  return request(`/api/flasher/deployments/${id}`, {
    method: "PATCH",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

/** Delete a deployment. The API refuses while any programming run records it,
 *  so history can never be orphaned by a cleanup. */
export function deleteDeployment(
  id: number,
): Promise<{ ok: boolean; deleted_versions: number }> {
  return request(`/api/flasher/deployments/${id}`, { method: "DELETE" });
}

export function composeVersion(
  deploymentId: number,
  body: ComposeBody,
): Promise<DeploymentVersionRow & { validation: ValidationResult }> {
  return request(`/api/flasher/deployments/${deploymentId}/versions`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function getDeploymentVersion(
  versionId: number,
  signal?: AbortSignal,
): Promise<DeploymentVersionDetail> {
  return request(`/api/flasher/deployment-versions/${versionId}`, { signal });
}

export function patchDeploymentVersion(
  versionId: number,
  body: Omit<ComposeBody, "from_version_id" | "latest_files">,
): Promise<DeploymentVersionRow & { validation: ValidationResult }> {
  return request(`/api/flasher/deployment-versions/${versionId}`, {
    method: "PATCH",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function getDeploymentDiff(
  versionId: number,
  against?: number,
  signal?: AbortSignal,
): Promise<DeploymentDiff> {
  const qs = against ? `?against=${against}` : "";
  return request(`/api/flasher/deployment-versions/${versionId}/diff${qs}`, { signal });
}

export function publishDeploymentVersion(
  versionId: number,
  approvedBy = "",
): Promise<DeploymentVersionRow> {
  return request(`/api/flasher/deployment-versions/${versionId}/publish`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ approved_by: approvedBy }),
  });
}

/** Delete a DRAFT nothing has used, so discarding one leaves no trace. Refused
 *  for a published version, and for a draft any programming run records —
 *  `rejectDeploymentVersion` keeps that one as history instead. */
export function deleteDeploymentVersion(versionId: number): Promise<{ ok: boolean }> {
  return request(`/api/flasher/deployment-versions/${versionId}`, { method: "DELETE" });
}

export function rejectDeploymentVersion(versionId: number): Promise<{ ok: boolean }> {
  return request(`/api/flasher/deployment-versions/${versionId}/reject`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({}),
  });
}

export function setDeploymentChannel(
  deploymentId: number,
  name: string,
  versionId: number | null,
  updatedBy = "",
): Promise<{ ok: boolean }> {
  return request(`/api/flasher/deployments/${deploymentId}/channels/${encodeURIComponent(name)}`, {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify({ deployment_version_id: versionId, updated_by: updatedBy }),
  });
}

/** Every set on the platform, newest first — optionally one kind. */
export function listFileSets(kind?: string, signal?: AbortSignal): Promise<FileSetRow[]> {
  return request(`/api/flasher/file-sets${kind ? `?kind=${encodeURIComponent(kind)}` : ""}`, { signal });
}

export function getFileSet(setId: number, signal?: AbortSignal): Promise<FileSetRow> {
  return request(`/api/flasher/file-sets/${setId}`, { signal });
}

/** One file's text, for a preview or the LightBurn thumbnail. */
export function getFileSetEntry(
  setId: number,
  filename: string,
  signal?: AbortSignal,
): Promise<VersionFileRow & { content: string }> {
  return request(`/api/flasher/file-sets/${setId}/entries/${encodeURIComponent(filename)}`, { signal });
}

/** The bytes of one file of a set — what the device downloads and what the
 *  bench fetches to mark. Unauthenticated on purpose (the device sends no
 *  headers), so it needs no credentials to link to. */
export function fileSetFilePath(setId: number, filename: string): string {
  return `${API_URL}/api/flasher/files/${setId}/${encodeURIComponent(filename)}`;
}

/** Rename or annotate. The manifest is the identity and never changes — a
 *  different set of files is a different set (derive one). */
export function patchFileSet(
  setId: number,
  body: { label?: string; comment?: string },
): Promise<FileSetRow> {
  return request(`/api/flasher/file-sets/${setId}`, {
    method: "PATCH",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function deleteFileSet(setId: number): Promise<{ ok: boolean; blobs_pruned: number }> {
  return request(`/api/flasher/file-sets/${setId}`, { method: "DELETE" });
}

export interface ImportedFile {
  filename: string;
  size_bytes: number;
  sha256: string;
  /** whether the bytes were new to the platform */
  state: "new" | "existing";
}

export interface FileSetImportResult {
  set: FileSetRow;
  /** false when the exact manifest already existed and was reused */
  created: boolean;
  files: ImportedFile[];
  changes: { replaced?: string[]; added?: string[]; removed?: string[]; borrowed?: string[] };
}

/** A whole folder or one file, the same path: unchanged bytes are reused
 *  and the manifest becomes a set — or finds the one that already exists.
 *  `kind: "artwork"` is what the marking step's upload asks for; the server
 *  refuses anything that is not a LightBurn file. */
export function importFileSet(
  files: File[],
  meta: { label?: string; comment?: string; kind?: string } = {},
): Promise<FileSetImportResult> {
  const form = new FormData();
  for (const f of files) form.append("files", f);
  if (meta.label) form.append("label", meta.label);
  if (meta.comment) form.append("comment", meta.comment);
  if (meta.kind) form.append("kind", meta.kind);
  return request(`/api/flasher/file-sets/import`, { method: "POST", body: form });
}

/** A new set from an existing one: swap or add files by upload, borrow files
 *  from any other set, leave some out. The base is untouched. */
export function deriveFileSet(
  setId: number,
  body: {
    files?: File[];
    remove?: string[];
    take?: { set_id: number; filename: string }[];
    label?: string;
    comment?: string;
  },
): Promise<FileSetImportResult> {
  const form = new FormData();
  for (const f of body.files ?? []) form.append("files", f);
  form.append("remove", JSON.stringify(body.remove ?? []));
  form.append("take", JSON.stringify(body.take ?? []));
  if (body.label) form.append("label", body.label);
  if (body.comment) form.append("comment", body.comment);
  return request(`/api/flasher/file-sets/${setId}/derive`, { method: "POST", body: form });
}

export function patchFirmware(
  assetId: number,
  body: { chip?: string; kind?: string; build_label?: string; notes?: string; git_commit?: string },
): Promise<FirmwareAssetRow> {
  return request(`/api/flasher/firmware/${assetId}`, {
    method: "PATCH",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function deleteFirmware(assetId: number): Promise<{ ok: boolean }> {
  return request(`/api/flasher/firmware/${assetId}`, { method: "DELETE" });
}

export interface FirmwareUsageRow {
  /** The procedure's name. The API calls a procedure a deployment. */
  deployment: string;
  version_no: number;
  version_id: number;
  status: string;
}

/** The procedure versions that pin an image: the same answer the DELETE reads. */
export function getFirmwareUsage(
  assetId: number,
  signal?: AbortSignal,
): Promise<{ versions: FirmwareUsageRow[] }> {
  return request(`/api/flasher/firmware/${assetId}/usage`, { signal });
}

export function listParamSets(projectId: number, signal?: AbortSignal): Promise<ParamSetRow[]> {
  return request(`/api/flasher/projects/${projectId}/param-sets`, { signal });
}

export function listParamRevisions(
  paramSetId: number,
  signal?: AbortSignal,
): Promise<ParamRevisionRow[]> {
  return request(`/api/flasher/param-sets/${paramSetId}/revisions`, { signal });
}

/** Put the values back to what a revision left, as a NEW revision. History is
 *  append-only: reverting r5 to r2 writes r6 and the record still says r3-r5
 *  happened and that somebody undid them. */
export function revertParamSet(
  paramSetId: number,
  revisionNo: number,
  opts: { note?: string; force?: boolean } = {},
): Promise<{ id: number; revision_no: number; reverted_to: number }> {
  return request(`/api/flasher/param-sets/${paramSetId}/revert`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({
      revision_no: revisionNo, note: opts.note ?? "", force: opts.force ?? false,
    }),
  });
}

export function putParamSet(
  projectId: number,
  name: string,
  values: Record<string, string | number>,
  updatedBy = "",
  opts: { note?: string; force?: boolean } = {},
): Promise<{ id: number; revision_no: number }> {
  return request(`/api/flasher/projects/${projectId}/param-sets/${encodeURIComponent(name)}`, {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify({
      values, updated_by: updatedBy,
      note: opts.note ?? "", force: opts.force ?? false,
    }),
  });
}

export function getParamSetValues(
  paramSetId: number,
  signal?: AbortSignal,
): Promise<{ id: number; name: string; values: Record<string, string | number> }> {
  return request(`/api/flasher/param-sets/${paramSetId}/values`, { signal });
}

export function deleteParamSet(paramSetId: number): Promise<{ ok: boolean }> {
  return request(`/api/flasher/param-sets/${paramSetId}`, { method: "DELETE" });
}

export function getFlasherMeta(signal?: AbortSignal): Promise<FlasherMeta> {
  return request("/api/flasher/meta", { signal });
}

/** The device list is the one list that pages on the SERVER — 5502 rows are
 *  1.98 MB and no rendering trick makes that arrive faster. Filtering and
 *  sorting therefore go to the server too: a client holding one page cannot
 *  honestly filter the rest. */
export interface DeviceListPage {
  items: DeviceListRow[];
  total: number;
  offset: number;
  limit: number;
  has_more: boolean;
}

export function listDevices(
  filters: {
    project_id?: number;
    production_run_id?: number;
    /** the devices a run of this procedure version touched */
    deployment_version?: number;
    status?: string;
    q?: string;
    limit?: number;
    offset?: number;
    sort?: string;
    dir?: "asc" | "desc";
    /** Per-column substring filters, `{column: text}` — sent as repeated
     *  `f=column:text` pairs and applied in SQL. */
    columns?: Record<string, string>;
  },
  signal?: AbortSignal,
): Promise<DeviceListPage> {
  const params = new URLSearchParams();
  if (filters.project_id) params.set("project_id", String(filters.project_id));
  if (filters.production_run_id) params.set("production_run_id", String(filters.production_run_id));
  if (filters.deployment_version) params.set("deployment_version", String(filters.deployment_version));
  if (filters.status) params.set("status", filters.status);
  if (filters.q) params.set("q", filters.q);
  if (filters.limit) params.set("limit", String(filters.limit));
  if (filters.offset) params.set("offset", String(filters.offset));
  if (filters.sort) params.set("sort", filters.sort);
  if (filters.dir) params.set("dir", filters.dir);
  for (const [col, text] of Object.entries(filters.columns ?? {})) {
    if (text.trim()) params.append("f", `${col}:${text.trim()}`);
  }
  const qs = params.toString();
  return request(`/api/flasher/devices${qs ? `?${qs}` : ""}`, { signal });
}

export function getDevice(
  deviceId: number,
  reveal = false,
  signal?: AbortSignal,
): Promise<DeviceDetailPayload> {
  return request(`/api/flasher/devices/${deviceId}${reveal ? "?reveal=true" : ""}`, { signal });
}

export function patchDevice(deviceId: number, notes: string): Promise<{ ok: boolean }> {
  return request(`/api/flasher/devices/${deviceId}`, {
    method: "PATCH",
    headers: JSON_HEADERS,
    body: JSON.stringify({ notes }),
  });
}

export function createProgrammingRun(body: {
  /** omit for a bench trial (allowed to run a draft version) */
  production_run_id?: number | null;
  deployment_version_id?: number | null;
  /** NO operator: the server stamps the run with the signed-in account. */
  station?: string;
  override_reason?: string;
}): Promise<{ run_id: number; deployment_version_id: number; draft_run: boolean }> {
  return request("/api/flasher/runs", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

/** Rebuild the derived checks from the runs' own steps and results. No dry run:
 *  each run's rows are deleted and written again. Both scopes are optional. */
export function recomputeChecks(scope: { projectId?: number | null; runId?: number | null }): Promise<{
  runs: number;
  checks: number;
}> {
  const qs = new URLSearchParams();
  if (scope.projectId) qs.set("project_id", String(scope.projectId));
  if (scope.runId) qs.set("run_id", String(scope.runId));
  const suffix = qs.toString();
  return request(`/api/flasher/checks/recompute${suffix ? `?${suffix}` : ""}`, { method: "POST" });
}

export function markRunAborted(runId: number): Promise<{ ok: boolean }> {
  return request(`/api/flasher/runs/${runId}/mark-aborted`, { method: "POST" });
}

export function getProgrammingRun(runId: number, signal?: AbortSignal): Promise<ProgrammingRunDetail> {
  return request(`/api/flasher/runs/${runId}`, { signal });
}

export function getProgrammingLogs(
  runId: number,
  after = 0,
  limit = 2000,
  dir?: string,
  signal?: AbortSignal,
): Promise<ProgrammingLogRow[]> {
  const params = new URLSearchParams({ after: String(after), limit: String(limit) });
  if (dir) params.set("dir", dir);
  return request(`/api/flasher/runs/${runId}/logs?${params}`, { signal });
}

/** The broker password file for every device, or one project's. */
export function mosquittoExportPath(projectId?: number | null): string {
  const qs = projectId == null ? "" : `?project_id=${projectId}`;
  return `${API_URL}/api/flasher/mosquitto${qs}`;
}

/** The file for every device of one project, under the project's name: what the
 *  Devices tab of the project page offers. */
export function projectMosquittoPath(projectId: number): string {
  return `${API_URL}/api/flasher/projects/${projectId}/mosquitto`;
}

/** A batch's programming coverage. `planned`, `missing` and `extra` compare with
 *  a typed serial list, and mean nothing when `planned` is 0. */
export interface BatchProgramming {
  planned: number;
  programmed_ok: number;
  failed_only: string[];
  extra: string[];
  missing: string[];
  /** attempts that named no device, so no device's row shows them */
  unidentified_attempts: number;
  /** the newest 200 of those */
  unidentified_runs: ProgrammingRunSummary[];
  runs: ProgrammingRunSummary[];
}

export function getBatchProgramming(productionRunId: number, signal?: AbortSignal): Promise<BatchProgramming> {
  return request(`/api/flasher/production-runs/${productionRunId}/programming`, { signal });
}

/** The same file for the units one batch built, current accounts only. */
export function batchMosquittoPath(productionRunId: number): string {
  return `${API_URL}/api/flasher/production-runs/${productionRunId}/mosquitto`;
}

/** The same file for the units of one shipment, current accounts only — what
 *  a client installs on their own broker. */
export function shipmentMosquittoPath(shipmentId: number): string {
  return `${API_URL}/api/flasher/shipments/${shipmentId}/mosquitto`;
}

/** ws:// (or wss://) address of a programming run's engine socket.
 *  Handles both API_URL shapes: an absolute origin (docker dev sets
 *  VITE_API_URL=http://localhost:8020) swaps http(s) for ws(s); a path
 *  prefix (deployed same-origin build) rides the page's own host. */
/** Download URL for the macOS profile that grants this origin serial access.
 *
 *  A plain <a href>, not a request(): the browser must fetch it itself so the
 *  file downloads, and so the API sees the bench's real Origin header — the
 *  profile is generated FOR that origin, and one written for the wrong address
 *  silently does nothing.
 */
export interface BenchRunIn {
  action: string;
  project_id: number;
  mac: string;
  chip: string;
  status: string;
  error?: string;
  station?: string;
  started_at?: string;
  log?: { dir: string; text: string }[];
  /** What the action produced — `{ marked: "D4E9F4F4DFD4" }` for a mark. */
  results?: Record<string, unknown>;
}

/** Record a bench action that ran no procedure — an erase, or a mark typed by
 *  hand — in the same history as the programming runs. Only called once a MAC
 *  is known: without one there is no device to attach it to. */
export const createBenchRun = (body: BenchRunIn) =>
  request<{ run_id: number; device_unit_id: number }>("/api/flasher/bench-runs", {
    method: "POST",
    body: JSON.stringify(body),
  });

/** The macOS profile for a Mac whose Chrome is managed. */
export const benchPolicyUrl = (): string => `${API_URL}/api/flasher/bench-policy.mobileconfig`;

/** The bench agent, as a zip the operator can expand and double-click. A
 *  plain <a href download> like the profile: the browser must fetch it itself
 *  so the API sees the bench's real Origin, which is baked into the launcher. */
export const benchAgentUrl = (): string => `${API_URL}/api/flasher/agent.zip`;

export function flasherWsUrl(runId: number): string {
  const path = `/api/flasher/ws/${runId}`;
  if (/^https?:\/\//.test(API_URL)) return API_URL.replace(/^http/, "ws") + path;
  const scheme = window.location.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${window.location.host}${API_URL}${path}`;
}

// ------------------------------------------------------------- review axis

/** Verification state of a version (see api/app/services/review.py).
 *
 * - `unreviewed` — nobody looked at this version yet.
 * - `failed`     — a machine check found a concrete violation.
 * - `partial`    — checklist items are still unanswered.
 * - `checked`    — every applicable checklist item answered. */
export type ReviewState = "unreviewed" | "failed" | "partial" | "checked";

export type ReviewActor = "machine" | "agent" | "human";

export type ReviewKind = "component" | "symbol" | "footprint";

export type LifecycleState = "in_design" | "released" | "deprecated" | "obsolete";

export interface ChecklistItemDef {
  key: string;
  text: string;
  hint?: string;
  machine?: boolean;
  /** The named variant of `key` that this subject resolved to. Part of an
   *  exception's identity, so a waiver on the NMOS rule does not excuse the
   *  PNP one. */
  variant?: string;
  /** Answered by the RECORD for a judgment item, and by computed conformance
   *  for a machine one — the card merges the two for display and the shapes
   *  must match. Add a field here whenever `_detail` starts sending one: a
   *  type that is behind is how `superseded` stayed invisible for a week. */
  answered?: {
    /** `skipped` was retired 2026-09-13 and is read-only history. */
    result: "checked" | "na" | "skipped" | "failed" | "flagged";
    note: string | null;
    actor: string;
    actor_type: ReviewActor;
    at: string | null;
    /** The severity the check carried when this was answered. A `failed` at
     *  `warning` is worth seeing and does not fail the part. Absent on rows
     *  written before 2026-09-14, read as `error`. */
    severity?: "error" | "warning" | "ignore";
    /** Why it does not apply, as a code — `waived`, `feature_absent`, … */
    reason?: string | null;
    /** Set when a standing exception is what closed this item. The row offers
     *  no second exception while it holds. */
    exception_id?: number | null;
    /** The answer this one replaced, kept so accepting a flag never erases
     *  what was flagged. A real finding (flagged/failed) outlives any number
     *  of later routine re-checks. */
    superseded?: {
      /** `skipped` was retired 2026-09-13 and is read-only history. */
      result: "checked" | "na" | "skipped" | "failed" | "flagged";
      note?: string | null;
      actor?: string;
      actor_type?: ReviewActor;
      at?: string;
      reason?: string;
    };
  };
}

export interface ReviewRecordItem {
  key: string;
  text?: string;
  /** `skipped` was retired 2026-09-13 and is read-only history. */
  result: "checked" | "na" | "skipped" | "failed" | "flagged";
  note?: string | null;
  /** The severity the check carried WHEN THIS WAS ANSWERED, stamped on the
   *  answer. Re-reading today's checklist instead would let an edit silently
   *  rewrite what a past record means — the same reason a record snapshots the
   *  list it was measured against. Absent on rows written before 2026-09-14,
   *  which are read as `error`. */
  severity?: "error" | "warning" | "ignore";
  actor: string;
  actor_type: ReviewActor;
  at: string;
}

export interface ReviewRecordRow {
  id: number;
  subject_kind: ReviewKind;
  subject_version_id: number;
  kind: "check" | "carry";
  carried_from_id: number | null;
  checklist_version_id: number | null;
  items: ReviewRecordItem[] | null;
  note: string | null;
  created_by: string;
  actor_type: ReviewActor;
  created_at: string | null;
  revoked_at: string | null;
  revoked_by: string | null;
  revoke_reason: string | null;
}

export interface ReviewStateDetail {
  state: ReviewState;
  provenance: ReviewActor | null;
  record_id: number | null;
  answered: number;
  total: number;
  skipped: number;
  failed: number;
  /** Items verified and found WRONG, deliberately not fixed (subset of failed). */
  flagged?: number;
  /** Failures of WARNING-severity checks. Worth seeing; they do not make the
   *  subject failed, which is what lets a new check ship at all. */
  warnings?: number;
  /** Judgment items a standing exception closes. They LEAVE the denominator —
   *  `total` does not include them — because an exception says the question is
   *  not about this part, never that somebody looked. Reported on its own so a
   *  part closed by exceptions never reads like a part that was judged. */
  excused?: number;
  unanswered: string[];
}

export interface ReviewDetail extends ReviewStateDetail {
  kind: ReviewKind;
  id: number;
  name: string;
  version_id: number | null;
  checklist_version_id: number | null;
  items: ChecklistItemDef[];
  /** The answers shown were recorded BEFORE the record that set the state —
   *  a one-click "Mark checked" carries no item breakdown of its own. */
  items_carried?: boolean;
  extra_items: ReviewRecordItem[];
  /** Checks the owner switched OFF for this subject in the checklist. Not run,
   *  not measured, and not work for anybody — shown so "why is this not
   *  checked" has an answer on the card. */
  switched_off?: { key: string; text: string; machine: boolean }[];
  /** Not switched off — not about parts like this one. Its `when` predicate
   *  did not match. A different statement, and never shown as the other. */
  inapplicable?: { key: string; text: string; when: Record<string, string> }[];
  /** Standing decisions in force on this subject. Reported even when stale,
   *  with the reason — an exception that has quietly stopped applying is
   *  exactly what somebody needs to see. */
  exceptions?: ReviewException[];
  record: ReviewRecordRow | null;
  history: ReviewRecordRow[];
  blocked_items?: string[];
}

export function getReviewDetail(kind: ReviewKind, id: number, signal?: AbortSignal): Promise<ReviewDetail> {
  return request(`/api/reviews/${kind}/${id}`, { signal });
}

export interface ReviewCheckAnswer {
  key: string;
  /** "flagged" = verified and found wrong, recorded without fixing — note required.
   *  An item nobody could verify is LEFT UNANSWERED; there is no "skipped".
   *
   *  `na` is still ACCEPTED by the API and is how an agent says "does not
   *  apply", but it is no longer stored as an answer: since 2026-09-14 the
   *  backend converts it into a standing exception pinned to the drawing (or,
   *  for a component, to its own fields), so it needs a `reason` AND a `note`
   *  and it outlives the version. The review card does not send it — it calls
   *  `grantReviewException` directly, where the scope can be asked. */
  result: "checked" | "na" | "flagged";
  note?: string;
  /** Required for a key the checklist does not define (a custom check added
   *  for this part alone): the record is the only place that wording lives. */
  text?: string;
  /** `na` only, and REQUIRED there above the machine tier: which way the item
   *  does not apply ("feature_absent", "kind_exempt", "waived", "other"). It
   *  becomes the exception's reason, so the health tab can aggregate it
   *  instead of re-reading free text. */
  reason?: string;
}

export function recordReviewCheck(
  kind: ReviewKind,
  id: number,
  body: { items?: ReviewCheckAnswer[] | null; note?: string; one_click?: boolean },
): Promise<ReviewDetail> {
  return request(`/api/reviews/${kind}/${id}/check`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({
      items: body.items ?? null,
      note: body.note ?? null,
      one_click: body.one_click ?? false,
    }),
  });
}

export function revokeReviewCheck(kind: ReviewKind, id: number, reason: string): Promise<ReviewDetail> {
  return request(`/api/reviews/${kind}/${id}/revoke`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ reason }),
  });
}

export function setLifecycle(
  comp_id: number,
  state: LifecycleState,
  note?: string,
): Promise<{ component_id: number; lifecycle_state: LifecycleState; changed: boolean; hidden_from_kicad?: boolean }> {
  return request(`/api/components/${comp_id}/lifecycle`, {
    method: "PATCH",
    headers: JSON_HEADERS,
    body: JSON.stringify({ state, note: note ?? null }),
  });
}

export interface ReviewQueueComponent {
  id: number;
  name: string;
  version_no: number | null;
  category_path: string;
  review_state: ReviewState;
  provenance: ReviewActor | null;
  blockers: string[];
  /** The facts under the one-word state. `conforms: null` means the automatic
   *  checks have not been worked out for this version yet — never "conforms".
   *  `judged`/`judged_of` counts JUDGMENT items only; an excused item leaves
   *  the denominator, because an exception says the question is not about this
   *  subject, never that somebody looked. */
  conforms: boolean | null;
  judged: number;
  judged_of: number;
  excused: number;
  warnings: number;
  signoff_state: SignoffState;
  lifecycle: LifecycleState;
  used_in: string[];
  /** An open agent-verification request exists for this subject. */
  agent_requested: boolean;
}

export interface ReviewQueueTemplate {
  id: number;
  name: string;
  kind: "symbol" | "footprint";
  review_state: ReviewState;
  provenance: ReviewActor | null;
  skipped: number;
  failed: number;
  unanswered: number;
  /** The facts under the one-word state. `conforms: null` means the automatic
   *  checks have not been worked out for this version yet — never "conforms".
   *  `judged`/`judged_of` counts JUDGMENT items only; an excused item leaves
   *  the denominator, because an exception says the question is not about this
   *  subject, never that somebody looked. */
  conforms: boolean | null;
  judged: number;
  judged_of: number;
  excused: number;
  warnings: number;

  /** Cache key for templatePreviewUrl — see that function. */
  version_id: number | null;
  /** Live components pinning this drawing — on a non-checked row, the number
   *  of parts this one template is holding down. Sort by it: 18 failed
   *  symbols were dragging 159 components when this landed. */
  used_by: number;
  agent_requested: boolean;
}

export interface ReviewQueue {
  components: ReviewQueueComponent[];
  symbols: ReviewQueueTemplate[];
  footprints: ReviewQueueTemplate[];
  /** Set when the queue is scoped to one snapshot's BOM (review-before-build). */
  scope: { snapshot_id: number; sha: string; project: string; components: number } | null;
}

export function getReviewQueue(signal?: AbortSignal, snapshotId?: number): Promise<ReviewQueue> {
  const q = snapshotId ? `?snapshot_id=${snapshotId}` : "";
  return request(`/api/reviews/queue${q}`, { signal });
}

export interface ReviewHealth {
  components: {
    total: number;
    review: Record<string, number>;
    signoff: Record<string, number>;
    lifecycle: Record<string, number>;
  };
  used_not_signed: string[];
  used_deprecated: string[];
  top_na_items: { key: string; count: number }[];
  /** WHICH WAY items do not apply, from the reason code `na` carries. */
  na_reasons: { reason: string; count: number }[];
  /** Retired 2026-09-13, still counted: items answered `skipped` on an older
   *  record, which now read as unanswered and are real open work. */
  legacy_skipped_items: { key: string; count: number }[];
  /** Every such answer, over every key: the panel's "open answers" chip. */
  legacy_skipped_total: number;
  /** Machine failures + flags grouped by checklist key — the work plan view:
   *  one systemic fix clears a whole row. `count` is the length of the list
   *  `getFailingSubjects` returns for the key (one function builds both), and
   *  `warnings` is how many of them are warning-level only. */
  failing_keys: Record<ReviewKind, { key: string; count: number; warnings: number }[]>;
  /** The second-pass worklist: every flagged item on a current version. */
  flagged: {
    kind: ReviewKind;
    id: number;
    name: string;
    key: string;
    note: string | null;
    actor: string;
    actor_type: ReviewActor;
    at: string;
  }[];
}

export function getReviewHealth(signal?: AbortSignal): Promise<ReviewHealth> {
  return request("/api/reviews/health", { signal });
}

// agent verification worklist

export interface ReviewRequestRow {
  id: number;
  kind: ReviewKind;
  subject_id: number;
  name: string;
  note: string | null;
  requested_by: string;
  requested_at: string;
  done_at: string | null;
  done_by: string | null;
}

/** Queue subjects for the agent to verify. Idempotent per open request. */
export function createReviewRequests(
  items: { kind: ReviewKind; id: number }[],
  note?: string,
): Promise<{ ok: true; added: number; already_queued_or_unpublished: number; open_total: number }> {
  return request("/api/reviews/requests", {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ items, note: note ?? null }),
  });
}

export function listReviewRequests(
  includeDone = false,
  signal?: AbortSignal,
): Promise<ReviewRequestRow[]> {
  return request(`/api/reviews/requests?include_done=${includeDone}`, { signal });
}

export function withdrawReviewRequest(id: number): Promise<{ ok: true }> {
  return request(`/api/reviews/requests/${id}`, { method: "DELETE" });
}

/** One human gesture over every agent-checked subject: writes the same
 *  one-click confirmation "Mark checked" writes, library-wide. Touches
 *  nothing partial, failed or already human-confirmed. */
export function confirmAgentChecks(): Promise<{
  ok: true;
  confirmed: Record<ReviewKind, string[]>;
  total: number;
}> {
  return request("/api/reviews/confirm-agent", { method: "POST" });
}

// checklists

export type CheckParamValue = number | boolean | string | string[] | Record<string, string>;

export interface ChecklistItem {
  key: string;
  text: string;
  hint?: string;
  machine?: boolean;
  /** What this automatic check measures against, on the check that uses it.
   *  Versioned with the checklist and snapshotted into the review record, so a
   *  past verification says what it was measured against. The item's `text` is
   *  written from these, so the sentence and the comparison cannot disagree.
   *  The DEFAULT's type is the parameter's type: a positive number, a switch,
   *  a name, a list of property names, or property -> regular expression. */
  params?: Record<string, CheckParamValue>;
  /** Which subjects this check is ABOUT. Every entry must match (AND), each
   *  value a regular expression over one fact. A bare name is a component
   *  property (`comp_type`); a `$` name is a structural fact
   *  (`$category`, `$base_symbol`, `$purchasable`, …). An item whose predicate
   *  a part does not satisfy is not expected of it at all — which is NOT the
   *  same as being switched off, and the card says which. */
  when?: Record<string, string>;
  /** Several items may share a key only as distinct NAMED variants. The name is
   *  the variant's identity — stable under reordering, unlike a list index —
   *  and its label: the Scope column reads `Transistors.NMOS` from it. A key
   *  with variants must split on ONE field with distinct literal values plus at
   *  most one variant with no `when` (the fallback), which is what lets
   *  resolution avoid an ordering rule and a sorted table avoid lying about
   *  precedence. */
  variant?: string;
  /** A DECLARATIVE check: one fact, one assertion. The validator answers any
   *  item carrying it, whatever its key — the second door to `machine: true`,
   *  since an author-chosen key cannot be in `validator.MACHINE_KEYS`. Its
   *  `text` is generated from it, so the sentence cannot disagree with the
   *  rule. The ceiling is deliberate: one assertion, no booleans, no arithmetic
   *  between facts. Needing more means it has become a rules language. */
  assert?: {
    fact: string;
    one_of?: string[];
    matches?: string;
    equals?: string;
    at_least?: number;
    at_most?: number;
    present?: boolean;
  };
  /** What a FAILURE of this check means, and — at `ignore` — whether it runs
   *  here at all. One control with three values, not a switch beside a
   *  severity. It applies at this level AND BELOW, which is how a category list
   *  says a base check does not apply to its parts; the merge is otherwise
   *  additive. `error` is the default and is not stored. */
  severity?: "error" | "warning" | "ignore";
  /** Retired spelling of `severity: "ignore"`, still READ on rows written
   *  before 2026-09-14. Never written. */
  disabled?: boolean;
}

export interface ChecklistDetail {
  id: number;
  name: string;
  subject_kind: ReviewKind;
  category_id: number | null;
  description: string;
  version_no: number | null;
  items: ChecklistItem[];
  /** What a category-scoped list inherits from the lists above it, each item
   *  tagged with the list it came from. Empty for a base list. */
  inherited: (ChecklistItem & { from: string })[];
  history: { version_no: number; created_at: string; created_by: string; comment: string | null; item_count: number }[];
}

/** One editing SCOPE — a (kind, category) pair — whether or not a checklist row
 *  exists for it yet. The editor is three sidebar entries and a category
 *  picker, so a category that has never stated anything still has to show what
 *  it inherits; the row is created on the first save, not by opening a
 *  dropdown. */
export interface ChecklistScope {
  id: number | null;
  name: string;
  subject_kind: ReviewKind;
  category_id: number | null;
  category_path: string | null;
  description: string;
  version_no: number | null;
  items: ChecklistItem[];
  inherited: (ChecklistItem & { from: string })[];
  /** False when this scope states nothing yet. */
  exists: boolean;
  history: ChecklistDetail["history"];
}

/** Every scope with the items it STATES — the one-table editor's data. Not the
 *  cross product of every check with every scope: a category contributes only
 *  what it changes, which is also the answer to "what does this category do
 *  differently". */
export interface ChecklistScopeRows {
  scopes: {
    id: number;
    name: string;
    subject_kind: ReviewKind;
    category_id: number | null;
    category_path: string | null;
    version_no: number | null;
    items: ChecklistItem[];
  }[];
}

/** How the live parts in a scope fall across one key's variants. A non-zero
 *  `no_match` on a settled category means the discriminator is not reliable —
 *  `comp_type` is free text and already carries a misspelling — and that
 *  category wants a subcategory rather than a predicate. */
export interface VariantCoverage {
  key: string;
  category_id: number | null;
  total: number;
  counts: { variant: string; count: number }[];
  no_match: number;
}

export function getChecklistCoverage(
  kind: ReviewKind,
  key: string,
  categoryId: number | null,
  signal?: AbortSignal,
): Promise<VariantCoverage> {
  const q = categoryId === null ? "" : `&category_id=${categoryId}`;
  return request(`/api/checklists/coverage?kind=${kind}&key=${encodeURIComponent(key)}${q}`, {
    signal,
  });
}

export function getAllChecklists(signal?: AbortSignal): Promise<ChecklistScopeRows> {
  return request("/api/checklists/all", { signal });
}

/** Publish this scope's checklist, creating it if it is the first thing the
 *  scope has stated. Saving an EMPTY list on a category DELETES the row — "adds
 *  nothing" and "has an empty list" must not be two states. */
export function saveChecklistScope(
  kind: ReviewKind,
  categoryId: number | null,
  items: ChecklistItem[],
  comment?: string,
  description?: string,
): Promise<ChecklistScope> {
  return request("/api/checklists/scope", {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify({
      kind,
      category_id: categoryId,
      items,
      comment: comment ?? null,
      description: description ?? null,
    }),
  });
}

/** One scope's list with its version history. */
export function getChecklist(id: number, signal?: AbortSignal): Promise<ChecklistDetail> {
  return request(`/api/checklists/${id}`, { signal });
}

/** Publish these items as a new version of a list that exists. Unlike
 *  `saveChecklistScope` it never deletes the row, so it is what puts an old
 *  version back. */
export function saveChecklist(
  id: number,
  items: ChecklistDetail["items"],
  comment?: string,
): Promise<ChecklistDetail> {
  return request(`/api/checklists/${id}`, {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify({ items, comment: comment ?? null, description: null }),
  });
}

export interface ChecklistVersionDetail {
  id: number;
  name: string;
  version_no: number;
  created_at: string;
  created_by: string;
  comment: string | null;
  items: ChecklistDetail["items"];
}

/** A past version's items — load one to read it or to put it back (saving
 *  republishes it as a new version; the history is append-only). */
export function getChecklistVersion(
  id: number,
  versionNo: number,
  signal?: AbortSignal,
): Promise<ChecklistVersionDetail> {
  return request(`/api/checklists/${id}/versions/${versionNo}`, { signal });
}

export interface ChecklistMeta {
  subject_kinds: ReviewKind[];
  /** Keys `services/validator.py` answers on publish, per kind. `machine: true`
   *  on anything else makes an item nobody can ever answer — the API refuses it
   *  and the editor greys the flag out. */
  machine_keys: Record<string, string[]>;
  /** The CATALOGUE of automatic checks — `validator.MACHINE_CHECKS`. The
   *  validator owns an automatic check's wording, so the editor renders these
   *  read-only with an on/off switch, and the API rewrites the stored text from
   *  here on every save. */
  machine_checks: Record<
    string,
    {
      key: string;
      text: string;
      hint?: string;
      /** Present only for a check that takes settings. */
      params?: Record<string, CheckParamValue>;
      /** `services/validator.py`'s own values, so a changed one shows as changed. */
      defaults?: Record<string, CheckParamValue>;
    }[]
  >;
  /** The fact vocabulary, per subject kind — what a `when` predicate or an
   *  `assert` may name besides a component property. The editor held its own
   *  copy of this list until 2026-09-14, which is how a fact could exist in
   *  the backend and be unselectable in the UI. */
  facts: Record<string, ChecklistFact[]>;
  /** The assertions a declarative check may make, from the validator. */
  assertions: string[];
}

/** One entry in the fact vocabulary. `$`-prefixed, unlike a component property,
 *  so a misspelling is REFUSED on save instead of silently matching nothing. */
export interface ChecklistFact {
  name: string;
  /** One line saying what it reads. Shown beside the name in the picker. */
  what: string;
  /** Which subject kinds carry it. */
  kinds: string[];
  /** True when it is computed from a drawing on demand rather than read off
   *  the row. Costs nothing until a check names it. */
  lazy?: boolean;
}

export function getChecklistMeta(signal?: AbortSignal): Promise<ChecklistMeta> {
  return request("/api/checklists/meta", { signal });
}


/** A standing decision that one check does not apply to this subject.
 *
 *  The durable half of an `na` answer: answering `na` closes the item on ONE
 *  version, and a pad move takes it with it. An exception outlives the version
 *  and dies only when it is revoked or when a fact it NAMED changes. */
export interface ReviewException {
  id: number;
  subject_kind: ReviewKind;
  subject_id: number;
  key: string;
  variant: string | null;
  reason: string;
  note: string;
  evidence: string | null;
  /** The facts it was granted against, `{fact: value}`. Empty means "this part,
   *  always"; `{$material_sha: …}` means "this drawing only". */
  depends_on: Record<string, string>;
  scope: string;
  created_by: string;
  actor_type: ReviewActor;
  created_at: string | null;
  revoked_at: string | null;
  revoked_by: string | null;
  revoke_reason: string | null;
  /** Why it no longer applies, or null while it holds. */
  stale_reason: string | null;
}

/** `scope`: "drawing" pins the material fingerprint and dies when the copper
 *  moves; "always" pins nothing and is a decision about the part itself. The
 *  choice is asked rather than inferred — a blanket waiver silently covering a
 *  future edit is the failure this is designed to prevent.
 *
 *  `pin` overrides the preset with an explicit fact list, for the case neither
 *  fits. A COMPONENT is the case: its `$material_sha` is the symbol's and the
 *  footprint's, so "while the drawing is unchanged" says nothing about the
 *  component's own fields — `["$property_sha"]` is what pins those. */
export function grantReviewException(
  kind: ReviewKind,
  id: number,
  body: { key: string; reason: string; note: string; scope?: "drawing" | "always";
          pin?: string[]; variant?: string; evidence?: string },
): Promise<ReviewDetail & { exception: ReviewException }> {
  return request(`/api/reviews/${kind}/${id}/exceptions`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

/** One standing exception, with the subject it is on. The register's row. */
export interface ReviewExceptionRow extends ReviewException {
  subject_name: string | null;
  /** The subject has been deleted. The row is still reported: a decision with
   *  nothing left to apply to is exactly what a register exists to surface. */
  subject_gone: boolean;
}

/** Every standing decision in the library. An exception was visible only on its
 *  own subject's card until 2026-09-14, so nothing could answer "what have we
 *  excused, and does it still hold". */
export function listAllReviewExceptions(
  includeRevoked = false,
  signal?: AbortSignal,
): Promise<ReviewExceptionRow[]> {
  return request(`/api/reviews/exceptions?include_revoked=${includeRevoked}`, { signal });
}

/** Every subject one check currently fails. The health panel groups failures by
 *  KEY because that is the work plan — "fp.model3d on 61 footprints" is one job
 *  and "218 failed parts" is a wall — and this is what a number opens. */
export interface FailingSubjects {
  kind: ReviewKind;
  key: string;
  subjects: {
    id: number;
    name: string;
    kind: ReviewKind;
    note: string | null;
    severity: "error" | "warning" | "ignore";
    text: string;
    variant: string | null;
  }[];
}

export function getFailingSubjects(
  kind: ReviewKind,
  key: string,
  signal?: AbortSignal,
): Promise<FailingSubjects> {
  return request(`/api/reviews/failing/${kind}/${encodeURIComponent(key)}`, { signal });
}

export function revokeReviewException(
  kind: ReviewKind,
  id: number,
  excId: number,
  reason: string,
): Promise<ReviewDetail> {
  return request(
    `/api/reviews/${kind}/${id}/exceptions/${excId}?reason=${encodeURIComponent(reason)}`,
    { method: "DELETE" },
  );
}


// project design review

export interface ProjectReviewRow {
  board: string;
  refs: string;
  qty: number;
  value: string;
  footprint: string;
  lcsc: string;
  mpn: string;
  lib_version: string;
  component_id: number | null;
  component_name: string | null;
  current_version_no: number | null;
  review_state: ReviewState | null;
  review_blockers: string[];
  signoff_state: SignoffState | null;
  lifecycle: LifecycleState | null;
  matched: boolean;
}

export interface ProjectReview {
  project_id: number;
  project_name: string;
  sha: string;
  ref_name: string;
  snapshot_id: number;
  rows: ProjectReviewRow[];
  unsigned: string[];
  /** Every review state except `checked`, `partial` included. */
  not_verified: string[];
  /** The `partial` part of `not_verified`: started, items still open. */
  partial: string[];
  deprecated: string[];
  unmatched_lines: number;
  reviewed: boolean;
  last_review: { id: number; reviewed_by: string; reviewed_at: string; note: string | null; sha: string } | null;
  changed_since_review: string[];
  clean: boolean;
  past_reviews: {
    id: number;
    sha: string;
    reviewed_by: string;
    reviewed_at: string;
    note: string | null;
    summary_counts: Record<string, number> | null;
  }[];
}

export function getProjectReview(projectId: number, sha?: string, signal?: AbortSignal): Promise<ProjectReview> {
  const q = sha ? `?sha=${encodeURIComponent(sha)}` : "";
  return request(`/api/projects/${projectId}/review${q}`, { signal });
}

export function completeProjectReview(projectId: number, sha: string, note?: string): Promise<ProjectReview> {
  return request(`/api/projects/${projectId}/review/complete`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ sha, note: note ?? null }),
  });
}

// ─── The change feed ───────────────────────────────────────────────────────
// What moved in the library lately, and who moved it. The list is a page of
// one-line rows; a row's diff is a SECOND request, made when it is expanded.
// Nothing here fetches a diff eagerly — there are ~18k events and rendering a
// symbol costs a kicad-cli invocation.

export type ChangeKind = "component" | "symbol" | "footprint" | "skill" | "model3d" | "event";

export interface ChangeRow {
  /** `kind:id` — stable across pages, used as the table's row key. */
  key: string;
  kind: ChangeKind;
  id: number;
  entity_id: string;
  /** What the row POINTS AT — the thing with a page. Resolved server-side
   *  because an audit row's `entity_id` names a VERSION, not the parent.
   *  `null` means there is nothing to link (a 3D upload, a deleted subject). */
  subject_kind: "component" | "symbol" | "footprint" | "skill" | null;
  subject_id: number | null;
  name: string;
  action: string;
  action_label: string | null;
  actor: string;
  ts: string;
  version_no: number | null;
  comment: string | null;
  /** False for 3D uploads and audit events: there is no predecessor to diff. */
  diffable: boolean;
}

export interface ChangePage {
  items: ChangeRow[];
  /** Pass back as `cursor`; null means the feed is exhausted. */
  next_cursor: string | null;
  has_more: boolean;
}

export interface ChangeFieldDiff {
  label: string;
  before: string;
  after: string;
}

export interface ChangePropDiff {
  key: string;
  before?: string;
  after?: string;
}

export interface ChangeRowDiff {
  /** "Pins" for a symbol, "Pads" for a footprint. */
  label: string;
  added: { id: string; after: Record<string, string> }[];
  removed: { id: string; before: Record<string, string> }[];
  changed: { id: string; before: Record<string, string>; after: Record<string, string> }[];
  unchanged: number;
}

export interface ChangeDetailPayload {
  kind: ChangeKind;
  id: number;
  name: string;
  created_at: string;
  created_by?: string;
  comment?: string | null;
  version_no?: number;
  version_id?: number;
  prev_version_no?: number | null;
  prev_version_id?: number | null;
  first_version?: boolean;
  // component
  fields?: ChangeFieldDiff[];
  properties?: {
    added: ChangePropDiff[];
    removed: ChangePropDiff[];
    changed: ChangePropDiff[];
    unchanged: number;
  };
  // symbol / footprint
  before_svg?: string | null;
  after_svg?: string;
  rows?: ChangeRowDiff;
  material_changed?: boolean;
  recheck_required?: boolean | null;
  // skill
  diff?: string[];
  diff_truncated?: boolean;
  added_lines?: number;
  removed_lines?: number;
  // model3d
  sha256?: string;
  size_bytes?: number;
  // event
  action?: string;
  actor?: string;
  entity_type?: string;
  entity_id?: string | null;
  details?: { key: string; value: unknown }[];
}

export function listChanges(
  opts: { cursor?: string | null; limit?: number; kinds?: ChangeKind[]; actor?: string; q?: string },
  signal?: AbortSignal,
): Promise<ChangePage> {
  const params = new URLSearchParams();
  if (opts.cursor) params.set("cursor", opts.cursor);
  if (opts.limit) params.set("limit", String(opts.limit));
  // Repeated `kind` params — FastAPI reads them as a list.
  (opts.kinds ?? []).forEach((k) => params.append("kind", k));
  if (opts.actor) params.set("actor", opts.actor);
  if (opts.q) params.set("q", opts.q);
  const qs = params.toString();
  return request(`/api/changes${qs ? `?${qs}` : ""}`, { signal });
}

export function getChangeDetail(
  kind: ChangeKind,
  id: number,
  signal?: AbortSignal,
): Promise<ChangeDetailPayload> {
  return request(`/api/changes/${kind}/${id}`, { signal });
}

/** The same render, plus how many units the symbol has.
 *
 *  `X-Unit-Count` is set by every symbol render (routers/libraries.py) and
 *  listed in the API's CORS `expose_headers` — without that listing a
 *  cross-origin dev browser is handed `null` here and every multi-unit symbol
 *  silently loses its pager in dev while keeping it in production. Anything
 *  that is not a symbol simply reports 1. */
export async function fetchSvgUnits(
  path: string,
  signal?: AbortSignal,
): Promise<{ text: string; units: number }> {
  const res = await fetch(`${API_URL}${path}`, { credentials: "include", signal });
  if (!res.ok) throw new ApiError(res.status, `render failed (${res.status})`);
  const units = Number(res.headers.get("X-Unit-Count") ?? "1");
  return { text: await res.text(), units: Number.isFinite(units) && units > 0 ? units : 1 };
}

// --------------------------------------------------------------- simulation

/** A simulation source: a board's schematic at an ingested commit, or a sheet
 *  set the user dropped in the browser. Both feed the same pipeline. */
export type SimSourceRef =
  | { kind: "snapshot"; snapshotId: number; board: string }
  | { kind: "upload"; uploadId: string };

function simBase(src: SimSourceRef): string {
  return src.kind === "snapshot"
    ? `/api/sim/snapshot/${src.snapshotId}/${encodeURIComponent(src.board)}`
    : `/api/sim/upload/${encodeURIComponent(src.uploadId)}`;
}

/** One sheet INSTANCE. A sheet file placed twice appears twice, with
 *  different paths and different net names. */
export interface SimSheet {
  name: string;
  /** Instance path — the identifier every other call takes. */
  path: string;
  page: string;
  depth: number;
  rel: string;
  /** How much is DRAWN here. A harness root is SPICE text and one sheet box,
   *  so these decide which sheet is worth opening. */
  symbols: number;
  wires: number;
  directives: number;
  error?: string;
}

/** A KiCad project inside one commit, and whether it is a simulation
 *  harness — a design repository keeps one `_sim` project per block. */
export interface SimProject {
  board: string;
  simulation: boolean;
  directives: number;
  has_schematic: boolean;
}

export async function getSimProjects(
  snapshotId: number,
  signal?: AbortSignal,
): Promise<{ projects: SimProject[] }> {
  return request(`/api/sim/snapshot/${snapshotId}/projects`, { signal });
}

export interface SimSheetList {
  source: { kind: string; label: string };
  sheets: SimSheet[];
}

export interface SimWire {
  id: string;
  pts: number[][];
  net: string | null;
}

export interface SimPin {
  ref: string;
  pin: string;
  name: string;
  type: string;
  /** Connection point (where the wire meets the pin). */
  at: number[];
  /** Body end of the pin stub — the direction a current arrow runs. */
  root: number[];
  power: boolean;
  net: string | null;
  group: string;
}

export interface SimSymbol {
  ref: string;
  value: string;
  lib_id: string;
  /** Every field on the placement, hidden ones included — what the part says
   *  about itself. The part dialog shows it. */
  props: { k: string; v: string }[];
  at: number[];
  angle: number;
  bbox: number[] | null;
  power: boolean;
  sim: Record<string, string>;
  /** What `alter` has to be given to change this part while it runs. Usually
   *  the reference, but `Sim.Device` prefixes it — a switch drawn `SW1` is
   *  `rsw1` in the netlist. */
  spice: string;
  index: number;
}

export interface SimGroup {
  id: string;
  pins: { ref: string; pin: string }[];
  labels: string[];
  wires: string[];
  net: string | null;
  /** Vector name in the run payload (`v(<spice>)` without the wrapper). */
  spice?: string;
  /** ngspice aliases ground to node 0 and emits no vector for it. */
  ground?: boolean;
  /** Named from a label rather than from the netlist — not a simulated node. */
  derived?: boolean;
}

export interface SimGeometry {
  size: number[];
  instance_path: string;
  /** Everything needed to DRAW the sheet, from the same parse as the nets. */
  draw: SheetDrawing;
  wires: (SimWire & { group: string })[];
  junctions: { at: number[]; net: string | null; group: string }[];
  labels: { id: string; text: string; kind: string; at: number[]; net: string | null }[];
  pins: SimPin[];
  symbols: SimSymbol[];
  subsheets: { name: string; file: string; uuid: string; at: number[]; size: number[] }[];
  texts: { at: number[]; text: string; directive: boolean }[];
  groups: SimGroup[];
  warnings: string[];
  sheet: { name: string; path: string; depth: number };
  source: { kind: string; label: string };
}

export interface SimNet {
  name: string;
  code: string;
  pins: { ref: string; pin: string }[];
  spice: string;
  ground: boolean;
}

export async function uploadSimSheets(
  files: File[],
  root = "",
  signal?: AbortSignal,
): Promise<{ id: string; root: string; files: string[] }> {
  const form = new FormData();
  for (const f of files) form.append("files", f);
  if (root) form.append("root", root);
  return request("/api/sim/uploads", { method: "POST", body: form, signal });
}

export async function getSimSheets(src: SimSourceRef, signal?: AbortSignal): Promise<SimSheetList> {
  return request(`${simBase(src)}/sheets`, { signal });
}

export async function getSimGeometry(
  src: SimSourceRef,
  sheet: string,
  signal?: AbortSignal,
): Promise<SimGeometry> {
  const qs = sheet ? `?sheet=${encodeURIComponent(sheet)}` : "";
  return request(`${simBase(src)}/geometry${qs}`, { signal });
}

export async function getSimNetlist(
  src: SimSourceRef,
  signal?: AbortSignal,
): Promise<{ spice: string; nets: SimNet[] }> {
  return request(`${simBase(src)}/netlist`, { signal });
}

export interface SimTextItem {
  id: string;
  kind: "control" | "analysis" | "stimulus" | "note";
  title: string;
  text: string;
  at: number[];
  /** How many PASS/FAIL lines the block prints, for a `.control`. */
  checks?: number;
}

export interface SimScenarios {
  scenarios: SimTextItem[];
  analyses: SimTextItem[];
  stimulus: SimTextItem[];
  notes: SimTextItem[];
  analysis_forms: unknown[];
}

/** What the harness offers to run, read off its own text items. */
export async function getSimScenarios(
  src: SimSourceRef,
  signal?: AbortSignal,
): Promise<SimScenarios> {
  return request(`${simBase(src)}/scenarios`, { signal });
}

/** The parts a schematic drawn in the browser starts with, with the graphics
 *  to draw each one. */
export async function getSimPalette(signal?: AbortSignal): Promise<{
  parts: PaletteEntry[];
  libs: Record<string, LibSymbol>;
  switch: { open: string; closed: string; open_r: string; closed_r: string };
}> {
  return request("/api/sim/palette", { signal });
}

/** Save a drawn schematic. It becomes an ordinary upload source, so the
 *  circuit runs through the same pipeline as one drawn in KiCad — and `sch`
 *  is the real `.kicad_sch`, which is what the user downloads. */
export async function saveSketch(
  doc: SchDoc,
  /** Rewrite this sketch in place. The editor saves on every pause in typing,
   *  and a new source per keystroke would fill the disk and move the address
   *  bar under the user. */
  id = "",
  signal?: AbortSignal,
): Promise<{ id: string; root: string; files: string[]; sch: string }> {
  return request(`/api/sim/sketch${id ? `?id=${encodeURIComponent(id)}` : ""}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(doc),
    signal,
  });
}

/** The document a sketch was drawn from — 404 when the source came from
 *  KiCad rather than the editor. */
/** The worked example, saved as an ordinary sketch. An empty sheet teaches
 *  nothing, and the parts that carry a model are the ones nobody guesses how
 *  to wire. */
export async function openSimExample(
  signal?: AbortSignal,
): Promise<{ id: string; root: string; files: string[]; sch: string }> {
  return request("/api/sim/example", { method: "POST", signal });
}

export async function getSketch(uploadId: string, signal?: AbortSignal): Promise<SchDoc> {
  return request(`/api/sim/upload/${encodeURIComponent(uploadId)}/sketch`, { signal });
}

/** Where a run named by `job` has got to.
 *
 *  ngspice says so itself: during a transient it prints the simulated time it
 *  has reached, and the process that owns it records that. A verdict harness
 *  solves the same transient TWICE — once for the rawfile, once for the
 *  `meas` verdicts — so `sweep`/`sweeps` say which pass this is and the
 *  `fraction` already spans both.
 *
 *  An empty object is NO NEWS, never a failure: a run that has not reached
 *  the solver, or one whose record has expired. */
export interface SimProgress {
  phase?: "netlisting" | "solving" | "reading" | "done" | "failed";
  fraction?: number;
  /** Simulated seconds reached, and the transient's stop time. */
  t?: number;
  tstop?: number | null;
  sweep?: number;
  sweeps?: number;
  /** Wall-clock seconds since the run was first heard from. */
  elapsed?: number;
}

export async function getSimProgress(job: string, signal?: AbortSignal): Promise<SimProgress> {
  return request(`/api/sim/progress/${encodeURIComponent(job)}`, { signal });
}

/** The schematic colours. Read from the same theme file kicad-cli renders
 *  the project's schematic tab with, so both views agree. */
export async function getSimTheme(signal?: AbortSignal): Promise<{ name: string; schematic: SchTheme }> {
  return request("/api/sim/theme", { signal });
}

/** Run one scenario. The answer is the binary 7SIM payload, not JSON —
 *  thousands of points across a dozen vectors are float arrays, and that is
 *  what the plotter wants. Decode it with `decodeSimPayload`.
 *
 *  A run has no sheet: it is always the whole project from its root, so the
 *  harness that a `_sim` project wraps around a block goes with it. */
export async function runSimulation(
  src: SimSourceRef,
  body: { control?: string | null; analysis?: string; timeout?: number; job?: string },
  signal?: AbortSignal,
): Promise<ArrayBuffer> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${simBase(src)}/run`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal,
    });
  } catch (err) {
    if (isAbortError(err)) throw err;
    throw new ApiError(0, `Cannot reach API at ${apiOrigin()} (${errorMessage(err)})`);
  }
  if (!res.ok) {
    let detail = "";
    try {
      const b = (await res.json()) as { detail?: unknown };
      if (typeof b.detail === "string") detail = b.detail;
    } catch {
      // a non-JSON error body — fall through to the status line
    }
    throw new ApiError(res.status, detail || `${res.status} ${res.statusText}`);
  }
  return res.arrayBuffer();
}

// ---------------------------------------------------------------- field solver
// 2D quasi-TEM solver for PCB transmission lines (api/app/routers/field_solver.py).

export interface FsLayer {
  type: "copper" | "dielectric";
  name?: string;
  label?: string;
  material?: string | null;
  thickness_mm: number;
  eps_r?: number;
  tand?: number;
  /** Copper weight where the fab publishes it ("1oz"). Never derived from thickness:
   *  an etched half-ounce inner measures 0.0152 mm and would round to the wrong one. */
  weight?: string;
}

export interface FsStackup {
  id: string;
  name: string;
  manufacturer: string;
  source: string;
  verified: boolean;
  builtin: boolean;
  /** The mask MATERIAL id, or null for a stackup built without one. The coating
   *  geometry is not here — it lives in `mask_geom`. The type used to claim an object
   *  with the geometry inlined, which no endpoint has ever sent: the editor read
   *  fields that did not exist (empty boxes) and wrote an object back where the server
   *  expects an id. */
  soldermask: string | null;
  finish: { type: string; thickness_um: number; assumed?: boolean } | null;
  layers: FsLayer[];
  total_mm: number;
  mask_geom: Record<string, number>;
  /** The outer layers PER FACE. `soldermask`, `finish` and `silkscreen` above are the
   *  TOP face, kept because the solver only ever coats the top. */
  faces?: {
    top?: { silkscreen?: unknown; soldermask?: string | null; finish?: FsStackup["finish"] };
    bottom?: { silkscreen?: unknown; soldermask?: string | null; finish?: FsStackup["finish"] };
  };
  silkscreen?: unknown;
  /** The drawable top-to-bottom row list, built by the same code as the comparison. */
  stack: FsStackRow[];
}

export interface FsMaterial {
  id: string;
  name: string;
  manufacturer: string;
  /** What it IS: "dielectric" or "conductor". */
  kind: string;
  /** Where it may be PUT: "laminate", "soldermask", "conductor", "ambient". A mask
   *  and air are both dielectrics and neither belongs in a stackup gap. */
  use: string;
  source: string;
  points: { f_hz: number; dk: number; tand: number; tand_assumed?: boolean }[];
}

export interface FsRuleSet {
  id: string;
  name: string;
  builtin: boolean;
  manufacturer?: string;
  source?: string;
  via_sizes?: { name: string; hole: number; pad: number }[];
  [key: string]: unknown;
}

export interface FsFinish {
  type: string;
  thickness_um: number;
  source: string;
}

/** One conductor or dielectric outline of the solved cross-section, in mm. */
export interface FsRegion {
  points: [number, number][];
  kind: string;
  name: string;
  role?: string;
  eps?: number;
}

export interface FsGeometry {
  regions: FsRegion[];
  overlays?: { points: [number, number][]; kind: string }[];
  xmin: number;
  xmax: number;
  ymin: number;
  ymax: number;
  notes: string[];
}

export interface FsField {
  nodes: [number, number][];
  tris: [number, number, number][];
  phi: number[];
  phi_air: number[];
  region_of: number[];
  conductor_of: number[];
  i_signal: number;
}

export interface FsSummary {
  Z0?: number | null;
  eps_eff?: number;
  delay_ps_per_mm?: number;
  alpha_db_m?: number;
  alpha_c_db_m?: number;
  alpha_d_db_m?: number;
  Zdiff?: number;
  Zodd?: number;
  Zeven?: number;
  Zcomm?: number;
  Z0_single?: number | null;
  coupling_k?: number;
  eps_eff_odd?: number;
  eps_eff_even?: number;
  delay_odd_ps_per_mm?: number;
  alpha_odd_db_m?: number;
  alpha_odd_c_db_m?: number;
  alpha_odd_d_db_m?: number;
}

export interface FsSweepPoint {
  f: number;
  modes: {
    eps_eff: number;
    alpha_db_m: number;
    alpha_c_db_m: number;
    alpha_d_db_m: number;
    z: Record<string, number | null>;
    v: number[];
  }[];
}

export interface FsResult {
  design: { C: number[][]; L: number[][] };
  summary: FsSummary;
  sweep: FsSweepPoint[];
  C0: number[][];
  mesh: { nodes: number; elements: number };
  notes: string[];
  geometry: FsGeometry;
  field?: FsField;
}

export interface FsFrame {
  f: number;
  phi: number[];
  i_signal: number;
  z?: number;
  eps_eff?: number;
  alpha_db_m?: number;
}

export interface FsSearchRow {
  w: number;
  s: number | null;
  gap: number | null;
  fence_distance: number | null;
  via_rows: number[] | null;
  soldermask: boolean;
  dev_pct: number;
  within: boolean;
  eps_eff?: number;
  alpha_db_m?: number;
  alpha_odd_db_m?: number;
  Zodd?: number;
  [key: string]: unknown;
}

export interface FsSearchResult {
  key: string;
  target: number;
  tolerance_pct: number;
  step: number | null;
  rows: FsSearchRow[];
  note: string;
}

export interface FsJobStatus {
  id: string;
  kind: string;
  state: "running" | "done" | "error" | "cancelled";
  message: string;
  fraction: number;
  phase?: string;
  error?: string;
  partial_no?: number;
  frames_f?: number[];
  result?: unknown;
  frames?: FsFrame[];
}

const fsJson = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export function fsMaterials(signal?: AbortSignal): Promise<FsMaterial[]> {
  return request("/api/fieldsolver/materials", { signal });
}

export function fsStackups(signal?: AbortSignal): Promise<FsStackup[]> {
  return request("/api/fieldsolver/stackups", { signal });
}

export function fsSaveStackup(body: unknown): Promise<FsStackup> {
  return request("/api/fieldsolver/stackups", fsJson(body));
}

export function fsDeleteStackup(id: string): Promise<{ ok: boolean }> {
  return request(`/api/fieldsolver/stackups/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function fsRules(signal?: AbortSignal): Promise<FsRuleSet[]> {
  return request("/api/fieldsolver/rules", { signal });
}

export function fsSaveRules(body: unknown): Promise<FsRuleSet> {
  return request("/api/fieldsolver/rules", fsJson(body));
}

export function fsDeleteRules(id: string): Promise<{ ok: boolean }> {
  return request(`/api/fieldsolver/rules/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function fsFinishes(signal?: AbortSignal): Promise<FsFinish[]> {
  return request("/api/fieldsolver/finishes", { signal });
}

export function fsGeometry(params: unknown, signal?: AbortSignal): Promise<FsGeometry> {
  return request("/api/fieldsolver/geometry", { ...fsJson(params), signal });
}

export function fsCheck(params: unknown, rule: string, signal?: AbortSignal): Promise<string[]> {
  return request(`/api/fieldsolver/check?rule=${encodeURIComponent(rule)}`, { ...fsJson(params), signal });
}

export function fsStartJob(kind: string, payload: unknown): Promise<{ id: string }> {
  return request("/api/fieldsolver/jobs", fsJson({ kind, payload }));
}

export function fsJobStatus(id: string, full = true): Promise<FsJobStatus> {
  return request(`/api/fieldsolver/jobs/${id}?full=${full ? 1 : 0}`);
}

export function fsJobPartial(id: string): Promise<FsResult> {
  return request(`/api/fieldsolver/jobs/${id}/partial`);
}

export function fsJobFrames(id: string, after: number): Promise<{ frames: FsFrame[] }> {
  return request(`/api/fieldsolver/jobs/${id}/frames?after=${after}`);
}

export function fsCancelJob(id: string): Promise<unknown> {
  return request(`/api/fieldsolver/jobs/${id}`, { method: "DELETE" });
}

/** A board's impedance work at one commit: the stackup it is built on, the
 *  impedance profiles it carries, and whatever the .kicad_pcb says about itself. */
export interface FsBoardProfile {
  id: number;
  position: number;
  name: string;
  config: Record<string, unknown>;
  result: Record<string, unknown> | null;
  solved_at: string | null;
  stackup_key: string;
  /** The result was computed against a different stackup than the board now uses. */
  outdated: boolean;
  created_by: string | null;
  updated_at: string | null;
}

export interface FsBoardState {
  revision: {
    id: number;
    board: string;
    stackup_key: string;
    mask_color: string;
    silk_color: string;
    anchor_sha: string;
    anchor_ref: string;
    anchor_committed_at: string | null;
  } | null;
  stackup: FsStackup | null;
  profiles: FsBoardProfile[];
  board_file: FsBoardFile | null;
  /** Plain-language differences between the board file and the assigned stackup. */
  mismatch: string[];
  /** The per-layer table behind `mismatch` — see services/field_state.py. */
  comparison: FsComparison;
  /** Why there is no `board_file`, when there is none. Empty when there is one. */
  board_file_note: string;
}

export interface FsBoardSheet {
  type: string;
  label: string;
  thickness_mm: number;
  eps_r: number | null;
  tand: number | null;
}

export interface FsBoardFile {
  copper_layers: number;
  /** Copper plus dielectric, the way a fab states a stackup. Mask excluded. */
  total_mm: number;
  /** Solder mask, both sides together. KiCad states it, a fab does not. */
  mask_mm: number;
  mask_top_mm: number | null;
  mask_bot_mm: number | null;
  finish: string;
  layers: { name: string; type: string; thickness_mm: number; sheets?: FsBoardSheet[] }[];
  copper: { name: string; thickness_mm: number }[];
  gaps: { above: string; below: string; thickness_mm: number; sheets: FsBoardSheet[] }[];
}

/** One thing compared. `ok` is null when a side does not state a value. */
export interface FsComparisonRow {
  what: string;
  board: string | number | null;
  stackup: string | number | null;
  ok: boolean | null;
  unit: string;
}

/** One side of a stack row — what the board file says, or what the stackup says. */
export interface FsStackFace {
  name: string;
  material: string;
  thickness_mm: number | null;
  dk: number | null;
  tand: number | null;
  weight: string;
  type: string;
}

/** One drawable layer, with the two sides already aligned by the backend.
 *
 *  `severity` is what the table paints: "differs" decides the verdict, "note" is a
 *  difference shown on purpose that does NOT (the surface finish), "none" is a row
 *  nothing could be compared on. See services/field_state.py: stack_rows. */
export interface FsStackRow {
  kind: "overlay" | "mask" | "finish" | "paste" | "copper" | "core" | "prepreg" | "dielectric";
  index: number | null;
  board: FsStackFace | null;
  stackup: FsStackFace | null;
  ok: Record<string, boolean | null>;
  advisory: Record<string, boolean | null>;
  row_ok: boolean | null;
  severity: "match" | "differs" | "note" | "none";
  note: string;
}

export interface FsComparison {
  verdict: "match" | "differs" | "unknown";
  differences: string[];
  rows: FsComparisonRow[];
  /** The same comparison drawn as a stackup, top to bottom. */
  stack: FsStackRow[];
  notes: string[];
  tolerance: { copper_mm: number; dielectric_mm: number; eps_r: number; tand: number };
}

export function fsBoardState(
  projectId: number,
  board: string,
  snapshotId: number | null,
  signal?: AbortSignal,
): Promise<FsBoardState> {
  const q = new URLSearchParams();
  if (board) q.set("board", board);
  if (snapshotId) q.set("snapshot_id", String(snapshotId));
  return request(`/api/fieldsolver/projects/${projectId}/board?${q}`, { signal });
}

export interface FsColor {
  id: string;
  name: string;
  hex: string;
  ink: string;
}

export interface FsColors {
  soldermask: FsColor[];
  silkscreen: FsColor[];
  /** JLCPCB does not offer the silkscreen as a free choice: white on every mask
   *  except a white one, where it is black. The page follows this unless overridden. */
  silkscreen_rule: { default: string; by_mask: Record<string, string>; source: string };
}

export function fsColors(signal?: AbortSignal): Promise<FsColors> {
  return request(`/api/fieldsolver/colors`, { signal });
}

/** Board appearance. PROJECT data — a colour is never written to a stackup, or the
 *  library would fill with one variant per colour that the solver cannot tell apart. */
export function fsSetAppearance(
  projectId: number,
  body: { mask_color: string; silk_color: string; board?: string; snapshot_id?: number | null },
): Promise<FsBoardState> {
  return request(`/api/fieldsolver/projects/${projectId}/appearance`, fsJson(body));
}

export function fsAssignStackup(
  projectId: number,
  body: { stackup_key: string; board?: string; snapshot_id?: number | null },
): Promise<FsBoardState> {
  return request(`/api/fieldsolver/projects/${projectId}/stackup`, fsJson(body));
}

/** The solver page as one person left it. Scratch space, one row per user — the
 *  moment work matters it is saved to a project, which is versioned. */
export function fsGetWorkspace(signal?: AbortSignal): Promise<{ data: unknown | null; updated_at: string | null }> {
  return request(`/api/fieldsolver/workspace`, { signal });
}

export function fsPutWorkspace(data: unknown): Promise<{ ok: boolean }> {
  return request(`/api/fieldsolver/workspace`, { ...fsJson(data), method: "PUT" });
}

/** Save several profiles to a board at once, all or nothing.
 *
 *  Refuses — writing NOTHING — when the board's assigned stackup is not the one the
 *  profiles were built on. Pass `assign_stackup` to assign it to a board that carries
 *  none as part of the same action. */
export function fsSaveProfiles(
  projectId: number,
  body: {
    profiles: { name: string; config: Record<string, unknown>; result?: Record<string, unknown> | null }[];
    board?: string;
    snapshot_id?: number | null;
    stackup_key?: string;
    assign_stackup?: boolean;
  },
): Promise<FsBoardState & { saved: { added: number; replaced: number } }> {
  return request(`/api/fieldsolver/projects/${projectId}/profiles/batch`, fsJson(body));
}

export function fsDeleteProfile(
  projectId: number,
  profileId: number,
  board: string,
  snapshotId: number | null,
): Promise<FsBoardState> {
  const q = new URLSearchParams();
  if (board) q.set("board", board);
  if (snapshotId) q.set("snapshot_id", String(snapshotId));
  return request(`/api/fieldsolver/projects/${projectId}/profiles/${profileId}?${q}`, { method: "DELETE" });
}

// ------------------------------------------------------------ sales orders
// Decision record 0003: orders above the project, invoices per order,
// shipments whose content is a set of devices, and a per-device history.

export interface CustomerRow {
  id: number;
  name: string;
  tax_id: string;
  address: string;
  payment_terms_days: number;
  notes: string;
  /** What an invoice prints for the buyer (decision 0066). */
  key?: string;
  legal_name?: string;
  address_l1?: string;
  address_l2?: string;
  country?: string;
  created_at: string | null;
}

export interface OrderLineRow {
  id: number;
  project_id: number;
  project: string;
  board: string;
  variant: string;
  product: string;
  qty_ordered: number;
  unit_price: number;
  net_total: number | null;
  /** devices delivered on this line, replacements excluded */
  qty_shipped: number;
  qty_open: number;
  qty_replacements: number;
  qty_returned: number;
  /** reserved plus packed in an open shipment */
  qty_allocated: number;
  /** the reservations alone, which the order page can release. A device packed
   *  in a box leaves it on the shipment's page. */
  reserved_devices: { device_id: number; serial: string }[];
  migrated_from_run_id: number | null;
}

export interface OrderInvoiceRow {
  id: number;
  order_id: number;
  kind: "proforma" | "advance" | "final" | "correction";
  number: string;
  issue_date: string;
  due_date: string;
  net_amount: number;
  currency: string;
  paid_at: string;
  attachment_id: number | null;
  notes: string;
}

export interface ShipmentDeviceRow {
  device_id: number;
  serial: string;
  mac: string;
  state: string;
  order_line_id: number;
  auto: boolean;
  replaces_device_id: number | null;
  replaces_serial?: string | null;
  run_id: number | null;
  /** when it went into an OPEN box */
  packed_at?: string | null;
  /** a SENT shipment only: what the fleet broker heard after the unit left */
  broker?: ShipmentDeviceBroker | null;
}

/** The fleet broker is the client's, so a live message after the shipment
 *  (and after the unit's last bench run) is the unit on its own account. */
export interface ShipmentDeviceBroker {
  topic: string;
  /** the later of the shipment and the unit's last bench run */
  since: string;
  heard_at: string | null;
  online: boolean;
  online_since: string | null;
}

export type ShipmentStatus = "open" | "sent" | "cancelled";

export interface ShipmentRow {
  id: number;
  order_id: number;
  kind: "delivery" | "return";
  /** `open` is a box being packed: its devices are `allocated` and nothing has
   *  shipped. `sent` is a delivery. Decision 0053. */
  status: ShipmentStatus;
  created_at: string | null;
  shipped_at: string;
  delivery_note: string;
  tracking: string;
  notes: string;
  qty: number;
  per_line: Record<string, number>;
  devices: ShipmentDeviceRow[];
  /** deliveries on this shipment that an `unshipped` event took back */
  reversed: number;
  /** false while ANY device event names the shipment, reversed or not — the
   *  delete endpoint refuses those, so the button must not offer it */
  deletable: boolean;
}

export interface OrderEconomics {
  currency: string;
  /** The ORDER's revenue: its money invoices, else its line totals. Not what the
   *  margin is taken on — that is `shipped_revenue_*`. */
  revenue_net: number | null;
  revenue_basis: "invoices" | "order";
  revenue_usd: number | null;
  /** What the units shipped so far earn: each line's price for each unit shipped
   *  against it, up to the quantity ordered. A fully shipped order earns its
   *  whole revenue. */
  shipped_revenue_net: number | null;
  shipped_revenue_pln: number | null;
  shipped_revenue_usd: number | null;
  shipped_units: number;
  ordered_units: number;
  /** Ordered and not shipped yet, at the line prices, in the order's currency. */
  to_ship_units: number;
  to_ship_net: number | null;
  devices_cost_usd: number | null;
  repair_cost_usd: number | null;
  cost_usd: number | null;
  /** Shipped revenue less cost. Null while nothing has shipped. */
  margin_usd: number | null;
  /** What the screen prints: each device at its batch's rate, so these are
   *  summed on the server and not converted from the USD figures (decision 0103). */
  revenue_pln: number | null;
  devices_cost_pln: number | null;
  repair_cost_pln: number | null;
  cost_pln: number | null;
  margin_pln: number | null;
  /** Over the shipped revenue. Null while nothing has shipped. */
  margin_pct: number | null;
  shipped_devices: number;
  replacements: number;
  uncosted_units: number;
  unknown_currencies: string[];
}

export interface OrderRow {
  id: number;
  /** The company that sold it (decision 0063). */
  company_id: number | null;
  customer_id: number;
  customer: string;
  order_ref: string;
  order_date: string;
  currency: string;
  vat_pct: number;
  status: "open" | "partial" | "fulfilled" | "cancelled" | "draft";
  cancelled: boolean;
  /** Decision 0107: a planned order the customer has not placed. */
  draft?: boolean;
  plan_id?: number | null;
  plan_key?: string;
  advance_due?: string;
  notes: string;
  created_at: string | null;
  lines: OrderLineRow[];
  qty_ordered: number;
  qty_shipped: number;
  total_net: number | null;
  invoiced_net: number | null;
  invoice_gap: number | null;
  invoice_count: number;
  unpaid_count: number;
  invoices?: OrderInvoiceRow[];
  shipments?: ShipmentRow[];
  economics?: OrderEconomics;
}

export interface OrderLineIn {
  project_id: number;
  board?: string;
  variant?: string;
  product?: string;
  qty_ordered: number;
  unit_price: number;
}

export interface OrderCreate {
  customer_id?: number | null;
  customer?: string;
  order_ref?: string;
  order_date?: string;
  currency?: string;
  vat_pct?: number;
  notes?: string;
  lines: OrderLineIn[];
}

export interface OrderPatchBody {
  /** The company that sells it (decision 0063). */
  company_id?: number;
  customer_id?: number;
  customer?: string; // create-or-find by name when no id
  order_ref?: string;
  order_date?: string;
  currency?: string;
  vat_pct?: number;
  notes?: string;
  cancelled?: boolean;
}

export interface InvoiceIn {
  kind: OrderInvoiceRow["kind"];
  number: string;
  issue_date: string;
  due_date?: string;
  net_amount: number;
  currency?: string;
  paid_at?: string;
  notes?: string;
}

/** One batch's finished devices, counted from the device records and nothing
 *  else (decision 0003 §8, narrowed by 0049). */
export interface FinishedStockRow {
  run_id: number;
  label: string;
  project_id: number;
  project: string;
  board: string;
  variant: string;
  run_date: string;
  status: string;
  /** devices that PASSED, counted from the device records. A batch with no
   *  device records is 0, never its typed quantity. */
  built: number;
  /** the quantity typed on the run — boards ordered or assembled, not devices */
  qty_recorded: number;
  devices_produced: number;
  /** everything on the shelf, whatever its condition */
  devices_in_stock: number;
  /** what a shipment may draw: in stock AND condition `ok` */
  devices_available: number;
  /** on the shelf but not sellable, by condition — {faulty: 32} */
  devices_held: Record<string, number>;
  devices_shipped: number;
  /** not found at a stock count (decision 0057): in no stock figure */
  devices_missing: number;
  stock: number;
  /** `stock` minus the units held back */
  available: number;
  /** the batch's average per-device cost */
  unit_cost_usd?: number | null;
  /** each unit at what it cost: its twin's price, else the batch average; a gap adds nothing */
  stock_value_usd?: number | null;
  unit_cost_pln?: number | null;
  stock_value_pln?: number | null;
  /** units on the shelf that nothing prices — a gap of a crafted batch */
  stock_uncosted?: number;
  pln_per_usd?: number | null;
}

export interface FinishedStock {
  runs: FinishedStockRow[];
  totals: {
    stock: number;
    devices_in_stock: number;
    devices_missing: number;
    /** devices that name NO batch, in every state, so no row above holds them */
    no_batch: number;
    no_batch_states: Record<string, number>;
    stock_uncosted: number;
    stock_value_usd: number | null;
    stock_value_pln: number | null;
  };
}

export interface DeviceEventRow {
  id: number;
  kind: "produced" | "allocated" | "unallocated" | "shipped" | "unshipped" | "returned" | "repaired" | "disposed" | "missing" | "found";
  at: string | null;
  actor: string;
  note: string;
  reason: string;
  auto: boolean;
  production_run_id: number | null;
  production_run: string | null;
  order_line_id: number | null;
  order_id: number | null;
  order_ref: string | null;
  customer: string | null;
  product: string | null;
  shipment_id: number | null;
  replaces_device_id: number | null;
  replaces_serial: string | null;
  cost_lines: {
    id: number;
    kind: "labour" | "material";
    amount: number;
    currency: string;
    component_id: number | null;
    qty: number;
    note: string;
  }[];
}

export interface DeviceHistory {
  device_id: number;
  state: string;
  production_run_id: number | null;
  production_run: string | null;
  events: DeviceEventRow[];
}

export function listCustomers(signal?: AbortSignal): Promise<CustomerRow[]> {
  return request(`/api/customers`, { signal });
}

export function createCustomer(body: Omit<CustomerRow, "id" | "created_at">): Promise<CustomerRow> {
  return request(`/api/customers`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) });
}

export function updateCustomer(
  id: number,
  body: Partial<Omit<CustomerRow, "id" | "created_at">>,
): Promise<CustomerRow> {
  return request(`/api/customers/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(body) });
}

export function listOrders(signal?: AbortSignal, projectId?: number): Promise<OrderRow[]> {
  return request(`/api/orders${projectId ? `?project_id=${projectId}` : ""}`, { signal });
}

/** Open order quantity against the shelf, the batches in work and the planned
 *  batches, per project. */
export interface DemandRow {
  project_id: number;
  project: string;
  open: number;
  open_orders: number;
  on_shelf: number;
  planned: number;
  planned_runs: { run_id: number; label: string; qty: number; run_date: string }[];
  /** what the batches ordered or in production will still finish */
  in_work: number;
  /** per batch: `units` live units not stock yet, `boards` not received yet */
  in_work_runs: { run_id: number; label: string; status: string; units: number; boards: number; run_date: string }[];
  shortfall: number;
  surplus: number;
}

export function getDemand(projectId?: number, signal?: AbortSignal): Promise<DemandRow[]> {
  return request(`/api/demand${projectId ? `?project_id=${projectId}` : ""}`, { signal });
}

export function createOrder(body: OrderCreate): Promise<OrderRow> {
  return request(`/api/orders`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) });
}

export function getOrder(id: number, signal?: AbortSignal): Promise<OrderRow> {
  return request(`/api/orders/${id}`, { signal });
}

export function updateOrder(id: number, body: OrderPatchBody): Promise<OrderRow> {
  return request(`/api/orders/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(body) });
}

export function deleteOrder(id: number): Promise<{ deleted: number }> {
  return request(`/api/orders/${id}`, { method: "DELETE" });
}

/** Reserve devices for an order line: reserved, not shipped (decision 0003). */
export function allocateOrderDevices(orderId: number, orderLineId: number, serials: string[]): Promise<OrderRow> {
  return request(`/api/orders/${orderId}/allocate`, jsonBody("POST", { order_line_id: orderLineId, serials }));
}

/** Give reserved devices back to stock. The history keeps both events. */
export function releaseOrderDevices(
  orderId: number,
  orderLineId: number,
  devices: { serials?: string[]; device_ids?: number[] },
): Promise<OrderRow> {
  return request(`/api/orders/${orderId}/release`, jsonBody("POST", { order_line_id: orderLineId, ...devices }));
}

export function addOrderLine(orderId: number, body: OrderLineIn): Promise<OrderRow> {
  return request(`/api/orders/${orderId}/lines`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function updateOrderLine(lineId: number, body: Partial<OrderLineIn>): Promise<OrderRow> {
  return request(`/api/order-lines/${lineId}`, {
    method: "PATCH",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function deleteOrderLine(lineId: number): Promise<OrderRow> {
  return request(`/api/order-lines/${lineId}`, { method: "DELETE" });
}

export function addOrderInvoice(orderId: number, body: InvoiceIn): Promise<OrderRow> {
  return request(`/api/orders/${orderId}/invoices`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function updateOrderInvoice(invoiceId: number, body: Partial<InvoiceIn>): Promise<OrderRow> {
  return request(`/api/order-invoices/${invoiceId}`, {
    method: "PATCH",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function deleteOrderInvoice(invoiceId: number): Promise<OrderRow> {
  return request(`/api/order-invoices/${invoiceId}`, { method: "DELETE" });
}

export function deleteShipment(shipmentId: number): Promise<OrderRow> {
  return request(`/api/shipments/${shipmentId}`, { method: "DELETE" });
}

// ---- open shipments: a box packed device by device, then sent (decision 0053)

export interface ShipmentListRow extends Omit<ShipmentRow, "devices"> {
  order_ref: string;
  customer: string;
  order_status: string;
  products: string[];
}

export interface ShipmentDetail extends ShipmentRow {
  order: OrderRow;
  /** a SENT shipment only: units heard on the fleet broker since they left */
  broker?: { heard: number; of: number; watching: boolean };
}

/** One scanned code, judged against an open box. Writes nothing. */
export interface ShipmentCheck {
  code: string;
  ok: boolean;
  device_id: number | null;
  serial: string | null;
  project: string | null;
  run_id: number | null;
  order_line_id: number | null;
  reason: string;
}

export function listShipments(status?: ShipmentStatus, signal?: AbortSignal): Promise<ShipmentListRow[]> {
  const q = status ? `?status=${status}` : "";
  return request(`/api/shipments${q}`, { signal });
}

export function openShipment(body: {
  order_id: number;
  delivery_note?: string;
  tracking?: string;
  notes?: string;
}): Promise<ShipmentDetail> {
  return request(`/api/shipments`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) });
}

export function getShipment(id: number, signal?: AbortSignal): Promise<ShipmentDetail> {
  return request(`/api/shipments/${id}`, { signal });
}

export function patchShipment(
  id: number,
  body: { delivery_note?: string; tracking?: string; notes?: string },
): Promise<ShipmentDetail> {
  return request(`/api/shipments/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(body) });
}

export function checkShipmentCodes(
  id: number,
  codes: string[],
  orderLineId?: number | null,
): Promise<ShipmentCheck[]> {
  return request(`/api/shipments/${id}/check`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ codes, order_line_id: orderLineId ?? null }),
  });
}

export function packShipment(id: number, deviceIds: number[], orderLineId?: number | null): Promise<ShipmentDetail> {
  return request(`/api/shipments/${id}/pack`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ device_ids: deviceIds, order_line_id: orderLineId ?? null }),
  });
}

/** `replaces` is the serial of a device delivered on this order; "" takes it back. */
export function markShipmentReplacement(id: number, deviceId: number, replaces: string): Promise<ShipmentDetail> {
  return request(`/api/shipments/${id}/replacement`, jsonBody("POST", { device_id: deviceId, replaces }));
}

export function unpackShipment(id: number, deviceIds: number[]): Promise<ShipmentDetail> {
  return request(`/api/shipments/${id}/unpack`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ device_ids: deviceIds }),
  });
}

export function sendShipment(
  id: number,
  body: { shipped_at?: string; delivery_note?: string; tracking?: string },
): Promise<ShipmentDetail> {
  return request(`/api/shipments/${id}/send`, { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) });
}

export function cancelShipment(id: number): Promise<ShipmentDetail> {
  return request(`/api/shipments/${id}/cancel`, { method: "POST" });
}

/** What reversing a shipment would take back (decision 0028). */
export interface ShipmentReversal {
  dry_run: boolean;
  shipment_id: number;
  order_id: number;
  devices: { device_id: number; order_line_id: number | null }[];
}

export function reverseShipment(
  shipmentId: number,
  body: { note?: string; dry_run: boolean },
): Promise<ShipmentReversal> {
  return request(`/api/shipments/${shipmentId}/reverse`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}


/** The shelf per PRODUCT, counted from the DEVICE RECORDS. */
export interface ProductStockRow {
  project_id: number;
  project: string;
  /** every device we hold, whatever condition */
  in_stock: number;
  /** condition `ok` — the only devices a shipment may draw */
  available: number;
  /** present but not sellable, by condition — {faulty: 35, prototype: 12} */
  held: Record<string, number>;
  shipped: number;
  allocated: number;
  /** not found at a stock count (decision 0057): off the shelf, location unknown */
  missing: number;
  /** each shelf device at what it cost: its twin's price, else its batch's
   *  per-device actual; a gap of a crafted batch and an unbatched device add nothing */
  value_usd: number | null;
  /** At each batch's own rate, so it is summed on the server (decision 0103). */
  value_pln: number | null;
  /** shelf devices nothing prices: no batch, a gap, or a batch with no unit cost */
  uncosted: number;
  /** devices naming no batch, in EVERY state, so no per-batch figure can see them */
  no_batch: number;
  /** the same devices by state: {in_stock: 3, shipped: 40, missing: 11} */
  no_batch_states: Record<string, number>;
  batches: number;
}

export function getProductStock(signal?: AbortSignal): Promise<{ products: ProductStockRow[] }> {
  return request("/api/finished-products", { signal });
}

export function getFinishedStock(projectId?: number, signal?: AbortSignal): Promise<FinishedStock> {
  return request(`/api/finished-stock${projectId ? `?project_id=${projectId}` : ""}`, { signal });
}

export function getDeviceHistory(deviceId: number, signal?: AbortSignal): Promise<DeviceHistory> {
  return request(`/api/devices/${deviceId}/history`, { signal });
}

export function returnDevice(
  deviceId: number,
  body: { order_line_id?: number | null; reason?: string; returned_at?: string; shipment_id?: number | null; note?: string },
): Promise<DeviceHistory> {
  return request(`/api/devices/${deviceId}/return`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function repairDevice(
  deviceId: number,
  body: {
    outcome: "to_stock" | "dispose";
    repaired_at?: string;
    cost_lines?: { kind: "labour" | "material"; amount: number; currency?: string; component_id?: number | null; qty?: number; note?: string }[];
    note?: string;
  },
): Promise<DeviceHistory> {
  return request(`/api/devices/${deviceId}/repair`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function disposeDevice(
  deviceId: number,
  body: { reason?: string; disposed_at?: string; note?: string },
): Promise<DeviceHistory> {
  return request(`/api/devices/${deviceId}/dispose`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

/** A stock count did not find this in-stock unit (decision 0057). */
export function markDeviceMissing(
  deviceId: number,
  body: { counted_at?: string; note?: string },
): Promise<DeviceHistory> {
  return request(`/api/devices/${deviceId}/missing`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

/** A missing unit turned up on our side: back to stock. */
export function markDeviceFound(
  deviceId: number,
  body: { found_at?: string; note?: string },
): Promise<DeviceHistory> {
  return request(`/api/devices/${deviceId}/found`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export interface UnshipPlan {
  dry_run: boolean;
  device_id: number;
  shipment_id: number | null;
  order_line_id: number | null;
}

/** Take this device off ONE delivery it never left on. `dry_run: true` answers
 *  with the plan; `false` writes it and answers with the new history. */
export function unshipDevice(
  deviceId: number,
  body: { shipment_id?: number | null; note?: string; dry_run: true },
): Promise<UnshipPlan>;
export function unshipDevice(
  deviceId: number,
  body: { shipment_id?: number | null; note?: string; dry_run: false },
): Promise<DeviceHistory>;
export function unshipDevice(
  deviceId: number,
  body: { shipment_id?: number | null; note?: string; dry_run: boolean },
): Promise<UnshipPlan | DeviceHistory> {
  return request(`/api/devices/${deviceId}/unship`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export function linkDevicesToRun(runId: number, body: { serials: string[]; dry_run: boolean }): Promise<{ linked: number; skipped: { id: number; reason: string }[] }> {
  return request(`/api/runs/${runId}/produced`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

// ------------------------------------------------------------------ activity
// Admin → Activity: the whole audit log, including the rows the tracker writes
// for every write call (`request`) and every database row it changed (`row.*`).
// Decision 0050; `api/app/routers/activity.py`.

export type ActivityKind = "request" | "event" | "row";

export interface ActivityRow {
  id: number;
  ts: string;
  kind: ActivityKind;
  actor: string;
  user_id: number | null;
  username: string;
  user_display: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  request_id: string | null;
  /** Free-form. A `request` row: method, path, query, status, duration_ms, ip,
   *  user_agent, auth_via. A `row.update`: column -> [old, new]. A
   *  `row.insert`/`row.delete`: column -> value. An event: whatever it wrote. */
  details: unknown;
  /** Only on a `request` row: what that request wrote besides itself. */
  counts?: { rows: number; events: number };
}

export interface ActivityPage {
  rows: ActivityRow[];
  next_before_id: number | null;
}

export function listActivity(
  opts: {
    kinds: ActivityKind[];
    who?: string;
    q?: string;
    requestId?: string;
    beforeId?: number | null;
    limit?: number;
  },
  signal?: AbortSignal,
): Promise<ActivityPage> {
  const params = new URLSearchParams();
  params.set("kind", opts.kinds.join(","));
  if (opts.who) params.set("who", opts.who);
  if (opts.q) params.set("q", opts.q);
  if (opts.requestId) params.set("request_id", opts.requestId);
  if (opts.beforeId) params.set("before_id", String(opts.beforeId));
  if (opts.limit) params.set("limit", String(opts.limit));
  return request(`/api/activity?${params.toString()}`, { signal });
}

/** The undoable batch a request ran, as Production → Write log lists it. */
export interface ActivityWriteBatch {
  id: number;
  kind: string;
  source_ref: string;
  reversed_at: string | null;
  reversed_by_batch_id: number | null;
}

export function getActivityRequest(
  requestId: string,
  signal?: AbortSignal,
): Promise<{ rows: ActivityRow[]; write_batches: ActivityWriteBatch[] }> {
  return request(`/api/activity/requests/${encodeURIComponent(requestId)}`, { signal });
}


// ----------------------------------------- production processes (0058, 0059)
// Mirrors api/app/routers/process.py, services/process.py and services/twins.py.

/** A library part (`component_id`), or a part the library does not hold —
 *  a shipping carton — named by the MPN its purchases carry (`mpn`). */
export interface ProcessInput {
  component_id?: number | null;
  mpn?: string;
  qty: number;
  /** decision 0115: the part can come out of a scrapped unit whole and go back to stock */
  salvageable?: boolean;
}

export function inputKey(i: ProcessInput): string {
  return i.component_id ? `c${i.component_id}` : `m${i.mpn ?? ""}`;
}

/** assembly / receive / step / program / mark_laser / label / finish — each
 *  kind is done at one station (`services/process.py::KINDS`). The assembly is
 *  the board's assembly at the supplier (decision 0060), recorded by a person
 *  on Batch → Process from a pre-filled draft (decision 0072). */
export type StepKind = "assembly" | "receive" | "step" | "program" | "test" | "mark_laser" | "label" | "finish";

export const STEP_STATION: Record<StepKind, string> = {
  assembly: "supplier", receive: "batch page", step: "batch page", program: "programming bench",
  test: "programming bench", mark_laser: "marking bench", label: "marking bench", finish: "batch page",
};

/** Kinds every process has exactly one of; their place is fixed. */
export const FIXED_KINDS: StepKind[] = ["assembly", "receive", "program", "finish"];

export interface ProcessStep {
  key: string;
  label?: string;
  kind: StepKind;
  station?: string;
  required?: boolean;
  /** steps sharing a group are a CHOICE: one of them is done */
  group?: string;
  /** step keys or group names a unit must have done */
  needs?: string[];
  /** step keys or group names a unit must NOT have done */
  needs_not?: string[];
  inputs?: ProcessInput[];
  /** a bench step: the deployment that says how it is done (decision 0060) */
  deployment_id?: number | null;
}

/** A deployment a bench step may name: `flash` for programming, `mark` for
 *  laser marking and labels. */
export interface ProcessDeployment {
  id: number;
  name: string;
  kind: "flash" | "test" | "mark";
  current_version_id: number | null;
  current_version_no: number | null;
}

/** The deployment kind each bench step kind may name. */
export const DEPLOYMENT_KIND_FOR: Partial<Record<StepKind, string>> = {
  program: "flash", test: "test", mark_laser: "mark", label: "mark",
};

/** A recipe for a PREPARED PART: an internal part made before it meets a
 *  device (an enclosure drilled and printed), held as a stock lot. */
export interface PreparedRecipe {
  key: string;
  label?: string;
  output_component_id: number;
  inputs: ProcessInput[];
  expected_scrap_pct?: number;
  preferred?: boolean;
}

export interface ProcessGraph {
  steps: ProcessStep[];
  route: string[];
  prepared: PreparedRecipe[];
}

export interface ProcessCheck {
  errors: string[];
  warnings: string[];
  ok: boolean;
}

export interface ProcessPartName {
  id: number;
  name: string;
  internal: boolean;
}

export interface ProcessVersionDetail {
  id: number;
  project_id: number;
  version_no: number;
  status: "draft" | "published" | "rejected";
  comment: string;
  created_by: string;
  approved_by: string | null;
  created_at: string | null;
  published_at: string | null;
  graph: ProcessGraph;
  /** component id (as a string) -> its name */
  parts: Record<string, ProcessPartName>;
  batches: { id: number; label: string }[];
  transformation_count: number;
  check?: ProcessCheck;
}

export interface ProcessVersionRow {
  id: number;
  version_no: number;
  status: string;
  comment: string;
  created_by: string;
  approved_by: string | null;
  published_at: string | null;
}

export interface StageLot {
  adjustment_id: number;
  key: string;
  component_id: number;
  date: string;
  reason: string;
  note: string;
  transformation_id: number | null;
  qty: number;
  remaining: number;
  unit_cost_usd: number;
  value_remaining_usd: number;
  open: boolean;
}

export interface PoolFigure {
  qty: number;
  value_usd: number;
  avg_usd: number;
}

export interface PreparedStock {
  component_id: number;
  name: string | null;
  recipes: string[];
  on_hand: number;
  value_usd: number;
  lots: StageLot[];
}

export interface TransformationRow {
  id: number;
  process_version_id: number;
  recipe_key: string;
  recipe_label: string;
  output_component_id: number;
  output_name: string | null;
  qty: number;
  scrap: number;
  made_at: string;
  run_id: number | null;
  run_label: string | null;
  input_value_usd: number;
  conversion_usd: number;
  unit_cost_usd: number | null;
  output_adjustment_id: number | null;
  note: string;
  actor: string;
  voided: boolean;
  void_reason: string;
  created_at: string | null;
}

export interface ProjectProcess {
  versions: ProcessVersionRow[];
  current_version_id: number | null;
  shown: ProcessVersionDetail | null;
  stock: {
    prepared: PreparedStock[];
    /** bought inputs, component id (as a string) -> name + pool figure */
    inputs: Record<string, ProcessPartName & { pool: PoolFigure }>;
  } | null;
  transformations: TransformationRow[];
  internal_parts: { id: number; name: string }[];
  deployments: ProcessDeployment[];
  /** on hand of each step input today, keyed by `inputKey` (decision 0103) */
  input_stock: Record<string, number>;
}

export function getProjectProcess(
  projectId: number, versionId: number | null, signal?: AbortSignal,
): Promise<ProjectProcess> {
  const q = versionId ? `?version_id=${versionId}` : "";
  return request(`/api/projects/${projectId}/process${q}`, { signal });
}

function jsonBody(method: string, body: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

export function composeProcessVersion(
  projectId: number, fromVersionId: number | null = null,
): Promise<ProcessVersionDetail> {
  return request(`/api/projects/${projectId}/process/versions`,
    jsonBody("POST", { from_version_id: fromVersionId }));
}

export function updateProcessDraft(
  versionId: number, body: { graph?: ProcessGraph; comment?: string },
): Promise<ProcessVersionDetail> {
  return request(`/api/process-versions/${versionId}`, jsonBody("PATCH", body));
}

/** `historical`: how older devices were made — published for their batches
 *  to pin, never the version in effect (decision 0074). */
export function publishProcessVersion(
  versionId: number, comment: string, historical = false,
): Promise<ProcessVersionDetail> {
  return request(`/api/process-versions/${versionId}/publish`, jsonBody("POST", { comment, historical }));
}

export function makeProcessCurrent(versionId: number): Promise<{
  current_version_id: number; version_no: number; previous_version_id: number | null;
}> {
  return request(`/api/process-versions/${versionId}/make-current`, { method: "POST" });
}

export interface RepinPlan {
  dry_run: boolean;
  from_version: number;
  to_version: number;
  twins: number;
  added_steps: string[];
  removed_steps: string[];
  /** steps the batch's twins have done that the target lacks — any refuses it */
  missing: { step: string; twins: number }[];
  bench_stack_missing: string[];
}

/** Move a batch to another published version of its process (decision 0074). */
export function repinRun(runId: number, versionId: number, dryRun: boolean): Promise<RepinPlan> {
  return request(`/api/runs/${runId}/process-version`, jsonBody("POST", { version_id: versionId, dry_run: dryRun }));
}

/** What a move into this batch would do (decision 0029). */
export interface RebatchPlan {
  dry_run: boolean;
  run_id: number;
  moved: { device_id: number; serial: string; from_run_id: number | null; to_run_id: number; attempts: number }[];
  skipped: { device_id: number; serial?: string; reason: string }[];
}

/** Move devices into this batch from the one they were filed against. */
export function rebatchDevices(runId: number, body: {
  serials: string[]; note: string; dry_run: boolean;
}): Promise<RebatchPlan> {
  return request(`/api/runs/${runId}/rebatch`, jsonBody("POST", body));
}

/** One row of the parts table: what was drawn against units × quantity. */
export interface RebuildPartRow {
  step: string;
  part: string;
  name: string;
  per_unit: number;
  units: number;
  need: number;
  drawn: number;
  surplus: number;
  deficit: number;
  settled: string | null;
  drawn_now: number;
  returned_usd: number;
  left_in_origin: number;
  /** present on an unsettled row: the statement it needs */
  why?: string;
}

export interface RebuildDevicePlan {
  device_id: number;
  serial: string | null;
  mac: string;
  produced: string | null;
  status: string;
  origin: string | null;
  steps: Record<string, { on?: string; by?: string; version?: string | null }>;
  lacks: string[];
  bench_says_not_done?: string[];
  price_usd?: number;
}

/** The dry run of a rebuild IS the review (decision 0075 §11). */
export interface RebuildPlan {
  dry_run: boolean;
  run_id: number;
  batch: string;
  process_version: number;
  append: boolean;
  twins: number;
  named: number;
  spares: number;
  finished: number;
  scrapped: number;
  active: number;
  /** a count on an append, the devices by name on a first rebuild */
  devices_with_a_twin_already: number | string[];
  boards_from_orders: number | null;
  more_units_than_boards: number;
  found_naming_this_batch: { twins: number; unnamed_active: number };
  origins: { from_run_id: number | null; from: string; twins: number }[];
  dates: { before_programming: string; steps_before_programming: string[] };
  recorded: { step: string; label?: string; units: number; evidence: string; clicks?: number; days?: number }[];
  not_recorded: { step: string; label: string; why: string }[];
  bench_says_not_done: Record<string, { devices: number; first: string[] }>;
  finish_lacks: string[];
  no_assembly_invoice: boolean;
  parts: RebuildPartRow[];
  unsettled: RebuildPartRow[];
  draws_added: { step: string; part: string; qty: number; usd: number }[];
  draws_returned: { step: string; part: string; qty: number }[];
  lines_whose_steps_were_not_recorded: { line_id: number; label: string; steps: string[] }[];
  left_in_origin: {
    lines: { line_id: number; label: string; plan_key: string }[];
    draws: { consumption_id: number; mpn: string }[];
    loss: { step: string; part: string; qty: number; usd: number }[];
  };
  check: {
    total_before_usd: number;
    total_usd: number;
    moved_usd: number;
    drawn_usd: number;
    returned_usd: number;
    carried_usd: number;
    from_other_batches_usd: number;
    twins: number;
    ok: boolean;
  };
  refusals: { message: string }[];
  can_write: boolean;
  device_cost_before_usd: number | null;
  /** one price when every twin costs the same, else the lowest and the highest */
  device_cost_after_usd: number | number[];
  devices: RebuildDevicePlan[];
  spare_units: { qty: number; done: string[]; note: string }[];
}

/** Everything `RebuildIn` takes. The plain fields are `version_id` and `append`;
 *  the rest arrive from the advanced box as the person typed them. */
export const REBUILD_ADVANCED_KEYS = [
  "assume", "draw", "since", "until", "costs", "spares", "settle", "tolerance", "active", "origins",
] as const;

/** Give a batch made before twins its twins (decisions 0060, 0075). */
export function rebuildRun(runId: number, body: {
  version_id?: number | null; append: boolean; dry_run: boolean; [advanced: string]: unknown;
}): Promise<RebuildPlan> {
  return request(`/api/runs/${runId}/rebuild`, jsonBody("POST", body));
}

/** One thing an undo takes back, by the way it is undone. */
export type RebuildUndoRow =
  | { kind: "journal"; batch_id: number; write: string;
      clicks: { click_id: number; step: string; label: string; made_at: string; units: number }[];
      twins_outside_the_rebuild: number }
  | { kind: "bench"; click_id: number; step: string; label: string; made_at: string;
      devices: (string | number)[]; draws: number }
  | { kind: "link"; line_id: number; click_id: number }
  | { kind: "key"; line_id: number; step: string };

export interface RebuildUndoPlan {
  dry_run: boolean;
  run_id: number;
  clicks: number;
  twins: number;
  takes_back: RebuildUndoRow[];
  rebuild_batches: number[];
  before_the_journal: boolean;
  refused: string[];
}

/** Take a rebuild back, with the live clicks that stand on its twins. */
export function undoRebuildRun(runId: number, dryRun: boolean): Promise<RebuildUndoPlan> {
  return request(`/api/runs/${runId}/rebuild/undo`, jsonBody("POST", { dry_run: dryRun }));
}

/** What linking old bench runs to their devices would do (decision 0075 §1). */
export interface BenchLinkPlan {
  dry_run: boolean;
  project_id: number;
  runs: number;
  linked: { run_id: number; kind: string; topic: string; device_id: number; serial: string | null;
            batch: string | null; started_at: string | null; status: string; marked: boolean; printed: boolean }[];
  by_batch: Record<string, number>;
  devices_with_an_active_twin: number[];
  ambiguous: { run_id: number; kind: string; topic: string; started_at: string | null; devices: number[] }[];
  unmatched: { run_id: number; kind: string; topic: string; started_at: string | null; devices: number[] }[];
  no_topic: { run_id: number; kind: string; started_at: string | null }[];
}

export function linkBenchRunsByTopic(projectId: number, dryRun: boolean): Promise<BenchLinkPlan> {
  return request(`/api/projects/${projectId}/bench-runs/link-by-topic`, jsonBody("POST", { dry_run: dryRun }));
}

export function deleteProcessDraft(versionId: number): Promise<{ deleted: number }> {
  return request(`/api/process-versions/${versionId}`, { method: "DELETE" });
}

export function createInternalPart(name: string): Promise<{ id: number; name: string }> {
  return request(`/api/internal-parts`, jsonBody("POST", { name }));
}

export interface TransformDraw {
  component_id: number;
  name: string;
  qty: number;
  unit_cost_usd: number;
  value_usd: number;
  lot_adjustment_id: number | null;
  internal: boolean;
}

export interface TransformShortage {
  component_id: number | null;
  label: string;
  needed: number;
  on_hand: number;
  short: number;
}

export interface TransformPlan {
  dry_run: boolean;
  process_version_id: number;
  version_no: number;
  recipe_key: string;
  recipe_label: string;
  output: {
    component_id: number;
    name: string | null;
    qty: number;
    scrap: number;
    value_usd: number;
    unit_cost_usd: number;
    lot_adjustment_id?: number;
  };
  made_at: string;
  run_id: number | null;
  draws: TransformDraw[];
  input_value_usd: number;
  shortages: TransformShortage[];
  problems: { component_id: number; name: string; needed?: number; short?: number; problem: string }[];
  unpriced: { component_id: number; name: string; problem: string; detail?: string }[];
  transformation_id?: number;
}

export interface TransformBody {
  recipe_key: string;
  qty: number;
  scrap?: number;
  made_at?: string;
  run_id?: number | null;
  version_id?: number | null;
  /** component id (as a string) -> the lots that input takes */
  lots?: Record<string, { adjustment_id: number; qty: number }[]> | null;
  note?: string;
  dry_run: boolean;
}

export function transformProcess(projectId: number, body: TransformBody): Promise<TransformPlan> {
  return request(`/api/projects/${projectId}/process/transform`, jsonBody("POST", body));
}

export function voidTransformation(id: number, reason: string): Promise<{ id: number; voided: boolean }> {
  return request(`/api/process-transformations/${id}/void`, jsonBody("POST", { reason }));
}

export interface BankPlan {
  dry_run: boolean;
  component_id: number;
  name: string;
  qty: number;
  unit_cost_usd: number;
  value_usd: number;
  at: string;
  lot_adjustment_id?: number;
}

export function bankStage(projectId: number, body: {
  component_id: number; qty: number; unit_cost_usd?: number; at?: string; note: string; dry_run: boolean;
}): Promise<BankPlan> {
  return request(`/api/projects/${projectId}/process/bank`, jsonBody("POST", body));
}

export interface StocktakePlan {
  dry_run: boolean;
  component_id: number;
  name: string;
  on_books: number;
  counted: number;
  delta: number;
  steps: unknown[];
}

export function stocktakeStage(projectId: number, body: {
  component_id: number; counted: number; at?: string; note: string; dry_run: boolean;
}): Promise<StocktakePlan> {
  return request(`/api/projects/${projectId}/process/stocktake`, jsonBody("POST", body));
}

export interface WriteOffPlan {
  dry_run: boolean;
  lot_adjustment_id: number;
  qty: number;
  unit_cost_usd: number;
  value_usd: number;
  charge_run_id: number | null;
  at: string;
}

export function writeOffStage(projectId: number, body: {
  lot_adjustment_id: number; qty: number; at?: string; charge_run_id?: number | null;
  note: string; dry_run: boolean;
}): Promise<WriteOffPlan> {
  return request(`/api/projects/${projectId}/process/write-off`, jsonBody("POST", body));
}

export interface CraftStack {
  /** "<batch id>:<stack key>" — the only way an unnamed twin is addressed */
  stack: string;
  run_id: number;
  run_label: string | null;
  key: string;
  done: string[];
  lots: string[];
  count: number;
  /** route steps these units can take next */
  next?: string[];
  /** every batch-page step these units can take */
  can?: string[];
}

export interface CraftDevice {
  device_id: number;
  serial: string | null;
  mac: string | null;
  status: "active" | "finished" | "scrapped";
  origin_run_id: number;
  done: string[];
  /** why it cannot be finished yet */
  missing: string[];
  /** the date of its latest finish step; null while it is not finished */
  finished_at: string | null;
  price_usd: number | null;
}

export interface CraftClick {
  id: number;
  step: string;
  label: string;
  kind: string;
  qty: number;
  chosen: string;
  made_at: string;
  actor: string;
  note: string;
  /** invoice positions that paid for this click (decision 0060), USD */
  costs_usd: number;
  /** its draws, USD */
  parts_usd: number;
  /** the journal batch that wrote it, while it can be undone (decision 0074);
   *  null for a bench click, an older click, or a closed batch */
  batch_id: number | null;
}

/** Money charged to the batch that no step claims: it stays in the origin
 *  batch cost (decision 0060). */
export interface CraftUnlinked {
  lines: { line_id: number; label: string; plan_key: string; usd: number }[];
  draws: { consumption_id: number; component_id: number | null; mpn: string; basis: string; qty: number;
           usd: number }[];
  usd: number;
}

export interface CraftAssembly {
  recorded: boolean;
  orders: string[];
  step_run_id?: number;
  made_at?: string;
  units?: number;
  chosen?: string;
  draws?: number;
  lines?: number;
}

export interface CraftView {
  run_id: number;
  /** PLN per USD at the batch's date (decision 0103). */
  pln_per_usd: number | null;
  process_version_id: number;
  version_no: number;
  graph: ProcessGraph;
  parts: Record<string, ProcessPartName>;
  /** per bought step input (component id): the alternates a step may draw in its place */
  alternates?: Record<string, StepInputAlternate[]>;
  stacks: CraftStack[];
  devices: CraftDevice[];
  gaps: { device_id: number; serial: string | null; mac: string | null }[];
  bench_stack: string | null;
  bench_left: number | null;
  bench_stacks: CraftStack[];
  origin: {
    origin_cost_usd?: number;
    scrap_carried_usd?: number;
    /** origin cost no alive twin carries (decision 0074); it blocks the close */
    uncarried_usd?: number;
    twins?: number;
    scrapped?: number;
    share_usd?: number | null;
    frozen?: boolean;
    /** the batch's own boards in, wherever they are now (processes.md) */
    received: number;
    /** the units finished in this batch */
    finished: number;
    step_costs_usd?: number;
  };
  /** the newest page of the clicks; `getCraftClicks` pages back */
  clicks: CraftClick[];
  /** how many clicks the batch holds */
  clicks_total: number;
  /** every click of each write batch on the page, so an Undo can name them all */
  writes: CraftWrites;
  /** positions linked to this batch's steps, a split one by its header —
   *  the line an unlink takes (decision 0074) */
  linked: { line_id: number; label: string; usd: number; steps: string[]; whole_steps: string[] }[];
  assembly: CraftAssembly;
  unlinked: CraftUnlinked;
  /** the process as figures, route first (decision 0103) */
  board: BoardStep[];
}

export type BoardState = "done" | "ready" | "idle" | "short" | "blocked";

export interface BoardInput {
  key: string;
  name: string;
  per_unit: number;
  on_hand: number;
  /** how many units the stock covers, its approved alternates' stock included */
  covers: number | null;
  /** approved alternates a step may draw in its place (feedback #2), with their stock */
  alternates?: (StepInputAlternate & { on_hand: number })[];
}

/** One field of the process board, computed by `twins.board`. */
export interface BoardStep {
  key: string;
  label: string;
  kind: StepKind;
  required: boolean;
  on_route: boolean;
  needs: string[];
  total: number;
  done: number;
  /** active units that meet the needs and do not have the step */
  waiting: number;
  waiting_named: number;
  waiting_unnamed: number;
  /** active units that lack the step and can still take it, plus the boards not received yet */
  still_to_do: number;
  /** `waiting`, limited by the stock of the step's parts */
  can_go: number;
  state: BoardState;
  inputs: BoardInput[];
  procedure: { id: number; name: string; version_no: number | null } | null;
}

export function getCraft(runId: number, signal?: AbortSignal): Promise<CraftView> {
  return request(`/api/runs/${runId}/craft`, { signal });
}

/** Write batch id → every click it wrote. */
export type CraftWrites = Record<string, { id: number; label: string; qty: number }[]>;

export interface CraftClickPage {
  clicks: CraftClick[];
  writes: CraftWrites;
  total: number;
  has_more: boolean;
}

/** The batch's clicks older than click `beforeId`, newest first. */
export function getCraftClicks(runId: number, beforeId: number, limit = 200, signal?: AbortSignal): Promise<CraftClickPage> {
  return request(`/api/runs/${runId}/craft/clicks?before_id=${beforeId}&limit=${limit}`, { signal });
}

/** Which units: a stack and a quantity before programming, devices after. */
export interface CraftSelection {
  stack?: string;
  qty?: number;
  device_ids?: number[];
  codes?: string[];
  chosen?: "stack" | "scanned" | "list";
}

export interface StepInputAlternate {
  component_id: number;
  name: string;
  kind: AlternateKind;
  note: string;
}

/** An alternate a step draws in place of its input (feedback #2). */
export interface StepPlanAlternate {
  input_component_id: number;
  component_id: number;
  name: string;
  qty: number;
  kind: AlternateKind;
  note: string;
  /** named in the click; false = a drop-in the step took on its own */
  chosen: boolean;
}

export interface StepPlan {
  dry_run: boolean;
  step: string;
  label: string;
  /** the units that take the step: on named devices, those not refused */
  units: number;
  /** the units the click named */
  selected: number;
  chosen: string;
  made_at: string;
  refused: { unit: string; why: string[] }[];
  draws: TransformDraw[];
  value_usd: number;
  per_unit_usd: number;
  shortages: TransformShortage[];
  problems: { component_id: number; name: string; needed?: number; problem: string }[];
  alternates?: StepPlanAlternate[];
  step_run_id?: number;
}

export function craftReceive(runId: number, body: {
  qty: number; made_at?: string; note?: string; dry_run: boolean;
}): Promise<{ qty: number; received_before: number; ordered: number; over_order: boolean;
              assembly_orders: string[] }> {
  return request(`/api/runs/${runId}/craft/receive`, jsonBody("POST", body));
}

/** The batch's cost, step by step (decision 0060). The board and its assembly
 *  are the assembly step's figures. */
export interface CostByStep {
  run_id: number;
  total_usd: number;
  steps: {
    step: string; label: string; kind: string; units: number;
    parts_usd: number; invoices_usd: number; total_usd: number; per_unit_usd: number | null;
    invoices: { plan_key: string; name: string; usd: number }[];
  }[];
  origin: { usd: number; share_usd: number | null; twins: number | null;
            lines: CraftUnlinked["lines"]; draws: CraftUnlinked["draws"] };
  board_and_assembly_usd: number | null;
  board_and_assembly_per_unit_usd: number | null;
}

export function getCostByStep(runId: number, signal?: AbortSignal): Promise<CostByStep> {
  return request(`/api/runs/${runId}/craft/cost-by-step`, { signal });
}

// ------------------------------------------- the Board assembly step (0072)
// Nothing records the assembly step by itself: not receiving the boards, not
// applying the JLC order. The person records it from "Record assembly…" on
// Batch → Process, pre-filled from the draft below, every row ticked.

export type AssemblyStatus = "no_assembly_step" | "no_twins" | "open" | "recorded";
/** Whose parts went on the board at a replaced position. */
export type AssemblySuppliedBy = "supplier" | "pool" | "both";

/** An invoice position charged to the batch and not in a step yet. */
export interface AssemblyDraftLine {
  line_id: number;
  label: string;
  plan_key: string;
  stage?: string;
  amount: number;
  currency: string;
  doc_id?: number;
  doc_number: string;
  supplier: string;
  doc_date?: string;
  /** `position`: a fee (`pcba:smt`, `fab:setup`). `supplied_part`: a part the
   *  assembler bought, already itemised on the invoice (a `pcba:parts` child).
   *  `parts_lump`: a parts total not split yet — its breakdown, when there is
   *  one, is in `parts_supplied`. Absent on `recorded.lines`. */
  kind?: "position" | "supplied_part" | "parts_lump";
  /** Same as `kind === "parts_lump"`, kept for compatibility. */
  is_parts_lump?: boolean;
}

/** A measured draw of the batch (the assembler used our stock), outside a step. */
export interface AssemblyDraftDraw {
  consumption_id: number;
  component_id: number | null;
  name: string;
  mpn: string;
  lcsc: string;
  qty: number;
  unit_cost_usd: number | null;
  value_usd: number | null;
  order?: string;
  lots?: { lot: string; qty: number }[];
}

/** One row of the supplier's BOM breakdown of an unsplit parts total. */
export interface AssemblySuppliedRow {
  parent_line_id: number;
  order: string;
  lcsc: string;
  mpn: string;
  designator: string;
  qty: number;
  unit_price: number;
  amount: number;
  source?: string;
}

/** An unsplit parts total charged to the batch. `reason` says why it has no
 *  breakdown, when it has none. */
export interface AssemblyPartsLump {
  line_id: number;
  label: string;
  amount: number;
  currency: string;
  order?: string;
  residual: number | null;
  reconciles: boolean | null;
  reason: string;
}

export interface AssemblyReplacementRow {
  designator: string;
  supplier_designator: string;
  specified_lcsc: string;
  specified_mpn: string;
  specified_component_id: number | null;
  fitted_lcsc: string;
  fitted_mpn: string;
  supplied_by: AssemblySuppliedBy | "" | null;
  supplier_source: string;
  match_type: string;
  board: string;
  variant: string;
  order: string;
  evidence: string;
}

/** Design BOM × boards — only when no JLC order is linked (another house). */
export interface AssemblyBomSuggestion {
  component_id: number | null;
  name: string;
  mpn: string;
  lcsc: string;
  designator?: string;
  qty_per_board: number;
  qty: number;
}

/** The step as it stands. */
export interface AssemblyRecorded {
  step_run_id: number;
  made_at: string;
  assembler: string;
  reference: string;
  note: string;
  units: number;
  chosen: string;
  lines: AssemblyDraftLine[];
  draws: AssemblyDraftDraw[];
  replacements: { id: number; designator: string; specified_lcsc: string; fitted_lcsc: string;
                  fitted_mpn?: string; supplied_by: string }[];
  /** Live `craft.assembly` journal batches of this run, newest first. */
  batch_ids: number[];
}

export interface AssemblyDraft {
  run_id: number;
  label: string;
  closed: boolean;
  status: AssemblyStatus;
  step: { key: string; label: string } | null;
  /** Empty (`{}`) when the process has no assembly step. */
  header: {
    assembler?: string;
    orders?: string[];
    reference?: string;
    made_at?: string;
    /** JLC's board count for the linked orders; null when unknown. */
    boards_jlc?: number | null;
    twins?: number;
    twins_not_in_step?: number;
  };
  recorded: AssemblyRecorded | null;
  lines: AssemblyDraftLine[];
  parts_from_stock: AssemblyDraftDraw[];
  parts_supplied: AssemblySuppliedRow[];
  parts_lumps: AssemblyPartsLump[];
  replacements: AssemblyReplacementRow[];
  bom_suggestion: AssemblyBomSuggestion[];
}

export function getAssemblyDraft(runId: number, signal?: AbortSignal): Promise<AssemblyDraft> {
  return request(`/api/runs/${runId}/craft/assembly/draft`, { signal });
}

export interface RecordAssemblyBody {
  dry_run: boolean;
  made_at: string;
  assembler: string;
  reference: string;
  note: string;
  line_ids: number[];
  draw_ids: number[];
  /** Our stock another assembly house used: NEW draws at the stock average. */
  parts: { component_id: number | null; mpn: string; lcsc: string; name?: string; qty: number }[];
  /** Parts the assembler bought: split each lump into these children. */
  supplied: { parent_line_id: number; lcsc: string; mpn: string; label: string; qty: number;
              unit_price: number; source?: string }[];
  replacements: {
    designator: string; supplier_designator?: string; specified_lcsc: string; specified_mpn?: string;
    specified_component_id: number | null; fitted_lcsc: string; fitted_component_id: number | null;
    fitted_mpn: string; supplied_by: AssemblySuppliedBy; supplier_source: string; board: string;
    variant: string; evidence?: string; note: string;
  }[];
}

export interface RecordAssemblyResult {
  dry_run: boolean;
  status: "recorded" | "extended";
  step_run_id: number;
  units: number;
  twins_added: number;
  lines_linked: number;
  draws_linked: number;
  draws_written: number;
  supplied_children: number;
  replacements_recorded: number;
  /** What the ticked rows left of each split parts total: charged to nobody. */
  supplied_residual?: { line_id: number; label: string; residual: number; currency: string }[];
  value_usd: { lines?: number; draws?: number; parts?: number };
  /** null on a dry run */
  batch_id: number | null;
}

/** Record the assembly step, or add to it. A dry run writes, reports the
 *  exact figures and rolls back. A real write is one journal batch, which
 *  "Undo assembly" reverses through `reverseWriteBatch`. */
export function recordAssembly(runId: number, body: RecordAssemblyBody): Promise<RecordAssemblyResult> {
  return request(`/api/runs/${runId}/craft/assembly`, jsonBody("POST", body));
}

/** Say which step click an invoice position paid for, or take the link away. */
export function craftCosts(runId: number, body: {
  step_run_ids: number[]; step_keys?: string[]; line_ids: number[]; unlink?: boolean; dry_run: boolean;
}): Promise<{ lines: { line_id: number; label: string }[];
              refused: { line_id: number; label: string; why: string }[] }> {
  return request(`/api/runs/${runId}/craft/costs`, jsonBody("POST", body));
}

/** What one scanned code is to a batch (decision 0103). */
export interface CodeCheck {
  code: string;
  device_id: number | null;
  serial: string | null;
  mac: string | null;
  ok: boolean;
  /** why it cannot be crafted here; reads after the code */
  why: string;
  status: string | null;
  done: string[];
  /** the step keys it can take now */
  can: string[];
}

export function checkCraftCodes(runId: number, codes: string[]): Promise<CodeCheck[]> {
  return request(`/api/runs/${runId}/craft/check-codes`, jsonBody("POST", { codes }));
}

export interface StepsPlan {
  dry_run: boolean;
  selected: number;
  chosen: string;
  /** one plan per step, in route order; a dry run counts the earlier steps */
  steps: StepPlan[];
  batch_id?: number;
}

/** One or more steps on one group of named devices, as one write. */
export function craftSteps(runId: number, body: {
  step_keys: string[]; device_ids: number[]; chosen: "scanned" | "list";
  made_at?: string; lots?: Record<string, number> | null; note?: string; stated?: string;
  substitutes?: Record<string, number> | null; dry_run: boolean;
}): Promise<StepsPlan> {
  return request(`/api/runs/${runId}/craft/steps`, jsonBody("POST", body));
}

export function craftStep(runId: number, body: CraftSelection & {
  step_key: string; made_at?: string; lots?: Record<string, number> | null; note?: string;
  /** why a person states a test, mark or label step no bench recorded (decision 0074) */
  stated?: string;
  /** on named devices: run on the units that can take the step, skip the refused ones */
  skip_refused?: boolean;
  /** input component id -> the approved alternate that covers what its own stock cannot */
  substitutes?: Record<string, number> | null;
  dry_run: boolean;
}): Promise<StepPlan> {
  return request(`/api/runs/${runId}/craft/step`, jsonBody("POST", body));
}

/** One part a scrapped device gives back to stock (decision 0115). */
export interface SalvageItem {
  device_id: number;
  step: string;
  component_id?: number | null;
  mpn?: string;
  qty: number;
}

/** What one named device can give back: per step, each salvageable input and
 *  the parts its click drew for it. */
export interface SalvageOption {
  device_id: number;
  device: string;
  steps: {
    step: string; label: string; click_id: number;
    inputs: {
      input: string; qty: number;
      parts: { component_id: number | null; mpn: string; name: string; drawn_per_unit: number;
        unit_cost_usd: number | null }[];
    }[];
  }[];
}

export interface ScrapPlan {
  units: number; chosen: string; disposed: number; refused: { unit: string; why: string[] }[];
  salvage_options: SalvageOption[];
  salvaged?: { device: string; step: string; component_id: number | null; mpn: string; qty: number;
    unit_cost_usd: number | null; lot: string | null }[];
  salvaged_usd?: number;
}

export function craftScrap(runId: number, body: CraftSelection & {
  reason: string; dry_run: boolean; salvage?: SalvageItem[];
}): Promise<ScrapPlan> {
  return request(`/api/runs/${runId}/craft/scrap`, jsonBody("POST", body));
}

/** Scrapped units back into work after a repair (decision 0115). */
export function craftRestore(runId: number, body: {
  device_ids: number[]; chosen: "scanned" | "list"; reason: string; dry_run: boolean;
}): Promise<{ units: number; refused: { unit: string; why: string[] }[] }> {
  return request(`/api/runs/${runId}/craft/restore`, jsonBody("POST", body));
}

/** Finished units back into work (decision 0074); they need a new finish. */
export function craftReopen(runId: number, body: {
  device_ids: number[]; chosen: "scanned" | "list"; reason: string; dry_run: boolean;
}): Promise<{ units: number; refused: { unit: string; why: string[] }[] }> {
  return request(`/api/runs/${runId}/craft/reopen`, jsonBody("POST", body));
}

/** A bench run filed against the wrong device moves to the right one, with
 *  the steps it recorded (decision 0074). `runId` is the right device's batch. */
export function craftRelink(runId: number, body: {
  programming_run_id: number; device_ids: number[]; dry_run: boolean;
}): Promise<{ programming_run_id: number; from_device: string | null; to_device: string; steps: string[];
              refused: { step: string; why: string[] }[] }> {
  return request(`/api/runs/${runId}/craft/relink`, jsonBody("POST", body));
}

/** The bench named a device from the wrong pile: it takes a twin of `stack`
 *  and its old twin goes back unnamed (decision 0074). */
export function craftSwap(runId: number, body: { device_ids: number[]; stack: string; dry_run: boolean }): Promise<{
  device: string; from_twin: number; to_twin: number; back_to_stack: string; later_steps: string[];
}> {
  return request(`/api/runs/${runId}/craft/swap`, jsonBody("POST", body));
}

export function craftFinish(runId: number, body: {
  device_ids?: number[]; codes?: string[]; chosen: "scanned" | "list"; note?: string; dry_run: boolean;
}): Promise<{ units: number; refused: { unit: string; why: string[] }[] }> {
  return request(`/api/runs/${runId}/craft/finish`, jsonBody("POST", body));
}

export function craftMerge(runId: number, body: {
  stack: string; device_ids?: number[]; codes?: string[]; chosen: "scanned" | "list"; dry_run: boolean;
}): Promise<{ units: number; stack: string }> {
  return request(`/api/runs/${runId}/craft/merge`, jsonBody("POST", body));
}

export function craftFound(runId: number, body: {
  qty?: number; done: string[]; origin_run_id: number; device_ids?: number[]; note: string;
  dry_run: boolean;
}): Promise<{ units: number; done: string[]; origin_run_id: number; named: boolean; stack?: string | null }> {
  return request(`/api/runs/${runId}/craft/found`, jsonBody("POST", body));
}

/** A step of a batch's process that a bench does (decision 0076), in route
 *  order, with the procedure its process names for it. */
export interface BenchStep {
  key: string;
  label: string;
  kind: "program" | "test" | "mark_laser" | "label";
  place: "programming_bench" | "marking_bench";
  required: boolean;
  /** null: the process names no procedure, so no bench can do the step */
  deployment: { id: number; name: string; kind: string; current_version_id: number | null } | null;
}

export interface BenchStacks {
  run_id: number;
  crafted: boolean;
  selected: string | null;
  left: number | null;
  stacks: CraftStack[];
  /** the deployment the process's program step names (decision 0060) */
  program_deployment: { deployment_id: number; name: string; current_version_id: number | null } | null;
  /** what the bench offers for this batch, and all it may run (decision 0076) */
  steps: BenchStep[];
}

export function getBenchStacks(runId: number, signal?: AbortSignal): Promise<BenchStacks> {
  return request(`/api/runs/${runId}/bench-stacks`, { signal });
}

export function setBenchStack(runId: number, stack: string | null): Promise<{
  run_id: number; stack: string | null; left?: number | null;
}> {
  return request(`/api/runs/${runId}/bench-stack`, jsonBody("PUT", { stack }));
}

export interface TwinStepRow {
  step: string;
  label: string;
  kind: string;
  process_version_id: number;
  batch: string | null;
  chosen: string;
  made_at: string;
  actor: string;
  note: string;
  parts: { component_id: number; name: string; qty: number; unit_cost_usd: number; lot: string | null }[];
  parts_usd: number;
  /** invoice positions that paid for the step, per unit (decision 0060) */
  costs: { line_id: number; label: string; plan_key: string; step_name: string; supplier: string;
           doc_number: string; usd: number;
           /** the steps one invoice paid for together, when more than one */
           shared_by: string[] }[];
  costs_usd: number;
  /** the bench run that did the step on this unit, and the deployment
   *  version it ran (decision 0074); null for a step done by hand */
  programming_run_id: number | null;
  deployment_version_id: number | null;
  /** "<deployment> v<n>" */
  deployment_version: string | null;
}

/** A passing programming run on the unit after the one that named it. */
export interface TwinReflash {
  programming_run_id: number;
  deployment_version_id: number | null;
  deployment_version: string | null;
  at: string | null;
}

/** One position of the supplier's own BOM for the board's assembly order. */
export interface TwinFitted {
  order: string;
  designator: string;
  per_board: number;
  lcsc: string;
  mpn: string;
  source: "our stock" | "supplier" | "both" | "unknown";
}

export interface TwinInfo {
  /** PLN per USD at the date of the twin's batch (decision 0103). */
  pln_per_usd: number | null;
  origin_run_id: number;
  origin_run: string | null;
  run_id: number;
  run: string | null;
  status: string;
  found: boolean;
  note: string;
  named_at: string | null;
  finished_at: string | null;
  price: { own_parts_usd: number; step_costs_usd: number; origin_share_usd: number; total_usd: number };
  steps: TwinStepRow[];
  reflashes: TwinReflash[];
  fitted: TwinFitted[];
}

export function getDeviceTwin(deviceId: number, signal?: AbortSignal): Promise<{
  device_id: number; twin: TwinInfo | null;
}> {
  return request(`/api/devices/${deviceId}/twin`, { signal });
}


/** A live transformation an invoice position can be aimed at (decision 0058 §4). */
export interface TransformationOption {
  id: number;
  project_id: number;
  project: string;
  recipe_label: string;
  made_at: string;
  qty: number;
  output_name: string | null;
}

export function listTransformations(signal?: AbortSignal): Promise<TransformationOption[]> {
  return request(`/api/process-transformations`, { signal });
}

// ---------------------------------------------------- sales invoices (0066)

export interface SalesLine {
  position?: number;
  name: string;
  qty: string | number;
  unit_net: string | number;
  vat_rate: string;
  unit: string;
  net?: string;
  vat?: string;
  gross?: string;
}

export interface SalesParty {
  name: string;
  address_l1: string;
  address_l2: string;
  nip: string;
  country?: string;
}

export interface SalesTotals {
  net: string;
  vat: string;
  gross: string;
  /** `vat_pln`: an invoice in another currency also states its VAT in PLN
   *  (FA(3) P_14_xW, decision 0084) */
  rates: Record<string, { net: string; vat: string; vat_pln?: string }>;
  vat_pln?: string;
}

/** Where a supplier document's printed invoice was read from (decisions 0084, 0085). */
export type PrintedSource =
  | { kind: "ksef"; ksef_number: string }
  | { kind: "file"; attachment_id: number; filename: string; actor: string; read_on: string;
      problems: { code: string; text: string }[]; reason: string };

export interface SalesInvoiceBody {
  title: string;
  place: string;
  seller: SalesParty;
  buyer: SalesParty;
  lines: SalesLine[];
  totals: SalesTotals;
  payment: { due_date: string | null; method: string; paid: boolean; paid_date: string | null; note: string };
  extra_info: string[];
  correction?: { of_number: string; of_date: string; of_ksef: string; reason: string;
                 before_lines: SalesLine[]; before_totals: SalesTotals | null };
  order?: { lines: SalesLine[]; totals: SalesTotals };
  /** the legal basis of a VAT exemption; FA(3) needs it for a `zw` position */
  exemption?: { basis: string; law: string };
  notes: string[];
}

export interface SalesInvoiceRow {
  id: number;
  company_id: number;
  kind: "vat" | "proforma" | "correction" | "advance" | "settlement";
  status: "draft" | "issued" | "error" | "cancelled";
  number: string;
  issue_date: string;
  sale_date: string;
  customer_id: number | null;
  buyer_nip: string;
  buyer_name: string;
  currency: string;
  net_total: string;
  vat_total: string;
  gross_total: string;
  amount_due: string;
  due_date: string;
  paid: boolean;
  paid_date: string;
  corrects_id: number | null;
  template_key: string;
  ksef_number: string;
  has_qr: boolean;
  source: string;
  created_by: string;
  overdue: boolean;
  body?: SalesInvoiceBody;
  corrected_by?: { id: number; number: string; status: string }[];
  /** The printed documents filed with the invoice (decision 0077). */
  files?: RecordFileRow[];
  /** Decision 0079: whether the accountant has this invoice. */
  accountant?: AccountantState;
}

export interface SalesInvoiceCreate {
  company_id: number;
  kind: "vat" | "proforma" | "advance";
  customer_id?: number | null;
  issue_date?: string;
  sale_date?: string;
  lines?: SalesLine[];
  payment?: { terms_days?: number; paid?: boolean; paid_date?: string | null; method?: string; note?: string };
  extra_info?: string[];
  order_lines?: SalesLine[];
  advance_gross?: string | number | null;
  /** the legal basis of a VAT exemption; FA(3) needs it for a `zw` position */
  exemption_basis?: string;
}

export interface SalesTemplate {
  id: number;
  company_id: number;
  key: string;
  description: string;
  customer_id: number | null;
  day: string;
  payment_terms_days: number;
  lines: SalesLine[];
  extra_info: string[];
  active: boolean;
}

export interface SalesProductRow {
  id: number;
  company_id: number;
  name: string;
  unit_net: string;
  vat_rate: string;
  unit: string;
  source: string;
}

export function listSalesInvoices(signal?: AbortSignal): Promise<SalesInvoiceRow[]> {
  return request("/api/sales-invoices", { signal });
}

export function getSalesInvoice(id: number, signal?: AbortSignal): Promise<SalesInvoiceRow> {
  return request(`/api/sales-invoices/${id}`, { signal });
}

export function nextSalesNumber(companyId: number, kind: string, issueDate: string): Promise<{ number: string }> {
  return request(`/api/sales-invoices/next-number?company_id=${companyId}&kind=${kind}&issue_date=${issueDate}`);
}

export function createSalesInvoice(body: SalesInvoiceCreate): Promise<SalesInvoiceRow> {
  return request("/api/sales-invoices", jsonBody("POST", body));
}

export function updateSalesInvoice(id: number, body: Record<string, unknown>): Promise<SalesInvoiceRow> {
  return request(`/api/sales-invoices/${id}`, jsonBody("PATCH", body));
}

export function cancelSalesInvoice(id: number): Promise<SalesInvoiceRow> {
  return request(`/api/sales-invoices/${id}/cancel`, { method: "POST" });
}

export function issueSalesInvoice(id: number, ksefNumber: string, xml: File | null): Promise<SalesInvoiceRow> {
  const fd = new FormData();
  if (xml) fd.append("xml", xml);
  return request(`/api/sales-invoices/${id}/issue?ksef_number=${encodeURIComponent(ksefNumber)}`,
                 { method: "POST", body: fd });
}

export function markSalesInvoicePaid(id: number, paidDate: string): Promise<SalesInvoiceRow> {
  return request(`/api/sales-invoices/${id}/paid`, jsonBody("POST", { paid_date: paidDate }));
}

export function correctSalesInvoice(id: number, reason: string): Promise<SalesInvoiceRow> {
  return request(`/api/sales-invoices/${id}/correction`, jsonBody("POST", { reason }));
}

/** Same-origin paths, for `fileHref` and plain links. */
export function salesInvoicePdfPath(id: number): string {
  return `/api/sales-invoices/${id}/pdf`;
}

export function salesInvoiceXmlPath(id: number): string {
  return `/api/sales-invoices/${id}/xml`;
}

/** Whether the accountant has a document (decision 0079). `via`: ksef, kpir, mail, manual, history, or
 *  `not_sent` — she never gets it, `ref` says why, and `ignored` is true (decision 0080). */
export interface AccountantState {
  sent: boolean;
  via: string;
  at: string;
  ref: string;
  ignored: boolean;
}

export interface AccountantRow {
  kind: "document" | "sales_invoice";
  id: number;
  date: string;
  party: string;
  number: string;
  net: number | null;
  currency: string;
  files: number;
}

export interface AccountantToSend {
  company_id: number;
  today: string;
  count: number;
  months: { month: string; deadline: string; overdue: boolean; rows: AccountantRow[] }[];
}

export function getAccountantToSend(companyId: number, signal?: AbortSignal): Promise<AccountantToSend> {
  return request(`/api/companies/${companyId}/accountant`, { signal });
}

/** The files of the to-send list as one ZIP, for a plain `<a href download>`: the
 *  browser fetches it with the session cookie. `rows` (`document:12`, `sales_invoice:5`)
 *  picks some; none means the whole list. Rows without a file are named inside it. */
export const accountantFilesUrl = (companyId: number, rows: string[] = []): string =>
  `${API_URL}/api/companies/${companyId}/accountant/files.zip${rows.length ? `?rows=${encodeURIComponent(rows.join(","))}` : ""}`;

/** Record (or, with an empty date, clear) that the accountant got these documents, or with
 *  `via: "not_sent"` and a `ref` reason that she never will (decision 0080). */
export function markAccountant(companyId: number, body: {
  document_ids?: number[]; sales_invoice_ids?: number[]; sent_at: string; via?: string; ref?: string;
}): Promise<{ marked: number }> {
  return request(`/api/companies/${companyId}/accountant`, jsonBody("POST", body));
}

/** A file kept as the evidence of a sales invoice or a tax entry (decision 0077). */
export interface RecordFileRow {
  id: number;
  filename: string;
  size_bytes: number;
  content_type: string;
  note?: string;
  uploaded_by?: string;
  uploaded_at?: string | null;
}

export function listSalesInvoiceFiles(id: number, signal?: AbortSignal): Promise<RecordFileRow[]> {
  return request(`/api/sales-invoices/${id}/files`, { signal });
}

export function uploadSalesInvoiceFile(id: number, file: File): Promise<RecordFileRow> {
  const fd = new FormData();
  fd.append("file", file);
  return request(`/api/sales-invoices/${id}/files`, { method: "POST", body: fd });
}

/** Same-origin PATH, for `viewkind.fileHref` (see `attachmentPath`). */
export function salesInvoiceFilePath(id: number, fileId: number): string {
  return `/api/sales-invoices/${id}/files/${fileId}?inline=true`;
}

/** A sales document a company issued elsewhere, as printed (decision 0077). */
export interface SalesHistoryIn {
  company_id: number;
  kind: string;
  number: string;
  issue_date: string;
  sale_date: string;
  due_date: string;
  buyer: { name: string; address_l1: string; address_l2: string; nip: string; country: string };
  currency: string;
  lines: { name: string; qty: string; unit: string; unit_net: string; vat_rate: string; net: string; vat: string }[];
  totals: { net: string; vat: string; gross: string; rates: Record<string, { net: string; vat: string }> };
  advance_numbers: string[];
  corrects_number: string;
  paid: boolean;
  paid_date: string;
  order_id: number | null;
  note: string;
}

export function recordSalesHistory(body: SalesHistoryIn): Promise<SalesInvoiceRow> {
  return request("/api/sales-invoices/history", jsonBody("POST", body));
}

/** What an import of the old script's files would do (decision 0066). */
export interface SalesImportPlan {
  dry_run: boolean;
  customers: { matched: { key: string; customer: string }[]; created: string[] };
  documents: { created: number; skipped: number };
  templates: string[];
  products: string[];
}

export function importSalesRegister(companyId: number, files: {
  register_file?: File | null; clients_file?: File | null; recurring_file?: File | null; products_file?: File | null;
}, dryRun: boolean): Promise<SalesImportPlan> {
  const fd = new FormData();
  for (const [name, file] of Object.entries(files)) if (file) fd.append(name, file);
  return request(`/api/sales-invoices/import?company_id=${companyId}&dry_run=${dryRun}`, { method: "POST", body: fd });
}

export function listTaxEntryFiles(companyId: number, entryId: number, signal?: AbortSignal): Promise<RecordFileRow[]> {
  return request(`/api/companies/${companyId}/tax-entries/${entryId}/files`, { signal });
}

export function uploadTaxEntryFile(companyId: number, entryId: number, file: File): Promise<RecordFileRow> {
  const fd = new FormData();
  fd.append("file", file);
  return request(`/api/companies/${companyId}/tax-entries/${entryId}/files`, { method: "POST", body: fd });
}

export function taxEntryFilePath(companyId: number, entryId: number, fileId: number): string {
  return `/api/companies/${companyId}/tax-entries/${entryId}/files/${fileId}?inline=true`;
}

export function listSalesTemplates(signal?: AbortSignal): Promise<SalesTemplate[]> {
  return request("/api/sales-invoice-templates", { signal });
}

export function generateFromTemplate(id: number, month: string): Promise<SalesInvoiceRow> {
  return request(`/api/sales-invoice-templates/${id}/generate`, jsonBody("POST", { month }));
}

/** What a recurring invoice's form writes. */
export type SalesTemplateIn = Omit<SalesTemplate, "id">;

export function createSalesTemplate(body: SalesTemplateIn): Promise<SalesTemplate> {
  return request("/api/sales-invoice-templates", jsonBody("POST", body));
}

/** The key and the company never change: the API refuses both. */
export function updateSalesTemplate(
  id: number,
  body: Partial<Omit<SalesTemplateIn, "company_id" | "key">>,
): Promise<SalesTemplate> {
  return request(`/api/sales-invoice-templates/${id}`, jsonBody("PATCH", body));
}

export function listSalesProducts(signal?: AbortSignal): Promise<SalesProductRow[]> {
  return request("/api/sales-products", { signal });
}

// ------------------------------------------------------------- KSeF (0067)

export interface KsefStatus {
  company_id: number;
  company: string;
  configured: boolean;
  last_sync_at: string | null;
  last_error: string;
  rate_limited_until: string | null;
  sales_read_to: string;
  purchases_read_to: string;
  counts: Record<string, number>;
}

export interface KsefInboxRow {
  id: number;
  company_id: number;
  side: "sales" | "purchase";
  ksef_number: string;
  invoice_number: string;
  invoice_type: string;
  issue_date: string;
  seller_nip: string;
  seller_name: string;
  buyer_nip: string;
  buyer_name: string;
  net: string | null;
  vat: string | null;
  gross: string | null;
  currency: string;
  has_xml: boolean;
  status: "new" | "linked" | "imported" | "skipped";
  sales_invoice_id: number | null;
  document_id: number | null;
  note: string;
  received_at: string;
}

export function getKsefStatus(signal?: AbortSignal): Promise<KsefStatus[]> {
  return request("/api/ksef/status", { signal });
}

export function setKsefToken(companyId: number, token: string): Promise<KsefStatus> {
  return request(`/api/ksef/credentials/${companyId}`, jsonBody("PUT", { token }));
}

export function runKsefSync(companyId: number): Promise<{
  fetched: Record<string, { listed: number; new: number }>; downloaded: number; linked: number;
  recorded: number; limit: string; refused?: { number: string; why: string }[];
}> {
  return request("/api/ksef/sync", jsonBody("POST", { company_id: companyId }));
}

/** Decision 0084: give documents imported from KSeF the invoice's tax data, from
 *  the XML each one stored. Writes nothing on a dry run. */
export interface KsefFillResult {
  dry_run: boolean;
  checked: number;
  filled: { document_id: number; ksef_number: string; fields: unknown }[];
  no_xml: { document_id: number; ksef_number: string }[];
  failed: { document_id: number; ksef_number: string; error: string }[];
}

export function fillKsefDocuments(dryRun: boolean): Promise<KsefFillResult> {
  return request(`/api/ksef/fill-documents?dry_run=${dryRun}`, { method: "POST" });
}

export function getKsefInbox(signal?: AbortSignal): Promise<KsefInboxRow[]> {
  return request("/api/ksef/inbox", { signal });
}

/** A supplier document typed by hand that may be the same purchase: the 409
 *  of an import lists these, and nothing is written until the person picks. */
export interface KsefDuplicateCandidate {
  id: number;
  supplier: string;
  doc_number: string;
  doc_date: string;
  total_amount: number | null;
  currency: string;
}

/** `linkTo` links the purchase to an existing document instead of importing
 *  it; `force` imports it although a hand-entered document may be the same. */
export function importKsefPurchase(
  id: number, opts: { force?: boolean; linkTo?: number } = {},
): Promise<KsefInboxRow & { document_id: number }> {
  const q = new URLSearchParams();
  if (opts.force) q.set("force", "true");
  if (opts.linkTo != null) q.set("document_id", String(opts.linkTo));
  const qs = q.toString();
  return request(`/api/ksef/inbox/${id}/import${qs ? `?${qs}` : ""}`, { method: "POST" });
}

export function skipKsefInvoice(id: number, reason: string): Promise<KsefInboxRow> {
  return request(`/api/ksef/inbox/${id}/skip`, jsonBody("POST", { reason }));
}

export function ksefXmlPath(id: number): string {
  return `/api/ksef/inbox/${id}/xml`;
}

// ---------------------------------------------------- company books (0068)

export interface BooksMonth {
  month: string;
  revenue_net: string;
  advances_net: string;
  costs_net: string;
  costs: Record<string, string>;
  income: string;
  sales_vat: string;
  purchase_vat: string;
  /** Purchase VAT the law gives no deduction for (decision 0087): notes,
   *  receipts, half of a mixed-use car's, all of a hotel's or a restaurant's. */
  purchase_vat_excluded?: string;
  vat_estimate: string;
  income_tax_estimate: string | null;
  /** The form this month is taxed under, and its effective rate if one is set (decision 0078). */
  tax_form?: string;
  tax_rate?: string | null;
  accountant: Record<string, {
    id: number; amount: string; status: string; due_date: string; paid_date: string; note: string; files?: number;
    /** Late-payment interest paid on top of `amount` (decision 0081). */
    interest?: string;
  }>;
  /** The month's late-payment interest, summed over its tax figures (decision 0081). Never a cost. */
  interest?: string;
}

export interface CompanyBooks {
  company_id: number;
  company: string;
  year: number;
  tax_form: string;
  lump_rate: string;
  legal_form?: string;
  /** The income tax the company pays, from its legal form: `pit` or `cit`. */
  income_tax?: "pit" | "cit";
  tax_periods?: TaxPeriod[];
  months: BooksMonth[];
  totals: Record<string, string>;
  overhead: Record<string, string>;
  overhead_labels: Record<string, string>;
}

export function getCompanyBooks(companyId: number, year: number, signal?: AbortSignal): Promise<CompanyBooks> {
  return request(`/api/companies/${companyId}/books?year=${year}`, { signal });
}

/** A company overhead category (decision 0091). A position stores `key`, so
 *  the key never changes; the label may. */
export interface OverheadCategory {
  key: string;
  label: string;
  /** live overhead positions that name it, over every company */
  positions: number;
  /** false for a key positions name that is not on the list (an undo put it back) */
  registered: boolean;
  /** the category a position with no category counts under; never removed */
  fallback: boolean;
}

/** A supplier document whose live positions name one overhead category. */
export interface OverheadCategoryDocument {
  id: number;
  supplier: string;
  doc_number: string;
  doc_date: string;
  currency: string;
  company_id: number | null;
  positions: number;
  net: number;
}

export function listOverheadCategories(signal?: AbortSignal): Promise<OverheadCategory[]> {
  return request(`/api/overhead-categories`, { signal });
}

export function overheadCategoryDocuments(key: string, signal?: AbortSignal): Promise<OverheadCategoryDocument[]> {
  return request(`/api/overhead-categories/${encodeURIComponent(key)}/documents`, { signal });
}

/** Admin. `key` is derived from the label when empty. */
export function createOverheadCategory(body: { label: string; key?: string }): Promise<{ key: string; label: string }> {
  return request(`/api/overhead-categories`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** Admin. The label only. */
export function relabelOverheadCategory(key: string, label: string): Promise<{ key: string; label: string }> {
  return request(`/api/overhead-categories/${encodeURIComponent(key)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ label }),
  });
}

/** Admin. Refused (409) while a live position names it. */
export function deleteOverheadCategory(key: string): Promise<{ ok: boolean }> {
  return request(`/api/overhead-categories/${encodeURIComponent(key)}`, { method: "DELETE" });
}

/** How each income-tax form reads on screen; `company_books.TAX_FORMS` holds the keys. */
export const LEGAL_FORM_TEXT: Record<string, string> = {
  sole_trader: "Sole trader (PIT)",
  company: "Company, sp. z o.o. (CIT)",
};

/** The tax forms a company of this income tax can have. */
export function taxFormsFor(incomeTax: string | undefined): [string, string][] {
  return Object.entries(TAX_FORM_TEXT).filter(([k]) => !incomeTax || (incomeTax === "cit") === k.startsWith("cit"));
}

export const TAX_FORM_TEXT: Record<string, string> = {
  pit_linear: "PIT linear 19%",
  pit_scale: "PIT scale (zasady ogólne)",
  lump: "Lump sum (ryczałt) on revenue",
  cit_9: "CIT 9%",
  cit_19: "CIT 19%",
};

/** The income-tax form FROM a quarter on (decision 0078). */
export interface TaxPeriod {
  id: number;
  from_quarter: string;
  form: string;
  rate: string | null;
  note: string;
  entered_by: string;
}

export function putTaxPeriod(companyId: number, body: {
  from_quarter: string; form: string; rate?: number | null; note?: string;
}): Promise<TaxPeriod> {
  return request(`/api/companies/${companyId}/tax-periods`, jsonBody("PUT", body));
}

export function deleteTaxPeriod(companyId: number, periodId: number): Promise<{ deleted: number }> {
  return request(`/api/companies/${companyId}/tax-periods/${periodId}`, { method: "DELETE" });
}

export function putTaxEntry(companyId: number, body: {
  period: string; kind: string; amount: number; status: string; due_date?: string; paid_date?: string; note?: string;
  interest?: number;
}): Promise<{ id: number }> {
  return request(`/api/companies/${companyId}/tax-entries`, jsonBody("PUT", body));
}

/* ---------------------------------------------- History: undo any change (0089) */

export interface ChangeGroup {
  key: string;
  at: string | null;
  until: string | null;
  user_id: number | null;
  actor: string;
  client: string;
  request: { method?: string; path?: string; status?: number } | string | null;
  rows: number;
  tables: Record<string, { inserted: number; updated: number; deleted: number }>;
  last_id: number;
  undone_by: string | null;
  undoes: string | null;
}

/** One row a request changed. NOT the change feed's `ChangeRow`: this file had both
 *  under that one name, TypeScript merged them without a word, and each screen's rows
 *  were typed with the other screen's fields as well. */
export interface JournalChange {
  id: number;
  table: string;
  op: "I" | "U" | "D";
  pk: unknown;
  old: Record<string, unknown> | null;
  new: Record<string, unknown> | null;
}

export function listChangeGroups(opts: { everyone?: boolean; before?: number; limit?: number } = {},
  signal?: AbortSignal): Promise<ChangeGroup[]> {
  const qs = new URLSearchParams();
  if (opts.everyone) qs.set("everyone", "true");
  if (opts.before) qs.set("before", String(opts.before));
  if (opts.limit) qs.set("limit", String(opts.limit));
  const tail = qs.toString();
  return request(`/api/undo/requests${tail ? `?${tail}` : ""}`, { signal });
}

export function getChangeGroup(key: string, signal?: AbortSignal): Promise<ChangeGroup & { changes: JournalChange[] }> {
  return request(`/api/undo/requests/${encodeURIComponent(key)}`, { signal });
}

export interface UndoPlan {
  key: string;
  dry_run: boolean;
  rows: number;
  refused: { why: string }[];
  undo_key?: string;
}

export function undoChangeGroup(key: string, dryRun: boolean): Promise<UndoPlan> {
  return request(`/api/undo/requests/${encodeURIComponent(key)}`, jsonBody("POST", { dry_run: dryRun }));
}

/** One recorded change of one row. On an update, `old` and `new` hold only the
 *  columns it changed; a long new value reads `{"$md5": …}` (decision 0089). */
export interface RowHistoryEntry {
  id: number;
  at: string;
  key: string;
  actor: string;
  client: string;
  op: "I" | "U" | "D";
  old: Record<string, unknown> | null;
  new: Record<string, unknown> | null;
}

/** Every recorded change of one row, newest first. A non-administrator gets
 *  only the changes their own requests made. */
export function getRowHistory(table: string, id: number, signal?: AbortSignal): Promise<RowHistoryEntry[]> {
  return request(`/api/undo/rows/${encodeURIComponent(table)}?id=${id}`, { signal });
}

/* --------------------------------------------- Library → Datasheets (0103) */

export interface DatasheetHit {
  component: string;
  datasheet: string;
  page: number;
  page_count: number;
  section: string;
  extract_kind: string;
  has_table: boolean;
  /** text with the found words in `<b>`; never set as HTML */
  snippet: string;
  /** the archived file, at this page */
  uri: string;
}

export function getDatasheetPage(id: number, page: number, signal?: AbortSignal): Promise<{
  datasheet: string; page: number; section: string; extract_kind: string; has_table: boolean; content: string;
}> {
  return request(`/api/datasheets/${id}/pages/${page}`, { signal });
}

export function getDatasheetOutline(id: number, signal?: AbortSignal): Promise<{
  datasheet: string; page_count: number | null; sections: { page: number; section: string }[];
  table_pages: number[]; drawing_pages: number[]; unreadable_pages: number[];
}> {
  return request(`/api/datasheets/${id}/outline`, { signal });
}

/** `count` is the hits returned, `total` every page that matches. They differ
 *  when the server's cap (100) or `limit` is hit, and then `truncated` is true. */
export function searchDatasheets(q: string, opts: { limit?: number; includeSuperseded?: boolean } = {},
  signal?: AbortSignal): Promise<{ query: string; hits: DatasheetHit[]; count: number; total: number; truncated: boolean }> {
  const qs = new URLSearchParams({ q });
  if (opts.limit) qs.set("limit", String(opts.limit));
  if (opts.includeSuperseded) qs.set("include_superseded", "true");
  return request(`/api/datasheets/search?${qs.toString()}`, { signal });
}

interface JobState {
  running: boolean;
  done: number;
  total: number;
  last_error: string | null;
}

export function getIndexStatus(): Promise<JobState & {
  documents_total: number; documents_indexed: number; pages_total: number; page_kinds: Record<string, number>;
}> {
  return request("/api/datasheets/index-status");
}

export function indexDatasheets(mode: "missing" | "current" | "all"): Promise<unknown> {
  return request("/api/datasheets/index", jsonBody("POST", { mode }));
}

export function stopIndexDatasheets(): Promise<unknown> {
  return request("/api/datasheets/index/stop", { method: "POST" });
}

export function getClassifyStatus(): Promise<JobState & { counts: Record<string, number> }> {
  return request("/api/datasheets/classify-status");
}

export function classifyDatasheets(mode: "missing" | "all"): Promise<unknown> {
  return request("/api/datasheets/classify", jsonBody("POST", { mode }));
}

export function getBrokenDatasheets(): Promise<{ items: Record<string, unknown>[] }> {
  return request("/api/datasheets/broken");
}

export function purgeBrokenDatasheets(): Promise<unknown> {
  return request("/api/datasheets/broken", { method: "DELETE" });
}

export function getRestamps(): Promise<{ items: Record<string, unknown>[] }> {
  return request("/api/datasheets/restamps");
}

export function collapseRestamps(): Promise<unknown> {
  return request("/api/datasheets/restamps/collapse", { method: "POST" });
}

export function getDatasheetStorage(): Promise<{
  documents: number; document_bytes: number; versions: number; documents_shared_by_several_datasheets: number;
  reclaim: { running: boolean; last_error: string | null };
}> {
  return request("/api/datasheets/storage");
}

export function reclaimDatasheetStorage(): Promise<unknown> {
  return request("/api/datasheets/storage/reclaim", { method: "POST" });
}


// ---------------------------------------------------------- office organizers
// Which box holds what (decision 0104). A box is shared by the companies; the
// pieces in it are a company's. A take is also a draw from the stock ledger.

export interface OrganizerPart {
  item_id: number;
  component_id: number | null;
  name: string;
  in_library: boolean;
  mpn: string;
  lcsc: string;
  qty: number;
  /** what the import brought with the part: its manufacturer and comment */
  note: string;
  /** only the companies that hold some; two means a take must say whose */
  companies: { id: number; name: string; qty: number }[];
  last_at: string;
  last_actor: string;
}

export interface OrganizerBoxRow {
  id: number;
  organizer: string;
  code: string;
  note: string;
  parts: OrganizerPart[];
}

export interface OrganizerOverview {
  boxes: OrganizerBoxRow[];
  organizers: { name: string; boxes: number; filled: number; pieces: number }[];
  totals: { boxes: number; filled: number; parts: number; pieces: number };
}

export interface OrganizerMoveRow {
  id: number;
  at: string;
  kind: "opening" | "count" | "take" | "move" | "clear";
  purpose: "" | "research" | "batch";
  qty: number;
  box_id: number;
  box: string;
  organizer: string;
  item_id: number;
  name: string;
  company_id: number;
  company: string;
  run_id: number | null;
  run_label: string | null;
  note: string;
  actor: string;
  unit_cost_usd: number | null;
  /** what a take cost. 0 for a piece with no purchase behind it. */
  value_usd: number | null;
}

/** The part a write names, as the overview gave it or as the picker chose it. */
export interface OrganizerPartRef {
  component_id?: number | null;
  mpn?: string;
  lcsc?: string;
}

export function getOrganizers(signal?: AbortSignal): Promise<OrganizerOverview> {
  return request("/api/organizers", { signal });
}

export function getOrganizerMoves(
  q: { box_id?: number; item_id?: number; purpose?: string; limit?: number },
  signal?: AbortSignal,
): Promise<OrganizerMoveRow[]> {
  const p = new URLSearchParams();
  if (q.box_id != null) p.set("box_id", String(q.box_id));
  if (q.item_id != null) p.set("item_id", String(q.item_id));
  if (q.purpose) p.set("purpose", q.purpose);
  if (q.limit != null) p.set("limit", String(q.limit));
  return request(`/api/organizers/moves?${p.toString()}`, { signal });
}

/** One draw for R&D, with its box when it came from one. */
export interface OrganizerResearchRow {
  id: number;
  at: string;
  name: string;
  box: string;
  qty: number;
  unit_cost_usd: number | null;
  value_usd: number;
  company_id: number | null;
  company: string;
  note: string;
  actor: string;
}

export function getOrganizerResearch(signal?: AbortSignal): Promise<{
  /** the newest rows, up to the route's limit */
  rows: OrganizerResearchRow[];
  /** over EVERY row, not only those in `rows` */
  total: { count: number; qty: number; value_usd: number };
  /** `rows` is not all of them */
  truncated: boolean;
  /** null when no PLN rate is stored: the screen then prints USD */
  pln_per_usd: number | null;
}> {
  return request("/api/organizers/research", { signal });
}

export function addOrganizerBoxes(organizer: string, codes: string[]): Promise<{
  made: { id: number; code: string }[]; batch_id: number;
}> {
  return request("/api/organizers/boxes", jsonBody("POST", { organizer, codes }));
}

export function renameOrganizer(name: string, newName: string): Promise<{ boxes: number; batch_id: number }> {
  return request("/api/organizers/rename", jsonBody("POST", { name, new_name: newName }));
}

export function countOrganizerBox(boxId: number, body: OrganizerPartRef & {
  company_id: number; qty: number; at?: string; note?: string;
}): Promise<{ changed: boolean; delta: number; found: number; written_off: number; batch_id: number }> {
  return request(`/api/organizers/boxes/${boxId}/count`, jsonBody("POST", body));
}

export function takeFromOrganizerBox(boxId: number, body: OrganizerPartRef & {
  qty: number; purpose: "research" | "batch"; company_id?: number | null; run_id?: number | null;
  at?: string; note?: string;
}): Promise<{
  company_id: number; draw_id: number | null; unit_cost_usd: number | null; value_usd: number | null;
  left: number; batch_id: number;
}> {
  return request(`/api/organizers/boxes/${boxId}/take`, jsonBody("POST", body));
}

export function moveOrganizerPart(boxId: number, body: OrganizerPartRef & {
  qty: number; to_box_id: number; company_id?: number | null; at?: string; note?: string;
}): Promise<{ left: number; batch_id: number }> {
  return request(`/api/organizers/boxes/${boxId}/move`, jsonBody("POST", body));
}

export function clearOrganizerPart(boxId: number, part: OrganizerPartRef): Promise<{ batch_id: number }> {
  return request(`/api/organizers/boxes/${boxId}/clear`, jsonBody("POST", part));
}

export function patchOrganizerBox(boxId: number, patch: { code?: string; note?: string }): Promise<{
  id: number; code: string; note: string;
}> {
  return request(`/api/organizers/boxes/${boxId}`, jsonBody("PATCH", patch));
}

/** Only a box that never held anything: the server answers 409 for any other. */
export function deleteOrganizerBox(boxId: number): Promise<{ deleted: number }> {
  return request(`/api/organizers/boxes/${boxId}`, { method: "DELETE" });
}

/** Pieces in no box. A use writes a draw with no batch, and a loss writes a scrap
 *  adjustment. The note is required: it is the only record of why. */
export function recordOrganizerUse(body: OrganizerPartRef & {
  qty: number; company_id: number; purpose: "research" | "external" | "loss"; at?: string; note: string;
}): Promise<{
  qty: number; unit_cost_usd: number; value_usd: number; batch_id: number;
  draw_id?: number; adjustment_id?: number;
}> {
  return request("/api/organizers/research", jsonBody("POST", body));
}

export interface OrganizerImportRow extends OrganizerPartRef {
  organizer: string;
  code: string;
  company_id?: number | null;
  qty?: number;
  note?: string;
}

/** What one row of a list does. The part's fields are absent on `empty_box`. */
export interface OrganizerImportPlanRow {
  organizer: string;
  code: string;
  new_box: boolean;
  status: "written" | "already_imported" | "empty_box";
  part?: string;
  company_id?: number;
  qty?: number;
  in_library?: boolean;
  pool_before?: number;
  jlc?: number;
  free_before?: number;
  /** only on `written`: the pieces no purchase covers, which enter at zero value */
  found_at_zero?: number;
}

export interface OrganizerImportResult {
  rows: OrganizerImportPlanRow[];
  totals: {
    rows: number; boxes_made: number; written: number; already_imported: number;
    pieces: number; found_rows: number; found_pieces: number;
  };
  dry_run: boolean;
  /** only when it wrote */
  batch_id?: number;
}

export function importOrganizers(body: {
  rows: OrganizerImportRow[]; at: string; source_ref?: string; dry_run: boolean;
}): Promise<OrganizerImportResult> {
  return request("/api/organizers/import", jsonBody("POST", body));
}


// ------------------------------------------------------------------ plans (decision 0107)

export type PlanNodeMode = "fixed" | "after";
export type PlanLagUnit = "days" | "workdays" | "weeks" | "months";
export type PlanParty = "ours" | "customer" | "supplier";
export type PlanSource = "" | "estimate" | "measured" | "confirmed";

/** One planned date. `after` holds references: "n:<node>", "order:<order>",
 *  "advance:<order>". */
export interface PlanNode {
  id: number;
  plan_id: number | null;
  kind: "delivery" | "batch_order" | "batch_arrival" | "po_order" | "po_arrival" | "lot" | "milestone" | "closure";
  subject_id: number | null;
  label: string;
  mode: PlanNodeMode;
  day: string;
  after: string[] | null;
  lag: number;
  lag_unit: PlanLagUnit;
  snap_weekday: number | null;
  end_day: string;
  duration_days: number | null;
  source: PlanSource;
  source_text: string;
  party: PlanParty;
  done_on: string;
  amount: number | null;
  currency: string;
  position: number;
}

export type PlanNodeIn = Partial<Omit<PlanNode, "id" | "plan_id" | "subject_id">>;

export interface PlanProjectRow {
  id: number;
  project_id: number;
  project: string;
  snapshot_mode: "fixed" | "branch";
  snapshot_id: number | null;
  branch: string;
  board: string;
  variant: string;
  line_rate_week: number | null;
}

export interface PlanAttention {
  plan_id: number;
  name: string;
  error?: string;
  counts: Partial<Record<"block" | "risk" | "decide", number>>;
  top: PlanBlocker[];
  purchases_this_week?: number;
  late_advances?: number;
  conflicts?: number;
  shortages?: number;
  broken_reservations?: number;
  public_only?: number;
}

export interface PlanRow {
  id: number;
  name: string;
  company_id: number | null;
  customer_id: number | null;
  customer: string;
  status: "draft" | "sent" | "agreed";
  sent_on: string;
  agreed_on: string;
  currency: string;
  vat_pct: number;
  advance_pct: number;
  advance_days: number;
  final_days: number;
  min_lead_months: number;
  advance_limit_net: number | null;
  /** 0 = Monday. */
  delivery_weekday: number | null;
  build_lead_days: number;
  attrition_pct: number;
  notes: string;
  reviewed: Record<string, { snapshot_id: number | null; process_version_id: number | null }>;
  created_at: string | null;
  created_by: string;
  projects: PlanProjectRow[];
  orders?: number;
  attention?: PlanAttention | null;
}

export type PlanIn = Partial<Omit<PlanRow, "id" | "customer" | "reviewed" | "created_at" | "created_by" | "projects" | "orders" | "attention">> & { name?: string };

export interface PlanFlag { code: string; text: string }

export interface PlanDelivery {
  id: number;
  qty: number;
  node_id: number | null;
  day: string;
  planned: string;
  late_days: number;
  conflict: string;
  mode: PlanNodeMode | "";
  done: boolean;
}

export interface PlanOrderLine {
  id: number;
  project_id: number;
  project: string;
  product: string;
  qty: number;
  unit_price: number;
  deliveries: PlanDelivery[];
  planned_qty: number;
  mismatch: boolean;
}

export interface PlanRealInvoice {
  number: string;
  issue_date: string;
  due_date: string;
  paid: boolean;
  paid_date: string;
  net: number;
  gross: number | null;
  sales_invoice_id?: number;
  order_invoice_id?: number;
}

export interface PlanOrder {
  id: number;
  key: string;
  order_ref: string;
  draft: boolean;
  status: string;
  order_date: string;
  advance_due: string;
  advance_due_override: string;
  advance_paid_on: string;
  advance_state: "paid" | "due" | "late";
  advance_effective: string;
  earliest_delivery: string;
  net: number;
  advance_net: number;
  advance_gross: number;
  final_net: number;
  final_gross: number;
  final_day: string;
  final_due: string;
  first_delivery: string;
  last_delivery: string;
  real_invoices: { advance: PlanRealInvoice[]; final: PlanRealInvoice[] };
  lines: PlanOrderLine[];
  flags: PlanFlag[];
}

export interface PlanBatch {
  id: number;
  label: string;
  project_id: number;
  project: string;
  qty: number;
  status: string;
  planned: boolean;
  order_node_id: number | null;
  arrival_node_id: number | null;
  order_day: string;
  arrival_day: string;
  order_late_days: number;
  arrival_late_days: number;
  order_planned: string;
  conflict: string;
  closures: string[];
  cost: number | null;
  cost_currency: string;
}

export interface PlanCoverage {
  project_id: number;
  project: string;
  short: { delivery: string; need_day: string; need: number; have: number; short: number; order: string }[];
  line_rate_week: number | null;
  over_rate: { week: string; units: number }[];
  units: number;
}

export interface PlanPoLine {
  id: number;
  component_id: number | null;
  mpn: string;
  lcsc: string;
  name: string;
  qty: number;
  unit_price: number | null;
  key?: string;
}

export interface PlanPurchase {
  id: number;
  supplier: string;
  supplier_id: number | null;
  status: "draft" | "ordered" | "received" | "cancelled";
  reference: string;
  currency: string;
  order_node_id: number | null;
  arrival_node_id: number | null;
  order_day: string;
  arrival_day: string;
  order_late_days: number;
  arrival_late_days: number;
  amount: number;
  amount_pln: number;
  proposal_key: string;
  proposal: Record<string, unknown> | null;
  lines: PlanPoLine[];
  out_of_date?: string;
  suggested_qty?: number;
  surplus?: { key: string; name: string; qty: number; value: number }[];
}

export interface PlanLotRow {
  id: number;
  project_id: number;
  recipe_key: string;
  label: string;
  qty: number;
  rate_per_day: number | null;
  workdays: number | null;
  start_node_id: number | null;
  start_day: string;
  end_day: string;
  late_days: number;
  output_component_id: number | null;
  inputs: { component_id: number | null; mpn: string; qty: number }[];
  unknown_recipe: boolean;
}

export interface PlanMilestone {
  id: number;
  kind: "milestone" | "closure";
  label: string;
  day: string;
  end_day: string;
  planned: string;
  late_days: number;
  done: boolean;
  conflict: string;
  party: PlanParty;
  source: PlanSource;
  source_text: string;
}

export interface PlanPart {
  key: string;
  component_id: number | null;
  mpn: string;
  lcsc: string;
  name: string;
  prepared: boolean;
  internal: boolean;
  need: number;
  on_hand: number;
  reserved: number;
  reserved_broken: number;
  other_reserved: number;
  in_work_other: number;
  free: number;
  jlc_public: number | null;
  incoming: number;
  from_lots: number;
  /** `public`: only JLC's public stock covers it, and nothing reserves that. */
  status: "ok" | "short" | "public";
  first_need: string;
  first_short: string;
  short: number;
  end_balance: number;
  points: { day: string; balance: number }[];
  unknown_arrivals: number;
  needs: { day: string; qty: number; why: string }[];
  supplies: { day: string; qty: number; tier: string; why: string }[];
  /** approved alternates (decision 0108) whose stock is counted in on_hand */
  alternates_on_hand?: { component_id: number; name: string; qty: number }[];
}

export interface PlanProposal {
  key: string;
  part_key: string;
  component_id: number | null;
  mpn: string;
  lcsc: string;
  name: string;
  supplier: string;
  supplier_id: number | null;
  qty: number;
  order_day: string;
  arrival_day: string;
  need_day: string;
  lead_days: number | null;
  lead_source: string;
  late: boolean;
  no_lead: boolean;
  /** The source sends this part at once (its quantity at once), not after its lead time. */
  at_once: boolean;
  /** The whole shortfall these proposals cover together. */
  of_short: number;
  /** [this one, of how many] proposals for the same shortfall. */
  split: [number, number];
  unit_price_pln: number | null;
  amount_pln: number | null;
  covered_by_po_id?: number;
  /** the part the plan needs, when this proposal buys its approved alternate (decision 0108) */
  instead_of?: string;
}

export interface PlanReservationRow {
  id: number;
  key: string;
  component_id: number | null;
  mpn: string;
  lcsc: string;
  qty: number;
  remaining: number;
  source_line_id: number | null;
  note: string;
  created_by: string;
  created_at: string;
}

export interface PlanCash {
  inflows: { day: string; net: number; key: string; paid: boolean }[];
  outflows: { day: string; net: number; label: string; kind: string }[];
  steps: { day: string; out: number; cum_out: number; cum_in: number; margin: number }[];
  lowest: { day: string; out: number; cum_out: number; cum_in: number; margin: number } | null;
  months: { month: string; advance: number; final: number; total: number; by_project: Record<string, number> }[];
  total_gross: number;
  total_net: number;
  vat_factor: number;
}

export interface PlanCustomerPartRow {
  id: number;
  name: string;
  project_id: number | null;
  per_unit: number;
  received: number;
  confirmed: boolean;
  note: string;
  needs: { need_day: string; cumulative: number }[];
  next_need: { need_day: string; cumulative: number } | null;
}

export interface PlanChange {
  project_id: number;
  first: boolean;
  snapshot_from: number | null;
  snapshot_to: number | null;
  process_from: number | null;
  process_to: number | null;
  bom: {
    added: { refs: string; qty: number; value: string; lcsc: string }[];
    removed: { refs: string; qty: number; value: string; lcsc: string }[];
    changed: { from: { refs: string; qty: number; value: string }; to: { refs: string; qty: number; value: string } }[];
    counts: { added: number; removed: number; changed: number };
  } | null;
}

export interface PlanDesign {
  project_id: number;
  project: string;
  snapshot_id: number | null;
  snapshot_ref: string;
  snapshot_sha: string;
  board: string;
  variant: string;
  process_version_id: number | null;
  process_version_no: number | null;
  bom_lines: number;
  step_inputs: number;
  recipes: { key: string; label: string; rate_per_day: number | null; output_component_id: number | null }[];
  warnings: string[];
}

export interface PlanBlocker {
  severity: "block" | "risk" | "decide";
  title: string;
  text: string;
  stops: string;
  action: string;
  by: string;
  source: string;
  /** "part:<key>" or "po:<id>", when the fix has a place. */
  link: string;
}

export interface PlanCheck { key: string; label: string; ok: boolean; items: string[]; skipped?: boolean }

export interface PlanEvent {
  day: string;
  party: PlanParty;
  kind: string;
  text: string;
  amount: number | null;
  status: "planned" | "late" | "done" | "blocked" | "fixed" | "proposal";
  project_id: number | null;
  problem: boolean;
  ref: string;
}

export interface PlanSchedule {
  today: string;
  cycle: string;
  orders: PlanOrder[];
  advances: { day: string; net: number; orders: string[] }[];
  over_limit: { day: string; net: number; orders: string[] }[];
  weeks: { day: string; by_project: Record<string, number>; total: number; orders: { order_id: number; key: string; qty: number; project_id: number }[] }[];
  batches: PlanBatch[];
  coverage: PlanCoverage[];
  purchase_orders: PlanPurchase[];
  lots: PlanLotRow[];
  milestones: PlanMilestone[];
  parts: PlanPart[];
  proposals: PlanProposal[];
  reservations: PlanReservationRow[];
  cash: PlanCash;
  customer_parts: PlanCustomerPartRow[];
  changes: PlanChange[];
  progress: { order_id: number; key: string; planned_by_today: number; shipped: number; behind: number }[];
  designs: PlanDesign[];
  checks: PlanCheck[];
  blockers: PlanBlocker[];
  agenda: PlanEvent[];
}

export interface PlanFull {
  plan: PlanRow;
  nodes: PlanNode[];
  lots: { id: number; project_id: number; recipe_key: string; label: string; qty: number; rate_per_day: number | null; duration_days: number | null; start_node_id: number | null }[];
  schedule: PlanSchedule;
}

export interface PlanDeliveryIn {
  qty: number;
  day?: string;
  mode?: PlanNodeMode | "";
  after?: string[] | null;
  lag?: number;
  lag_unit?: PlanLagUnit;
  snap_weekday?: number | null;
  source?: PlanSource;
  source_text?: string;
  done_on?: string;
}

export interface PlanOrderIn {
  plan_key?: string;
  order_ref?: string;
  order_date: string;
  advance_due?: string;
  customer_id?: number | null;
  notes?: string;
  lines: { project_id: number; product?: string; qty_ordered: number; unit_price: number; deliveries: PlanDeliveryIn[] }[];
}

/** A date step of a batch, a lot or a purchase: fixed on `day`, or after refs + lag. */
export interface PlanStepIn {
  mode?: PlanNodeMode | "";
  day?: string;
  after?: string[] | null;
  lag?: number | null;
  lag_unit?: PlanLagUnit;
  amount?: number | null;
  currency?: string;
  source?: PlanSource;
  source_text?: string;
}

export function listPlans(signal?: AbortSignal): Promise<PlanRow[]> {
  return request(`/api/plans`, { signal });
}
export function getPlansAttention(signal?: AbortSignal): Promise<PlanAttention[]> {
  return request(`/api/plans/attention`, { signal });
}
export function createPlan(body: PlanIn): Promise<PlanFull> {
  return request(`/api/plans`, jsonBody("POST", body));
}
export function getPlan(id: number, signal?: AbortSignal): Promise<PlanFull> {
  return request(`/api/plans/${id}`, { signal });
}
export function updatePlan(id: number, body: PlanIn): Promise<PlanFull> {
  return request(`/api/plans/${id}`, jsonBody("PATCH", body));
}
export function setPlanProjects(id: number, projects: Omit<PlanProjectRow, "id" | "project">[]): Promise<PlanFull> {
  return request(`/api/plans/${id}/projects`, jsonBody("PUT", { projects }));
}
export function markPlanReviewed(id: number): Promise<PlanFull> {
  return request(`/api/plans/${id}/reviewed`, { method: "POST" });
}
export interface PlanOwned {
  dry_run: boolean;
  delete: { draft_orders: { id: number; key: string }[]; planned_batches: { id: number; label: string }[]; draft_purchase_orders: { id: number; supplier: string }[]; reservations: number; lots: number; nodes: number; customer_parts: number };
  keep: { orders: { id: number; key: string }[]; batches: { id: number; label: string }[]; purchase_orders: { id: number; supplier: string; status: string }[] };
}
export function deletePlan(id: number, dryRun: boolean): Promise<PlanOwned> {
  return request(`/api/plans/${id}/delete`, jsonBody("POST", { dry_run: dryRun }));
}
export function addPlanOrder(id: number, body: PlanOrderIn): Promise<PlanFull> {
  return request(`/api/plans/${id}/orders`, jsonBody("POST", body));
}
export function updatePlanOrder(id: number, orderId: number, body: { plan_key?: string; order_date?: string; advance_due?: string; notes?: string }): Promise<PlanFull> {
  return request(`/api/plans/${id}/orders/${orderId}`, jsonBody("PATCH", body));
}
export function deletePlanOrder(id: number, orderId: number): Promise<PlanFull> {
  return request(`/api/plans/${id}/orders/${orderId}`, { method: "DELETE" });
}
export function setLineDeliveries(lineId: number, deliveries: PlanDeliveryIn[]): Promise<PlanFull> {
  return request(`/api/order-lines/${lineId}/deliveries`, jsonBody("PUT", { deliveries }));
}
export function addPlanNode(id: number, body: PlanNodeIn): Promise<PlanFull> {
  return request(`/api/plans/${id}/nodes`, jsonBody("POST", body));
}
export function updatePlanNode(nodeId: number, body: PlanNodeIn): Promise<PlanFull> {
  return request(`/api/plan-nodes/${nodeId}`, jsonBody("PATCH", body));
}
export function deletePlanNode(nodeId: number): Promise<PlanFull> {
  return request(`/api/plan-nodes/${nodeId}`, { method: "DELETE" });
}
export function addPlanBatch(id: number, body: { project_id: number; label?: string; qty: number; notes?: string; order?: PlanStepIn; arrival?: PlanStepIn; ack_review?: boolean }): Promise<PlanFull> {
  return request(`/api/plans/${id}/batches`, jsonBody("POST", body));
}
export function markPlanBatchOrdered(id: number, runId: number, orderedOn: string): Promise<PlanFull> {
  return request(`/api/plans/${id}/batches/${runId}/ordered`, jsonBody("POST", { ordered_on: orderedOn }));
}
export function deletePlanBatch(id: number, runId: number): Promise<PlanFull> {
  return request(`/api/plans/${id}/batches/${runId}`, { method: "DELETE" });
}
export function addPlanLot(id: number, body: { project_id: number; recipe_key: string; label?: string; qty: number; rate_per_day?: number | null; duration_days?: number | null; start?: PlanStepIn }): Promise<PlanFull> {
  return request(`/api/plans/${id}/lots`, jsonBody("POST", body));
}
export function updatePlanLot(lotId: number, body: { label?: string; qty?: number; rate_per_day?: number | null; duration_days?: number | null }): Promise<PlanFull> {
  return request(`/api/plan-lots/${lotId}`, jsonBody("PATCH", body));
}
export function deletePlanLot(lotId: number): Promise<PlanFull> {
  return request(`/api/plan-lots/${lotId}`, { method: "DELETE" });
}
export function acceptPlanProposals(id: number, keys: string[]): Promise<PlanFull> {
  return request(`/api/plans/${id}/proposals/accept`, jsonBody("POST", { keys }));
}
export interface PlanReservationIn { component_id?: number | null; mpn?: string; lcsc?: string; qty?: number; source_line_id?: number | null; note?: string }
export function addPlanReservations(id: number, reservations: PlanReservationIn[]): Promise<PlanFull> {
  return request(`/api/plans/${id}/reservations`, jsonBody("POST", { reservations }));
}
export function deletePlanReservation(resId: number): Promise<PlanFull> {
  return request(`/api/plan-reservations/${resId}`, { method: "DELETE" });
}
export interface ReservableLines {
  document_id: number;
  supplier: string;
  external_id: string;
  lines: { id: number; component_id: number | null; mpn: string; lcsc: string; description: string; qty: number; reserved: { plan_id: number; qty: number }[] }[];
}
export function getReservableLines(docId: number, signal?: AbortSignal): Promise<ReservableLines> {
  return request(`/api/run-documents/${docId}/reservable`, { signal });
}
export function addPlanCustomerPart(id: number, body: { project_id?: number | null; name: string; per_unit?: number; received?: number; confirmed?: boolean; note?: string }): Promise<PlanFull> {
  return request(`/api/plans/${id}/customer-parts`, jsonBody("POST", body));
}
export function updatePlanCustomerPart(cpId: number, body: { name?: string; per_unit?: number; received?: number; confirmed?: boolean; note?: string }): Promise<PlanFull> {
  return request(`/api/plan-customer-parts/${cpId}`, jsonBody("PATCH", body));
}
export function deletePlanCustomerPart(cpId: number): Promise<PlanFull> {
  return request(`/api/plan-customer-parts/${cpId}`, { method: "DELETE" });
}

export interface PurchaseOrderListRow {
  id: number;
  plan_id: number | null;
  plan: string;
  supplier: string;
  supplier_id: number | null;
  status: "draft" | "ordered" | "received" | "cancelled";
  reference: string;
  currency: string;
  lines: number;
  amount: number;
  order_day: string;
  arrival_day: string;
  names: string;
}
export interface PurchaseOrderRow {
  id: number;
  plan_id: number | null;
  plan: string;
  company_id: number | null;
  supplier_id: number | null;
  supplier: string;
  status: "draft" | "ordered" | "received" | "cancelled";
  reference: string;
  currency: string;
  ordered_on: string;
  expected_on: string;
  received_on: string;
  order_day: string;
  arrival_day: string;
  notes: string;
  document_id: number | null;
  proposal_key: string;
  proposal: Record<string, unknown> | null;
  order_node_id: number | null;
  arrival_node_id: number | null;
  created_by: string;
  created_at: string | null;
  amount: number;
  lines: PlanPoLine[];
}
export interface PurchaseOrderIn {
  plan_id?: number | null;
  company_id?: number | null;
  supplier_id?: number | null;
  supplier?: string;
  reference?: string;
  currency?: string;
  notes?: string;
  expected_on?: string;
  lines?: { component_id?: number | null; mpn?: string; lcsc?: string; name?: string; qty: number; unit_price?: number | null }[];
  order?: PlanStepIn;
  arrival?: PlanStepIn;
}
export function listPurchaseOrders(signal?: AbortSignal, opts: { status?: string; planId?: number } = {}): Promise<PurchaseOrderListRow[]> {
  const q = new URLSearchParams();
  if (opts.status) q.set("status", opts.status);
  if (opts.planId) q.set("plan_id", String(opts.planId));
  const qs = q.toString();
  return request(`/api/purchase-orders${qs ? `?${qs}` : ""}`, { signal });
}
export function createPurchaseOrder(body: PurchaseOrderIn): Promise<PurchaseOrderRow> {
  return request(`/api/purchase-orders`, jsonBody("POST", body));
}
export function getPurchaseOrder(id: number, signal?: AbortSignal): Promise<PurchaseOrderRow> {
  return request(`/api/purchase-orders/${id}`, { signal });
}
export function updatePurchaseOrder(id: number, body: Omit<PurchaseOrderIn, "plan_id" | "company_id" | "order" | "arrival"> & { status?: string; status_day?: string; document_id?: number | null; take_proposal?: boolean }): Promise<PurchaseOrderRow> {
  return request(`/api/purchase-orders/${id}`, jsonBody("PATCH", body));
}
export function deletePurchaseOrder(id: number): Promise<{ deleted: number }> {
  return request(`/api/purchase-orders/${id}`, { method: "DELETE" });
}

export function confirmOrder(id: number, body: { order_ref?: string; order_date?: string }): Promise<OrderRow> {
  return request(`/api/orders/${id}/confirm`, jsonBody("POST", body));
}
export interface OrderPlanView {
  plan_id: number | null;
  plan?: string;
  order: PlanOrder | null;
  shipped?: Record<string, number>;
}
export function getOrderDeliveries(id: number, signal?: AbortSignal): Promise<OrderPlanView> {
  return request(`/api/orders/${id}/deliveries`, { signal });
}

// ---- Approved alternates (decision 0108) -------------------------------------

export interface ComponentAlternateRow {
  id: number;
  component_id: number;
  component_name: string;
  alternate_id: number;
  alternate_name: string;
  buy: boolean;
  /** drop_in: a production step draws it on its own when the part runs short;
   *  manual: only when the step's click names it, and `note` says what to change */
  kind: AlternateKind;
  note: string;
  created_by: string;
  created_at: string;
}

export type AlternateKind = "drop_in" | "manual";

export interface AlternateBlockRow {
  id: number;
  project_id: number;
  project_name: string;
  component_id: number;
  component_name: string;
  alternate_id: number;
  alternate_name: string;
  refs: string;
  note: string;
  created_by: string;
  created_at: string;
}

export interface ComponentAlternates {
  /** parts that may replace this one */
  alternates: ComponentAlternateRow[];
  /** parts this one may replace */
  alternate_of: ComponentAlternateRow[];
  blocks: AlternateBlockRow[];
}

export function getComponentAlternates(componentId: number, signal?: AbortSignal): Promise<ComponentAlternates> {
  return request(`/api/components/${componentId}/alternates`, { signal });
}

export function approveAlternate(
  componentId: number,
  body: { alternate_id: number; buy?: boolean; kind?: AlternateKind; note?: string },
): Promise<ComponentAlternates> {
  return request(`/api/components/${componentId}/alternates`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function updateAlternate(
  componentId: number,
  rowId: number,
  body: { buy?: boolean; kind?: AlternateKind; note?: string },
): Promise<ComponentAlternates> {
  return request(`/api/components/${componentId}/alternates/${rowId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function removeAlternate(componentId: number, rowId: number): Promise<ComponentAlternates> {
  return request(`/api/components/${componentId}/alternates/${rowId}`, { method: "DELETE" });
}

export function blockAlternate(
  projectId: number,
  body: { component_id: number; alternate_id: number; refs?: string; note?: string },
): Promise<ComponentAlternates> {
  return request(`/api/projects/${projectId}/alternate-blocks`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function unblockAlternate(projectId: number, blockId: number): Promise<ComponentAlternates> {
  return request(`/api/projects/${projectId}/alternate-blocks/${blockId}`, { method: "DELETE" });
}


// ---------------------------------------------------------------- feedback
/** A bug report or feature request about the platform (`routers/feedback.py`). */
export interface FeedbackReport {
  id: number;
  kind: "bug" | "feature";
  title: string;
  body: string;
  page: string;
  status: "open" | "planned" | "done" | "declined";
  response: string;
  created_by: string;
  /** How it was filed: browser, mcp or token. */
  client: string;
  created_at: string | null;
  updated_at: string | null;
}

export function getFeedback(signal?: AbortSignal): Promise<FeedbackReport[]> {
  return request("/api/feedback", { signal });
}

export function reportFeedback(body: {
  kind: "bug" | "feature";
  title: string;
  body: string;
  page: string;
}): Promise<FeedbackReport> {
  return request("/api/feedback", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(body) });
}

export function triageFeedback(
  id: number,
  body: { status?: FeedbackReport["status"]; response?: string },
): Promise<FeedbackReport> {
  return request(`/api/feedback/${id}`, { method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify(body) });
}
