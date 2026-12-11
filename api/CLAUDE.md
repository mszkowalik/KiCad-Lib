# Platform API (`api`)

FastAPI backend for Henry, the platform. Postgres is the **source of
truth**; the file mirror under `DATA_DIR/mirror` (served at `/files`) is a
disposable projection. This codebase originally copied logic from the YAML
pipeline's `kicad_lib/` (now retired to the `archive/yaml-library` branch)
but never imports it.

## Running a script inside the api container

`docker compose exec api python /tmp/script.py` runs the **wrong code**. Python
puts the *script's own directory* on `sys.path`, not the working directory, so
`app` resolves to a stale copy installed in `site-packages` rather than the
live-mounted `/srv/app`. It fails on whatever the schema has since changed —
`column datasheet_versions.content_type does not exist` — and the swallowed
error poisons the transaction, so every later call reports
`InFailedSqlTransaction` and the real cause is three screens back.

```
docker compose exec -T -e PYTHONPATH=/srv api python /tmp/script.py
```

A heredoc (`docker compose exec -T api python - <<'PY'`) is safe: `sys.path[0]`
is then the working directory. Found 2026-09-14, after ~330 component versions
published against the September 3 copy.

## Running the tests

```
docker compose exec -T -e PYTHONPATH=/srv api python -m pytest tests -q
```

Two things this needs, and both have silently produced a false pass:

- **`compose.yaml` mounts `./api/tests` as well as `./api/app`.** Without that
  mount, `tests/` is the copy baked into the image: an edited or newly written
  test does not run, and the suite reports a confident pass for code nobody
  checked. The mount was added 2026-09-21, after two rounds of "179 tests pass"
  that never saw the tests being written.
- **`pytest` is not in the image**, so it is `pip install`ed into the RUNNING
  container — and recreating the container (any `docker compose up -d api`)
  wipes it. `No module named pytest` means exactly that; install it again.

The tests use the dev database and roll their transaction back, so the database
must be up and is left untouched.

## Reuse first — do not reinvent

Before adding a helper, model, status string, or endpoint pattern, **find the
existing one and reuse it**. This codebase already has a settled vocabulary;
new parallel implementations are the main thing to avoid.

| Need | Reuse (don't recreate) |
|---|---|
| Category full path / descendant ids | `routers/util.py` → `category_path`, `category_and_descendant_ids` |
| A component's live version | `routers/util.py` → `current_version(comp)` |
| Properties as a dict | `routers/util.py` → `props_dict(cv)` |
| Resolve a `{Template}` value | `routers/util.py` → `resolved_value(value, props)` (wraps `services/templates.py`) |
| Write an audit row | `routers/util.py` → `audit(db, action, entity_type, entity_id, details=…, actor=…)` |
| Store WHO did something (`author`, `created_by`, `decided_by`…) | `routers/util.py` → `acting_name(claimed)` — never a name from the body or query. Rules: [change-tracking.md](../docs/reference/change-tracking.md) |
| What to CALL a part on screen | `routers/util.py` → `part_display_name(db, component_id, lcsc, mpn)` → `(name, in_library)` |
| DB session in a route | `Depends(get_db)` from `db.py` |
| Price key → column map | `services/generator.py` → `PRICE_KEY_TO_COL` |
| Create a draft proposal | the pattern in `services/agent_tools.py` (`propose_new_component` / `propose_component_edit`) |
| Expose an agent capability over HTTP | Tag the route: `openapi_extra={"x-agent-tool": "<name>"}` (decision 0106). Only when the answer must be shaped, add a function to `services/agent_tools.py::TOOLS`. `routers/agent.py` dispatches both by name; never hand-write a per-tool agent route |
| S-expr parsing / symbol+footprint parse cache | `util/sexpr.py`, `services/parse_cache.py` |
| Free-form notes on ANY entity | the generic `comments` table (`M.Comment`, `target_type`+`target_id`) via `routers/comments.py` — never add a per-entity comment table |
| A file download's `Content-Disposition` | `routers/util.py` → `content_disposition(kind, filename)` — a name with "Ł" in a plain `filename="…"` answers 500 (headers are latin-1) |

If a helper is *almost* right, extend it in place rather than forking a near-copy.

## Layout

| Path | Role | Its own rules |
|---|---|---|
| `app/main.py` | App factory, router registration, startup (datasheet autofetch) | — |
| `app/config.py` | `Settings` (pydantic-settings) — everything env-overridable; import `settings` | — |
| `app/db.py` | `Base`, `engine`, `SessionLocal`, `get_db` | — |
| `app/models.py` | SQLAlchemy models — the versioned schema | — |
| `app/routers/*.py` | HTTP endpoints — one `APIRouter(prefix="/api/…")` per file | `app/routers/CLAUDE.md` |
| `app/routers/util.py` | Shared router helpers (see the table above) | — |
| `app/services/*.py` | Business logic (importer, generator, mirror, render, lcsc, agent_tools, …) | `app/services/CLAUDE.md` |
| `app/services/fieldsolver/` | 2D quasi-TEM field solver | `app/services/fieldsolver/CLAUDE.md` |
| `app/services/flasher/` | Production programming | `app/services/flasher/CLAUDE.md` |
| `app/services/pcm_plugin/` | Source of the KiCad sync plugin | `app/services/pcm_plugin/CLAUDE.md` |
| `app/services/select_similar_plugin/` | Source of the Select Similar KiCad plugin | `app/services/select_similar_plugin/CLAUDE.md` |
| `app/services/workbench_plugin/` | Source of the Layout Workbench KiCad plugin (Gloss and the area generators) | `app/services/workbench_plugin/CLAUDE.md` |
| `app/services/mcp_server/` | The stdio MCP server, served at `/api/agent/mcp-server` | `app/services/mcp_server/CLAUDE.md` |
| `app/seed_skills/*.md` | The seed convention docs (skills) | — |
| `kiutils/` | **Vendored** KiCad-10-patched kiutils — never `pip install` a different one | — |

Routers stay thin (parse request → call a service/helper → shape the response).
Non-trivial logic and anything with side effects lives in `services/`.

**The deep rules live beside the code they govern.** A CLAUDE.md in a
subdirectory is read when you open a file in it, so this file holds only what
applies to the whole backend. `app/services/CLAUDE.md` carries the publish
invariant and a table that routes every backend topic — datasheets, production
economics, the review axis, projects, simulation models — to its document under
[docs/reference/](../docs/reference/).

**The one invariant to know before you touch anything versioned**: every publish
goes through `services/publish.py`, and a path that bypasses it silently loses
the datasheet pins, the sign-off carry, the review-record carry and the machine
check. `app/services/CLAUDE.md` states it in full.


## Conventions

- **Never run a script inside the api container as a *file*.** The image does
  `pip install .`, so a **stale copy of the whole `app` package** sits in
  `site-packages` (`kicadlib_platform_api-0.1.0.dist-info`), frozen at image
  build time. Running `docker compose exec api python /tmp/x.py` puts the
  script's own directory on `sys.path` — `/srv` is not on it — so `import app`
  resolves to that stale copy, silently executing yesterday's code against
  today's database. Verified 2026-07-28: the installed `models.py` was 1345
  lines against the live 1550, missing `JlcOrderDecision` entirely. It fails
  loudly on a *missing* attribute and silently on a *changed* one.
  Pipe via stdin instead — `docker compose exec -T api python - <<'PY'` — which
  sets `sys.path[0] = ''` and picks up the live mount at `/srv/app`. Assert it
  when the script writes money: `assert M.__file__ == "/srv/app/models.py"`.
- **Config**: read via `from ..config import settings`; add new knobs to
  `Settings` with an env-overridable default. Don't hardcode paths/URLs.
- **New seed-skill files** (`app/seed_skills/*.md`) must be listed in
  `[tool.setuptools.package-data]` in `pyproject.toml` so they ship in the
  non-editable Docker install.
- **`Footprint_Name` belongs to the footprint, not the component.**
  `Footprint.display_name` (unversioned) holds the short package name;
  `generator.footprint_name_props()` injects it **ahead of** the component's own
  properties, so a component that still carries its own row overrides it. Never
  re-add it as a per-component property. Because the name is baked into generated
  `ki_description` values, changing it rebuilds the symbol libraries of every
  category using that footprint — not the `.kicad_mod`.

  Three doors, one body in `services/publish.py::set_footprint_package_name`:
  `PATCH /api/footprints/{id}` (Templates browser), the
  `set_footprint_package_name` agent tool, and the Templates UI itself. Keep them
  going through the service — the audit row records `previous` as well as the new
  value, and it is the ONLY revert path for an unversioned field.

  **A brand-new footprint has no `display_name`**, so the first component to
  reference it publishes with an `unresolved template {Footprint_Name}` mirror
  warning. That is the default outcome of pairing a new component with a new
  footprint, not an edge case — which is why the agent tool exists.
- **Template resolution is order-independent.** `apply_properties` resolves
  `{Key}` against the *final* property set. It used to resolve against the
  properties applied so far, so a `ki_description` positioned before the
  property it referenced emitted a spurious "unresolved template" warning. Only
  safe while no property value references another property that is itself a
  template — check before introducing nesting.
- **`Skill.description` is unversioned** — it is a when-to-use label on the
  skill, not part of the document, so it lives on `Skill` (not `SkillVersion`)
  and is written through `PATCH /api/skills/{id}`, which never mints a version.
  Keep it a single line: it is what an agent reads to decide whether to open the
  document (the `list_skills` tool, and the `description` frontmatter of
  the mirrored Claude Code skill — see the root `CLAUDE.md`).
- **Lint**: Ruff, line length 120, target py311 (`[tool.ruff]` in `pyproject.toml`).
- **kiutils**: always the vendored `api/kiutils/` (KiCad-10 patch). Never depend
  on an upstream build.
- **Comments are one generic table** (`M.Comment`: `target_type` ∈
  {`component`,`symbol`,`footprint`} + `target_id`), NOT per-entity. Component,
  symbol and footprint notes all flow through `routers/comments.py`
  (`GET/POST /api/{components|symbols|footprints}/{id}/comments`, generic
  `DELETE /api/comments/{id}`). The legacy `component_comments` table is drained
  into `comments` by a one-time idempotent startup migration in `main.py` and is
  never written again. When a new commentable entity appears, add a
  `target_type` + URL pair — don't fork a table. The agent tools surface these as
  `user_notes` (via `_user_notes(db, target_type, id)`) on every read tool
  (full-read policy), so new comment targets get a matching read.
- When a non-obvious backend convention or workaround emerges, record it here.


## Authorization — the gate is not the role

`AuthGate` answers "is this a known caller". It never answers "may this caller
do this", which is per route and lives in `require_admin`
(`routers/users.py`). Both questions are needed and neither substitutes for
the other. The rules (decision
[0045](../docs/decisions/0045-configuration-is-an-administrators-surface.md)):

- **`api/tests/auth/test_role_gates.py` is the list of admin-only routes**, and
  it is a test, not a comment. Adding an admin route means adding a line to
  `EXPECTED`; removing a gate fails the suite. It asserts BOTH directions, so a
  gate nobody wrote down fails too. It needs no database —
  `python -m pytest tests/auth -q` from `api/`. There was no test of the role
  model at all until 2026-09-19, which is how `/api/settings` stayed ungated
  while `/api/users` beside it was gated on every route.
- **Admin-only is the deployment, other people's credentials, and the SHARED
  reference data — not the work.** `/api/settings`, `/api/users`,
  `/api/mqtt`, the field solver's stackups and rule sets, the exchange-rate
  writes, the supplier register writes (decision 0055), the overhead
  category writes (decision 0091), the archive-wide
  datasheet jobs, and `/api/activity` (every user's changes at once —
  decision 0050). A component's own supplier links stay open: they are
  library work. The review axis, production,
  orders, invoices, projects, the flasher, the agent and the library itself
  are open to any signed-in user on purpose. Do not gate a route because it
  writes something important; gate it because it reconfigures the deployment,
  touches a credential that is not the caller's, or rewrites a fact every
  other project reads.
- **A gated WRITE does not imply a gated READ, and three reads say so.**
  `GET /api/fx`, `GET /api/fx/at` and `GET /api/datasheets/fetch-status` stay
  open while their writes do not. `/api/fx/at` backs the invoice pages, and
  the other two answer a question a non-admin genuinely has ("is HUF
  missing", "is this datasheet archived"). Hiding the answer as well as the
  button helps nobody. Same reasoning keeps the PER-DATASHEET
  `POST /{id}/fetch` and `POST /{id}/upload` open: one part's document is
  library work, the archive-wide sweep is maintenance.
- **`require_admin` returns `None` when `auth_enabled` is false**, the dev
  posture the rest of the API takes. A router that records an actor therefore
  needs an `_actor(admin)` helper rather than `admin.username` — see
  `routers/settings.py` and `routers/users.py`.
- **Two spellings, both fine.** `Depends(require_admin)` on the signature, or
  a bare `require_admin(request)` first in the body where the function already
  takes the `Request` (the four field-solver routes). The test accepts either.
- **Hiding a control in the UI is a courtesy, never the gate.** `web/` gates
  the Admin tabs and the field-solver Edit buttons on `useAuth().isAdmin` so
  the page does not offer a control that can only answer 403. The API refuses
  regardless, and it must keep doing so.
- **`/api/git-credentials` stays open to any signed-in user** and that is
  deliberate — setting a raw token on a project always was, so gating one half
  forbids the safe path and leaves the unsafe one. Decision
  [0010](../docs/decisions/0010-a-git-token-belongs-to-an-account.md). Revisit
  the pair together, never one of them.

## Authentication — default deny, one gate

The platform is reachable from the internet. Before this landed it was
**publicly readable and writable**: `https://disfunction.cc/lib/` answered for
anyone, including `/api/settings`, `/api/proposals`, `/api/invoices` and the
whole `/files` mirror. The compose comment claiming "LAN only" was wrong —
the published port restricts direct LAN access, but `cloudflared` reaches
`kicadlib-web` by container name on the shared docker network.

- **`app/authgate.py::AuthGate` is the ONE gate, and it denies by default.**
  Adding a router does not require thinking about auth — it is covered the
  moment it is mounted. Never re-open a hole with a per-route exemption; the
  only exemptions live in `_OPEN_PATHS` / `_OPEN_PREFIXES` there, and each one
  carries its reason.
- **It is pure ASGI, not `BaseHTTPMiddleware`, and that is load-bearing.**
  `BaseHTTPMiddleware` never runs for a WebSocket, so the flasher run socket
  would have been left open; and it wraps responses in an anyio task pair,
  which is the shape that breaks long NDJSON streams. Pure ASGI also
  covers `app.mount("/files", StaticFiles(...))`, which a router dependency
  cannot reach at all — that mount is exactly what was publicly readable.
- **Middleware order is the reverse of reading order.** `add_middleware`
  prepends, so CORS is registered AFTER the gate to end up OUTSIDE it. Get this
  backwards and the gate's 401 leaves the stack with no CORS headers, and a
  cross-origin dev browser reports an opaque network failure instead of the 401
  it can act on.
- **Four credentials, and `?t=` is scoped on purpose.** Session cookie,
  `Authorization: Bearer`, `Authorization: Token` (KiCad's fixed format), and a
  `t` query parameter allowed ONLY on `_QUERY_TOKEN_PATHS`. KiCad's Plugin and
  Content Manager sends no headers of any kind, so a query parameter is the only
  credential it can carry — and a token in a URL lands in the nginx and
  Cloudflare access logs, which is why the list is three entries and not a
  global fallback.
- **The gate also binds WHO is calling, for every request.** Audit rows,
  who-columns and the `request` / `row.*` log rows read it from a `ContextVar`, so a
  thread a route starts itself must copy the context or its writes name
  nobody. See [change-tracking.md](../docs/reference/change-tracking.md).
- **An open path still resolves identity.** `/api/auth/me` must be reachable
  signed out AND report who you are when signed in. The gate therefore refuses
  only non-open paths, rather than skipping resolution for open ones — the first
  version skipped it and `me` reported `user: null` for a signed-in browser.
  It still short-circuits when NO credential is present, so a liveness probe
  never touches Postgres.
- **Tokens are verified against a SHA-256 digest, not a password hash.** The
  secret is 32 random bytes, so there is nothing to brute-force, and this check
  sits on the KiCad symbol chooser's critical path (one request per category on
  every chooser open) where argon2 would add ~100 ms a call. Passwords, which
  are low-entropy, get argon2id. Do not "harmonise" these.
- **`ApiToken` stores the secret TWICE and both copies are needed.**
  `token_hash` verifies; `token_enc` (Fernet, `services/crypto.py`) lets the
  Setup page show a user their token again months later. User decision
  2026-07-31: the token is baked into a personal PCM repository URL, so
  show-once would mean a rotation and a KiCad re-install every time somebody
  loses the link. Consequence to keep in mind: a database dump plus SECRET_KEY
  yields every token, and changing SECRET_KEY makes them unreadable (still
  verifiable — the fix is a rotation).
- **Legacy shared tokens are SCOPED, not global.** `httplib_token` still opens
  `/kicad/v1`, `/files/` and `/api/kicad/`; `mcp_token` still opens
  `/api/agent/`. Granting either globally would have turned the KiCad library
  token — which lives in the clear in every user's `.kicad_httplib` — into a
  master key. Turn both off with `AUTH_LEGACY_TOKENS=false` once every client
  carries a personal token.
- **`require_token` / `_require_auth` in `kicad_http.py` and `agent.py` are
  now fallbacks, not the gate.** They accept `request.state.user` first. Do not
  tighten either back to an equality test against the shared token: that is
  precisely what rejected every per-user `.kicad_httplib`.
- **The first admin comes from `ADMIN_PASSWORD`, and only into an EMPTY users
  table** (`auth.bootstrap_admin`). It must run, or a fresh deployment can
  never be signed into; it must never run twice, or the environment could
  silently reset a live account. A deployment with auth on and no admin logs a
  warning naming the problem.
- **The home LDAP password is a second way to sign in, never a second source of
  accounts** (decision
  [0114](../docs/decisions/0114-a-browser-sign-in-also-takes-the-home-ldap-password.md),
  `services/ldap_login.py`). Only an account with `users.ldap_uid` asks the
  directory, and its local password keeps working beside it. Do not make
  accounts or roles from the directory, and do not drop the empty-password
  refusal in `ldap_login.check`: an LDAP bind with a DN and no password is an
  unauthenticated bind that a server may report as success.
- **No registration endpoint and no password-reset endpoint exist** (user
  decision 2026-07-31). An admin creates accounts and resets passwords in
  `routers/users.py`. Do not add either — the login page has no link to them, so
  an endpoint would be a way in that the UI does not admit to.
- **A password change or reset ends every session** for that user, and
  deactivating or deleting one does the same. A reset that leaves live sessions
  has not reset anything.
- **Two self-lockout guards in `routers/users.py`**: an admin cannot remove
  their own admin role, deactivate themselves, or delete themselves, and the
  last active admin cannot be demoted or deactivated by anyone. Either would
  leave the platform recoverable only by editing the database.

