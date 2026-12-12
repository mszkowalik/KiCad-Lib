# Flasher & bench agent (`api/app/services/flasher`, `bench_agent`)

Production programming engine, deployment versions, and the local macOS bench agent.
Full deep rules (file sets, param revisions, CUPS/printer traps, connect ladder, bench UI) live in
[docs/reference/flasher-and-bench.md](../../../../docs/reference/flasher-and-bench.md),
[docs/reference/laser-marking.md](../../../../docs/reference/laser-marking.md),
[docs/reference/label-printing.md](../../../../docs/reference/label-printing.md), and
[docs/reference/bench-serial-ports.md](../../../../docs/reference/bench-serial-ports.md).

## Non-negotiable engine invariants (`flasher/`)

- **Built vs programmed are separate facts:** `DeviceUnit.production_run_id` (set once from a
  passing `flash` `produced` event, carries cost) != `ProgrammingRun.production_run_id` (one row
  per attempt). Never derive one from the other.
- **One verdict function:** `checks.verdict` decides "is programmed" (newest flash passed → any
  later test passed → no erase since, using pinned `ProgrammingRun.test_required`, decision
  [0021](../../../../docs/decisions/0021-a-device-is-judged-by-the-rule-it-was-made-under.md)).
  Device grid shows newest measuring (`flash`/`test`) run, never best-ever.
- **Bench checks ([0037](../../../../docs/decisions/0037-the-bench-says-what-it-already-knows.md)):**
  only one check blocks (device belongs to another project). Ordinary case stays silent; never
  block on `ProductionRun.status`. Only `broker_heard` ([0093](../../../../docs/decisions/0093-a-procedure-may-require-that-the-broker-heard-the-unit.md))
  may judge from `device_presence`.
- **Single validation gate (`validate.check()`):** runs on compose, publish, AND draft run start.
  Adding a step op requires updating **four** sites (plus `params.OP_PARAM_FIELDS` /
  `validate.OP_LOCAL_VARS` if applicable): `engine._exec`, `validate.py`,
  `routers/flasher.py::STEP_OPS`, and `web/src/components/flasher/stepSchema.ts`.
- **Immutable releases & pinned params:** `DeploymentVersion` pins images, `file_set_id`
  (berryware), `artwork_set_id` (marking), steps, and `param_set_id` ([0024](../../../../docs/decisions/0024-a-version-declares-the-parameters-it-needs.md),
  [0029](../../../../docs/decisions/0029-a-release-is-a-file-set.md)). Deleting firmware or file
  sets is usage-guarded (`_firmware_usage`, `bundle.set_users`).
- **Safety & secrets:**
  - `lte_sim_pin` is sent ONCE and **never retried** (firmware PUK guard).
  - Run records keep every value **in clear** ([0094](../../../../docs/decisions/0094-the-run-record-keeps-every-value-the-bench-sent.md));
    only change history redacts secrets.
  - `credentials.py` is **frozen** (fleet MQTT password derivation since 2024-06).
  - Global mosquitto export must keep every historical topic name per device; batch/shipment exports
    use current accounts only.
  - `_identity_value` enforces 8–12 non-whitespace serials for marking/labels.
  - `SKIPPABLE_OPS` allows skipping only `mark_laser`, `print_label`, `wait_boot`.
- **`programming_logs`:** composite PK `(run_id, seq)`, no surrogate `id` (multi-million-row table;
  keep row width minimal).
- **Hardware settings live on the platform/step** (`transports.py`, per-step `baud` gated by
  `FLASH_BAUDS`, `/meta`), never hardcoded in the browser.

## Non-negotiable bench agent invariants (`bench_agent/`)

- **Browser opens no serial ports** ([0023](../../../../docs/decisions/0023-the-agent-programs-the-device.md)).
  The agent owns all serial I/O, the esptool connect ladder (`EspRun`), LightBurn UDP, and CUPS
  label printing.
- **Per-port isolation ([0099](../../../../docs/decisions/0099-the-agent-serves-each-port-on-its-own.md)):**
  one console and one esptool **subprocess** per `/dev/cu.*` node so stations run concurrently and
  `POST /esp/cancel` stops a job immediately.
- **Stdlib + `vendor.zip` only (macOS `/usr/bin/python3`):** never add compiled dependencies.
  Rebuild `vendor.zip` only via `scripts/build-agent-vendor.sh`.
- **Protocol & capabilities:** bump `PROTOCOL_VERSION` when adding required routes and report
  capabilities in `/hello` (`canProgram`, `per_port`, `esp_cancel`, `image_cache`).
- **macOS traps:**
  - Tk 8.5 draws Label/Text/Canvas/ttk blank — keep the window as native buttons + title and serve
    status/actions on `GET /` (POST forms for mutations).
  - Bind `127.0.0.1` only and enforce `Origin` allow-list.
  - Match CUPS printer make-and-model / PPD NickName **exact** (never substring). Run slow CUPS
    probes only on `watch_printers`, never inside `bench_facts`.
  - Hold `udp_lock` across check+bind for LightBurn; clear `busy` inside `try...finally`.
  - Keep `web/src/flasher/label.ts` in sync with `code128`/`label_pdf`.
