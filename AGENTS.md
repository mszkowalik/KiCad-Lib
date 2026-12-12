# Henry — the 7Sigma platform

Web-hosted KiCad component library, production/economics platform, circuit & field simulator, and
KiCad PCM repository (`https://henry.disfunction.cc`, decision
[0101](docs/decisions/0101-the-platform-is-henry-on-its-own-hostname.md)).

**Postgres is the source of truth.** The file mirror under `DATA_DIR/mirror` is a disposable
projection; the legacy YAML pipeline lives only on the `archive/yaml-library` branch. The platform
runs no in-app agent — agents connect over MCP only (decision
[0062](docs/decisions/0062-the-platform-runs-no-agent-of-its-own.md)).

## Where the rules live

Read the scoped `AGENTS.md` (symlinked as `CLAUDE.md`) next to the code you touch, and the topic
page in [docs/reference/index.md](docs/reference/index.md). Never copy a rule into two files.

| Path | Scope |
|---|---|
| [api/AGENTS.md](api/AGENTS.md) | FastAPI backend, routers, services, auth/company gates, MCP server |
| [api/app/services/flasher/AGENTS.md](api/app/services/flasher/AGENTS.md) | Production flasher engine, bench agent, procedures |
| [api/app/services/fieldsolver/AGENTS.md](api/app/services/fieldsolver/AGENTS.md) | 2D quasi-TEM field solver (server + KiCad plugin) |
| [api/app/services/workbench_plugin/AGENTS.md](api/app/services/workbench_plugin/AGENTS.md) | Layout Workbench KiCad IPC plugin & golden tests |
| [web/AGENTS.md](web/AGENTS.md) | React + Vite UI, style system, shared components, pages |
| [web/src/sim/AGENTS.md](web/src/sim/AGENTS.md) | Browser circuit simulator, schematic renderer, sketch editor, field UI |
| [docs/reference/index.md](docs/reference/index.md) | Long-form architecture & domain reference pages |
| [docs/decisions/index.md](docs/decisions/index.md) | Architecture Decision Records (MADR, append-only) |

## Skills — Postgres is the source of truth

Component/library conventions live in Postgres **skill documents** mirrored to
`.claude/skills/kicad-<name>/SKILL.md` (stamped with `<!-- platform-skill: <name> vN -->`).

1. Before library work, call `list_skills` (MCP: `henry`).
2. If a local stamp is behind, call `get_skill(name)` and refresh `SKILL.md` (keep frontmatter,
   update stamp). Never treat a stale local copy as authoritative.
3. To change a convention, call `propose_skill_update(skill_name, content, comment)` — note the
   argument is `skill_name` (not `name`), and `content` is the body only without frontmatter/stamp.
   Writes **auto-publish immediately**. Then refresh the local file.

## Deployment traps (`compose.yaml`, `compose.prod.yaml`, `.github/workflows/images.yml`)

Full rules: [docs/reference/deployment.md](docs/reference/deployment.md). Images are `linux/amd64`
only; `api/app` and `web/` live-mount in dev.

- **Same-origin UI:** `web/src/api.ts` must default `API_URL` to `""`.
- **`compose.yaml` web service** must keep `target: dev`.
- **`render/` carries byte-identical copies of five files** from `api/app/services/` — edit both or
  CI's `guard` job fails.
- **Two-part build cache:** keep both `cache-to` in the workflow and `cache_from` in `compose.yaml`.
- **Served clients live inside `api/app/services/`** (`pcm_plugin/`, `select_similar_plugin/`,
  `workbench_plugin/`, `bench_agent/`, `mcp_server/`), never `clients/`, because `clients/` is not
  copied into the `api` image.

## Access control, companies & URLs

- **Default-deny API:** browser session cookie, personal API token (`7s_…`), or Google OAuth for
  remote `/mcp` ([0111](docs/decisions/0111-a-remote-mcp-endpoint-signs-in-with-google.md)). No
  sign-up or password-reset endpoints; admins manage accounts on Admin → Users.
- **Admin vs user ([0045](docs/decisions/0045-configuration-is-an-administrators-surface.md)):**
  admin-only is deployment config, other users' credentials, and shared reference data (tested by
  `api/tests/auth/test_role_gates.py`). Library, reviews, production, orders, invoices, projects,
  and flasher stay open to any signed-in user.
- **Multi-company scope ([0063](docs/decisions/0063-two-companies-own-projects-over-time.md),
  [0065](docs/decisions/0065-a-record-of-another-company-does-not-exist-for-the-caller.md)):**
  records of another company return 404 (`services/access.py`). See
  [docs/reference/companies.md](docs/reference/companies.md).
- **URLs:** `PUBLIC_BASE_URL`, `APP_BASE` and nginx move together. `disfunction.cc/lib/…` keeps
  returning 307 redirects for legacy schematic links ([0101](docs/decisions/0101-the-platform-is-henry-on-its-own-hostname.md)).
  **`DEVICE_BASE_URL` is deliberately plain `http://`** on prod because Tasmota does not validate
  Cloudflare TLS ([0025](docs/decisions/0025-a-device-fetches-from-its-own-address.md)) — never
  "fix" it to match `PUBLIC_BASE_URL`.

## Core invariants

- **Every library & skill write auto-publishes** (no draft gate or approval queue). Accountability
  lives on the review axis ([docs/reference/review-axis.md](docs/reference/review-axis.md)).
- **Fleet MQTT broker is strictly read-only** — subscribe to leaf topics only, **never publish**
  (`cmnd/` commands customer devices), fill missing MACs only ([docs/reference/mqtt-presence.md](docs/reference/mqtt-presence.md)).
- **Every web UI input is a shared component** (`Field.tsx`, `SiInput.tsx`, `styles.css` — see
  [web/AGENTS.md](web/AGENTS.md)).
- **Datasheets** are versioned by extracted text, stored once by content hash, and fetched nightly
  ([docs/reference/datasheets.md](docs/reference/datasheets.md)).
- **KiCad Sync button** owns library updates after initial PCM install
  ([docs/reference/kicad-integration.md](docs/reference/kicad-integration.md)).

## Documentation is part of the change

A change is not done until its docs land in the **same commit** (state in your final report which
items you updated and which did not apply):

| Write | When |
|---|---|
| `docs/decisions/NNNN-*.md` + row in [docs/decisions/index.md](docs/decisions/index.md) | New external dependency, deployment/access change, or hard-to-reverse architecture choice. Never edit an accepted ADR — supersede it. |
| [CHANGELOG.md](CHANGELOG.md) | Any user-visible capability, behaviour change, or fix (dated section at top). |
| [docs/todo.md](docs/todo.md) | Open work found and not done now (**ask first** unless requested). Delete rows when done; never strike through. |
| Nearest `AGENTS.md` or `docs/reference/` page | Non-obvious gotchas or correcting stale statements. Follow [docs/reference/writing-instruction-files.md](docs/reference/writing-instruction-files.md). |
| Platform skill via `propose_skill_update` | Component/library convention or trap. |

Run before finishing:
- `python3 scripts/check-docs.py` (instruction file budget & links)
- `python3 scripts/check-ui-routes.py` (when adding/changing screens, buttons, or API routes — read
  [docs/reference/ui-map.md](docs/reference/ui-map.md) first)
- `python3 scripts/check-css.py` (when touching `web/src/styles.css`)

## Leave the library better than you found it

When the same component/library defect or process friction recurs three times, finish the current
task first, then flag where the rule belongs: a checklist item (`custom:<slug>` until promoted), a
validator rule, a platform skill (`propose_skill_update`), or an `AGENTS.md` file.
