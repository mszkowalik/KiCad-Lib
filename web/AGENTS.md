# Platform Web (`web`)

React + TypeScript + Vite frontend for Henry.
Before adding any screen, tab, or button, read [docs/reference/ui-map.md](../docs/reference/ui-map.md).
Deep component, page, invoice and run-materials rules live in
[docs/reference/web-ui.md](../docs/reference/web-ui.md).
Flasher UI rules: [docs/reference/flasher-and-bench.md](../docs/reference/flasher-and-bench.md).
Simulator rules: [src/sim/AGENTS.md](src/sim/AGENTS.md).

## Style system & single stylesheet (`src/styles.css`)

- **One global stylesheet (`src/styles.css`), no CSS modules, no hardcoded colours/fonts/radii.**
  Use palette variables (`--bg`, `--surface`, `--surface-2`, `--text`, `--muted`, `--line`,
  `--accent`, `--copper`, `--ok`/`--warn`/`--err` + `-soft`, `--mono`, `--sans`, `--radius*`).
  Avoid inline `style={{…}}` except genuinely dynamic values (e.g. computed width %).
- **Dark theme is the default; test in dark.** `:root` is light, `:root[data-theme="dark"]` is dark
  (no `prefers-color-scheme` CSS rules). Every new colour token goes in both blocks.
- **Run `python3 scripts/check-css.py`** when editing `styles.css` — CI fails on unused classes
  (dynamic class names must be registered in `ALLOW`).
- **Two input sizes only:** `.text` (standard forms) and `.row-input` (compact table/toolbar rows).
  All text controls share one base rule in `styles.css` with pinned heights (34 / 26 / 22 px).
  Keep `.kv` element-qualified (`dl.kv` vs `table.kv`).

## Shared components — always reuse, never fork

| Need | Component / module |
|---|---|
| Page wrapper / loading state | `components/PageShell.tsx` (`PageShell`, `PageLoading`) |
| Labelled form fields & checkboxes | `components/Field.tsx` (`Field`, `FieldRow`, `FieldGrid`, `FieldSet`, `CheckField`) |
| Values with a unit | `components/SiInput.tsx` (one prefix ladder, RKM per quantity, SPICE `M`→`MEG`) |
| Multi-line inputs / file pickers | `components/AutoTextarea.tsx`, `components/FilePick.tsx` (sole `<input type="file">`) |
| Sortable/filterable lists | `components/DataTable.tsx` (fixed layout, single-line rows, no horizontal scroll) |
| Secondary lists (> 8 rows) & tabs | `components/FoldSection.tsx`, `components/TabStrip.tsx` |
| Atoms & navigation | `components/Ui.tsx` (`Spinner`, `ErrorBanner`, `StatusPill`, `SignoffPill`, `ReviewPill`, `LifecyclePill`, `BackLink`), `CountTile`, `CommentsPanel`, `InfoTip` |
| Modals & confirmations | `components/modal.ts` (`useModal`), `components/Dialog.tsx` (`useDialog` — **never native `alert`/`confirm`/`prompt`**; confirm **every** delete with `tone: "danger"`) |
| Previews & attachments | `GeometryPreview` / `FootprintPreview` / `GeometryDiff`, `Viewer3D`, `PdfFrame` (blob URL — nginx sends `X-Frame-Options: DENY`), `viewkind.fileHref(..., inline=true)` |
| Domain pickers & formatters | `ComponentPickDialog`, `StackupTable`, `ScanList`, `components/costs.tsx`, `src/format.ts` (totals PLN, unit prices USD, invoices native currency) |

### High-frequency UI traps

- **Every table is fixed-layout, single-line, zero horizontal scroll.** Column widths live on
  `DataTable`'s `Column.width` (summing to 100 %; CSS lengths like `"126px"` allowed for 2–3
  fixed-width columns), never in `styles.css`. Never put `display: flex` on a `<td>` (wrap an inner
  `<div>`). Size columns to fit whole `.pill`s (`td.scrollWidth - td.clientWidth`).
- **Passing checks draw nothing** (no empty "all ok" cards or spinners).
- **Tooltips (`InfoTip`, `SiInput`):** `position: fixed` placed by JS — no ancestor may carry a
  `transform`.
- **No per-property KiCad visibility UI** (curated on base symbols only; round-trip dormant columns
  untouched).
- **Tab state goes in the URL (`?tab=`)** with `useStickyState` as bare-visit fallback only.

## Data access, auth & scroll

- **All API calls go through `src/api.ts`** (`request<T>()` sends `credentials: "include"`, parses
  structured `detail.error`). Never call `fetch` directly from components.
- **Mount fetches go through `useLoad`** (`components/useLoad.ts`), not ad-hoc `AbortController`
  effects (exceptions: polls/streams/WS, server-paged `useInfiniteScroll`, debounced searches,
  blob-URL fetches).
- **Same-origin `API_URL` defaults to `""`:** never call `.startsWith(API_URL)` without checking
  non-empty first; display `apiOrigin()` in user messages.
- **Sign-in (`src/auth.tsx`):** `AuthGate` replaces the router (never `<Route path="/login">`);
  any non-auth 401 drops back to Login. Keep `Shell` free of background fetches. Gate admin UI on
  `useAuth().isAdmin` (true when `AUTH_ENABLED=0`) — courtesy only, always paired with backend
  `require_admin` + `api/tests/auth/test_role_gates.py`. No sign-up or password-reset links.
- **Scroll restoration (`src/scrollRestore.ts`):** `useScrollRestore` discovers inner scrollers; do
  not wrap `.main-solo` in extra containers.

## Build & dev container traps

- **Typecheck before finishing:** `tsc --noEmit` (node under `~/.nvm/versions/node/v22.19.0/bin` if
  needed).
- **Adding a package to `package.json`** requires renewing the anonymous `node_modules` volume:
  `docker compose up -d --build --force-recreate --renew-anon-volumes web`.
- **Vite bind-mount cache:** a newly created file on macOS can be missed by container Vite and
  served stale silently. Verify with `curl -s http://localhost:5173/src/...` or run
  `docker compose restart web`.
