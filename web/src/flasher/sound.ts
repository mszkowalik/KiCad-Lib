/** What the bench and the scan boxes say out loud (user requests 2026-10-24,
 *  2026-12-15): a loud rising chime for PASS / valid scan, and a loud three-
 *  pulse error buzzer for FAIL / any scan error or alert.
 *
 *  Synthesised with Web Audio, so there is no file to fetch and nothing to
 *  keep in step with a deploy. Output passes through a DynamicsCompressorNode
 *  limiter so both signals stay loud and clear on small laptop/monitor
 *  speakers without clipping. Chrome starts an AudioContext suspended until
 *  the page has had a user gesture; `unlockAudio()` and a one-shot global
 *  pointer/key listener wake it on the first click or barcode-scanner Enter.
 */
let ctx: AudioContext | null = null;
let limiter: DynamicsCompressorNode | null = null;

function ensureContext(): AudioContext | null {
  try {
    if (!ctx) {
      ctx = new AudioContext();
      limiter = ctx.createDynamicsCompressor();
      limiter.threshold.value = -6;
      limiter.knee.value = 6;
      limiter.ratio.value = 12;
      limiter.attack.value = 0.002;
      limiter.release.value = 0.08;
      limiter.connect(ctx.destination);
    }
    return ctx;
  } catch {
    return null;
  }
}

/** Wake the shared AudioContext inside a user gesture (click, keydown, scan). */
export function unlockAudio(): void {
  const ac = ensureContext();
  if (ac && ac.state === "suspended") void ac.resume().catch(() => {});
}

if (typeof window !== "undefined") {
  const wake = () => {
    unlockAudio();
    if (ctx && ctx.state === "running") {
      window.removeEventListener("pointerdown", wake, true);
      window.removeEventListener("keydown", wake, true);
    }
  };
  window.addEventListener("pointerdown", wake, { capture: true, passive: true });
  window.addEventListener("keydown", wake, { capture: true, passive: true });
}

/** One sustained note: frequency in Hz, start and length in seconds from now. */
function note(
  ac: AudioContext,
  dest: AudioNode,
  freq: number,
  at: number,
  length: number,
  type: OscillatorType,
  peak: number,
) {
  const osc = ac.createOscillator();
  const gain = ac.createGain();
  osc.type = type;
  osc.frequency.value = freq;
  const t0 = ac.currentTime + at;
  const attack = Math.min(0.008, length * 0.2);
  const holdEnd = t0 + Math.max(attack, length * 0.65);
  gain.gain.setValueAtTime(0.0001, t0);
  gain.gain.linearRampToValueAtTime(peak, t0 + attack);
  gain.gain.setValueAtTime(peak, holdEnd);
  gain.gain.exponentialRampToValueAtTime(0.0001, t0 + length);
  osc.connect(gain).connect(dest);
  osc.start(t0);
  osc.stop(t0 + length + 0.02);
}

function schedule(ac: AudioContext, verdict: "pass" | "fail") {
  const dest = limiter ?? ac.destination;
  if (verdict === "pass") {
    // Loud bright rising fifth (C6 -> G6) with octave shimmer: cuts through
    // workshop noise and stays short enough for rapid consecutive scans.
    note(ac, dest, 1046.5, 0, 0.13, "triangle", 0.85);
    note(ac, dest, 2093.0, 0, 0.11, "sine", 0.35);
    note(ac, dest, 1568.0, 0.11, 0.24, "triangle", 0.9);
    note(ac, dest, 3136.0, 0.11, 0.2, "sine", 0.35);
  } else {
    // Loud three-pulse low-mid error horn: layered sawtooth + square in the
    // 230-310 Hz fundamental range (rich 600-2400 Hz harmonics) so small laptop
    // speakers project it clearly across a room.
    for (const at of [0, 0.2, 0.4]) {
      note(ac, dest, 311.1, at, 0.15, "sawtooth", 0.8);
      note(ac, dest, 233.1, at, 0.15, "square", 0.6);
    }
  }
}

/** PASS: loud rising double chime. FAIL: loud three-pulse error buzzer, so the
 *  two cannot be mistaken for each other across a room. */
export function playVerdict(verdict: "pass" | "fail") {
  const ac = ensureContext();
  if (!ac) return;
  if (ac.state === "running") {
    schedule(ac, verdict);
  } else if (ac.state === "suspended") {
    void ac.resume().then(() => {
      if (ac.state === "running") schedule(ac, verdict);
    }).catch(() => {});
  }
}
