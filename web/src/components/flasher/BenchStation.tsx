/** One bench slot: a granted serial port, a live log, and the run lifecycle
 *  against the backend engine. Chromium-only (Web Serial). */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  apiBaseUrl,
  createBenchRun,
  createProgrammingRun,
  errorMessage,
  getDeploymentVersion,
  type FlasherMeta,
} from "../../api";
import {
  runMarkJob,
  runPrintJob,
  watchSerialPorts,
  type AgentPort,
  type AgentPrinter,
  type AgentRoll,
} from "../../flasher/benchAgent";
import { rollChoiceText, rollChoices, rotateFor } from "../../flasher/label";
import RollSelect from "./RollSelect";
import { RunClient, type BenchNotice, type RunSpec } from "../../flasher/runClient";
import { playVerdict } from "../../flasher/sound";
import {
  CANCELLED,
  Station,
  canClaimSole,
  claimSole,
  releaseSole,
  watchSole,
  readStationName,
  readStationSocket,
  writeStationName,
  type LogDir,
} from "../../flasher/station";
import SocketPicker from "./SocketPicker";
import Field from "../Field";
import { useModal } from "../modal";
import { useStickyState } from "../../useStickyState";
import { useLoad } from "../useLoad";

/** The two actions a marking procedure can perform. */
export type MarkOp = "mark_laser" | "print_label";

/** One run of the selected steps (decision 0076): a procedure version, and for
 *  a marking procedure which of its actions this run performs. The page builds
 *  them from the batch's process, in route order; a press runs them in turn
 *  and stops at the first that does not pass. */
export interface BenchSegment {
  versionId: number;
  /** what the operator reads: "Program", "Test", "Laser mark + Barcode label" */
  label: string;
  /** the marking actions this run performs; empty for a programming run */
  markOps: MarkOp[];
}

const MARK_OPS: MarkOp[] = ["mark_laser", "print_label"];

export interface StationSlotProps {
  index: number;
  /** null = bench trial: no batch, and a DRAFT version is allowed */
  productionRunId: number | null;
  /** the selected steps, as runs, in order */
  segments: BenchSegment[];
  overrideReason: string;
  simPin: string;
  /** Which project an erased device belongs to, for the run record. */
  projectId: number | null;
  /** `/meta`. The station keeps NO constants that decide what happens to a
   *  device: the serial bounds, the marking placeholders and the label rolls
   *  all come from the platform (decision 2026-09-17). */
  meta?: FlasherMeta | null;
  /** "mark" when the selected steps include a marking one: ONE station, since
   *  there is one laser and one device is marked at a time, laid out around the
   *  device's serial. "program" otherwise. */
  layout: "program" | "mark";
  /** Run the selected steps by itself when a device arrives, armed once per
   *  device. Opt-in, off by default, because a programming run erases the
   *  device first. A marking run also waits until the device has said who it
   *  is and the machines it needs are ready. */
  autoStart?: boolean;
  /** Play the PASS or FAIL sound when the selected steps have all ended
   *  (user request 2026-10-24). On by default; the page has the switch. */
  sound?: boolean;
  /** The agent serves one station at a time — it is from before per-port
   *  consoles (decision 0099). A press then claims the bench (`claimSole`),
   *  and an automatic start waits until the claim is free. */
  oneAtATime?: boolean;
  /** Another station is working under that rule: the buttons say so. */
  othersBusy?: boolean;
  /** This station started or stopped working, for the rule above. */
  onBusyChange?: (busy: boolean) => void;
  /** Marking only: what the bench agent reports, polled by the page. The
   *  station shows each machine above its own button, because "the laser is
   *  not answering" and "the printer has no roll" are fixed in two different
   *  places and neither is fixed here. */
  agentUp?: boolean;
  laser?: {
    responsive: boolean;
    busy: boolean | null;
    /** the laser CONTROLLER on the bench machine's USB bus; null = the agent cannot tell */
    laserUsb?: { present: boolean; name: string; ids: string } | null;
  };
  printers?: AgentPrinter[];
  /** The rolls that printer's PPD actually offers. */
  rolls?: AgentRoll[];
  onRunCreated?: (runId: number) => void;
}

interface LogRow {
  dir: LogDir;
  text: string;
}

type SlotStatus = "empty" | "ready" | "busy" | "pass" | "fail" | "aborted";

/** What the port row reports, which is NOT the same as the run's status: a
 *  device can be sitting there ready while the slot has never been run. */
type PortState = "none" | "empty" | "waiting" | "working" | "gone";

/** Chip erase reports no progress at all, so the bar is an estimate: it walks
 *  to 90% over this long and then waits for the real completion. Measured on a
 *  V2 dongle (run 6329): 2.8 s. The estimate is deliberately longer than that,
 *  because a bar that stalls at 90% reads better than one that finishes early
 *  and then sits at 100% doing nothing. */
/** Stations a bench can have, for reading back which sockets are taken.
 *  Mirrors MAX_STATIONS in pages/Bench.tsx. */
const MAX_SLOTS = 4;

const ERASE_ESTIMATE_MS = 6000;

/** How long a socket must stay empty, with the station idle, before the SAME
 *  unit coming back counts as a new arrival. A C6 on USB-Serial/JTAG leaves
 *  the bus for 2 to 3 s on each of its own resets (runs 8981, 8994), and one
 *  that reset after its run must not start that run again. A different unit
 *  needs no wait: its USB serial number (its MAC) says so at once. */
const REPLUG_GAP_MS = 6000;

/** What a serial may be, for anything that goes ON a part (user decision
 *  2026-09-17). The same bounds the engine enforces in `_identity_value`: the
 *  bench checks them so a bad one is caught before a run is created, and the
 *  engine checks them because the bench is not the only way in.
 *
 *  A V2 dongle's MAC is twelve hex characters and shorter product serials
 *  exist. Something outside this range is a capture that went wrong — a whole
 *  Tasmota topic, an empty split — not a serial anybody meant to engrave. */
/** "" when the value is usable, otherwise why it is not. The bounds come from
 *  `/meta`; the engine is still the gate, and these only catch a bad capture
 *  before a run is created. */
function serialProblem(value: string, min: number, max: number): string {
  if (!value) return "no serial yet";
  if (value.split(/\s/).length > 1) return `"${value}" has a space in it`;
  if (value.length < min || value.length > max)
    return `"${value}" is ${value.length} characters — a serial is ${min} to ${max}`;
  return "";
}

/** The roll to offer when nothing else says. The AGENT lists what the
 *  printer's PPD actually knows and the `print_label` step names the one a
 *  procedure expects — this is only the last resort, and buying a new roll must
 *  not be a code change (decision 2026-09-17: bench settings live on the
 *  platform or on the step, never in a bundle). */
const FALLBACK_ROLL = { size: "w72h154", label: "25 x 54 mm", note: "11352 return address" };

/** What a CUPS state reason means in a sentence. Matched against the DYMO
 *  LabelWriter 550 PPD's `cupsIPPReason` set (and generic IPP reasons). */
const PRINTER_ADVICE: Record<string, string> = {
  "com.dymo.slot-status-error":
    "there is no roll in it, the lid is open, or the labels are not DYMO Authentic",
  "com.dymo.busy-error":
    "the printer did not answer over USB — power-cycle it if a retry does not clear it",
  "com.dymo.out-of-paper-error": "the roll has run out",
  "com.dymo.paper-size-error": "the selected label size does not match the loaded roll",
  "com.dymo.paper-size-undefine-error": "no label roll detected — check the roll and lid",
  "com.dymo.head-overheat-error": "the print head is overheated — wait a moment",
  "com.dymo.counterfeit-error": "the roll is not recognised as DYMO Authentic",
  "com.dymo.read-error": "cannot read data from the printer — check the USB cable",
  "com.dymo.general-error": "general print error — check the printer and power-cycle if needed",
  "media-empty-error": "the roll has run out",
  "media-jam": "a label is jammed",
  "cover-open": "the lid is open",
  "offline-report": "it is switched off or unplugged",
};

function printerAdvice(reasons: string): string {
  const parts: string[] = [];
  for (const raw of (reasons || "").split(",")) {
    const advice = PRINTER_ADVICE[raw.trim()];
    if (advice && !parts.includes(advice)) parts.push(advice);
  }
  return parts.join("; ");
}

/** Advice for the failures an operator can act on, rather than a wall of text
 *  on every error.
 *
 *  A device that resets but never reaches the bootloader is the DTR/IO0 half of
 *  the auto-reset circuit not pulling the pin low — measured on one unit
 *  (2026-09-16) where EN worked and IO0 did not, and esptool from a terminal
 *  failed the same way. Holding BOOT grounds IO0 by hand, which is both the
 *  workaround and the test that proves where the fault is.
 */
function hintFor(message: string): string | null {
  if (/failed to connect|no serial data|wrong boot mode|invalid head of packet/i.test(message))
    return "Hold the device's BOOT button while you start, and release it once it says Connecting. If that works, the board's auto-reset circuit is not pulling IO0 low.";
  if (/failed to open serial port/i.test(message))
    return "Unplug the device and plug it back in, then try again.";
  if (/timed out|timeout|head of packet|no response/i.test(message))
    return "The device answered and then stopped. That is usually a marginal USB cable or socket, which fails once the link speeds up — try another one.";
  return null;
}

export default function BenchStation(props: StationSlotProps) {
  const [station] = useState(() => new Station());
  const [status, setStatus] = useState<SlotStatus>("empty");
  const [stepLabel, setStepLabel] = useState("idle");
  const [portLabel, setPortLabel] = useState("—");
  const [progress, setProgress] = useState<number | null>(null);
  // Two bars: how far through THIS step, and how far through the procedure.
  // The first is the one an operator watches during a 90-second flash write.
  const [stepNo, setStepNo] = useState<{ index: number; total: number } | null>(null);
  const [portState, setPortState] = useState<PortState>("none");
  // One marking station, so it is named for the job rather than numbered.
  const nameKey = props.layout === "mark" ? "mark" : props.index;
  const slotName = props.layout === "mark" ? "Marking station" : `Station ${props.index + 1}`;
  const [name, setName] = useState(() => readStationName(nameKey) || slotName);
  const [renaming, setRenaming] = useState(false);
  const [bootWait, setBootWait] = useState(false);
  /** What the last run actually engraved. The operator's check is against the
   *  PART, so this has to be readable from arm's length — it is the one number
   *  a marking bench exists to get right. */
  const [marked, setMarked] = useState<string | null>(null);
  /** MANUAL means the operator supplies the serial instead of the device.
   *  For a unit that is dead, uncased, or whose label was spoiled — the laser
   *  does not care where the string came from, and the box is the same box. */
  const [manual, setManual] = useState(false);
  const [typed, setTyped] = useState("");
  /** What the last run printed, shown beside what it engraved. */
  const [printed, setPrinted] = useState<string | null>(null);
  /** What the device said when it arrived, before anything was pressed.
   *
   *  The marking bench reads the identity as soon as a device appears, so the
   *  operator checks the serial against the part FIRST and a press does not
   *  wait for the firmware. `value` is what would go on the part — the capture
   *  put through the same `take_after` split the action steps use, so the box
   *  and the laser cannot show different strings. */
  const [preread, setPreread] = useState<{ value: string; raw: string } | null>(null);
  const [prereadError, setPrereadError] = useState<string | null>(null);
  const [prereading, setPrereading] = useState(false);
  /** The two machines are armed separately: a bench may be engraving all day
   *  and printing nothing, or the other way round while the laser is down.
   *  One checkbox for both made the working half wait for the broken one. */
  /** Nodes the agent can see: the list for Assign socket…, and the answer to
   *  "is anything plugged into this station's socket". There is no browser path
   *  any more — all serial work is the agent's (decision 0023). */
  const [agentPorts, setAgentPorts] = useState<AgentPort[] | null>(null);
  const [picking, setPicking] = useState(false);
  /** Two counters, read off the agent's port list. `appeared` goes up every
   *  time the socket's node comes back, the station's own resets included.
   *  `arrival` goes up only for a NEW device: another USB serial number, or
   *  the socket empty for a while with the station idle. The verdict clear
   *  and the automatic start act once per ARRIVAL — acting on every
   *  reappearance would run a C6 again after the reset that ends its own run.
   *  The marking read acts once per appearance, since asking is harmless. */
  const [appeared, setAppeared] = useState(0);
  const [arrival, setArrival] = useState(0);
  const presence = useRef<{ present: boolean; serial: string; gapSince: number | null }>(
    { present: false, serial: "", gapSince: null },
  );
  const appearedRef = useRef(0);
  /** Forget what was in the socket: it is another socket now. */
  const resetPresence = () => {
    presence.current = { present: false, serial: "", gapSince: null };
    appearedRef.current = 0;
  };
  /** `busy` and `arrival` for callbacks that must read the latest value. */
  const busyRef = useRef(false);
  const arrivalRef = useRef(0);
  /** The arrival the automatic start last acted on, or a press used up. */
  const autoHandled = useRef(0);
  /** Goes up when another station lets go of the bench (`releaseSole`). */
  const [soleTick, setSoleTick] = useState(0);
  useEffect(() => watchSole(() => setSoleTick((n) => n + 1)), []);
  /** Open by default: the log is what an operator watches during a run, and a
   *  fold they have to open every time is one they stop opening. Remembered
   *  per station once they close it. */
  const [logOpen, setLogOpen] = useStickyState<boolean>(`flasher.log-open.${nameKey}`, true);
  // ONE poll for the whole page (`watchSerialPorts`): four stations asking on
  // their own cost twenty lsof runs every two seconds on the bench machine.
  useEffect(() => watchSerialPorts(setAgentPorts), []);
  /** The roll is the PROCEDURE's: its label step names it (decision 0076).
   *  This is the bench's override, for the rare day another roll is loaded —
   *  empty means "the procedure's". A new key, so a roll remembered under the
   *  old rule does not read as an override. */
  const [roll, setRoll] = useStickyState<string>("mark.roll.override", "");
  const [printer, setPrinter] = useStickyState<string>("mark.printer", "");
  const [labelSetupOpen, setLabelSetupOpen] = useState(false);
  /** The marking procedure's own template and placeholder, so a typed mark and
   *  a run cannot disagree about which drawing a unit gets. */
  const [log, setLog] = useState<LogRow[]>([]);
  const [runId, setRunId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [hint, setHint] = useState<string | null>(null);
  // The `finally` that records the run cannot read state it just set, so the
  // outcome is kept where it can.
  const statusRef = useRef<string>("pass");
  const errorRef = useRef<string>("");
  const [prompt, setPrompt] = useState<{
    label: string;
    secret: boolean;
    kind: "text" | "confirm";
    hint: string;
    resolve: (v: string) => void;
  } | null>(null);
  const [notice, setNotice] = useState<
    { n: BenchNotice; resolve: (r: { ok: boolean; reason: string }) => void } | null
  >(null);
  // The SIM PIN prompt has no cancel: the flashing run is waiting on the answer, so
  // Escape and a click outside must not dismiss it. It still locks the page behind it.
  const modal = useModal(null, { active: !!prompt });
  const noticeModal = useModal(null, { active: !!notice });
  const clientRef = useRef<RunClient | null>(null);
  /** Abort was pressed: what is running stops, and nothing after it starts. */
  const stopRef = useRef(false);
  const logBox = useRef<HTMLDivElement>(null);
  /** Follow the tail only while the operator is already AT the tail. Read on
   *  every scroll rather than measured after the append, because by then the
   *  new line has already moved the bottom away from them. */
  const logStick = useRef(true);

  const pushLog = useCallback((dir: LogDir, text: string) => {
    setLog((rows) => {
      const next = [...rows, { dir, text }];
      // keep the DOM bounded; the FULL log is in Postgres
      return next.length > 1500 ? next.slice(-1000) : next;
    });
  }, []);

  // Scroll the LOG BOX, never the page. scrollIntoView() walks every scrollable
  // ancestor, so one log line dragged the whole bench view down and an operator
  // reading anything else on the page lost their place four times a second.
  useEffect(() => {
    const box = logBox.current;
    if (box && logStick.current) box.scrollTop = box.scrollHeight;
  }, [log]);

  // Adopt a port the browser has ALREADY granted, so a configured bench needs
  // no click at all: plug the device in and the slot is ready. Without a serial
  // policy this finds nothing and the operator picks once per device, which is
  // the most Web Serial allows for an adapter with no USB serial number.
  /** ONE place that reads the port's state into the UI.
   *
   *  Every path that can change it calls this — adoption, the connect and
   *  disconnect events, picking a port by hand, and the end of a run. It is one
   *  function because it was four, and the two that updated only the label left
   *  the pill saying "device disconnected" until the page was reloaded.
   */
  /** The run that marks, if the selected steps include one. */
  const markSeg = props.segments.find((s) => s.markOps.length > 0) ?? null;
  const markVersionId = markSeg?.versionId ?? null;
  const { data: markVersion } = useLoad(
    (signal) => getDeploymentVersion(markVersionId as number, signal).catch(() => null),
    [markVersionId],
    { enabled: !!markVersionId, keep: true },
  );

  const syncPort = useCallback(
    (working = false) => {
      setPortLabel(station.portLabel);
      // The agent's list IS the truth: a node that exists is a cable that is
      // plugged in. Nothing in this tab holds a handle, so there is no "gone".
      const node = station.socket;
      const present = !!node && (agentPorts ?? []).some((p) => p.device === node);
      setPortState(working ? "working" : !node ? "none" : present ? "waiting" : "empty");
      setStatus((cur) => (cur === "empty" && present ? "ready" : cur));
    },
    [station, agentPorts],
  );

  // A cable arriving or leaving is a change in the agent's list. While a run
  // works the pill keeps saying so: a C6 leaves the bus on every reset of its
  // run, and the pill flickering "socket empty" mid-run read as a fault.
  useEffect(() => {
    syncPort(busyRef.current);
  }, [agentPorts, syncPort]);

  // Is this a NEW device? See `appeared` and `arrival` above.
  useEffect(() => {
    if (!agentPorts) return; // the agent is not answering: no news either way
    const node = station.socket;
    const entry = node ? agentPorts.find((x) => x.device === node) : undefined;
    const p = presence.current;
    const now = Date.now();
    if (!entry) {
      p.present = false;
      // A gap counts only while the station is idle. During a run the
      // station's own resets take the node away, and that is not a removal.
      if (busyRef.current) p.gapSince = null;
      else p.gapSince ??= now;
      return;
    }
    const serial = entry.serial_number ?? "";
    // Still there, and still the same unit. A swap quicker than one poll
    // shows only as another serial number.
    if (p.present && (!serial || serial === p.serial)) return;
    if (busyRef.current) {
      // Nothing is an arrival while the station works on its unit: whatever
      // the bus says meanwhile — a reset, a serial read differently in ROM
      // mode — is the unit under the run. Counting it would start the run
      // again the moment this one ends.
      p.present = true;
      if (serial) p.serial = serial;
      appearedRef.current += 1;
      setAppeared((n) => n + 1);
      return;
    }
    const gap = p.gapSince === null ? null : now - p.gapSince;
    // Does this unit leave the bus when it resets? The run's transport says
    // so once a run has had one (a C6 on USB-Serial/JTAG does; a bridge stays
    // on the bus whatever the chip does). Before that, a USB serial number is
    // the hint: the C6 has one, a CH340 has none.
    const resets = station.transport ? station.transport.reenumerates_on_reset : Boolean(serial);
    const isNew =
      appearedRef.current === 0 || // the first device this station has seen
      (Boolean(serial) && Boolean(p.serial) && serial !== p.serial) ||
      (gap !== null && gap >= (resets ? REPLUG_GAP_MS : 0));
    p.present = true;
    p.gapSince = null;
    if (serial) p.serial = serial;
    appearedRef.current += 1;
    setAppeared((n) => n + 1);
    if (isNew) setArrival((n) => n + 1);
  }, [agentPorts, station]);

  // The station talks BEFORE a run too. RunClient wires this up when a run
  // starts, which left port adoption, re-acquisition and every open failure
  // reporting into a no-op — the operator saw an idle slot and no reason why.
  useEffect(() => {
    station.onEvent = pushLog;
    // Not a modal: the bench keeps retrying while the operator reaches for the
    // device, so this is a notice with a way out, not a question that blocks.
    station.onBootWait = setBootWait;
    // The slot number is the tie-break when an unclaimed port appears, so it
    // has to be registered before anything can arrive.
    station.register(props.index);
    return () => station.unregister();
    // NOT `syncPort` or `adopt`: both depend on the agent's port list, which is
    // re-polled every two seconds, so this effect tore the station down and
    // built it up again on every poll — visible as "port released" scrolling
    // through a running flash (bench, 2026-09-17).
  }, [station, pushLog, props.index]);

  // No navigator.serial listeners: this tab holds no port, so a plug event
  // means nothing here. The agent's port list, polled above, is the signal.

  /** Sockets other stations own, so the picker can say so. */
  const takenBy = useMemo(() => {
    const out: Record<string, string> = {};
    for (let i = 0; i < MAX_SLOTS; i++) {
      if (i === props.index && props.layout !== "mark") continue;
      const node = readStationSocket(i);
      if (node) out[node] = readStationName(i) || `Station ${i + 1}`;
    }
    // The marking station is keyed "mark", not by slot.
    if (props.layout !== "mark") {
      const markNode = readStationSocket("mark" as unknown as number);
      if (markNode) out[markNode] = readStationName("mark") || "Marking station";
    }
    return out;
  }, [props.index, props.layout, picking]);

  /** Assign this station a USB socket.
   *
   *  A LIVE list, not Chrome's port picker: the agent sees the real `/dev/cu.*`
   *  names, and `SocketPicker` watches them while it is open so the operator can
   *  plug the device in and take the row that appears (decision 0023, user
   *  request 2026-09-17). Nothing here asks the browser for a serial
   *  permission, which is what makes the bench browser-independent.
   */
  const pickPort = () => {
    setError(null);
    setPicking(true);
  };

  /** Chip erase, straight from the browser and deliberately NOT a run.
   *
   *  It is a workshop action — clear a unit before re-programming it — and a
   *  row per erase would bury the production runs it sits next to. The
   *  programming run that follows is the traceable event (user decision
   *  2026-09-16). esptool reports no progress for an erase, so the bar is
   *  estimated; see ERASE_ESTIMATE_MS.
   */
  const erase = async () => {
    try {
      await station.ensurePort();
    } catch (err) {
      setError(errorMessage(err));
      return;
    }
    if (props.oneAtATime && !claimSole(props.index)) {
      setError("Another station is working, and this bench agent runs one station at a time.");
      return;
    }
    setError(null);
    setHint(null);
    setStatus("busy");
    syncPort(true);
    setStepNo({ index: 0, total: 1 });
    setStepLabel("erasing flash");
    const startedAt = new Date().toISOString();
    // Everything the station says during the erase, so a failure is readable
    // afterwards instead of only while it is on screen.
    const lines: { dir: string; text: string }[] = [];
    const record = station.onEvent;
    station.onEvent = (dir, text) => {
      lines.push({ dir, text });
      record(dir, text);
    };
    let mac = "";
    let chip = "";
    const started = performance.now();
    const ticker = setInterval(() => {
      const share = Math.min(1, (performance.now() - started) / ERASE_ESTIMATE_MS);
      setProgress(Math.round(share * 90));
    }, 100);
    stopRef.current = false;
    try {
      // 115200: no baud change, so a marginal board cannot fall over on the
      // one step an erase does not need. See Station.espOpen.
      ({ mac, chip } = await station.espOpen("", 115200));
      // Abort between the two agent jobs: there is no job to cancel then.
      if (stopRef.current) throw new Error(CANCELLED);
      await station.espErase();
      setProgress(100);
      statusRef.current = "pass";
      errorRef.current = "";
      setStatus("pass");
      setStepLabel("flash erased");
    } catch (err) {
      const message = errorMessage(err);
      // Abort during Erase stops esptool on the agent (work list row 51). The
      // flash may be half erased, so the record keeps it — as aborted.
      const stopped = message === CANCELLED;
      statusRef.current = stopped ? "aborted" : "fail";
      errorRef.current = message;
      if (!stopped) {
        setError(message);
        setHint(hintFor(message));
      }
      setStatus(stopped ? "aborted" : "fail");
      setStepLabel(stopped ? "erase stopped" : "erase failed");
    } finally {
      releaseSole(props.index);
      clearInterval(ticker);
      station.onEvent = record;
      await station.cleanup();
      setStepNo(null);
      setProgress(null);
      syncPort();
      // Once the MAC is known the attempt belongs in the device's history —
      // a failure that leaves no trace is the one you meet again next batch.
      // An erase that never reached a MAC has no device to attach to.
      if (mac && props.projectId) {
        try {
          const made = await createBenchRun({
            action: "erase", project_id: props.projectId, mac, chip,
            status: statusRef.current, error: errorRef.current,
            station: `slot ${props.index + 1}`,
            started_at: startedAt, log: lines,
          });
          setRunId(made.run_id);
        } catch (err) {
          pushLog("err", `could not record this erase: ${errorMessage(err)}`);
        }
      }
    }
  };

  /** Engrave what the operator typed, with no device in the loop.
   *
   *  It goes through `runMarkJob` — the SAME path a marking run takes — so the
   *  template, the placeholder and the agent are identical and only the source
   *  of the string differs.
   *
   *  It is NOT recorded (user decision 2026-09-17). A typed value names no run
   *  and proves nothing about a device — the operator is replacing a spoiled
   *  label or engraving a bare part — and a history row that says a unit was
   *  marked, with nobody able to say against what, is worse than no row.
   *  Everything the two BUTTONS do runs the procedure, and that still records.
   */
  const markTyped = async (): Promise<boolean> => {
    const step = (markVersion?.steps ?? []).find(
      (x) => (x as { op?: string }).op === "mark_laser",
    ) as
      | { template?: string; placeholder?: string; job_timeout?: number; device?: string }
      | undefined;
    // Only the artwork: a version that configures AND marks pins its
    // berryware beside the drawing, and the engine applies the same filter.
    const files = (markVersion?.files ?? []).filter((f) => f.kind === "artwork");
    const file = step?.template
      ? files.find((f) => f.filename === step.template)
      : files.length === 1
        ? files[0]
        : undefined;
    const value = typed.trim().toUpperCase();
    if (!file || serialProblem(value, props.meta?.serial_len?.min ?? 8, props.meta?.serial_len?.max ?? 12)) {
      return false;
    }

    setError(null);
    setHint(null);
    setStatus("busy");
    setStepLabel(`engraving ${value}`);
    setMarked(null);
    let out: { status: string; error?: string };
    try {
      out = await runMarkJob(
        apiBaseUrl(),
        {
          fileSetId: file.set_id,
          filename: file.filename,
          value,
          // Stated, never guessed: the step's own, else the platform's.
          placeholders: step?.placeholder
            ? [String(step.placeholder)]
            : (props.meta?.mark_placeholders ?? []),
          device: step?.device,
          start: true,
          jobTimeoutS: Number(step?.job_timeout ?? 300),
        },
        (dir, text) => pushLog((dir as LogDir) ?? "app", text),
      );
    } catch (err) {
      out = { status: "fail", error: errorMessage(err) };
      pushLog("err", out.error ?? "");
    }
    if (out.status === "pass") {
      setMarked(value);
      setStatus("pass");
      setStepLabel("engraved");
      return true;
    }
    setError(out.error ?? "the mark failed");
    setStatus("fail");
    setStepLabel("mark failed");
    return false;
  };

  /** Print what the operator typed, with no device in the loop.
   *
   *  The twin of the manual mark, through `runPrintJob` — the same path a run
   *  takes — and unrecorded for the same reason. A spoiled label is the
   *  commonest thing on a marking bench, and reprinting one is not a new fact
   *  about the unit.
   */
  const printTyped = async (): Promise<boolean> => {
    const value = typed.trim().toUpperCase();
    if (serialProblem(value, props.meta?.serial_len?.min ?? 8, props.meta?.serial_len?.max ?? 12)) return false;
    setError(null);
    setHint(null);
    setStatus("busy");
    setStepLabel(`printing ${value}`);
    setPrinted(null);
    let out: { status: string; error?: string };
    try {
      out = await runPrintJob(
        { value, printer: printer || undefined, roll: rollUsed, ...labelStepArgs() },
        (dir, text) => pushLog((dir as LogDir) ?? "app", text),
      );
    } catch (err) {
      out = { status: "fail", error: errorMessage(err) };
      pushLog("err", out.error ?? "");
    }
    if (out.status === "pass") {
      setPrinted(value);
      setStatus("pass");
      setStepLabel("printed");
      return true;
    }
    setError(out.error ?? "the label did not print");
    setStatus("fail");
    setStepLabel("print failed");
    return false;
  };

  /** The step that reads the device's identity, and the split applied to it.
   *
   *  Read off the VERSION rather than hard-coded, so the bench asks the device
   *  exactly what the procedure asks it. A marking version that captured
   *  something else would pre-read that instead, with no change here.
   */
  const identityPlan = useCallback(() => {
    const steps = (markVersion?.steps ?? []) as Record<string, unknown>[];
    const read = steps.find(
      (x) => x.op === "command" && Object.keys((x.capture as object) ?? {}).length,
    );
    if (!read) return null;
    const capture = read.capture as Record<string, string>;
    const path = Object.values(capture)[0];
    const action = steps.find((x) => x.op === "mark_laser" || x.op === "print_label");
    return {
      cmd: [read.cmd, read.payload].filter(Boolean).join(" "),
      expectKey: String(read.expect_key ?? read.cmd ?? "Status"),
      path,
      takeAfter: action?.take_after ? String(action.take_after) : "",
    };
  }, [markVersion]);

  /** Ask the device who it is, the moment it arrives.
   *
   *  Measured on runs 6372-6374: `wait_boot` costs 0.7-1.1 s of every press and
   *  its only job is to wait for the firmware to answer. Doing it once when the
   *  device is plugged in gets the serial on screen before the operator presses
   *  anything, and lets the run leave that step out. The run still reads the
   *  identity itself, so nothing here is taken on trust.
   */
  const preRead = useCallback(async () => {
    const plan = identityPlan();
    if (!plan) return;
    setPrereading(true);
    setPrereadError(null);
    try {
      const reply = await station.probeIdentity(
        markVersion?.monitor_baud ?? 115200,
        plan.cmd,
        plan.expectKey,
      );
      const raw = String(
        plan.path.split(".").reduce<unknown>(
          (o, k) => (o && typeof o === "object" ? (o as Record<string, unknown>)[k] : undefined),
          reply,
        ) ?? "",
      );
      if (!raw) throw new Error(`the device answered, but said nothing at ${plan.path}`);
      const value = (plan.takeAfter ? raw.split(plan.takeAfter).pop() ?? raw : raw).toUpperCase();
      const bad = serialProblem(value, props.meta?.serial_len?.min ?? 8, props.meta?.serial_len?.max ?? 12);
      // A device that answers with something that is not a serial is not an
      // identified device. Saying so here stops a run that would fail on its
      // action step anyway, after the part is already in the fixture.
      if (bad) throw new Error(`${bad}. The device said ${raw}`);
      setPreread({ value, raw });
      pushLog("app", `device identified as ${raw} before any action`);
    } catch (err) {
      setPreread(null);
      setPrereadError(errorMessage(err));
      pushLog("err", `could not read the device: ${errorMessage(err)}`);
    } finally {
      setPrereading(false);
    }
  }, [identityPlan, markVersion, station, pushLog]);

  /** What the version says about its label, for a print that runs no steps.
   *  The same reason the manual mark reads the template off the step: a typed
   *  label and a run's label must not disagree about what they are. */
  const labelStep = (markVersion?.steps ?? []).find(
    (x) => (x as { op?: string }).op === "print_label",
  ) as { roll?: string; dots?: number } | undefined;
  /** The roll this bench prints on: its override, else the label step's. */
  const rollUsed = roll || String(labelStep?.roll ?? "") || FALLBACK_ROLL.size;
  const rollChoice = rollChoices(props.rolls ?? [], Number(labelStep?.dots ?? 3), [rollUsed])
    .find((c) => c.sizes.includes(rollUsed));
  const rollName = rollChoice
    ? rollChoiceText(rollChoice)
    : (rollUsed === FALLBACK_ROLL.size ? FALLBACK_ROLL.label : rollUsed);
  const labelStepArgs = () => {
    const step = (markVersion?.steps ?? []).find(
      (x) => (x as { op?: string }).op === "print_label",
    ) as { dots?: number; rotate?: boolean; copies?: number; job_timeout?: number } | undefined;
    return {
      dots: Number(step?.dots ?? 3),
      rotate: rotateFor(rollUsed, String(labelStep?.roll ?? ""), step?.rotate !== false),
      copies: Number(step?.copies ?? 1),
      jobTimeoutS: Number(step?.job_timeout ?? 120),
    };
  };

  /** Run ONE procedure version. `skipOps` is which marking action this run
   *  leaves out.
   *
   *  ONE procedure reads the device once and then acts on it. Which action
   *  this press asked for is the bench's business, so it travels in the hello
   *  rather than in the version — and the engine only honours it for the two
   *  action ops, so a bench can never quietly change what a unit was made
   *  under (decision 0021). Resolves with how the run ended.
   */
  const run = async (versionId: number, skipOps: string[] = []): Promise<SlotStatus> => {
    // Check the socket before creating a run: a station with none cannot
    // program anything, and a run row that exists for that is noise.
    try {
      await station.ensurePort();
    } catch (err) {
      setError(errorMessage(err));
      return "fail";
    }
    setError(null);
    setHint(null);
    setStatus("busy");
    syncPort(true);
    setStepLabel("creating run…");
    let created: { run_id: number; draft_run: boolean };
    try {
      created = await createProgrammingRun({
        production_run_id: props.productionRunId,
        deployment_version_id: versionId,
        station: `slot ${props.index + 1}`,
        override_reason: props.overrideReason,
      });
    } catch (err) {
      setError(errorMessage(err));
      setStatus("ready");
      return "fail";
    }
    setRunId(created.run_id);
    props.onRunCreated?.(created.run_id);
    if (created.draft_run) pushLog("app", "=== BENCH TRIAL of a DRAFT version ===");

    setMarked(null);
    setPrinted(null);
    let ended: SlotStatus = "fail";
    const params: Record<string, string> = {};
    if (props.simPin.trim()) params.sim_pin = props.simPin.trim();
    // `operator` is NOT a bench param: the server stamps the run with the
    // signed-in account and the engine seeds `{operator}` from that row.

    const client = new RunClient(station, created.run_id, params, {
      onSpec: (spec: RunSpec) => {
        pushLog(
          "app",
          `=== ${spec.deployment_name} v${spec.deployment_version_no}` +
            `${spec.draft ? " (draft)" : ""} — ${spec.steps.length} steps ===`,
        );
      },
      onState: (s) => {
        setStepLabel(s.label);
        setStepNo({ index: s.index, total: s.total });
      },
      onLog: pushLog,
      onProgress: setProgress,
      onMarked: setMarked,
      onPrinted: setPrinted,
      onPrompt: (_field, label, secret, kind, hint) =>
        new Promise<string>((resolve) => setPrompt({ label, secret, kind, hint, resolve })),
      onNotice: (n) =>
        new Promise<{ ok: boolean; reason: string }>((resolve) => setNotice({ n, resolve })),
      onDone: (st, err, results) => {
        if (err) setHint(hintFor(err));
        if (typeof results.marked === "string") setMarked(results.marked);
        if (typeof results.printed === "string") setPrinted(results.printed);
        ended = st === "pass" ? "pass" : st === "aborted" ? "aborted" : "fail";
        setStatus(ended);
        setStepLabel(st === "pass" ? "finished" : st);
        setStepNo(null);
        setProgress(null);
        syncPort();
        if (err) setError(err);
      },
    },
    // The roll only when this bench overrides the procedure's: empty, the
    // label step's own roll is the one printed.
    { printer: printer || undefined, roll: roll || undefined, skipOps },
    );
    clientRef.current = client;
    try {
      await client.start();
    } catch (err) {
      setError(errorMessage(err));
      setStatus("fail");
      ended = "fail";
    } finally {
      clientRef.current = null;
    }
    return ended;
  };

  /** The selected steps, one run after another, stopping at the first that
   *  does not pass: a label for a unit that failed its test is worse than no
   *  label. One log for the whole press. */
  const runPlan = async (segments: BenchSegment[] = props.segments): Promise<SlotStatus> => {
    if (!segments.length) {
      setError("Select the steps to run.");
      return "fail";
    }
    if (props.oneAtATime && !claimSole(props.index)) {
      setError("Another station is working, and this bench agent runs one station at a time.");
      return "fail";
    }
    setLog([]);
    // Any press uses up this device's automatic start: a unit already run by
    // hand must not run again because Automatic was ticked afterwards.
    autoHandled.current = arrivalRef.current;
    stopRef.current = false;
    let st: SlotStatus = "pass";
    try {
      for (const seg of segments) {
        const skip = seg.markOps.length
          ? [...MARK_OPS.filter((o) => !seg.markOps.includes(o)), ...skipRead]
          : [];
        st = await run(seg.versionId, skip);
        if (st !== "pass" || stopRef.current) break;
      }
    } finally {
      releaseSole(props.index);
    }
    finished(st);
    return st;
  };

  /** The end of a press, once EVERY selected step has ended: the PASS or the
   *  FAIL sound (user request 2026-10-24). Not for an Abort — the operator
   *  caused it and is looking at the station already. */
  const finished = (st: SlotStatus) => {
    if (props.sound !== false && (st === "pass" || st === "fail")) playVerdict(st);
  };

  /** Abort reaches the engine (a run) AND the agent's esptool (a run, or an
   *  Erase, which is not a run) — work list row 51. */
  const abort = () => {
    stopRef.current = true;
    clientRef.current?.abort();
    void station.cancelEsp();
  };

  const answerPrompt = (value: string) => {
    prompt?.resolve(value);
    setPrompt(null);
  };

  const answerNotice = (ok: boolean, reason: string) => {
    notice?.resolve({ ok, reason });
    setNotice(null);
  };

  const busy = status === "busy";
  busyRef.current = busy;
  arrivalRef.current = arrival;
  const devicePresent = portState === "waiting" || portState === "working";
  // `othersBusy`: an agent from before per-port consoles serves one station at
  // a time, so this one waits for the other (decision 0099).
  const canRun = devicePresent && !busy && props.segments.length > 0 && !props.othersBusy;
  // The page keeps which stations are working, for the rule above.
  const busyReport = useRef(props.onBusyChange);
  busyReport.current = props.onBusyChange;
  useEffect(() => {
    busyReport.current?.(busy);
  }, [busy]);
  useEffect(() => () => busyReport.current?.(false), []);
  /** The device answered a moment ago, so the run has nothing to wait for. The
   *  identity is still read inside the run, by the step after this one. */
  const skipRead = preread ? ["wait_boot"] : [];
  const marking = props.layout === "mark";

  // --- what each machine is doing, as its own answer ------------------------
  // Two hops for the laser and two for the printer, and the agent is the hop
  // they share. A pill that said "not ready" for all four would be true and
  // useless: each of these is fixed somewhere different.
  const printers = props.printers ?? [];
  const chosenPrinter =
    printers.find((x) => x.queue === printer) ??
    printers.find((x) => x.default) ??
    printers[0] ??
    null;
  // LightBurn answering is not the laser being there: STATUS says OK with the
  // board unplugged, so the agent also reports whether the controller is on USB.
  const laserMissing = props.laser?.laserUsb?.present === false;
  const laserReady = Boolean(props.agentUp && props.laser?.responsive && !laserMissing);
  // CUPS latches `printer-state-reasons` (e.g. com.dymo.busy-error or
  // slot-status-error) on an idle DYMO queue until another job runs. Keep
  // `printerReady` strict so Automatic mode pauses on a fault, while explicit
  // operator clicks only require a queue to exist (`hasPrinter`) so a retry can
  // actually clear the latched alert.
  const hasPrinter = Boolean(props.agentUp && chosenPrinter);
  const printerReady = Boolean(hasPrinter && chosenPrinter?.ok);
  const hasOp = (op: MarkOp) => (markVersion?.steps ?? []).some((x) => (x as { op?: string }).op === op);
  const hasLabelStep = hasOp("print_label");
  /** What this press will do on the marking side: the selected actions the
   *  procedure actually has. */
  const wantsLaser = Boolean(markSeg?.markOps.includes("mark_laser")) && hasOp("mark_laser");
  const wantsLabel = Boolean(markSeg?.markOps.includes("print_label")) && hasLabelStep;
  /** The press starts with marking, so the device must say who it is first.
   *  A press that programs first reads the serial inside its own runs. */
  const firstMarks = (props.segments[0]?.markOps.length ?? 0) > 0;

  const laserPill = !props.agentUp
    ? { text: "agent down", tone: "err", note: "The bench agent is not running on this machine." }
    : !props.laser?.responsive
      ? {
          text: "not answering",
          tone: "warn",
          note:
            "LightBurn is not started, a dialog is waiting for a click, or the licence is " +
            "Core — Core cannot drive a galvo, and fails silently.",
        }
      : laserMissing
        ? {
            text: "no laser on USB",
            tone: "err",
            note: "LightBurn answers, but the laser controller is not on this machine's USB bus. " +
              "Is the marker powered on and plugged in?",
          }
        : props.laser.busy
          ? { text: "busy", tone: "neutral", note: "A job is running." }
          : {
              text: "ready",
              tone: "ok",
              note: props.laser.laserUsb
                ? `LightBurn is answering and the ${props.laser.laserUsb.name} is on USB.`
                : "LightBurn is answering.",
            };

  const printerPill = !props.agentUp
    ? { text: "agent down", tone: "err", note: "The bench agent is not running on this machine." }
    : !chosenPrinter
      ? { text: "none", tone: "warn", note: "No printer on this machine. Add one in System Settings." }
      : chosenPrinter.ok
        ? { text: "ready", tone: "ok", note: `${chosenPrinter.queue} is ready.` }
        : {
            text: "check it",
            tone: "err",
            note: `${chosenPrinter.queue}: ${chosenPrinter.reasons}${
              printerAdvice(chosenPrinter.reasons) ? ` — ${printerAdvice(chosenPrinter.reasons)}` : ""
            } (CUPS keeps the last fault until another label prints — fix the printer and press Print again to clear it.)`,
          };

  // The marking read, once per APPEARANCE of the device: asking it who it is
  // costs nothing, and a unit that went away and came back may be another.
  // Cleared while the socket is empty, so no serial is shown for nothing.
  const readHandled = useRef(0);
  useEffect(() => {
    if (!marking || !firstMarks) return;
    if (portState !== "waiting") {
      if (portState === "none" || portState === "gone" || portState === "empty") {
        setPreread(null);
        setPrereadError(null);
      }
      return;
    }
    if (readHandled.current === appeared || busy || !markVersion) return;
    readHandled.current = appeared;
    void preRead();
  }, [marking, firstMarks, portState, busy, markVersion, preRead, appeared]);

  /** A VERDICT BELONGS TO THE DEVICE THAT EARNED IT (user report 2026-09-17).
   *
   *  PASS, FAIL and ABORTED used to survive a device swap: `syncPort` promoted
   *  `empty` to `ready` and nothing else touched the status, so the next unit
   *  arrived under the last one's result and an operator read it as its own.
   *
   *  It is cleared when the NEXT device ARRIVES, not when the finished one is
   *  taken out, so the operator still reads PASS with the part in their hand.
   *  An arrival is a new USB serial number or a socket left empty for a while
   *  (see `arrival`): a C6 leaves the bus on the resets of its own run, and
   *  counting those cleared every C6 verdict the moment its run ended.
   *
   *  The LOG is not cleared. It is the station's record and the failure it
   *  explains is often read after the part is out; a separator line says where
   *  one device ends and the next begins. The run LINK goes, because "run #N"
   *  beside a fresh device reads as this device's run.
   */
  // 1, not 0: the first device a station sees has no verdict before it.
  const verdictHandled = useRef(1);
  useEffect(() => {
    if (arrival <= verdictHandled.current || busy) return;
    verdictHandled.current = arrival;
    setStatus((cur) => (cur === "busy" ? cur : "ready"));
    setStepLabel("idle");
    setStepNo(null);
    setProgress(null);
    setMarked(null);
    setPrinted(null);
    setError(null);
    setHint(null);
    setRunId(null);
    setTyped("");
    pushLog("app", "— a new device is in the socket —");
  }, [arrival, busy, pushLog]);

  // Nothing starts until the device has said who it is (user decision
  // 2026-09-17): a press that cannot name the part is not worth the label.
  const identified = !marking || !firstMarks || Boolean(preread);
  /** The machines this press needs, ready (gates Automatic mode). */
  const machinesReady = (!wantsLaser || laserReady) && (!wantsLabel || printerReady);
  /** Explicit operator clicks still allow retrying a printer with a latched CUPS alert. */
  const machinesPressable = (!wantsLaser || laserReady) && (!wantsLabel || hasPrinter);
  /** Manual mode's own verification. The read path is checked in `preRead`. */
  const typedProblem = manual
    ? serialProblem(typed.trim().toUpperCase(),
                    props.meta?.serial_len?.min ?? 8, props.meta?.serial_len?.max ?? 12)
    : "";
  // ONE switch for the bench: it runs the selected steps, and a marking press
  // waits for the serial and the machines it needs.
  const autoOn = Boolean(props.autoStart) && (!marking || (identified && machinesReady));
  // Start by itself ONCE per ARRIVAL. The arrival count goes up for a new unit
  // only (see `arrival`), so a finished part left in the fixture is not run
  // again, a C6 coming back from the reset at the end of its run is not run
  // again, and a failing unit is never retried in a loop. Any press uses the
  // arrival up as well (`runPlan`). Until 2026-10-24 the arm returned only
  // when the station lost its socket, so Automatic ran the first device of a
  // session and no other (user report).
  useEffect(() => {
    if (!autoOn || arrival === autoHandled.current) return;
    if (portState !== "waiting" || busy || !canRun) return;
    // Another station holds the bench: wait, and fire when it lets go.
    if (props.oneAtATime && !canClaimSole(props.index)) return;
    autoHandled.current = arrival;
    void runPlan();
    // `runPlan` is stable for the life of the slot; listing it would re-fire
    // this on every render that redefines it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoOn, portState, busy, canRun, arrival, props.oneAtATime, props.othersBusy, soleTick]);

  /** The one marking button, read or typed. Typed runs no procedure, so it
   *  engraves and then prints by the bench agent alone, unrecorded. */
  const press = async () => {
    if (!manual) {
      await runPlan();
      return;
    }
    let ok = true;
    if (wantsLaser) ok = await markTyped();
    if (ok && wantsLabel) ok = await printTyped();
    finished(ok ? "pass" : "fail");
  };

  /** Redo one marking action — a spoiled label, a faint engraving. */
  const again = async (op: MarkOp) => {
    if (manual) {
      finished((await (op === "mark_laser" ? markTyped() : printTyped())) ? "pass" : "fail");
      return;
    }
    if (!markSeg) return;
    await runPlan([{ ...markSeg, markOps: [op] }]);
  };

  /** What the press does, in words. */
  const planLabel = props.segments.map((s) => s.label).join(" → ");
  const pressLabel = !firstMarks || props.segments.length > 1
    ? planLabel
    : wantsLaser && wantsLabel ? "Mark + label" : wantsLaser ? "Mark" : "Print label";
  const overall = stepNo ? Math.round((stepNo.index / stepNo.total) * 100) : null;

  /** One socket row: the marking layout draws it in its left column. */
  const portRow = (
    <div className="bench-port-row">
      <span className={`pill ${PORT_PILL[portState]}`}>{PORT_TEXT[portState]}</span>
      {portLabel && portLabel !== "—" ? (
        <span className="mono dim bench-port" title={portLabel}>
          {portLabel}
        </span>
      ) : null}
      {station.assigned ? (
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => {
            station.unbind();
            resetPresence();
            syncPort();
          }}
          disabled={busy}
          title="Give up this socket. The station stops taking whatever is plugged into it, and another station can claim it."
        >
          Free socket
        </button>
      ) : (
        <button type="button" className="btn btn-sm" onClick={pickPort} disabled={busy}>
          Assign socket…
        </button>
      )}
    </div>
  );

  return (
    <div className={`card pad bench-station${marking ? " is-mark" : ""}`}>
      <div className="toolbar">
        {renaming ? (
          <input
            className="bench-name"
            value={name}
            autoFocus
            onChange={(e) => setName(e.target.value)}
            onBlur={() => {
              // An empty name is not a name: fall back to the slot, and store
              // nothing so the default follows the slot if stations are moved.
              const kept = name.trim() || slotName;
              setName(kept);
              writeStationName(nameKey, kept === slotName ? "" : kept);
              setRenaming(false);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") (e.target as HTMLInputElement).blur();
              if (e.key === "Escape") {
                setName(readStationName(nameKey) || slotName);
                setRenaming(false);
              }
            }}
          />
        ) : (
          <>
            <strong className="bench-name-text">{name}</strong>
            <button
              type="button"
              className="cat-act"
              title={`Rename ${name}`}
              onClick={() => setRenaming(true)}
            >
              ✎
            </button>
          </>
        )}
        {runId ? (
          <Link className="val-link" to={`/production/flash-runs/${runId}`}>
            run #{runId}
          </Link>
        ) : null}
      </div>
      {marking ? null : <div className="muted bench-slot">{slotName}</div>}

      {marking ? (
        /* Two columns, because the bench does two jobs on one device and each
           has its own machine. Left is the DEVICE: what its serial is, whether
           its port is live, and what the station is doing. Right is the two
           things that can be done to it, each under the status of the machine
           that does it — a laser that is not answering and a printer with no
           roll are fixed in different rooms, and one shared status pill sent
           the operator to the wrong one. */
        <div className="bench-mark-cols">
          <div className="bench-mark-left">
            {marking ? (
                    <div className="bench-serial">
                      <div className="bench-serial-row">
                        <span className="muted">Serial</span>
                        {firstMarks && props.segments.length === 1 ? (
                          <label className="field-check bench-manual-toggle" title="Type the serial yourself, for a unit that cannot be read">
                            <input type="checkbox" checked={manual} onChange={(e) => setManual(e.target.checked)} />
                            <span>Manual</span>
                          </label>
                        ) : null}
                      </div>
                      <input
                        className="text mono bench-serial-box"
                        value={manual ? typed : (marked ?? preread?.value ?? "")}
                        readOnly={!manual}
                        placeholder={
                          manual
                            ? "D4E9F4F4DFD4"
                            : prereading
                              ? "asking the device…"
                              : "read from the device"
                        }
                        onChange={(e) => setTyped(e.target.value.toUpperCase())}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" && manual && !busy && !typedProblem)
                            void markTyped();
                        }}
                      />
                      {/* Why the buttons are dead. Without this the station
                          looks broken rather than waiting for a device that
                          has not said who it is. */}
                      {manual && typedProblem && typed.trim() ? (
                        <div className="bench-did">{typedProblem}</div>
                      ) : null}
                      {!manual && !preread ? (
                        <div className="bench-did">
                          {!firstMarks
                            ? "Read by the run, after programming."
                            : prereading
                              ? "Reading the device…"
                              : prereadError
                                ? `${prereadError} — unplug it and plug it back in, or tick Manual.`
                                : "Waiting for a device."}
                        </div>
                      ) : null}
                    </div>
                  ) : null}
            <div className={`bench-verdict v-${status}`}>{VERDICT[status]}</div>
            <div className="bench-progress">
                    <div className="bench-step">
                      {stepNo ? <span className="mono dim">{stepNo.index + 1}/{stepNo.total}</span> : null}{" "}
                      {stepLabel}
                    </div>
                    <Bar label="step" pct={progress} />
                    <Bar label="all" pct={overall} />
                  </div>
            {busy ? (
              <div className="btn-row">
                <button type="button" className="btn btn-danger btn-sm" onClick={abort}>
                  Abort
                </button>
              </div>
            ) : null}
            {portRow}
          </div>

          <div className="bench-mark-right">
            {/* The machines this press needs, each with its own status: a laser
                that is not answering and a printer with no roll are fixed in
                different places. A machine the selected steps do not use is
                not shown. */}
            {wantsLaser ? (
              <div className="bench-action-head">
                <strong>Laser</strong>
                <span className={`pill ${laserPill.tone}`} title={laserPill.note}>
                  {laserPill.text}
                </span>
              </div>
            ) : null}
            {wantsLabel ? (
              <div className="bench-action-head">
                <strong>Printer</strong>
                <span className={`pill ${printerPill.tone}`} title={printerPill.note}>
                  {printerPill.text}
                </span>
              </div>
            ) : null}
            {/* ONE button for every selected step (decision 0076). It used to
                be a Mark button, a Print button and a link between them, with
                an Automatic box under each. */}
            <button
              type="button"
              className="btn btn-primary bench-action-btn"
              onClick={() => void press()}
              disabled={
                manual
                  ? busy || !!typedProblem || (wantsLaser && !markVersion)
                  : !canRun || !identified || (firstMarks && !machinesPressable)
              }
              title={
                firstMarks && !machinesPressable
                  ? "A machine this press needs is not ready — see its status above"
                  : planLabel
              }
            >
              {pressLabel}
            </button>
            {wantsLaser && wantsLabel ? (
              <div className="btn-row">
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => void again("mark_laser")}
                  disabled={manual ? busy || !!typedProblem : !canRun || !identified || !laserReady}
                  title="Engrave this device again, and print nothing"
                >
                  Engrave again
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => void again("print_label")}
                  disabled={manual ? busy || !!typedProblem : !canRun || !identified || !hasPrinter}
                  title="Print this device's label again, and engrave nothing"
                >
                  Print again
                </button>
              </div>
            ) : null}
            {wantsLabel ? (
              <div className="bench-did">
                Label roll {rollName} · {roll ? "set on this bench" : "from the procedure"}
                {chosenPrinter ? ` · ${chosenPrinter.queue}` : ""}{" "}
                <button
                  type="button"
                  className="cat-act"
                  onClick={() => setLabelSetupOpen((o) => !o)}
                  disabled={busy}
                  title="Another printer, or another roll loaded today"
                >
                  {labelSetupOpen ? "Done" : "Change…"}
                </button>
              </div>
            ) : null}
            {wantsLabel && labelSetupOpen ? (
              <div>
                {printers.length > 1 ? (
                  <select
                    className="bench-roll"
                    value={chosenPrinter?.queue ?? ""}
                    onChange={(e) => setPrinter(e.target.value)}
                    disabled={busy}
                    title="Which printer on this machine"
                  >
                    {printers.map((x) => (
                      <option key={x.queue} value={x.queue}>
                        {x.queue}
                      </option>
                    ))}
                  </select>
                ) : null}
                {props.rolls?.length ? (
                  <RollSelect
                    className="bench-roll"
                    rolls={props.rolls}
                    value={roll}
                    onChange={setRoll}
                    empty="the procedure's roll"
                    procedure={String(labelStep?.roll ?? "")}
                    dots={Number(labelStep?.dots ?? 3)}
                    disabled={busy}
                    title="The roll loaded in the printer, by label size. The printer cannot report it."
                  />
                ) : (
                  <select
                    className="bench-roll"
                    value={roll}
                    onChange={(e) => setRoll(e.target.value)}
                    disabled={busy}
                    title="The roll loaded in the printer. The printer cannot report it."
                  >
                    <option value="">the procedure's roll</option>
                    {/* The agent lists no rolls: only the roll this bench has always run. */}
                    <option value={FALLBACK_ROLL.size}>{FALLBACK_ROLL.label}</option>
                  </select>
                )}
              </div>
            ) : null}
            {marked ? <div className="bench-did mono">engraved {marked}</div> : null}
            {printed ? <div className="bench-did mono">printed {printed}</div> : null}
          </div>
        </div>
      ) : (
        <>
          <div className="btn-row">
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => void runPlan()}
                    disabled={!canRun}
                    title={
                      props.othersBusy
                        ? "This bench agent runs one station at a time and another station is working. Download the agent again to run several at once."
                        : props.segments.length ? "Run the selected steps on this device" : "Select the steps to run"
                    }
                  >
                    {planLabel || "Run"}
                  </button>
                  <button type="button" className="btn btn-sm" onClick={() => void erase()}
                          disabled={!devicePresent || busy}>
                    Erase
                  </button>
                  {busy ? (
                    <button type="button" className="btn btn-danger btn-sm" onClick={abort}>
                      Abort
                    </button>
                  ) : null}
                </div>

          <div className={`bench-verdict v-${status}`}>{VERDICT[status]}</div>

          <div className="bench-progress">
                  <div className="bench-step">
                    {stepNo ? <span className="mono dim">{stepNo.index + 1}/{stepNo.total}</span> : null}{" "}
                    {stepLabel}
                  </div>
                  <Bar label="step" pct={progress} />
                  <Bar label="all" pct={overall} />
                </div>
        </>
      )}

      {bootWait ? (
              <div className="banner-warn bench-bootwait">
                <strong>Hold the BOOT button on the device.</strong> This board does not enter
                download mode by itself. Keep holding — the bench retries every second until it
                answers.
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => void station.cancelEsp()}
                >
                  Stop waiting
                </button>
              </div>
            ) : null}
      {error ? (
              <div className="banner-error">
                {error}
                {hint ? <div className="bench-hint">{hint}</div> : null}
              </div>
            ) : null}
      {marking ? null : portRow}

      <details
        className="bench-log-wrap"
        open={logOpen}
        onToggle={(e) => setLogOpen((e.currentTarget as HTMLDetailsElement).open)}
      >
        <summary className="muted">Log ({log.length})</summary>
        <div
          className="flash-log mono"
          ref={logBox}
          onScroll={() => {
            const box = logBox.current;
            if (box) logStick.current = box.scrollHeight - box.scrollTop - box.clientHeight < 24;
          }}
        >
          {log.map((row, i) => (
            <div key={i} className={`fl-${row.dir}`}>
              {row.dir === "tx" ? "\u2192 " : row.dir === "rx" ? "\u2190 " : ""}
              {row.text}
            </div>
          ))}
        </div>
      </details>

      {picking ? (
        <SocketPicker
          stationName={name}
          takenBy={takenBy}
          onCancel={() => setPicking(false)}
          onPick={(node) => {
            setPicking(false);
            station.assignSocket(node);
            resetPresence();
            syncPort();
          }}
        />
      ) : null}
      {prompt ? (
        <div className="modal-backdrop">
          <div className="card pad modal-card" {...modal.cardProps}>
            <h2 className="card-title">{prompt.label}</h2>
            {prompt.hint ? <p className="muted">{prompt.hint}</p> : null}
            {prompt.kind === "confirm" ? (
              <ConfirmButtons onAnswer={answerPrompt} />
            ) : (
              <PromptInput secret={prompt.secret} onSubmit={answerPrompt} />
            )}
          </div>
        </div>
      ) : null}
      {notice ? (
        <div className="modal-backdrop">
          <div className="card pad modal-card" {...noticeModal.cardProps}>
            <NoticeBody n={notice.n} onAnswer={answerNotice} />
          </div>
        </div>
      ) : null}
    </div>
  );
}

/** The one thing an operator reads from across the bench. */
const VERDICT: Record<SlotStatus, string> = {
  empty: "IDLE",
  ready: "IDLE",
  busy: "WORKING",
  pass: "PASS",
  fail: "FAIL",
  aborted: "ABORTED",
};

const PORT_TEXT: Record<PortState, string> = {
  none: "no socket assigned",
  empty: "socket empty",
  waiting: "device connected",
  working: "communicating",
  gone: "device disconnected",
};

const PORT_PILL: Record<PortState, string> = {
  none: "neutral",
  empty: "neutral",
  waiting: "ok",
  working: "warn",
  gone: "err",
};

/** A bar with no value renders empty rather than disappearing, so the layout
 *  does not jump every time a step starts or ends. */
function Bar({ label, pct }: { label: string; pct: number | null }) {
  return (
    <div className="progress-bar" title={`${label}: ${pct ?? 0}%`}>
      <i style={{ width: `${pct ?? 0}%` }} />
    </div>
  );
}

/** A bench check, in front of the operator before anything is written.
 *
 *  A BLOCK has no choice to offer — the engine ended the run before sending it,
 *  so the only button closes the box. A WARN asks, and the reason box is
 *  offered without being required (user decision 2026-09-19): demanding a
 *  sentence to get past a dialog produces sentences like ".", not reasons.
 */
function NoticeBody({
  n,
  onAnswer,
}: {
  n: BenchNotice;
  onAnswer: (ok: boolean, reason: string) => void;
}) {
  const [reason, setReason] = useState("");
  const blocked = n.level === "block";
  return (
    <>
      <h2 className="card-title">{blocked ? "Cannot program this unit" : "Check before you continue"}</h2>
      <p className={blocked ? "err" : "warn"}>{n.text}</p>
      {n.hint ? <p className="muted">{n.hint}</p> : null}
      {blocked ? (
        <div className="btn-row modal-actions">
          <button type="button" className="btn btn-primary" autoFocus onClick={() => onAnswer(false, "")}>
            Close
          </button>
        </div>
      ) : (
        <>
          <Field label="Reason" hint="Optional — it goes in the run’s history with your name.">
            <input
              className="row-input"
              value={reason}
              autoFocus
              onChange={(e) => setReason(e.target.value)}
              placeholder="why this is expected"
            />
          </Field>
          <div className="btn-row modal-actions">
            <button type="button" className="btn" onClick={() => onAnswer(false, reason.trim())}>
              Stop the run
            </button>
            <button type="button" className="btn btn-primary" onClick={() => onAnswer(true, reason.trim())}>
              Continue
            </button>
          </div>
        </>
      )}
    </>
  );
}

/** An `operator_check` question. No Skip: the step passes on Yes and fails on
 *  No, and either answer is recorded on the run with the operator's name. */
function ConfirmButtons({ onAnswer }: { onAnswer: (v: string) => void }) {
  return (
    <div className="btn-row modal-actions">
      <button type="button" className="btn btn-danger" onClick={() => onAnswer("no")}>
        No
      </button>
      <button type="button" className="btn btn-primary" autoFocus onClick={() => onAnswer("yes")}>
        Yes
      </button>
    </div>
  );
}

function PromptInput({ secret, onSubmit }: { secret: boolean; onSubmit: (v: string) => void }) {
  const [value, setValue] = useState("");
  return (
    <div className="btn-row modal-actions">
      <input
        className="row-input mono"
        type={secret ? "password" : "text"}
        value={value}
        autoFocus
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") onSubmit(value);
        }}
      />
      <button type="button" className="btn" onClick={() => onSubmit("")}>
        Skip
      </button>
      <button type="button" className="btn btn-primary" onClick={() => onSubmit(value)}>
        OK
      </button>
    </div>
  );
}
