# Backend invariants (`api`)

Deep backend rules referenced from [api/AGENTS.md](../../api/AGENTS.md).

## Authentication & authorization (`authgate.py`, `routers/users.py`)

Decision [0045](../decisions/0045-configuration-is-an-administrators-surface.md).

- **`AuthGate` is pure ASGI, default-deny.** Never replace with `BaseHTTPMiddleware` (skips
  WebSockets and breaks long NDJSON streams) and never add per-route auth exemptions outside
  `_OPEN_PATHS` / `_OPEN_PREFIXES`. Pure ASGI also covers `/files` (`StaticFiles`).
- **Middleware order is reverse of reading order:** register CORS AFTER `AuthGate` so CORS wraps
  outside it and 401 responses still carry CORS headers.
- **Four credential types:** session cookie, `Authorization: Bearer`, `Authorization: Token`
  (KiCad HTTP lib), and `?t=` ONLY on `_QUERY_TOKEN_PATHS` (KiCad PCM sends no headers; query
  tokens land in access logs). Open paths still resolve identity when a credential is present (so
  `/api/auth/me` works), short-circuiting when none is sent.
- **Identity `ContextVar`:** `AuthGate` binds who is calling for `audit_log` / `row_changes`; any
  background thread spawned by a route must copy the context (see [change-tracking.md](change-tracking.md)).
- **Hashing & storage:** personal tokens (`7s_` prefix, 32 random bytes) verify via SHA-256 (fast
  path for KiCad symbol chooser) and also store Fernet-encrypted `token_enc` so Account can display
  them later. Passwords use argon2id. Legacy shared `httplib_token` / `mcp_token` are scoped to
  their prefixes only (`AUTH_LEGACY_TOKENS=false` disables them). `require_token` / `_require_auth`
  accept `request.state.user` first.
- **Admin bootstrap & LDAP:** `ADMIN_PASSWORD` creates the first admin only when `users` is empty.
  Home LDAP ([0114](../decisions/0114-a-browser-sign-in-also-takes-the-home-ldap-password.md),
  `services/ldap_login.py`) is an extra password check for accounts with `users.ldap_uid` — never
  creates accounts/roles and always refuses empty passwords.
- **No self-registration or password-reset endpoints.** Password change/reset, deactivation, or
  deletion invalidates all sessions. Self-lockout guards in `routers/users.py` prevent an admin
  from demoting/deactivating/deleting themselves or the last active admin.
- **Role gates:** `api/tests/auth/test_role_gates.py` asserts every admin-only route in BOTH
  directions. Admin-only = deployment config, other users' credentials, and shared reference data
  (`/api/settings`, `/api/users`, `/api/mqtt`, fieldsolver stackups/rules, FX writes, supplier
  register writes, overhead categories, archive-wide datasheet jobs, `/api/activity`). Gated writes
  do not imply gated reads (`GET /api/fx`, `GET /api/fx/at`, `GET /api/datasheets/fetch-status`
  stay open). `/api/git-credentials` stays open to any signed-in user ([0010](../decisions/0010-a-git-token-belongs-to-an-account.md)).
  `require_admin` returns `None` when `auth_enabled` is false — use `_actor(admin)`.

## Versioning, auto-publish & mirror refresh (`publish.py`, `rename.py`, `mirror.py`)

- **Auto-publish everywhere for library entities and skills.** Every publish goes through
  `services/publish.py` (`publish_component_version`, `publish_geometry_version`,
  `publish_skill_version`) — never set `status` or `current_version_id` by hand, or you skip
  datasheet pins, sign-off/review carry, and machine validation. `draft`/`rejected` rows are
  read-only history; deployment and process versions keep their own draft gate.
- **`current_version_id`** is a plain `Integer` (not a FK); `None` means no published version yet.
- **Prices, datasheets and suppliers are NOT `ComponentProperty` rows.** They live in
  `component_prices`, `datasheets`, `component_suppliers`. Prices are never emitted to KiCad.
- **`Footprint_Name`** lives unversioned on `Footprint.display_name` via
  `publish.set_footprint_package_name` (rebuilds symbol libs of affected categories; new footprints
  start empty so first component gets an expected unresolved-template warning).
- **`Template` resolution** (`apply_properties`) resolves `{Key}` against the final property set
  (order-independent; assumes non-nested templates).
- **Names are references, not labels.** Never mutate `Symbol.name` or `Footprint.name` directly —
  use `services/rename.py` ([0012](../decisions/0012-rename-a-footprint-or-base-symbol-in-place.md)),
  the sole caller allowed to pass `rename` to `signoff.data_carries`.
- **Mirror refresh & caching (`services/mirror.py`):** call `db.expire_all()` before any
  post-commit mirror refresh (`expire_on_commit=False` leaves preloaded `comp.versions` stale).
  `write_manifest` caches SHA-256 by `(mtime_ns, size)` and `write_symbol_libs` caches
  `7Sigma_Base.kicad_sym` by `_base_symbol_fingerprint(db)` — keep both advisory guards intact.
- **Change feed (`services/changes.py`):** list rows are lightweight; diffs load on expand via
  `GET /api/changes/{kind}/{id}`. Keyset pagination on `(ts, src, row_id)` (unparseable cursor
  starts at top). `EVENT_PREFIXES` excludes `publish`/`proposal.*` to avoid duplicates. Never
  select `Model3D.data` in feed queries.

## Cost pool, destinations, steps & closed batches (`run_actuals.py`, `supplier_parts.py`)

See also [production-economics.md](production-economics.md) and decisions
[0040](../decisions/0040-a-purchase-cannot-be-removed-from-under-its-draws.md)–[0047](../decisions/0047-the-step-says-what-a-position-is.md).

- **Two-sided pool guard:** `check_purchase_loss` delegates to `check_shortages` — never write a
  second timeline replay. `_guard_purchase_loss` runs on delete/patch/void/split/batch edit;
  `force=true` never waives it.
- **Line destinations (`run_actuals.line_destination`):** single source of priority order
  (`excluded` > `overhead` > named run > `pooled` > document default), mirrored in
  `InvoiceLinesTable.goesToOf`. Editors always write all four of `run_id`, `project_id`,
  `allocate`, `basis`. Proformas are filtered at `_pool_events`, not in `line_destination`.
- **No stored `kind` column on `run_cost_lines` ([0047](../decisions/0047-the-step-says-what-a-position-is.md)):**
  derive bucket via `cost_steps.kind_of(plan_key)` and stock test via `cost_steps.PART_STEPS` /
  `run_actuals.IS_STOCK` / `run_actuals.is_stock(li)`.
- **Closed batch lock (`run_actuals.closed_lock`):** locks direct-cost documents created before
  `closed_at` (comparing server `created_at`, never `doc_date`). Corrections are ordinary documents
  with `doc_type="correction"` and `corrects_document_id` inheriting the original FX rate. Charged
  attrition pins `unit_cost_usd` at write time.
- **Supplier-sourced parts (`supplier_parts.py`, [0041](../decisions/0041-the-supplier-parts-lump-is-a-small-bom.md)):**
  `extPrice == unitPrice * shopStock`; `componentSource` has three values (include `preSaleAndShop`);
  use `componentRealCount`, never `componentNum` (per panel). Itemised children keep `run_id` so
  they stay out of the pool. Queries over pooled purchases must use `run_actuals.pooled_part_lines`
  (and `jlc_web.is_parts_order` when comparing with JLC warehouse).
- **Batch costs vs order revenue ([0043](../decisions/0043-a-batch-costs-an-order-earns-and-a-unit-joins-them.md)):**
  denominator is `produced_counts` (never planned `qty`); a batch with no device records has `None`
  unit cost. Crafted devices carry twin price (`twins.device_costs`). Run `sale_*` columns are
  dormant history — never read them.

## MCP server (`api/app/services/mcp_server/server.py`)

Decision [0062](../decisions/0062-the-platform-runs-no-agent-of-its-own.md) (no in-platform
agent), [0088](../decisions/0088-an-agent-reaches-every-api-route-as-its-user.md),
[0106](../decisions/0106-a-tagged-route-is-an-agent-tool.md),
[0111](../decisions/0111-a-remote-mcp-endpoint-signs-in-with-google.md). Also see
[agent-tools.md](agent-tools.md) and [remote-mcp.md](remote-mcp.md).

- **Served from `GET /api/agent/mcp-server`**, run via `uv run --script` (PEP 723 deps: `mcp>=2.3,<3`,
  `httpx`). Keep the `<3` upper bound — mcp 2.0 broke 1.x decorators. Bump `SERVER_VERSION` when
  `server.py` changes.
- **Token resolution:** `KICAD_MCP_TOKEN`, else `~/.config/henry/token` (mode 600), with fallback to
  legacy `~/.config/kicad-library/token`. Never put tokens in setup prompts, `.mcp.json`, or
  `.claude/settings.json`. Personal tokens start with `7s_`; `KICAD_API_URL` is
  `https://henry.disfunction.cc` (never `disfunction.cc/lib`, which redirects).
- **Local tools (`LOCAL_TOOLS`):** `upload_model3d` (duplicates `pcm_plugin/model_paths.suggest_rel_path`
  — update both together), `attach_invoice_file`, and general-purpose `api_routes` / `api_request`
  (DELETE requires `confirm`; never add a second permission check here).
- **Remote `/mcp` (`services/mcp_remote.py`)** calls `server.py` handlers with `server.CALLER` set —
  always build HTTP clients with `_client()`.
- **Full read access + honest verifications:** new tables/services get read tools; `record_verification`
  cannot overwrite human answers and `failed` is machine-only. Production sign-off stays human-only.
