# Platform API (`api`)

FastAPI backend for Henry. Postgres is truth; `DATA_DIR/mirror` is a disposable projection.
Deep auth, publish, cost-pool and MCP rules live in
[docs/reference/backend-invariants.md](../docs/reference/backend-invariants.md).

## Running scripts & tests in the `api` container

- **Never run a script as a file without `PYTHONPATH=/srv`.** The image runs `pip install .`,
  leaving a stale `app` copy in `site-packages`. Running `python /tmp/script.py` puts `/tmp` first
  on `sys.path` and imports the stale copy. Always use either:
  ```bash
  docker compose exec -T -e PYTHONPATH=/srv api python /tmp/script.py
  # or pipe via stdin (sys.path[0] == ''):
  docker compose exec -T api python - <<'PY'
  ```
- **Tests:** `docker compose exec -T -e PYTHONPATH=/srv api python -m pytest tests -q`
  (`compose.yaml` live-mounts `./api/tests`; `pytest` is installed into the running container and
  must be reinstalled after container recreate). Role-gate tests run without DB:
  `cd api && python -m pytest tests/auth -q`.
- **Lint:** Ruff, line length 120, target py311 (`pyproject.toml`).
- **Vendored `kiutils`:** always use `api/kiutils/` (KiCad-10 patched); never install upstream.
- **Seed skills (`app/seed_skills/*.md`):** list any new file in `pyproject.toml`
  `[tool.setuptools.package-data]`.

## Reuse first — settled helpers

| Need | Reuse |
|---|---|
| Category paths / descendants | `routers/util.py` → `category_path`, `category_and_descendant_ids` |
| Live version / properties / templates | `routers/util.py` → `current_version`, `props_dict`, `resolved_value` |
| Component list loader (avoid N+1) | `routers/util.py` → `components_with_current(db)` (use returned map!) |
| Audit & acting user | `routers/util.py` → `audit(...)`, `acting_name()` (never accept actor from client) |
| Display part name | `routers/util.py` → `part_display_name(db, component_id, lcsc, mpn)` |
| File download header (UTF-8 safe) | `routers/util.py` → `content_disposition(kind, filename)` |
| String column max length | `Field(max_length=util.col_cap(Model, "col"))` |
| Free-form notes on any entity | `M.Comment` (`target_type` + `target_id`) via `routers/comments.py` |
| S-expr parse / cache | `util/sexpr.py`, `services/parse_cache.py` |
| Expose an agent tool | Tag route `openapi_extra={"x-agent-tool": "<name>"}` ([0106](../docs/decisions/0106-a-tagged-route-is-an-agent-tool.md)) or add to `services/agent_tools.py::TOOLS` — never hand-write per-tool agent routes |

## Router & query traps

- **Routers stay thin:** parse request → call `services/` → shape response.
- **List performance:** use `components_with_current(db)` and pass `cvs=live` to
  `review.states_for_components` (calling `current_version(comp)` lazy-loads entire history).
  SQLAlchemy's identity map holds weak refs — memoise hot immutable rows (like `ChecklistVersion`).
  Page large lists in SQL (`GET /api/flasher/devices`, allow-listed sorts/filters).
- **Company scope & access:** list routes filter with `companies.scope_ids(db, request)` (default
  `request: Request = None` for direct test calls). Single-record access is enforced app-wide by
  `services/access.py` — classify every new path param and `*_id` query/body key and verify with
  `tests/auth/test_company_access.py`.
- **Previews:** `/{kind}/{id}/preview.svg?v=` renders current (`v` is cache key);
  `/{kind}/{id}/versions/{n}/preview.svg` (and `.glb`) renders that immutable version.

## Core backend invariants (full detail in [backend-invariants.md](../docs/reference/backend-invariants.md))

- **Publish choke point:** every component, symbol, footprint and skill publish MUST go through
  `services/publish.py` (`publish_*_version`, then `db.expire_all()` + `refresh_mirror_for_*` after
  commit). Never mutate version rows or move `current_version_id` by hand.
- **Renames:** never mutate `Symbol.name` / `Footprint.name` directly — use `services/rename.py`.
- **Auth & roles:** `app/authgate.py::AuthGate` is pure ASGI default-deny (mounted inside CORS).
  Add/remove admin gates in lockstep with `api/tests/auth/test_role_gates.py`.
- **MCP server (`app/services/mcp_server/server.py`):** served at `/api/agent/mcp-server`, keeps
  `mcp>=2.3,<3`, bumps `SERVER_VERSION` on edit, uses `_client()` so remote `/mcp` works.

## Topic routing table (`docs/reference/` & scoped `AGENTS.md`)

Open the matching document before editing any module below:

| Topic | Modules | Document |
|---|---|---|
| Auth, publish, mirror, cost-pool, MCP server | `authgate.py`, `publish.py`, `mirror.py`, `changes.py`, `mcp_server/` | [docs/reference/backend-invariants.md](../docs/reference/backend-invariants.md) |
| Production economics, JLC sync & substitutions | `cost_state.py`, `run_actuals.py`, `stock.py`, `orders.py`, `jlc_*.py`, `supplier_parts.py` | [docs/reference/production-economics.md](../docs/reference/production-economics.md) |
| Processes, twins, crafting & bench links | `process.py`, `twins.py`, `twin_rebuild.py`, `bench_links.py` | [docs/reference/processes.md](../docs/reference/processes.md) |
| Material ledger (stock/work/units storage) | `material_ledger/` | [docs/reference/material-ledger.md](../docs/reference/material-ledger.md) |
| Office organizers | `organizers.py` | [docs/reference/organizers.md](../docs/reference/organizers.md) |
| Two companies, scope, stock split & transfers | `companies.py`, `transfers.py`, `access.py` | [docs/reference/companies.md](../docs/reference/companies.md) |
| Sales invoices, company books, KSeF | `invoicing/`, `company_books.py`, `overhead.py`, `ksef/` | [sales-invoices.md](../docs/reference/sales-invoices.md), [company-books.md](../docs/reference/company-books.md), [ksef.md](../docs/reference/ksef.md) |
| Contract planning & suppliers | `planning.py`, `plans.py`, `suppliers.py`, `ladder.py` | [planning.md](../docs/reference/planning.md), [suppliers.md](../docs/reference/suppliers.md) |
| Review axis, sanitization, checks | `signoff.py`, `review.py`, `geometry_proposals.py`, `validator.py` | [review-axis.md](../docs/reference/review-axis.md), [publish-sanitization.md](../docs/reference/publish-sanitization.md), [what-a-check-can-hold.md](../docs/reference/what-a-check-can-hold.md) |
| Datasheets | `datasheet_store.py`, `datasheet_pages.py` | [docs/reference/datasheets.md](../docs/reference/datasheets.md) |
| Projects, SPICE runs & sim models | `gitrepo.py`, `project_ops.py`, `sim_*.py`, `simmodel.py` | [projects-module.md](../docs/reference/projects-module.md), [spice-runs.md](../docs/reference/spice-runs.md), [simulation-models.md](../docs/reference/simulation-models.md) |
| Agent tools, remote MCP, change tracking | `agent_tools.py`, `mcp_remote.py`, `tracking.py` | [agent-tools.md](../docs/reference/agent-tools.md), [remote-mcp.md](../docs/reference/remote-mcp.md), [change-tracking.md](../docs/reference/change-tracking.md) |
| Fleet MQTT presence | `mqtt_monitor.py`, `mqtt_config.py` | [docs/reference/mqtt-presence.md](../docs/reference/mqtt-presence.md) |
| KiCad HTTP lib, PCM & plugins | `generator.py`, `pcm.py`, `pcm_plugin/`, `select_similar_plugin/` | [kicad-integration.md](../docs/reference/kicad-integration.md), [pcm-packaging.md](../docs/reference/pcm-packaging.md), [kicad-plugins.md](../docs/reference/kicad-plugins.md) |
| Layout Workbench KiCad plugin | `workbench_plugin/` | [workbench_plugin/AGENTS.md](app/services/workbench_plugin/AGENTS.md) |
| 2D field solver | `fieldsolver/` | [fieldsolver/AGENTS.md](app/services/fieldsolver/AGENTS.md) |
| Production flasher & bench agent | `flasher/`, `bench_agent/` | [flasher/AGENTS.md](app/services/flasher/AGENTS.md) |
