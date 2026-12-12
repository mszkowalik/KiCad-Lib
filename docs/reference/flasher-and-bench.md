# Flasher, bench agent & bench UI

Deep rules for `api/app/services/flasher/`, `api/app/services/bench_agent/`, and
`web/src/components/flasher/`. High-level invariants sit in
[api/app/services/flasher/AGENTS.md](../../api/app/services/flasher/AGENTS.md).
Also see [bench-serial-ports.md](bench-serial-ports.md), [laser-marking.md](laser-marking.md),
and [label-printing.md](label-printing.md).

## Backend flasher engine (`api/app/services/flasher`)

- **Bench checks (`bench_checks.py`, [0037](../decisions/0037-the-bench-says-what-it-already-knows.md)):**
  only one check blocks (device belongs to another project). Ordinary case stays silent; never
  block on `ProductionRun.status`. `online_elsewhere` is silent during/within `BENCH_SESSION_GRACE`
  of an earlier run of the same unit. `broker_heard` ([0093](../decisions/0093-a-procedure-may-require-that-the-broker-heard-the-unit.md))
  is the only step allowed to judge from `device_presence`.
- **Twin & process links ([0059](../decisions/0059-every-unit-has-a-twin-and-programming-names-it.md),
  [0060](../decisions/0060-the-process-is-the-one-source-of-history-materials-and-cost.md),
  [0061](../decisions/0061-an-invoice-can-pay-for-several-steps-and-the-benches-record-theirs.md)):**
  a new `produced` event names a twin in a savepoint (`twins.name_at_bench`); missing/empty stack
  warns but never blocks or invents a twin. Marking/test runs without MAC link by captured topic
  (`_register_by_topic`, existing device in same project only). Only a passing `flash` deployment
  writes `produced` and warns `no_stack`/`stack_empty`. `_finalize` calls `twins.record_marking` /
  `twins.record_test`; `bench_checks._about_the_process` checks only ops that will actually run
  after `skip_ops`.
- **Device unplugged & echo handling:** unplugged console sends `{t:"device_lost"}`, ending current
  wait and failing subsequent device steps until `serial_open`/`reset` (`optional` steps still
  pass). Tasmota `CMD: ...` echoes are ignored by `protocol.is_echo` / `wait_for` (still visible to
  `pattern`).
- **Built vs programmed:** `DeviceUnit.production_run_id` (set once from `produced`, carries cost)
  != `ProgrammingRun.production_run_id` (per attempt; NULL on retro imports).
- **`programming_logs`:** composite PK `(run_id, seq)`, no surrogate `id` (millions of rows — keep
  row width minimal; bulk-inserted every 0.5 s via `RunEngine._db`).
- **Deployment versions & FileSets ([0029](../decisions/0029-a-release-is-a-file-set.md)):**
  one `DeploymentVersion` pins images, `file_set_id` (berryware), `artwork_set_id` (artwork),
  steps, and `param_set_id`. `file_sets` are immutable content-addressed manifests over `file_blobs`
  (LF-normalised text; `is_binary` column for binary/NUL, JSON key `binary`), platform-wide, created
  via `bundle.ensure_set` (import or derive), read via `bundle.version_entries`, delete-guarded by
  `bundle.set_users` + `bundle.prune_blobs`. `bundle.stamp()` recomputes firmware fingerprint only;
  `_pick_set` enforces kind match.
- **Parameters & ParamSetRevision ([0024](../decisions/0024-a-version-declares-the-parameters-it-needs.md)):**
  `services/flasher/params.py` is the single implementation of declared keys (`OP_PARAM_FIELDS`
  lists ops reading params directly, e.g. `derive_credentials`). `Deployment.param_set_id` is the
  default for new versions; `DeploymentVersion.param_set_id` is pinned at creation and read by the
  engine. `PUT /param-sets/{name}` refuses dropping a key used by any published version; every edit
  or revert appends a `ParamSetRevision` (storing encrypted snapshot). `name@station` overrides
  `name` per bench slot (`params.for_station`).
- **Validation (`validate.check()`):** single gate for compose, publish, AND draft run start
  (unresolved placeholders would otherwise compare literally in `set_and_check`). Only ops in
  `validate.CONTINUE_OPS` with a `check` name may use `continue_on_fail`. Adding a step op requires
  updating: `engine._exec`, `validate.py` (+ `OP_LOCAL_VARS` / `params.OP_PARAM_FIELDS` if needed),
  `routers/flasher.py::STEP_OPS`, and `web/src/components/flasher/stepSchema.ts`.
- **Hardware settings live on the platform/step** (`services/flasher/transports.py`, per-step
  `baud` gated by `FLASH_BAUDS`, `engine.DEFAULT_MARK_PLACEHOLDERS`, `/meta` `serial_len`) — never
  hardcoded in the browser. Drafts without runs can be deleted; published versions cannot.
- **Checks & verdict ([0021](../decisions/0021-a-device-is-judged-by-the-rule-it-was-made-under.md)):**
  `checks.verdict` is the one "is programmed" rule (newest flash passed -> any subsequent test
  passed -> no erase since; respects pinned `ProgrammingRun.test_required`). Device grid shows
  newest measuring (`flash`/`test`) run, never best-ever. `checks.recompute` rebuilds `run_checks`
  from evidence (`CATALOG`).
- **Device identity, URLs & secrets:** server computes `_identity_rows` for `DeviceDetail.tsx`;
  config card shows last configuring run only. `GET /api/flasher/files/{set_id}/{filename}` is open
  for Tasmota `UrlFetch`. `_resolve_base_url` prefers `base_url` param > `device_base_url` ([0025](../decisions/0025-a-device-fetches-from-its-own-address.md))
  > `public_base_url` > bench origins (vetted by `usable_base()`). `RunEngine._url` builds fetch
  URLs. `lte_sim_pin` is sent once and NEVER retried (PUK guard). Run records keep values in clear
  ([0094](../decisions/0094-the-run-record-keeps-every-value-the-bench-sent.md)); only change
  history redacts secrets.
- **Marking & labels ([0020](../decisions/0020-marking-goes-through-lightburn.md),
  [0022](../decisions/0022-labels-are-generated-by-the-bench-agent.md)):** `mark` deployment uses
  `artwork_set_id` (no `marking_templates` table); `print_label` pins no file. `_identity_value`
  enforces 8–12 non-whitespace serials. `SKIPPABLE_OPS` allows skipping only `mark_laser`,
  `print_label`, `wait_boot`. Erase records a run only once MAC is known.
- **Mosquitto export & credentials:** `services/flasher/credentials.py` is frozen. Global export
  lists every historical topic name per device (`user:password` plaintext); batch/shipment exports
  list current accounts only. Broker-linked devices must always have a derived account ([0054](../decisions/0054-a-device-named-from-the-broker-gets-its-account-from-its-topic.md)).

## Bench agent (`api/app/services/bench_agent`)

macOS-only local appliance served as a `.app` inside a per-request zip (baking the bench `Origin`
into the launcher; DMG rejected).

- **Stdlib + `vendor.zip` only:** runs on macOS `/usr/bin/python3` (3.9.6, no pip/venv). `vendor.zip`
  (esptool + pyserial, pure Python only — no `cryptography` or compiled extensions) extracts to
  `~/Library/Caches/7Sigma Agent/vendor-<hash>/`. Rebuild only with `scripts/build-agent-vendor.sh`.
- **Per-port isolation ([0023](../decisions/0023-the-agent-programs-the-device.md),
  [0099](../decisions/0099-the-agent-serves-each-port-on-its-own.md)):** one console and one
  esptool **subprocess** per `/dev/cu.*` node. Every wait in `EspRun` respects `cancelled`
  (`POST /esp/cancel`). Connect ladder lives only in `EspRun` (default_reset at baud -> 115200 ->
  no_reset with EN pulse + 30 s BOOT retry). `open_port` waits `PORT_WAIT_S` after reset for C6
  USB re-enumeration. Console reads 1 byte then drains `in_waiting`; `GET /monitor?wait=N`
  long-polls (client timeout must exceed `N`, e.g. `N + 5`). Idle consoles close after 120 s
  (`watch_monitor`, never during active jobs). Flash images cache by SHA-256 in
  `~/Library/Caches/7Sigma Agent/images`.
- **Protocol & capabilities:** bump `PROTOCOL_VERSION` when adding routes a page depends on, and
  advertise capabilities in `/hello` (`canProgram`, `per_port`, `esp_cancel`, `image_cache`).
- **UDP & thread cleanup:** `LightBurn` client lives in `agent.py` (`mark.py` imports it). Hold
  `udp_lock` for check+bind (macOS rejects duplicate UDP bind with errno 48). Never build fallible
  objects outside the `try...finally` that clears `busy`; wrap all worker threads in catch-all
  `except Exception`.
- **CUPS & printers:** match make-and-model / PPD NickName **exact** (never substring — wrong DYMO
  PPD completes silently without printing). `lpinfo -v` lists backends too — require `://`. Never
  spawn slow probes in `bench_facts`: `watch_printers` refreshes `agent.printers` every 10 s and
  auto-creates missing queues once per run. Cancel faulted print jobs on give-up; "printed" does
  not wait for `job-state = completed`. Bar widths must be whole printer dots; keep
  `web/src/flasher/label.ts` in sync with `code128`/`label_pdf`.
- **UI & security:** launcher picks a Python with `tkinter`. On macOS Tk 8.5, Label/Text/Canvas/ttk
  draw blank — window stays five native buttons + title; status/actions live on `GET /` (mutations
  use POST forms). Bind `127.0.0.1` only; enforce `Origin` allow-list; merge Chrome loopback policy
  in user defaults without root. `GET /serial-ports` includes `held_by` from `lsof`.

## Bench & procedure UI (`web/src/components/flasher`)

- **No Web Serial in the browser:** `src/flasher/station.ts` relays to the bench agent; `runClient.ts`
  drives the WebSocket. Vite dev proxy must keep `ws: true` for `/api`.
- **Procedures (`/production/procedures`):** tiles across top, timeline left, `VersionView` right
  (procedure card before firmware/berryware). No separate composer modal — drafts edit in place on
  `VersionView` (`Edit procedure`, debounced PATCH returning server `validation`, inherit by
  omission; `Edit as new version` on published). `.card-subtitle` is caption-only; publish note uses
  `.version-note`. Deleting unused drafts removes them; used drafts fall back to reject.
- **Files (`/production/procedures/files`):** single `FileSetsPanel` for releases/artwork
  (platform-wide, modified only via `Derive…`, `FilePick` for uploads), firmware keeps project
  selector. `LabelPreview` mirrors agent layout (in step editor only, not marking station).
- **One bench page (`/production/bench`, [0076](../decisions/0076-the-bench-runs-what-the-batchs-process-lists.md)):**
  batch selector is the only mode switch (no batch = bench trial). Lists process steps in route
  order; operator ticks active steps (marking steps collapse to 1 wide station `.is-mark`, name
  keyed `"mark"`, programming up to 4). Pre-reads serial on arrival (`preRead`, closes port after
  probe); Automatic fires once per genuine new arrival (`REPLUG_GAP_MS = 6 s` or new USB serial,
  ignoring C6 reset re-enumeration). Verdict clears on next arrival (not removal), keeping log with
  separator. `SocketPicker` polls agent and marks newly plugged nodes `new`.
- **Marking & labels on bench:** manual and run marking share `runMarkJob`; typed marks/labels are
  never recorded. Roll defaults to procedure's `print_label.roll`, overridden via `RollSelect`
  (grouped by whole-mm size, fitting rolls first; override also updates `rotateFor`). Report agent
  hop (`AgentStrip`) and machine hop (LightBurn / printer pills) separately. Firmware/artwork cache
  in `flasher/fileCache.ts`. Sounds play once per press (`flasher/sound.ts`, never on Abort).
