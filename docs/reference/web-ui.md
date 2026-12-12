# Web UI deep rules (`web`)

Detailed component, page, invoice and run-materials rules referenced from
[web/AGENTS.md](../../web/AGENTS.md). Screen placement lives in [ui-map.md](ui-map.md).

## Style system & input details

- **Single control rule:** `input.text, select.text, textarea.text, input.row-input, ...` in
  `web/src/styles.css` owns border, background, radius, focus ring and explicit `font-size` (never
  `font: inherit`). Heights are pinned to 34 / 26 / 22 px. Appearance modifiers on inputs must be
  element-qualified (`input.mono`, `textarea.skill-textarea`) to beat `input.text` specificity.
- **Two sizes only:** `.text` (standard forms) and `.row-input` (compact table/toolbar rows).
  Modifiers compose (`num-input`, `modal-input`, `mono`). `<Field inline>` for toolbars; `<Field group>`
  for nested labels (`CheckField`, `FilePick`).
- **`.kv` is element-qualified:** `dl.kv` (two-column CSS grid) vs `table.kv` (plain table). Never
  drop the element tag; give auto-layout tables holding `.row-input` `table-layout: fixed` + widths.
- **`.card-subtitle`** is an 11 px uppercase mono qualifier (never prose — use `<p className="muted dim">`).
  **`meta-card`** is a modifier only (`card pad meta-card`).
- **Dark theme default:** written in 4 places (`users.theme` model & `main.py`, `theme.ts`,
  `index.html` pre-paint snippet reading `localStorage["ui-theme"]`). `:root` is light,
  `:root[data-theme="dark"]` is dark — no `prefers-color-scheme` CSS rules. New theme tokens go in
  both blocks. `AuthGate` applies the account's theme; pages use `useAuth().theme` / `setTheme`.
- **Page shell & scroll:** use `PageShell` / `PageLoading` (do not add wrappers around `.main-solo`,
  which `scrollRestore.ts` discovers by class + index). `useScrollRestore` discovers inner scrollers
  dynamically and pauses saving until restore settles; height-changing folds persist open state
  (`readOpen`/`writeOpen`).

## `SiInput` (`components/SiInput.tsx`, `si.ts`)

- **One prefix ladder** putting 1–999 before the decimal point (max 3 decimals; warm ⓘ tooltip
  shows exact value when rounded). Do not remember the typed unit.
- **RKM notation** (`4k7`, `4R7`, `2G4`) is enabled per quantity (`rkm: true`), never on `length`.
  `parseSi` checks exact case before lowercase (`10M` = mega, `10m` = milli).
- **SPICE strings:** `parseSpice` reads ngspice rules (`M` = milli, `MEG` = mega); `toSpice` writes
  mega as `MEG` while user input treats `M` as mega. Unitless fields get SI prefixes only when
  logarithmic (`quantityForField`, e.g. op-amp gain; never Dk or Df). `quantityForUnit` maps server
  unit strings automatically.
- **Tooltip placement:** ⓘ sits inside the input wrapper (pass size class to wrap + input). `.si-tip`
  and `InfoTip` use `position: fixed` positioned by JS (no ancestor may carry `transform`), flip to
  whichever side has room with `maxHeight` + scroll, and keep the bubble a child of the marker.
- **Stackup specifics:** copper weights validate against `COPPER_WEIGHTS` (both nominal and fab
  etched thicknesses); solder mask over trace is derived as half the thickness over substrate.

## Tables, pills, modals & previews

- **`DataTable` (`components/DataTable.tsx`):** fixed layout, widths summing to 100 % (CSS length
  strings like `"126px"` allowed for up to 2–3 hard-maximum columns like serials/timestamps).
  Widths live in `Column.width`, never in `styles.css`. `ctr`/`numeric` copy to `<th>` and clip
  overflow (no stray ellipsis on checkboxes). Never put `display: flex` on `<td>` (wrap inner
  `<div>`, give `.row-input` `flex: 1 1 auto; min-width: 0`). Empty lists must sort safely.
  `onVisibleChange` compares content element-wise. Server-paged lists (ChangesFeed, Devices) use
  `useInfiniteScroll` + `useDebounced` + `serverFilter`/`serverSort` (non-server columns stay
  `interactive: false`).
- **Pills (`Ui.tsx`):** `StatusPill`, `SignoffPill`, `ReviewPill`, `LifecyclePill` — never mix
  sign-off into `STATUS_TONES`. `.pill` is `inline-block; nowrap; align-self: center`; size column
  widths to fit whole pills (measure `td.scrollWidth - td.clientWidth`). Actor mark is one glyph
  (`actorMark`: ⚙ / 🤖 / none). Merge stacked pills in narrow cells.
- **Modals & dialogs (`modal.ts`, `Dialog.tsx`):** all overlays use `useModal` (locks body scroll
  with scrollbar padding, closes on backdrop `mousedown` and document `Escape`, stack-aware; pass
  `null` onClose for mandatory prompts like SIM PIN). Never call native `alert`/`confirm`/`prompt`;
  every destructive delete calls `dialog.confirm(..., { tone: "danger" })` naming the target.
  `dialog.select` handles fixed-choice prompts.
- **Folds (`FoldSection.tsx`):** secondary lists fold above `FOLD_LIMIT = 8` with up to 4
  `StatChip`s (amber/red chips surface problems). Whole row head is clickable (`.note-head.clickable`);
  never auto-open folds by state. Passing checks draw nothing (no "22/22 ok" card or empty spinner).
- **Previews (`GeometryPreview`, `GeometryDiff`, `Viewer3D`, `PdfFrame`):**
  - All KiCad symbol/footprint previews use `GeometryPreview` (canvas `--kicad-canvas` for symbols,
    `board` prop / `--kicad-board-canvas` for footprints; `FootprintPreview` owns the 2D/3D switch).
    Always include version in URL (`templatePreviewUrl(kind, id, versionId)`). Send
    `credentials: "include"` on fetch / `crossOrigin="use-credentials"` on cross-origin `<img>`.
    Multi-unit symbols page via `X-Unit-Count` + `UnitPager`. Inside flex columns, `.preview-fill`
    needs `flex: none` alongside explicit height.
  - `GeometryDiff` flattens each SVG against opaque black in `.diff-layer` before `mix-blend-mode:
    difference` and centres layers explicitly.
  - `PdfFrame` fetches bytes and frames a `blob:` URL (shared nginx sends `X-Frame-Options: DENY`).
  - Attachments link through `viewkind.fileHref(path, filename)` with `inline=true` and `target="_blank"`.
  - `RecordFiles` renders append-only file lists ([0077](../decisions/0077-a-record-keeps-its-files-and-a-company-its-issued-history.md)).
- **`StackupTable`:** deliberately not a `DataTable` (layer order is physical). Server supplies
  aligned `field_state.stack_rows`; board colour is passed in with WCAG-contrasting text colour.
- **`ComponentPickDialog`:** single library part picker everywhere. Seed with MPN alone; `onPick`
  returns `(id, mpn)` without writing, omitting `onPick` patches the cost line. Offer
  `allowFreeText` only for supplier-sourced parts.
- **`GeometryPaste`:** single widget for symbol/footprint edit and create (publishes immediately,
  preview revokes blob URLs, `minor_change` defaults unticked).
- **`ChangesFeed`:** groups rows by subject name (`groupRows`); fetches diff on expand only.

## Page-specific invariants (`pages/`, `components/invoices/`, `components/run/`)

- **Account vs Admin:** `/account` holds own password (`POST /api/auth/password`), own tokens, git
  credentials, KiCad URLs/MCP card; `/admin` holds `TABS` for deployment & other users. Never show
  an unchecked git credential as working; print `token_source` on projects.
- **Navigation & URLs:** tabs live in `?tab=` (`useStickyState` fallback only); `BackLink` calls
  `navigate(-1)` with required `to` fallback. Keep legacy route redirects (`Moved` in `App.tsx`).
- **Reviews & Checklists:** `waitsForReview` (`Ui.tsx`) is the single "needs review" test (excludes
  sign-off). Review card has no edit mode (inline staging, attention-sorted on saved state,
  standing exceptions drawn on the row via `exception_id` with fallback block for orphaned ones).
  `Checklists.tsx` is one `DataTable` across all scopes with inline draft first row, declarative
  checks whose text is server-generated, and per-scope publishing by `(kind, category)`.
- **Datasheets on ComponentDetail:** `.ds-file` (our archive) gets primary visual weight; `.ds-origin`
  is "original" link; `.ds-row` wraps. `TextLayerTag` renders server `text_layer` directly.
- **Batches (`RunDetail.tsx`, `Runs.tsx`):** edited only on `/production/batches/:id` (planned
  batches edited on Plan Setup). Batch card edits behind "Edit…" + Save/Cancel sending diff only
  (denominators `qty`/`qty_good` never live-PATCH per keystroke). `RunsTab` = per-project list;
  `Runs.tsx` = cross-project list.
- **Run materials (`components/run/`):** match batch-scoped supply on FITTED part above the
  `cons`/`subs` guard; `SupplyCoverage` runs double-supply check even when `known: false`; fully
  substituted positions render as 2 rows (design row with `used = 0` and no delta + stand-in row
  named from library > invoice MPN > typed string via `subName`); `source` reads "chosen in the
  order" / "recorded here"; use single glyphs (`⇄`, `↳`) and merged supply pills so cells never clip.
- **Invoices (`components/invoices/`):** `InvoiceLinesTable` handles both `draft` and `saved`
  ("Edit this invoice" saves header + all lines in one transaction). `goesToOf` mirrors
  `run_actuals.line_destination`. Header rows are non-editable and fold (parts headers start
  folded). `SplitLineDialog` edits shares in place, rounds calculated amounts down to 4 decimals,
  uses Qty/Unit (not %) for part lines, and requires `<ExcludeReasonInput>` for `excluded`.
  `SalesLinesEditor` strips commas via `linesBody`. JLC `RunPicker` always offers every batch
  (shortlist first); distinguish `pasteNumber` (fabricated) vs `allPatchNum` (assembled).
- **Orders, Shelf & Shipments:** `FinishedDevices` has two separate cuts (per product via
  `/api/finished-products` including `no_batch`, and per batch via `/api/finished-stock` counting
  recorded devices only, listing all built batches even when empty). Supply counts sellable (`ok`)
  units only. Shipments are Pack -> Send (`ScanList` keeps focus, never steals it with a dialog);
  on open shipments `devices`/`qty` are packed units (gate "Take back" on `status === "sent"` and
  Delete on `sh.deletable`).
