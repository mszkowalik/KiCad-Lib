"""The run engine: executes ONE deployment version against one device.

A deployment version binds firmware + berryware + procedure + parameters, so
the engine loads a single id and has everything (design.md §14).

Execution split (docs/flasher/design.md §3): the BROWSER performs the esptool
phase (erase/flash/verify — thousands of latency-sensitive SLIP round trips)
as `action` messages it acknowledges with `result`; the BACKEND owns the whole
scenario — step order, the Tasmota dialog (browser = dumb byte pipe), file
downloads, credential derivation, SIM PIN — and writes every line and step
outcome to Postgres AS IT ARRIVES, so a closed tab loses nothing.

DB pattern: the engine lives in an async WebSocket handler; every DB touch
runs in a thread with its own short-lived session. The serial log is buffered
and flushed in batches (a boot prints hundreds of lines per second).

WebSocket protocol (server view):
  recv {t:"hello", params, client_info}     — operator params (sim_pin, …)
  send {t:"run", spec}                      — steps overview + flash spec
  send {t:"action", id, op, args}           — browser-side op
  recv {t:"result", id, ok, error?, info?}
  send {t:"tx", data}                       — dialog byte pipe
  recv {t:"rx", data}                       — one console line per message
  recv {t:"log", dir, text}                 — esptool/app lines for the record
  send {t:"prompt", id, field, label, secret, kind, hint} / recv {t:"prompt_result", id, value}
                                            — kind "text" asks for a value, "confirm" for yes/no
  send {t:"notice", id, level, code, text, hint} / recv {t:"notice_ack", id, ok, reason}
  send {t:"state", index, total, label, status}
  recv {t:"device_lost", error}             — the console port died (unplugged)
  recv {t:"abort"}
  send {t:"done", status, error?, results}
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from ...config import settings
from ...db import SessionLocal
from ... import models as M
from .. import crypto
from . import (bench_checks, bundle, checks, credentials, params as params_svc,
               protocol, transports)

BROWSER_OPS = {
    "esp_connect", "erase", "flash", "esp_reset", "await_reenumerate",
    "serial_open", "serial_close", "reset",
}
# Generous per-op ceilings for browser actions (a C6 full flash measured 116 s;
# an ESP32 erase ~20 s). A step's own `timeout` (seconds) overrides.
ACTION_TIMEOUTS = {"erase": 240, "flash": 900, "await_reenumerate": 90, "esp_connect": 90}
# Default URL template for the files the DEVICE fetches. A step may carry its
# own `url`; both go through `RunEngine._url`, so `{base_url}` means the same
# thing in either. See `_resolve_base_url` for where that value comes from.
FILE_URL_TEMPLATE = "{base_url}/api/flasher/files/{file_set_id}/{filename}"
# The text a marking template carries where the serial goes. A step names its
# own with `placeholder`; these are what the CE artwork has always used, tried
# in order. They lived in the BROWSER until 2026-09-17, which meant a constant
# in a bundle decided what got engraved — the engine states it now, so the
# bench only does what it is told (user decision: settings that decide what
# happens to hardware live on the platform).
DEFAULT_MARK_PLACEHOLDERS = ("123456789011", "123456")
# A device on WiFi reaches none of these, whoever configured them.
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
# Captured variables with these names also update the device row — the
# "all identification stored per device" requirement (2026-07-29).
IDENTITY_VARS = {
    "topic": "tasmota_id",
    "imei": "imei",
    "iccid": "iccid",
    "imsi": "imsi",
    "modem_model": "modem_model",
    "modem_fw": "modem_fw",
}


def devices_by_topic(db, project_id: int, topic: str) -> list:
    """The project's devices a Tasmota topic names: the exact `tasmota_id`
    first, then the serial after the last underscore (`dongle_<serial>`).
    Used for a run that never reads a MAC (decision 0061); the caller takes a
    unit only when exactly one matches."""
    t = (topic or "").strip()
    if not t:
        return []
    q = db.query(M.DeviceUnit).filter(M.DeviceUnit.project_id == project_id)
    hits = q.filter(M.DeviceUnit.tasmota_id == t).all()
    if not hits and "_" in t:
        hits = q.filter(M.DeviceUnit.serial == t.rsplit("_", 1)[1].upper()).all()
    return hits


# What a serial may be, for anything that goes ON a part. Eight to twelve
# characters, no spaces (user decision 2026-09-17). A V2 dongle's MAC is twelve
# hex characters; shorter product serials exist, and something outside this
# range is a capture that went wrong — a whole Tasmota topic, an empty split, a
# fragment of a log line — not a serial anybody meant to engrave.
SERIAL_MIN, SERIAL_MAX = 8, 12

# The only ops a bench may leave out of a run. See the note where they are read.
#
# `wait_boot` is here because its whole job is to WAIT until the device answers,
# and a bench that has just had an answer has nothing to wait for. The identity
# is still read inside the run by the `command` step that follows, so skipping
# this proves nothing and assumes nothing — a device that has gone quiet in the
# meantime fails there rather than waiting out a boot that already happened.
SKIPPABLE_OPS = {"mark_laser", "print_label", "wait_boot"}

# Steps that talk to the device over the open serial console. Only these fail
# BECAUSE `device_lost` fired: a printer or laser error after the operator
# unplugged a finished unit must not blame the serial port.
SERIAL_OPS = {
    "wait_boot", "command", "set_and_check", "backlog", "berry",
    "expect", "poll_until", "download_files", "lte_sim_pin",
}


class Aborted(Exception):
    pass


class StepFailed(Exception):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def usable_base(url: str) -> str:
    """Why this address cannot be a base, or "" when it can.

    Every candidate passes through here, the bench-reported ones included: what
    the engine does with the winner is tell a DEVICE to fetch from it, so it is
    checked like input rather than read like configuration.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return "is not an http(s) address"
    if not parts.hostname:
        return "has no host"
    if parts.username or parts.password:
        return "carries credentials"
    if loopback(url):
        return "is loopback"
    return ""


def loopback(url: str) -> bool:
    """True when this address only resolves on the machine that serves it.

    The device fetches over WiFi, so a loopback base is not a URL that happens
    to fail — it is a URL that cannot be right. Candidates are SKIPPED on this
    test rather than used and failed on at step 18.
    """
    host = (urlsplit(url if "//" in url else f"//{url}").hostname or "").lower()
    return host in LOOPBACK_HOSTS or host.endswith(".localhost")


class RunEngine:
    def __init__(self, ws, run_id: int):
        self.ws = ws
        self.run_id = run_id
        self.vars: dict[str, Any] = {}
        self.results: dict[str, Any] = {}
        # Where base_url came from, and every candidate weighed — the failure
        # message is only useful if it names what was tried.
        self.base_url_source = ""
        self.base_url_tried: list[str] = []
        self.last_response: Any = None
        self.rx_q: asyncio.Queue[str] = asyncio.Queue()
        self.pending: dict[int, asyncio.Future] = {}
        self.abort_event = asyncio.Event()
        # The device left the bus during the console phase (the bench says
        # `device_lost`): every wait for it ends, and every step that talks to
        # it fails, until the console is opened again.
        self.device_lost = ""
        self.lost_event = asyncio.Event()
        self._msg_id = 0
        self._seq = 0
        self._logbuf: list[dict] = []
        self._loglock = asyncio.Lock()
        self._recv_task: asyncio.Task | None = None
        self._flush_task: asyncio.Task | None = None
        self.device_unit_id: int | None = None
        # Server clock, the same one the broker monitor stamps `last_seen_at`
        # with: `broker_heard` counts only what the broker heard after these.
        self.started_at = utcnow()
        self.flashed_at: datetime | None = None
        self.spec: dict = {}
        # Whose name goes on an acknowledged bench check. Filled from the run
        # row when the spec is built; "bench" until then.
        self.operator: str = ""

    # ------------------------------------------------------------- DB helpers

    async def _db(self, fn):
        def wrapped():
            db = SessionLocal()
            try:
                out = fn(db)
                db.commit()
                return out
            finally:
                db.close()

        return await asyncio.to_thread(wrapped)

    async def _load(self) -> None:
        def load(db):
            run = db.get(M.ProgrammingRun, self.run_id)
            if run is None:
                raise StepFailed(f"programming run {self.run_id} not found")
            if run.status != "running":
                raise StepFailed(f"run {self.run_id} is {run.status}, not running")
            # ONE id carries the whole truth: images, files, procedure, params.
            v = db.get(M.DeploymentVersion, run.deployment_version_id)
            if v is None:
                raise StepFailed("this run points at no deployment version")
            dep = db.get(M.Deployment, v.deployment_id)
            prod = db.get(M.ProductionRun, run.production_run_id) if run.production_run_id else None
            images = [
                {
                    "firmware_asset_id": img.asset.id, "filename": img.asset.filename,
                    "address": img.address, "sha256": img.asset.sha256,
                    "size": img.asset.size_bytes, "kind": img.asset.kind,
                    "url": f"/api/flasher/firmware/{img.asset.id}/bin",
                }
                for img in v.images
            ]
            # The berryware release first, then the artwork: two sets, each
            # an ordered manifest, and the set id is what the URL names.
            files = [
                {
                    "set_id": e.file_set_id,
                    "filename": e.filename,
                    "kind": kind,
                    "size_bytes": e.blob.size_bytes,
                    "sha256": e.blob.sha256,
                }
                for e, kind in bundle.version_entries(v)
            ]
            params: dict[str, Any] = {}
            if v.param_defaults:
                params.update(v.param_defaults)
            if v.param_set_id:
                ps = db.get(M.ParamSet, v.param_set_id)
                if ps and ps.values_enc:
                    import json as _json
                    params.update(_json.loads(crypto.decrypt_token(ps.values_enc)))
            # Who is at the bench is a property of the RUN, stamped from the
            # signed-in account when it was created. A client-sent `operator`
            # param no longer exists; seeding it here keeps `{operator}` usable
            # in a step without trusting the bench for it.
            params.setdefault("operator", run.operator or "")
            self.operator = run.operator or ""
            # A `name@station` value replaces `name` for this run's station.
            params, by_station = params_svc.for_station(params, run.station or "")
            return {
                "project_id": dep.project_id,
                "production_run_id": prod.id if prod else None,
                "deployment_name": dep.name,
                "deployment_version_no": v.version_no,
                "draft": v.status == "draft",
                "chip": dep.chip,
                "transport_profile": v.transport_profile,
                # The RESOLVED transport — baud, reset style, monitor signals —
                # so the bench keeps no table of its own. It is the profile with
                # this version's `flash_config.baud` applied, and it is why a
                # baud change is a version publish and not a web deploy
                # (user decision 2026-09-17).
                "transport": transports.resolve(v.transport_profile),
                "monitor_baud": v.monitor_baud,
                "flash_config": v.flash_config,
                "steps": v.steps or [],
                "images": images,
                "files": files,
                "params": params,
                "by_station": by_station,
            }

        self.spec = await self._db(load)
        self.vars = dict(self.spec["params"])
        for line in self.spec.get("by_station") or []:
            self.log("app", f"station parameter: {line}")
        # base_url is resolved AFTER hello, not here: the bench's own address is
        # one of the candidates and it arrives with the hello message.

    # ------------------------------------------------------------- addresses

    def _resolve_base_url(self, client_info: dict) -> None:
        """Pick the address the DEVICE will fetch from, best candidate first.

        The platform does not know its own reachable address: in production it
        is a public name, on a dev machine it is whatever LAN address the
        operator opened the bench by, and the container only ever sees a bridge
        IP. So the BENCH reports the two addresses it is provably reaching the
        platform by — as a LAST resort.

        A DEVICE IS NOT A BROWSER, so `device_base_url` sits above
        `public_base_url`: the public name is what a person opens, and this is
        what an ESP32 can actually fetch from.

        CONFIGURATION OUTRANKS THE BENCH, on purpose. The winner is an address
        the engine then tells a DEVICE to fetch its berryware from, so a value
        the browser merely asserts is used only where the platform has no usable
        one of its own. That is exactly the dev case, where `public_base_url` is
        `localhost`. In production the configured value is reachable, wins, and
        the bench candidates are never weighed at all.
        """
        candidates = [
            # A param set or an operator field says it on purpose: it wins.
            ("param", self.vars.get("base_url")),
            # The address configured for DEVICES specifically, when it differs
            # from the one browsers use. Unset almost everywhere; on this
            # deployment it is the http:// twin of the public name, because the
            # device cannot complete TLS to it. See `config.device_base_url`
            # for the measurement and decision 0025 for what it costs.
            ("device_base_url", settings.device_base_url),
            # The platform's own configuration. Reachable in production; the
            # `localhost` default on a dev machine drops out here.
            ("public_base_url", settings.public_base_url),
            # The API origin this browser calls, then the address the bench page
            # itself was opened by. In dev the Vite server proxies /api, so the
            # page address reaches the API even when the API origin is a
            # loopback port no device could use.
            ("bench api", client_info.get("api_base")),
            ("bench page", client_info.get("page_base")),
        ]
        self.base_url_tried = []
        for source, raw in candidates:
            value = str(raw or "").rstrip("/")
            if not value:
                continue
            self.base_url_tried.append(f"{source}={value}")
            why = usable_base(value)
            if why:
                self.log("app", f"base_url: {source} {value} {why} — skipped")
                continue
            self.vars["base_url"] = value
            self.base_url_source = source
            self.log("app", f"base_url = {value} (from {source})")
            return
        self.vars["base_url"] = ""
        self.base_url_source = "none"
        self.log("app", "base_url: no candidate is reachable from a device")

    def _url(self, template: str, **extra: Any) -> str:
        """Resolve a URL template against the run vars plus an op's own names.

        EVERY op that makes the device fetch something builds its URL here
        rather than gluing a base onto a path, so one resolution of `base_url`
        serves them all and a step can override the whole shape. The names in
        `extra` are per-item (a file's version id, say) and the validator knows
        them as `OP_LOCAL_VARS`.
        """
        url = str(protocol.subst(template, {**self.vars, **extra}))
        if loopback(url):
            raise StepFailed(
                f"{url} is not reachable from the device. base_url came from "
                f"{self.base_url_source or 'nothing'}; tried "
                + (", ".join(self.base_url_tried) or "nothing")
            )
        return url

    # --------------------------------------------------------------- logging

    def log(self, direction: str, text: str, device_ts: str = "") -> None:
        self._seq += 1
        self._logbuf.append({
            "run_id": self.run_id, "seq": self._seq, "ts": utcnow(),
            "device_ts": device_ts, "dir": direction, "text": text[:4000],
        })

    async def _flush_logs(self) -> None:
        async with self._loglock:
            if not self._logbuf:
                return
            batch, self._logbuf = self._logbuf, []

            def write(db):
                db.bulk_insert_mappings(M.ProgrammingLog, batch)

            await self._db(write)

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            try:
                await self._flush_logs()
            except Exception:
                pass  # never let a log hiccup kill the run

    # ------------------------------------------------------------ WS plumbing

    async def _send(self, msg: dict) -> None:
        await self.ws.send_json(msg)

    async def _recv_loop(self) -> None:
        try:
            while True:
                msg = await self.ws.receive_json()
                t = msg.get("t")
                if t == "rx":
                    line = str(msg.get("data", ""))
                    self.log("rx", line, protocol.device_ts(line))
                    self.rx_q.put_nowait(line)
                elif t == "log":
                    self.log(str(msg.get("dir", "app"))[:10], str(msg.get("text", "")))
                elif t in ("result", "prompt_result", "notice_ack"):
                    fut = self.pending.pop(int(msg.get("id", -1)), None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                elif t == "device_lost":
                    if not self.device_lost:
                        self.device_lost = str(msg.get("error") or "the port is gone")[:300]
                        self.log("err", f"the device disconnected: {self.device_lost}")
                    self.lost_event.set()
                elif t == "abort":
                    self.log("app", "operator aborted the run")
                    self.abort_event.set()
        except Exception:
            # Socket gone: abort whatever is in flight; the outer handler
            # decides the run status.
            self.abort_event.set()

    async def _await_msg(self, msg_id: int, timeout: float) -> dict:
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[msg_id] = fut
        abort_wait = asyncio.create_task(self.abort_event.wait())
        try:
            done, _ = await asyncio.wait(
                {fut, abort_wait}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
            if fut in done:
                return fut.result()
            if abort_wait in done:
                raise Aborted()
            raise StepFailed(f"no reply from the bench within {timeout:.0f}s")
        finally:
            abort_wait.cancel()
            self.pending.pop(msg_id, None)

    async def action(self, op: str, args: dict | None = None, timeout: float | None = None) -> dict:
        self._msg_id += 1
        mid = self._msg_id
        await self._send({"t": "action", "id": mid, "op": op, "args": args or {}})
        limit = timeout or ACTION_TIMEOUTS.get(op, 60)
        msg = await self._await_msg(mid, limit)
        if not msg.get("ok"):
            raise StepFailed(msg.get("error") or f"{op} failed on the bench")
        return msg.get("info") or {}

    async def prompt(self, field: str, label: str, secret: bool = True, *, kind: str = "text",
                     hint: str = "", timeout: float = 600) -> str:
        self._msg_id += 1
        mid = self._msg_id
        self.log("app", f"waiting for operator input: {label}")
        await self._send({"t": "prompt", "id": mid, "field": field, "label": label, "secret": secret,
                          "kind": kind, "hint": hint})
        msg = await self._await_msg(mid, timeout)
        return str(msg.get("value", ""))

    async def notice(self, n: dict, wait: bool = True) -> None:
        """Say it, record it, and for a warning wait for somebody to take it.

        A `block` never asks: continuing would write something false, so the
        run ends. A `warn` is the operator's call and their name goes on it
        (user decision 2026-09-19) — the reason box is offered, never required,
        because a rule that demands typing is a rule that gets typed \".\".
        """
        from ...routers.util import audit

        self._msg_id += 1
        mid = self._msg_id
        level, code = n["level"], n["code"]
        self.log("app", f"{level}: {n['text']}")

        def record(db, *, ok: bool | None = None, reason: str = ""):
            audit(db, f"flasher.check.{code}", "programming_run", self.run_id,
                  {"level": level, "text": n["text"], "data": n.get("data") or {},
                   **({} if ok is None else {"acknowledged": ok, "reason": reason})},
                  actor=self.operator or "bench")
            db.commit()

        if level == "block":
            await self._db(record)
            await self._send({"t": "notice", "id": mid, "level": level, "code": code,
                              "text": n["text"], "hint": n.get("hint") or ""})
            raise StepFailed(n["text"])

        if not wait:
            # Logged and recorded, never held: a run that found its unit by the
            # topic (marking, test) must not stop the laser on a stock state.
            await self._db(record)
            return
        await self._send({"t": "notice", "id": mid, "level": level, "code": code,
                          "text": n["text"], "hint": n.get("hint") or ""})
        msg = await self._await_msg(mid, 600)
        ok = bool(msg.get("ok", True))
        reason = str(msg.get("reason", "")).strip()[:300]
        await self._db(lambda db: record(db, ok=ok, reason=reason))
        self.log("app", f"{code}: {'continued' if ok else 'stopped'} by "
                        f"{self.operator or 'operator'}" + (f" — {reason}" if reason else ""))
        if not ok:
            raise Aborted()

    # --------------------------------------------------------- dialog helpers

    def drain_rx(self) -> None:
        while not self.rx_q.empty():
            self.rx_q.get_nowait()

    async def next_line(self, timeout: float) -> str | None:
        """The next console line, or None at the deadline — at once when the
        device is gone, since no line will come."""
        abort_wait = asyncio.create_task(self.abort_event.wait())
        lost_wait = asyncio.create_task(self.lost_event.wait())
        getter = asyncio.create_task(self.rx_q.get())
        try:
            done, _ = await asyncio.wait(
                {getter, abort_wait, lost_wait}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
            if getter in done:
                return getter.result()
            if abort_wait in done:
                raise Aborted()
            return None
        finally:
            abort_wait.cancel()
            lost_wait.cancel()
            if not getter.done():
                getter.cancel()

    async def send_serial(self, text: str) -> None:
        if self.device_lost:
            raise StepFailed(f"the device disconnected ({self.device_lost})")
        self.log("tx", text.rstrip("\n"))
        await self._send({"t": "tx", "data": text})

    async def wait_for(self, key: str, timeout: float, pattern: re.Pattern | None = None) -> Any:
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                return None
            line = await self.next_line(remaining)
            if line is None:
                return None
            if pattern is not None and pattern.search(line):
                return line
            if protocol.is_echo(line):
                continue   # the command coming back, not the answer to it
            parsed = protocol.parse_line(line)
            if parsed is not None and key and protocol.matches(parsed, key):
                return parsed

    async def send_command(
        self, cmd: str, payload: Any = None, expect_key: str | None = None,
        timeout: float = 10,
    ) -> Any:
        self.drain_rx()
        body = f"{cmd}\n" if payload in (None, "") else f"{cmd} {payload}\n"
        await self.send_serial(body)
        resp = await self.wait_for(expect_key or cmd, timeout)
        self.last_response = resp
        return resp

    # ------------------------------------------------------------- lifecycle

    async def run(self) -> None:
        status, error = "pass", None
        try:
            await self._load()
            hello = await self.ws.receive_json()
            if hello.get("t") != "hello":
                raise StepFailed("bench did not say hello")
            operator_params = hello.get("params") or {}
            self.vars.update({k: v for k, v in operator_params.items() if v not in (None, "")})
            # The bench may ask for the two ACTION ops to be left out, and
            # nothing else. One marking procedure reads the device once and
            # then engraves, prints, or both — which is what the two buttons on
            # the bench are. Letting a bench skip anything else would let it
            # decide what a unit was made under, and decision 0021 says that is
            # the version's answer, not the bench's.
            asked = {str(o) for o in (hello.get("skip_ops") or [])}
            refused = asked - SKIPPABLE_OPS
            skip = asked & SKIPPABLE_OPS
            if refused:
                self.log("app", f"the bench asked to skip {', '.join(sorted(refused))}, "
                                "which is not skippable — running it")
            if skip:
                kept = [s for s in self.spec["steps"] if s.get("op") not in skip]
                left_out = len(self.spec["steps"]) - len(kept)
                if not kept:
                    raise StepFailed(
                        "skipping " + ", ".join(sorted(skip)) + " would leave nothing to run")
                self.spec["steps"] = kept
                self.log("app", f"{left_out} step(s) left out at the bench's request: "
                                + ", ".join(sorted(skip)))
            client_info = hello.get("client_info") or {}
            self._resolve_base_url(client_info)
            # Every value, secrets included (decision 0094): the snapshot is the
            # record of what this unit was programmed with.
            snapshot = dict(self.vars)

            def start(db):
                run = db.get(M.ProgrammingRun, self.run_id)
                run.params_snapshot = snapshot
                # WHICH revision of the values this unit got (decision 0024):
                # the snapshot holds the values, the revision says which edit
                # of the set they came from.
                v = db.get(M.DeploymentVersion, run.deployment_version_id)
                run.param_set_revision_id = params_svc.current_revision_id(
                    db, v.param_set_id if v else None
                )
                run.client_info = client_info

            await self._db(start)
            self._recv_task = asyncio.create_task(self._recv_loop())
            self._flush_task = asyncio.create_task(self._flush_loop())
            await self._send({"t": "run", "spec": {
                k: self.spec[k] for k in (
                    "deployment_name", "deployment_version_no", "draft", "chip",
                    "transport_profile", "transport", "monitor_baud", "flash_config",
                    "images",
                )
            } | {"steps": [{"op": s.get("op"), "label": s.get("label", s.get("op"))}
                           for s in self.spec["steps"]]}})

            steps = self.spec["steps"]
            # Checks that failed on a `continue_on_fail` step. The run goes on
            # so one run gives the unit's whole defect list (bench gaps item 8),
            # and still ends as a fail.
            continued: list[str] = []
            for idx, step in enumerate(steps):
                label = step.get("label") or step.get("op", "?")
                await self._send({"t": "state", "index": idx, "total": len(steps),
                                  "label": label, "status": "running"})
                self.log("app", f"--- step {idx + 1}/{len(steps)}: {label} ({step.get('op')})")
                step_id = await self._db(lambda db, i=idx, s=step: self._step_start(db, i, s))
                t0 = asyncio.get_running_loop().time()
                try:
                    outcome = await self._exec(step) or "pass"
                    dur = int((asyncio.get_running_loop().time() - t0) * 1000)
                    await self._db(lambda db, sid=step_id, o=outcome, d=dur:
                                   self._step_end(db, sid, o, d, None))
                    await self._send({"t": "state", "index": idx, "total": len(steps),
                                      "label": label, "status": outcome})
                    self.log("app", f"--- step {idx + 1} {outcome} in {dur / 1000:.2f}s")
                except (StepFailed, Aborted) as e:
                    dur = int((asyncio.get_running_loop().time() - t0) * 1000)
                    msg = str(e) or ("aborted" if isinstance(e, Aborted) else "fail")
                    lost = isinstance(e, StepFailed) and self._failure_from_lost_device(step, msg)
                    if lost:
                        # A wait that ended because the device left the bus says so.
                        msg = f"the device disconnected ({self.device_lost}) — {msg}"
                    await self._db(lambda db, sid=step_id, d=dur, m=msg:
                                   self._step_end(db, sid, "fail", d, m))
                    if lost:
                        raise StepFailed(msg) from e
                    if isinstance(e, StepFailed) and step.get("continue_on_fail"):
                        continued.append(f"step {idx + 1} ({label}): {msg}")
                        self.results["continued_failures"] = list(continued)
                        await self._send({"t": "state", "index": idx, "total": len(steps),
                                          "label": label, "status": "fail"})
                        self.log("app", f"--- step {idx + 1} fail in {dur / 1000:.2f}s — "
                                        "the run goes on (continue_on_fail)")
                        continue
                    raise
            if continued:
                raise StepFailed(f"{len(continued)} check(s) failed: " + "; ".join(continued))
        except Aborted:
            status, error = "aborted", "aborted"
        except StepFailed as e:
            status, error = "fail", str(e)
            earlier = self.results.get("continued_failures") or []
            if earlier and not error.startswith(f"{len(earlier)} check(s) failed"):
                error = f"{error} (and {len(earlier)} earlier check(s) failed)"
        except Exception as e:  # engine bug or socket death — still record it
            status, error = "fail", f"engine error: {e}"
        finally:
            await self._finalize(status, error)

    def _failure_from_lost_device(self, step: dict, msg: str) -> bool:
        """True when a step failed because the open serial console vanished."""
        return bool(self.device_lost and step.get("op") in SERIAL_OPS and "disconnected" not in msg)

    def _step_start(self, db, idx: int, step: dict) -> int:
        row = M.ProgrammingStep(
            run_id=self.run_id, idx=idx, op=str(step.get("op", ""))[:40],
            label=str(step.get("label", ""))[:200], status="running",
            check_name=str(step.get("check", ""))[:60],
        )
        db.add(row)
        db.flush()
        return row.id

    def _step_end(self, db, step_id: int, status: str, dur_ms: int, error: str | None) -> None:
        row = db.get(M.ProgrammingStep, step_id)
        row.status = status
        row.duration_ms = dur_ms
        row.error = error
        resp = self.last_response
        if isinstance(resp, (dict, list)):
            row.response = resp

    async def _finalize(self, status: str, error: str | None) -> None:
        for task in (self._recv_task, self._flush_task):
            if task:
                task.cancel()
        try:
            await self._flush_logs()
        except Exception:
            pass
        clean_results = dict(self.results)

        def fin(db):
            run = db.get(M.ProgrammingRun, self.run_id)
            if run.status != "running":
                return
            run.status = status
            run.finished_at = utcnow()
            if run.started_at:
                run.duration_ms = int((run.finished_at - run.started_at).total_seconds() * 1000)
            run.error = error
            run.results = clean_results
            if run.device_unit_id:
                dev = db.get(M.DeviceUnit, run.device_unit_id)
                dv = (db.get(M.DeploymentVersion, run.deployment_version_id)
                      if run.deployment_version_id else None)
                dep = db.get(M.Deployment, dv.deployment_id) if dv is not None else None
                kind = (dep.kind if dep is not None else None) or "flash"
                dev.last_seen = utcnow()
                # A marking run found its unit by the topic (decision 0061): a
                # failed print is no verdict on the device, so only programming
                # and test runs say how the unit last did.
                if kind != "mark":
                    dev.last_status = status
                # Decision 0003 §5: the first PASS in a batch is the device's
                # `produced` event — it enters finished-goods stock at that
                # run's per-device cost, and nobody has to record it by hand.
                # Only a PROGRAMMING pass: a test or a marking run that found its
                # unit by the topic (decision 0061) never produces or names it.
                if status == "pass" and run.production_run_id and not run.draft_run and kind == "flash":
                    from ..orders import mark_produced
                    ev = None
                    try:
                        ev = mark_produced(db, dev, run.production_run_id,
                                           actor=run.operator or "flasher",
                                           note=f"passed programming run #{run.id}")
                    except Exception as e:  # noqa: BLE001 — a history conflict must not fail the run
                        import logging
                        logging.getLogger(__name__).warning(
                            f"device {dev.id}: produced event not written: {e}")
                    # Decision 0059 §7: a NEW produced event names one twin of the
                    # batch's selected stack, in this same transaction. A reflash
                    # returns no event and names nothing. The naming sits in its
                    # own savepoint after the event is flushed: if it fails, the
                    # device stays produced (a true fact) and shows as a gap.
                    if ev is not None:
                        from .. import twins as _twins

                        batch = db.get(M.ProductionRun, run.production_run_id)
                        db.flush()
                        try:
                            with db.begin_nested():
                                _twins.name_at_bench(db, dev, ev, batch, programming_run=run)
                        except Exception as e:  # noqa: BLE001 — never fail the run on bookkeeping
                            import logging
                            logging.getLogger(__name__).warning(
                                f"device {dev.id}: twin not named: {e}")
                # The marking bench engraved or labelled this device: its twin
                # records the matching process steps (0059 §5). Recorded from
                # what the run DID, whatever its final status.
                if self.results.get("marked") or self.results.get("printed"):
                    from .. import twins as _twins

                    try:
                        with db.begin_nested():
                            _twins.record_marking(db, dev, laser=bool(self.results.get("marked")),
                                                  label=bool(self.results.get("printed")),
                                                  deployment_id=dv.deployment_id if dv else None,
                                                  actor=run.operator or "",
                                                  copies=int(self.results.get("label_copies") or 1),
                                                  programming_run_id=run.id,
                                                  deployment_version_id=run.deployment_version_id)
                    except Exception as e:  # noqa: BLE001
                        import logging
                        logging.getLogger(__name__).warning(
                            f"device {dev.id}: marking steps not recorded: {e}")
                # A test procedure passed: its twin records the process's test
                # step (decision 0061).
                if status == "pass" and kind == "test" and not run.draft_run:
                    from .. import twins as _twins

                    try:
                        with db.begin_nested():
                            _twins.record_test(db, dev, deployment_id=dep.id if dep is not None else None,
                                               actor=run.operator or "", programming_run_id=run.id,
                                               deployment_version_id=run.deployment_version_id)
                    except Exception as e:  # noqa: BLE001
                        import logging
                        logging.getLogger(__name__).warning(
                            f"device {dev.id}: test step not recorded: {e}")
            # The green/red grid the device view shows. Derived here so it exists
            # for a run that died mid-way too: the steps that did pass still
            # prove their functionality, and the rest go grey.
            db.flush()
            checks.recompute(db, run)

        await self._db(fin)
        try:
            await self._send({"t": "done", "status": status, "error": error,
                              "results": clean_results})
        except Exception:
            pass

    # ------------------------------------------------------------ device row

    async def _register_device(self, chip: str, mac: str) -> None:
        mac_norm = mac.strip().lower()
        serial = mac_norm.replace(":", "").upper()

        def upsert(db):
            dev = db.query(M.DeviceUnit).filter(M.DeviceUnit.mac == mac_norm).one_or_none()
            created = dev is None
            if created:
                dev = M.DeviceUnit(
                    project_id=self.spec["project_id"], mac=mac_norm, chip=chip,
                    serial=serial,
                )
                db.add(dev)
                db.flush()
            else:
                dev.chip = chip or dev.chip
                dev.serial = dev.serial or serial
                dev.last_seen = utcnow()
            run = db.get(M.ProgrammingRun, self.run_id)
            run.device_unit_id = dev.id
            run.mac_read = mac_norm
            run.chip_read = chip
            run.attempt_no = (
                db.query(M.ProgrammingRun)
                .filter(M.ProgrammingRun.device_unit_id == dev.id,
                        M.ProgrammingRun.id != self.run_id)
                .count() + 1
            )
            # Read INSIDE the session that holds the row: `bench_checks` walks
            # `dev.events` and the batch, and the answer must come from the
            # state this run just wrote, not from a later one.
            found = bench_checks.for_device(db, run, dev, created=created,
                                            project_id=self.spec["project_id"],
                                            ops={st.get("op") for st in self.spec["steps"]})
            return dev.id, found

        self.device_unit_id, found = await self._db(upsert)
        # Outside the DB call: a warning waits for the operator, which must not
        # hold a session open. Most serious first, and a block never returns.
        for n in found:
            await self.notice(n)
        self.vars["mac"] = mac_norm
        self.vars["serial"] = serial
        self.results["chip"] = chip
        self.results["mac"] = mac_norm

    async def _register_by_topic(self, topic: str) -> None:
        """Find the unit by its Tasmota topic when the run never read a MAC.

        A marking or a test procedure talks to the firmware and reads only the
        topic (`dongle_<serial>`), so it never reaches `_register_device`, and
        until 2026-10-04 none of the 259 live marking runs was linked to a
        device — the marking steps were never recorded on a twin (decision
        0061). Only an EXISTING device of this project is taken: the exact
        topic first, then the serial after the last underscore. Nothing is
        created, and no match leaves the run unlinked, as before."""
        t = (topic or "").strip()
        if not t:
            return

        def find(db):
            hits = devices_by_topic(db, self.spec["project_id"], t)
            if len(hits) != 1:
                return None, [], len(hits)
            dev = hits[0]
            run = db.get(M.ProgrammingRun, self.run_id)
            run.device_unit_id = dev.id
            run.attempt_no = (db.query(M.ProgrammingRun)
                              .filter(M.ProgrammingRun.device_unit_id == dev.id,
                                      M.ProgrammingRun.id != self.run_id).count() + 1)
            found = bench_checks.for_device(db, run, dev, created=False,
                                            project_id=self.spec["project_id"],
                                            ops={st.get("op") for st in self.spec["steps"]})
            return dev.id, found, 1

        dev_id, found, n = await self._db(find)
        if dev_id is None:
            self.log("app", f"no single device of this project carries the topic {t!r} "
                            f"({n} found): the run is not linked to a unit")
            return
        self.device_unit_id = dev_id
        self.log("app", f"unit identified by its topic {t!r}")
        for n_ in found:
            # A block still ends the run; a warning is logged and recorded and
            # does not hold the bench (bench-safety review, 2026-10-04).
            await self.notice(n_, wait=False)

    async def _store_identity(self, names: dict[str, Any]) -> None:
        if not self.device_unit_id and names.get("topic"):
            await self._register_by_topic(str(names["topic"]))
        cols = {IDENTITY_VARS[k]: str(v) for k, v in names.items()
                if k in IDENTITY_VARS and v not in (None, "")}
        # A value longer than its column is a capture that went wrong — a
        # Berry answer with the modem's whole reply in it — not an identity.
        # Writing it would fail the run in the database, after the work is done.
        for col, val in list(cols.items()):
            limit = M.DeviceUnit.__table__.c[col].type.length
            if limit and len(val) > limit:
                self.log("app", f"{col} {val[:40]!r} is {len(val)} characters, more than the "
                                f"device record holds ({limit}) — not stored")
                del cols[col]
        if not cols or not self.device_unit_id:
            return

        def write(db):
            dev = db.get(M.DeviceUnit, self.device_unit_id)
            # Before the columns are overwritten: is one of these already on a
            # DIFFERENT unit? Afterwards the duplicate would be this device's
            # own value and nothing would be found.
            found = bench_checks.for_identity(db, dev, cols)
            # A REPLACED identity is a fact about the hardware, not a typo to
            # paint over. Writing the new IMEI/ICCID silently loses the only
            # record that the SIM in this unit was ever a different one, so a
            # change is noted on the device (user decision 2026-09-18). Filling
            # an empty column is not a change and is not noted.
            changed = []
            for col, val in cols.items():
                was = (getattr(dev, col, "") or "").strip()
                if was and was != val:
                    changed.append(f"{col}: {was} → {val}")
                setattr(dev, col, val)
            if changed:
                stamp = utcnow().strftime("%Y-%m-%d %H:%M")
                line = f"[{stamp}] identity changed on re-flash — " + "; ".join(changed)
                dev.notes = f"{dev.notes}\n{line}".strip() if dev.notes else line
                db.add(M.AuditLog(actor="flasher", action="device.identity_changed",
                                  entity_type="device_unit", entity_id=str(dev.id),
                                  details={"serial": dev.serial, "changed": changed}))
            return found

        for n in await self._db(write):
            await self.notice(n)

    def _capture(self, step: dict, resp: Any) -> dict[str, Any]:
        got: dict[str, Any] = {}
        for name, path in (step.get("capture") or {}).items():
            value = protocol.dig(resp, path)
            self.vars[name] = value
            self.results[name] = value
            got[name] = value
            self.log("app", f"captured {name} = {value!r}")
        return got

    # ----------------------------------------------------------------- steps

    async def _exec(self, step: dict) -> str | None:
        op = step.get("op")
        V = lambda v: protocol.subst(v, self.vars)  # noqa: E731
        timeout = float(step.get("timeout", 10))
        if self.device_lost and step.get("optional") and op in SERIAL_OPS:
            # Silence is what an optional step expects, and a device that is
            # gone is silent: the V2 flow's last step restarts the device.
            self.log("app", f"{step.get('cmd') or op}: the device is gone, which this step allows")
            return "pass"

        if op in BROWSER_OPS:
            args = dict(step)
            args.pop("op", None)
            args.pop("label", None)
            if op == "flash":
                images = self.spec["images"]
                kinds = step.get("kinds")
                if kinds:
                    images = [i for i in images if i["kind"] in kinds]
                if not images:
                    raise StepFailed("flash step, but the script pins no release images")
                args["images"] = images
                args["flash_config"] = self.spec["flash_config"] or {}
                self.results["images"] = [f"{i['filename']}@{i['address']}" for i in images]
            if op == "serial_open":
                args.setdefault("baud", self.spec["monitor_baud"])
            info = await self.action(op, args, timeout=float(step["timeout"]) if "timeout" in step else None)
            if op in ("serial_open", "reset"):
                # A console opened again (a C6 re-enumerates after a reset)
                # talks to whatever is on the port now.
                self.device_lost = ""
                self.lost_event.clear()
            if op == "flash":
                # From here on the device runs THIS run's firmware: anything the
                # broker hears after it is this run's doing (`broker_heard`).
                self.flashed_at = utcnow()
            if op == "esp_connect":
                chip, mac = str(info.get("chip", "")), str(info.get("mac", ""))
                if not mac:
                    raise StepFailed("bench reported no MAC")
                want = (self.spec["chip"] or "").lower().replace("-", "")
                if want and want not in chip.lower().replace("-", "").replace(" ", ""):
                    raise StepFailed(f'release expects {self.spec["chip"]} but the device reports "{chip}"')
                # HOW the bench got the chip's attention is a property of the
                # BOARD, not of the procedure: a unit that only answers with
                # BOOT held, or only at the ROM baud, has a fault worth seeing
                # in its history rather than being quietly rescued every run.
                mode = str(info.get("connect_mode", ""))
                if mode:
                    self.results["connect_mode"] = mode
                    self.log("app", f"connect mode: {mode}")
                await self._register_device(chip, mac)
            return None

        if op == "sleep":
            await asyncio.sleep(float(step.get("seconds", 1)))
            return None

        if op == "wait_boot":
            probe = step.get("probe") or {"cmd": "Status", "payload": "0", "expect_key": "Status"}
            every = float(step.get("probe_every", 2))
            pattern = re.compile(step["pattern"], re.I) if step.get("pattern") else None
            deadline = asyncio.get_running_loop().time() + timeout
            attempt = 0
            while asyncio.get_running_loop().time() < deadline:
                attempt += 1
                self.drain_rx()
                payload = probe.get("payload")
                await self.send_serial(f"{probe['cmd']} {payload}\n" if payload else f"{probe['cmd']}\n")
                window = min(every, deadline - asyncio.get_running_loop().time())
                hit = await self.wait_for(probe.get("expect_key", probe["cmd"]), window, pattern)
                if hit is not None:
                    self.log("app", f"device answered on probe {attempt} — firmware is up")
                    await asyncio.sleep(0.3)
                    self.drain_rx()
                    return None
                self.log("app", f"probe {attempt}: no answer yet")
            raise StepFailed(
                f'device never answered "{probe["cmd"]}" within {timeout:.0f}s '
                "(is it running the app, or still in the ROM/stub loader?)"
            )

        if op == "command":
            resp = await self.send_command(V(step["cmd"]), V(step.get("payload")),
                                           step.get("expect_key"), timeout)
            if resp is None:
                # `optional` means silence is the EXPECTED outcome. The V2 flow
                # ends by clearing the bench WiFi, after which the device
                # restarts and stops answering — config.py wrapped exactly this
                # call in try/except. Without the flag a correct run fails on
                # its last step.
                if step.get("optional"):
                    self.log("app", f"{step['cmd']}: no answer, which this step expects")
                    return "pass"
                raise StepFailed(f'no response to "{step["cmd"]}" within {timeout:.0f}s')
            got = self._capture(step, resp)
            await self._store_identity(got)
            return None

        if op == "set_and_check":
            value = V(step["value"])
            confirm = value if "confirm" not in step else V(step["confirm"])
            key = step.get("response_key") or step["cmd"]
            resp = await self.send_command(V(step["cmd"]), value, key, timeout)
            if resp is None:
                raise StepFailed(f"no response for {step['cmd']}")
            if not isinstance(resp, dict):
                raise StepFailed(f"unexpected response type for {step['cmd']}: {resp!r}")
            hit = next((k for k in resp if key.lower() in k.lower()), None)
            if hit is None:
                raise StepFailed(f"response for {step['cmd']} has no {key}: {resp}")
            if str(resp[hit]) != str(confirm):
                raise StepFailed(f'{step["cmd"]}: got "{resp[hit]}", expected "{confirm}"')
            self.log("app", f"{step['cmd']} confirmed = {confirm}")
            got = self._capture(step, resp)
            await self._store_identity(got)
            return None

        if op == "backlog":
            cmds = [V(c) for c in step.get("commands", [])]
            resp = await self.send_command("Backlog", "; ".join(cmds),
                                           step.get("expect_key"), timeout)
            if step.get("expect_key") and resp is None:
                raise StepFailed(f"no {step['expect_key']} response to Backlog")
            return None

        if op == "berry":
            resp = await self.send_command("Br", V(step["code"]), "Br", timeout)
            if resp is None:
                raise StepFailed("no Br response")
            # Berry is how the modem's own identity is read (IMEI, IMSI, modem
            # firmware), so its captures reach the device row exactly as a
            # `command` step's do. Before 2026-10-18 they stopped at the run.
            got = self._capture(step, resp)
            await self._store_identity(got)
            return None

        if op == "expect":
            pattern = re.compile(V(step["pattern"]), re.I)
            deadline = asyncio.get_running_loop().time() + timeout
            while asyncio.get_running_loop().time() < deadline:
                line = await self.next_line(deadline - asyncio.get_running_loop().time())
                if line is None:
                    break
                if pattern.search(line):
                    return None
            raise StepFailed(f"expected /{step['pattern']}/ not seen")

        if op == "assert_equals":
            got = self.vars.get(step["var"]) if step.get("var") else protocol.dig(self.last_response, step["path"])
            want = V(step["equals"])
            if str(got) != str(want):
                raise StepFailed(f'assert_equals: got "{got}", expected "{want}"')
            self.log("app", f"assert ok: {step.get('var') or step.get('path')} == {want}")
            return None

        if op == "assert_range":
            raw = self.vars.get(step["var"]) if step.get("var") else protocol.dig(self.last_response, step["path"])
            # A limit is a number or a {parameter}, so a station can carry its
            # own (bench gaps item 10).
            lo, hi = V(step.get("min")), V(step.get("max"))
            try:
                lo, hi = float(lo), float(hi)
            except (TypeError, ValueError):
                raise StepFailed(f"assert_range: the limits {lo!r} and {hi!r} are not both numbers")
            try:
                got = float(raw)
            except (TypeError, ValueError):
                raise StepFailed(f"assert_range: {raw!r} is not a number")
            # The value beside the limits it was judged by, per check: what
            # the first units' results are read back for to set the limits.
            name = step.get("check") or step.get("var") or step.get("path")
            self.results.setdefault("limits", {})[str(name)] = {"value": got, "min": lo, "max": hi}
            if not (lo <= got <= hi):
                raise StepFailed(f"assert_range: {got:g} outside [{lo:g}, {hi:g}]")
            self.log("app", f"assert ok: {got:g} in [{lo:g}, {hi:g}]")
            return None

        if op == "poll_until":
            return await self._poll_until(step, timeout)

        if op == "download_files":
            return await self._download_files(step)

        if op == "derive_credentials":
            return await self._derive_credentials(step)

        if op == "lte_sim_pin":
            return await self._lte_sim_pin(step, timeout)

        if op == "mark_laser":
            return await self._mark_laser(step, timeout)

        if op == "print_label":
            return await self._print_label(step, timeout)

        if op == "operator_check":
            return await self._operator_check(step)

        if op == "broker_heard":
            return await self._broker_heard(step, float(step.get("timeout", 120)))

        raise StepFailed(f'unknown op "{op}"')

    # ------------------------------------------------------------ complex ops

    def _identity_value(self, step: dict, op: str) -> str:
        """What goes on the part: the same rule for the laser and the label.

        `take_after` exists for the one shape the old tool relied on: Tasmota's
        device name is `<something>_<MAC without separators>`, and the MAC is
        what goes on the part. Keeping the split here rather than in a capture
        path means the step says out loud what it puts on the unit — and a
        device that is engraved and labelled carries the SAME string, because
        both ops read it from here.
        """
        value = str(protocol.subst(step.get("value", "{mac}"), self.vars))
        after = step.get("take_after")
        if after:
            value = value.rsplit(str(after), 1)[-1]
        if not value or "{" in value:
            raise StepFailed(f"{op}: nothing to put on the part — value resolved to {value!r}")
        if value.split() != [value]:
            raise StepFailed(
                f"{op}: {value!r} has whitespace in it, so it is not a serial")
        if not SERIAL_MIN <= len(value) <= SERIAL_MAX:
            raise StepFailed(
                f"{op}: {value!r} is {len(value)} characters. A serial is "
                f"{SERIAL_MIN} to {SERIAL_MAX}, so this is a capture that went wrong rather "
                "than something to put on a part")
        return value

    async def _print_label(self, step: dict, timeout: float) -> None:
        """Print the device's own identity on a label, through the bench agent.

        No pinned file, unlike marking: a Code 128 label has no artwork. Its
        geometry comes out of the printer's own PPD, on the bench, so the AGENT
        lays it out and this step only says what to put on it. The roll is a
        bench setting that the station may override — the printer is physical
        and the procedure is not — so the run records the roll the bench
        reports back, never the one this step asked for.
        """
        value = self._identity_value(step, "print_label")
        args = {
            "value": value,
            "size": str(step.get("roll") or ""),
            "dots": int(step.get("dots") or 3),
            "rotate": step.get("rotate", True) is not False,
            "copies": int(step.get("copies") or 1),
            "job_timeout": float(step.get("job_timeout", 120)),
        }
        self.log("app", f"printing {value}")
        info = await self.action("print_label", args,
                                 timeout=max(timeout, args["job_timeout"] + 30))
        self.results["printed"] = value
        # How many labels left the roll: the label step draws one per copy
        # (decision 0061).
        self.results["label_copies"] = args["copies"]
        if info.get("roll"):
            self.results["label_roll"] = info["roll"]
        if info.get("printer"):
            self.results["label_printer"] = info["printer"]
        if info.get("job_seconds") is not None:
            self.log("app", f"the printer finished in {info['job_seconds']:.1f}s")

    async def _mark_laser(self, step: dict, timeout: float) -> None:
        """Engrave the device's own identity, through LightBurn on the bench.

        The artwork is a device file pinned by THIS deployment version, exactly
        like berryware: the version owns which drawing a unit gets, so a
        changed logo is a version bump and the run record says which one was
        used. The bench fetches it, replaces the placeholder text with `value`,
        and hands the finished job to the marking agent — this engine never
        touches the XML and never sees the laser.

        What is engraved comes from `_identity_value`, the same rule the label
        uses, so a unit that gets both carries one string.
        """
        # Only the ARTWORK the version pins is a candidate: a version that
        # both configures and marks a unit pins its berryware beside the
        # drawing, and a .be file is not something to hand to a laser.
        files = [f for f in self.spec["files"] if f.get("kind", "berryware") == "artwork"]
        if not files:
            raise StepFailed("mark_laser: this version pins no artwork")
        wanted = str(protocol.subst(step.get("template", ""), self.vars))
        if wanted:
            match = next((f for f in files if f["filename"] == wanted), None)
            if match is None:
                have = ", ".join(f["filename"] for f in files) or "nothing"
                raise StepFailed(f"mark_laser: no pinned file called {wanted!r} (this version pins {have})")
        elif len(files) == 1:
            match = files[0]
        else:
            have = ", ".join(f["filename"] for f in files)
            raise StepFailed(f"mark_laser: name the template, this version pins {len(files)}: {have}")

        value = self._identity_value(step, "mark_laser")

        args = {
            "file_set_id": match["set_id"],
            "filename": match["filename"],
            "value": value,
            "start": bool(step.get("start", True)),
            "job_timeout": float(step.get("job_timeout", 300)),
        }
        # `device` is a LightBurn DEVICE PROFILE, not a laser source: the
        # profile carries one source's galvo calibration, and the artwork's
        # layers say which source fires ("Use Laser 2"). Which profile a product
        # is marked under is a property of the product, so the VERSION says it
        # (docs/reference/laser-marking.md, "The machine").
        if step.get("device"):
            args["device"] = str(step["device"])
        # ALWAYS stated, never inferred by the bench: the step's own if it names
        # one, else the platform's defaults.
        args["placeholders"] = ([str(step["placeholder"])] if step.get("placeholder")
                                else list(DEFAULT_MARK_PLACEHOLDERS))
        self.log("app", f"marking {value} from {match['filename']}")
        info = await self.action("mark_laser", args, timeout=max(timeout, args["job_timeout"] + 30))
        self.results["marked"] = value
        self.results["mark_template"] = match["filename"]
        if step.get("device"):
            self.results["mark_device"] = str(step["device"])
        if info.get("job_seconds") is not None:
            self.results["mark_seconds"] = info["job_seconds"]
            self.log("app", f"laser reported idle after {info['job_seconds']:.1f}s")

    async def _poll_until(self, step: dict, timeout: float) -> None:
        """Send `cmd` every `every` seconds until the response satisfies the
        condition (path+equals / path+matches / min+max), or just answers when
        no condition is given. This is how the LTE switch-over is proven:
        poll LteState until the modem reports a connection."""
        every = float(step.get("every", 2))
        path = step.get("path")
        deadline = asyncio.get_running_loop().time() + timeout
        attempt = 0
        while asyncio.get_running_loop().time() < deadline:
            attempt += 1
            resp = await self.send_command(
                protocol.subst(step["cmd"], self.vars), step.get("payload"),
                step.get("expect_key"), min(every, max(deadline - asyncio.get_running_loop().time(), 0.5)),
            )
            if resp is not None:
                ok = True
                if path:
                    value = protocol.dig(resp, path)
                    if "equals" in step:
                        ok = str(value) == str(protocol.subst(step["equals"], self.vars))
                    elif "matches" in step:
                        ok = value is not None and re.search(step["matches"], str(value), re.I) is not None
                    elif "min" in step or "max" in step:
                        try:
                            v = float(value)
                            ok = (float(protocol.subst(step.get("min", "-inf"), self.vars)) <= v
                                  <= float(protocol.subst(step.get("max", "inf"), self.vars)))
                        except (TypeError, ValueError):
                            ok = False
                    else:
                        ok = value not in (None, "")
                if ok:
                    self.log("app", f"poll_until satisfied on attempt {attempt}")
                    got = self._capture(step, resp)
                    await self._store_identity(got)
                    return None
            wait = deadline - asyncio.get_running_loop().time()
            if wait > 0:
                await asyncio.sleep(min(every, wait))
        raise StepFailed(f'poll_until: condition on "{step["cmd"]}" not met within {timeout:.0f}s')

    async def _operator_check(self, step: dict) -> None:
        """Ask the operator one yes/no question and record the answer on the run.

        For what only a person can see or do with no test jig: an LED's colour,
        a button press (CE_Dongle_V3 bench gaps, item 6). The step passes on
        "yes" and fails on anything else, with the question, the answer and the
        signed-in operator in the step's response, so the check row carries the
        evidence and the run's results keep every answer in order.
        """
        question = str(protocol.subst(step.get("question", ""), self.vars)).strip()
        if not question:
            raise StepFailed("operator_check: the step asks no question")
        hint = str(protocol.subst(step.get("hint", ""), self.vars)).strip()
        answer = (await self.prompt("confirm", question, secret=False, kind="confirm", hint=hint,
                                    timeout=float(step.get("timeout", 600)))).strip().lower()
        record = {"question": question, "answer": answer or "none",
                  "by": self.operator or "operator"}
        self.last_response = record
        self.results.setdefault("operator_answers", []).append(record)
        if answer != "yes":
            raise StepFailed(f"the operator answered {answer or 'nothing'}: {question}")
        self.log("app", f"{record['by']} answered yes: {question}")

    async def _broker_heard(self, step: dict, timeout: float) -> None:
        """Wait until the platform's broker monitor hears the unit's topic.

        `MqttCount` proves the device logged in; this proves a message the
        device published reached the broker and was read back (bench gaps,
        item 9). Only a LIVE message counts — `last_seen_at` never moves on a
        retained replay (decision 0056) — and only one heard after the flash,
        or after the run started when the run flashes nothing, so a message
        from the firmware the unit arrived with proves nothing. With `fresh`,
        only one heard after this step began. The platform never publishes to
        the broker (decision 0033): the DEVICE has to send it, so put this step
        after the one that brings MQTT up.
        """
        topic = str(protocol.subst(step.get("topic") or "{topic}", self.vars)).strip()
        if not topic or "{" in topic:
            raise StepFailed(f"broker_heard: no topic to look for (resolved to {topic!r})")
        since = utcnow() if step.get("fresh") else (self.flashed_at or self.started_at)
        every = max(float(step.get("every", 3)), 0.5)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        self.log("app", f"waiting for the broker to hear {topic} after "
                        f"{since.isoformat(timespec='seconds')}")

        def look(db):
            row = (db.query(M.DevicePresence.last_seen_at, M.DevicePresence.lwt)
                   .filter(M.DevicePresence.topic == topic).one_or_none())
            return (row[0], row[1]) if row else (None, "")

        seen, lwt = None, ""
        while True:
            seen, lwt = await self._db(look)
            if seen is not None and seen > since:
                self.last_response = {"topic": topic, "last_seen_at": seen.isoformat(),
                                      "lwt": lwt}
                self.results["broker_heard_at"] = seen.isoformat()
                self.log("app", f"the broker heard {topic} at {seen.isoformat(timespec='seconds')}")
                return None
            if self.abort_event.is_set():
                raise Aborted()
            left = deadline - loop.time()
            if left <= 0:
                break
            await asyncio.sleep(min(every, left))
        before = (f"it last heard it at {seen.isoformat(timespec='seconds')}" if seen is not None
                  else "it has never heard this topic")
        raise StepFailed(
            f"broker_heard: the broker monitor heard nothing from {topic} within {timeout:.0f}s "
            f"({before}). Check that the device publishes to the platform's broker and that "
            "the monitor is connected (Admin → Fleet broker).")

    async def _download_files(self, step: dict) -> None:
        """The device fetches every pinned file version from THIS platform over
        HTTP (UrlFetch), then the size is verified against the stored byte
        count — the V2 config.py loop, with the platform as the file host."""
        # The device gets the BERRYWARE only. Marking artwork pinned beside it
        # is the bench's business, not the device's.
        files = [f for f in self.spec["files"] if f.get("kind", "berryware") == "berryware"]
        if not files:
            raise StepFailed("download_files: the script version pins no berryware")
        if not str(self.vars.get("base_url", "")):
            raise StepFailed(
                "download_files: no address the device could fetch from — tried "
                + (", ".join(self.base_url_tried) or "nothing")
                + ". Open the bench by the platform's LAN address, or set the "
                "base_url param."
            )
        template = step.get("url") or FILE_URL_TEMPLATE
        per_file_timeout = float(step.get("timeout", 30))
        retries = int(step.get("retries", 3))
        for f in files:
            url = self._url(template, file_set_id=f["set_id"], filename=f["filename"])
            ok = False
            for attempt in range(1, retries + 1):
                resp = await self.send_command("UrlFetch", url, "UrlFetch", per_file_timeout)
                if isinstance(resp, dict) and any(
                    str(v) == "Done" for k, v in resp.items() if "urlfetch" in k.lower()
                ):
                    ok = True
                    break
                self.log("app", f"download attempt {attempt} for {f['filename']} failed")
            if not ok:
                raise StepFailed(f"failed to download {f['filename']} after {retries} attempts")
            size = await self._file_size(f["filename"])
            if size != f["size_bytes"]:
                raise StepFailed(
                    f"{f['filename']}: device reports {size} bytes, platform stored {f['size_bytes']}"
                )
            self.log("app", f"{f['filename']} downloaded, {size} bytes verified")
            self.results.setdefault("downloaded", []).append(f["filename"])

    async def _file_size(self, filename: str) -> int:
        resp = await self.send_command("Br", f'return open("{filename}", "r").size()', "Br", 10)
        if isinstance(resp, dict):
            value = next((v for k, v in resp.items() if k.lower() == "br"), None)
            try:
                return int(value)
            except (TypeError, ValueError):
                return -1
        return -1

    async def _derive_credentials(self, step: dict) -> None:
        """Port of the V2 credential block: username = the device's Tasmota
        topic, password derived from username + fleet salt. Written to
        device_config_values (per-device, clear by decision 2026-07-27)."""
        user_var = step.get("user_var", "topic")
        username = str(self.vars.get(user_var, "") or "")
        if not username or len(username.split("_")) != 2:
            raise StepFailed(f"derive_credentials: no usable device name in var {user_var!r} ({username!r})")
        salt = str(self.vars.get(step.get("salt_param", "creds_salt"), "") or "")
        if not salt:
            raise StepFailed("derive_credentials: creds_salt param is missing")
        username, password, salt, final_hash = credentials.derive(username, "", salt)
        line = credentials.mosquitto_line(username, salt, final_hash)
        self.vars["mqtt_user"] = username
        self.vars["mqtt_password"] = password
        self.results["mqtt_user"] = username
        if not self.device_unit_id:
            raise StepFailed("derive_credentials: no device identified yet (esp_connect must run first)")

        def write(db):
            for key, value, secret in (
                ("mqtt_user", username, False),
                ("mqtt_password", password, True),
                ("mqtt_creds_line", line, True),
            ):
                (db.query(M.DeviceConfigValue)
                   .filter(M.DeviceConfigValue.device_unit_id == self.device_unit_id,
                           M.DeviceConfigValue.key == key,
                           M.DeviceConfigValue.current.is_(True))
                   .update({"current": False}))
                db.add(M.DeviceConfigValue(
                    device_unit_id=self.device_unit_id, key=key, value=value,
                    is_secret=secret, set_by_run_id=self.run_id, current=True,
                ))

        await self._db(write)
        self.log("app", f"MQTT credentials derived for {username}")

    async def _lte_sim_pin(self, step: dict, timeout: float) -> str | None:
        """Provision the SIM PIN, once. Resolution order (user decision
        2026-07-29): operator field on the bench → param set default → mid-run
        prompt. A script for PIN-less SIMs omits this step, or marks it
        optional so an empty value skips it.

        NEVER retried: the firmware's own driver documents that a re-sent
        wrong PIN would PUK-lock the SIM within minutes (xdrv_128 ~483)."""
        pin = str(self.vars.get("sim_pin", "") or "").strip()
        if not pin:
            if step.get("optional"):
                self.log("app", "no SIM PIN configured — step marked optional, skipping")
                return "skipped"
            pin = (await self.prompt("sim_pin", "Enter the SIM PIN for this device", secret=True)).strip()
            if not pin:
                raise StepFailed("no SIM PIN provided")
            self.vars["sim_pin"] = pin
        resp = await self.send_command("LteSimPin", pin, "LteSimPin", timeout)
        if resp is None:
            raise StepFailed("no response to LteSimPin")
        self.log("app", "SIM PIN provisioned (sent once, never retried)")
        return None
