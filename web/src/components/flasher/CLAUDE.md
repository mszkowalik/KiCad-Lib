# Flasher UI (`web/src/components/flasher`)

The production programming screens. The backend rules are in
`api/app/services/flasher/CLAUDE.md` and the wider design is in
[docs/flasher/design.md](../../../../docs/flasher/design.md).

## A version's NOTE is prose, and the deployment card is not a form to scroll

Two things on the Deployments page were reported unreadable from the bench
(2026-09-17), and both were the same mistake — a style chosen for one length of
text applied to another.

- **`.card-subtitle` is a CAPTION style** — 11px uppercase mono with
  letter-spacing. It suits "retro-import · 2026-07-29 · changed: berryware".
  `VersionView` used it for the version's publish comment as well, which is
  free text of any length: a five-line paragraph rendered that way looks like a
  heading and reads like nothing. The note now has `.version-note`, sentence
  case, under its own label. Keep the caption for captions.
- **The note is NOT repeated on the timeline row.** Seven versions of one
  deployment share an opening sentence, so a clipped copy per row told them
  apart not at all while costing a line each. The row carries the CHANGE
  summary, which does; the note is on its `title` and in full on the card.
- **Two columns, and the wide one belongs to the PROCEDURE.** The page was
  three — a picker for three deployments down the left at 15%, the timeline at
  30%, and the composed version in what was left — so the 28-step procedure,
  which is the thing the page exists to show, read in about half the window and
  truncated every step's command. The deployments are `.depl-tiles` across the
  top now (tiles, not a dropdown: the pills say which version each channel runs
  and what kind the procedure is), the timeline is the left column, and the
  deployment's fields sit with the version in the right one. Measured at
  1500 px: the detail column went 660 → 864 px, and the head 415 → 224 px.
- **The procedure card comes BEFORE firmware and berryware in `VersionView`.**
  Firmware is one table row and berryware is one pill; they pushed the steps
  off the bottom of the window for no benefit.

## Flasher UI — where things live

- `src/flasher/station.ts` is a RELAY to the bench agent, not an
  implementation (decision
  [0023](../../../../docs/decisions/0023-the-agent-programs-the-device.md)).
  One station = one USB SOCKET on the bench machine. It names the socket and
  the operation; the agent runs Python's esptool and holds the console. **This
  page opens no serial port, so there is no Web Serial here at all** — no
  picker, no permission, no `navigator.serial`. The transport rules are still
  measured requirements and are honoured by the agent (ESP32-C6 native USB:
  `monitor_signals` is null and DTR/RTS are left alone) — do not "clean them
  up" on either side.
- `src/flasher/runClient.ts` talks to the engine WebSocket: it executes
  `action` ops, pipes `tx`/`rx`, answers `prompt`s (the SIM PIN, and the
  Yes/No of an `operator_check` step) and
  forwards every station log line as `{t:"log"}` so the stored record is
  complete. The scenario itself NEVER runs in the browser.
- Pages: **`/production/procedures`** is the home of the flasher — deployment
  tiles across the top, then two columns (version timeline → the deployment's
  own fields and the selected version), with `DiffView` for comparisons.
  **`/production/procedures/files`** administers what a version PINS, one kind per tab
  (`?tab=releases|artwork|firmware`; `bundles` and `files` are aliases of
  `releases`) — releases first, because that is the unit berryware ships in.
  Releases and drawings are platform wide, so those tabs have no project
  selector; firmware keeps it. `?open=<set id>` opens one row, which is how
  the version card links here. `/production/artifacts` redirects there.
  **`/production/procedures/parameters`** is what a version DEPENDS on and does not
  contain: the values, who needs each key, and the revision log (decision
  [0024](../../../../docs/decisions/0024-a-version-declares-the-parameters-it-needs.md)).
  It was a fourth tab under Files until 2026-09-17; Then `/production/bench` (stations),
  `/production/devices` (+ `/:id`), `/production/flash-runs/:id` (step
  timeline + full log, live-tails by polling `after=<last seq>`). The bench log
  box keeps a bounded tail — the full log is in Postgres.
- **There is no composer. A draft is edited where it is read** (2026-09-17,
  user request). `Composer.tsx` was a modal that rendered the same four
  sections a second time, editable, over `VersionView` — two renderings of a
  procedure, which is two places every step op has to be understood, and they
  had already diverged on which controls a section carries. `New version` now
  POSTs a draft inheriting everything, selects it, and `VersionView` becomes
  the editor. Four consequences:

  1. **`VersionView` is one component with a `status` branch, not two views.**
     `StepEditor`'s `readOnly` was always a flag; now the whole card is.
  2. **Every edit PATCHes and takes the server's `validation` back whole.**
     Never re-implement a rule in the browser — `validate.check()` is the one
     gate and the errors under the header must be the publish button's own.
  3. **Inherit by omission still holds.** A PATCH sends only what changed; a
     section you did not touch must stay `undefined`, or a berryware bump
     becomes a full rewrite of the version.
  4. **Firmware, berryware and artwork have no controls of their own**, and
     never did — a `flash` step picks its images, a `download_files` step its
     release and a `mark_laser` step picks or UPLOADS its drawing, inside
     `StepEditor`. The Firmware and Files cards are summaries of what the
     procedure pinned. An artwork change is ONE patch carrying `steps` and
     `artwork_set_id` together (`changeArtwork` in `VersionView`), because a
     step naming a file the version does not pin is what the gate refuses.
  5. **The procedure opens read-only and `Edit procedure` turns editing on**
     (user request 2026-09-17). A published version offers `Edit as new
     version`, which mints the draft and opens it editing (`autoEdit`, set by
     the page for the draft it just made — `New version` lands editing too).
     Edits still commit as they are made; typed ones are debounced
     (`editSteps`, 600 ms) and `flushSteps` runs before a pin change, before
     publish and when editing ends. Every control is TYPED: a `seconds` field
     is an `SiInput`, a count a `NumberInput`, a flag a `CheckField`, a value
     the value/parameter toggle; command, capture and image lists are
     numbered rows with ↑ ↓ ×. Do not add a Save button — there is nothing
     it would save that is not already saved.
- **Discarding a draft DELETES it; rejecting keeps it.** `DELETE
  /deployment-versions/{id}` removes a draft nothing has used, because a
  version minted by one click and looked at must not leave a rejected row
  behind forever. The server refuses for a published version, and for any
  version a programming run records (a draft runs as a bench trial) — the UI
  falls back to `reject`, which keeps the row as history. The card offers
  `Delete this version` on anything not published.
- **A flash step selects its firmware and a download step its release**, and
  both write the VERSION's pins (`file_set_id` for the release,
  `artwork_set_id` for the drawing — decision 0029). Keep it that way: the
  version stays the single definition of a payload — the step editor only
  puts the controls where the work happens. The pickers list every set on the
  platform (`listFileSets`), because a set belongs to no project.
- **Berryware reads as a RELEASE, not a file list** (user feedback 2026-07-30).
  The version view leads with one pill per set — the release, green, and the
  drawing, blue — each a link to its row on the Files page, and puts the file
  table behind a fold at any length (`FoldSection`, `limit={0}`). **The card is titled by `files_kind`** —
  Berryware, Artwork or Files; the diff, the timeline line and the bench
  summary read `file_set` / `artwork_set` the same way (2026-09-17, after a
  mark version's drawing was labelled berryware). There is no "unnamed set":
  every set has a label, and one you did not name reads "N files".
  Deleting an artifact goes through the API's usage guard; surface the 409
  text, never pre-filter in the browser (the backend knows every reference).
- **A `print_label` step DRAWS its label** (`LabelPreview`, 2026-09-17), from
  `flasher/label.ts` — a mirror of the agent's `code128` and `label_pdf`, same
  table, quiet zone, padding, text size and gap. The agent still prints; this
  only shows what it will print and says a value does not fit before the job
  is queued. It is drawn in the STEP only — the marking station shows no
  picture (user decision 2026-09-17). **Change the agent's layout and change the mirror in the same
  commit.** The roll's printable area comes from the agent (`listPrinters`)
  when it answers, which it does only from the bench's own origin — on a dev
  server the CORS refusal is expected and the preview falls back to the
  roll's nominal size from its name (`w72h154` = 72 × 154 pt) and says so in
  the caption. Never guess a margin.
- **The Files page is ONE panel for both kinds** (`FileSetsPanel`, `kind`
  prop, 2026-09-18). A release enters by folder import or file upload, and
  only ever changes by **Derive…** — a dialog that plans replacements,
  additions, borrowings from another release and omissions, and sends them
  as one `deriveFileSet` call; the base row is never edited. There is no
  per-file upload and no paste. The row opens `SetDetail`: who pins it, and
  the manifest with a "vs previous" cell read off the older sets. The eye
  opens `FilePreview` (the LightBurn thumbnail via `lbrnThumbnail` in
  `common.tsx`, then the text; a binary gets its size and Download). The
  row's × deletes the SET and the server's 409 is the guard; the `Used by`
  column prints the same join before the click.
  **`components/FilePick.tsx` is the shared file button** — never write
  another `<input type="file">`.
- **The BATCH is the only mode control, and "no batch" is the bench trial**
  (user decision 2026-09-17). There used to be a `batch run` / `bench trial`
  dropdown beside the batch one, which made "batch run with no batch picked" a
  state the page had to detect and warn about — and which disabled Automatic
  until it was resolved. One control cannot express it: a batch means
  production on what that batch's process names, none means a trial that may
  run a draft and is recorded as such.
- **ONE bench page, and the batch's PROCESS says what it can do** (decision
  0076, `pages/Bench.tsx`). The page lists the process's bench steps
  (`bench-stacks` → `steps`: Program and Test at the programming stations,
  Laser mark and Label at the marking station), in route order, each with the
  procedure its process names; the operator ticks what this bench does today,
  remembered per project. A step whose process names no procedure is shown and
  cannot be ticked. A bench trial (no batch) picks a procedure instead. The
  separate Marking page and the version picker for a batch are gone; a batch
  runs each procedure's CURRENT version, and "Versions…" picks another with a
  reason (the API's override rule).
- **`BenchStation` takes `segments` and a `layout`, not a version and a
  mode.** The page turns the ticked steps into runs: one per procedure, and
  consecutive Laser mark + Label that name one procedure are ONE run doing both
  (`markOps`). A press runs them in turn and stops at the first that does not
  pass. A selection with a marking step gets ONE station in the marking
  layout — there is one laser, one device at a time; programming alone keeps
  up to four. A station has ONE run button for the selection (plus Erase on a
  programming station); there is no separate Test or Mark button.
- **Automatic is ONE switch on the page**, and it fires ONCE per ARRIVAL. An
  arrival is a NEW unit in the socket: another USB serial number (a C6
  reports its MAC there), or the socket empty for `REPLUG_GAP_MS` (6 s) with
  the station idle; for a bridge, which stays on the bus when the chip
  resets, any idle gap counts. Nothing counts while the station works. A
  node that merely comes back is NOT an arrival — a C6 leaves the bus for
  2 to 3 s on every reset of its own run, and counting that would run it
  again after it finished. Any press uses the arrival up. Keep the rule: a
  retry loop on a failing unit is the failure mode it exists to prevent. A
  marking press also waits for the device's serial and for the machines it
  needs. It is off by default, because a programming run erases the device
  before it writes.
- **Stations run side by side, one esptool job and one console per port**
  ([0099](../../../../docs/decisions/0099-the-agent-serves-each-port-on-its-own.md)).
  With an agent that lacks `per_port` the page lets ONE station work: a press
  takes `claimSole` in `station.ts` SYNCHRONOUSLY, because two devices that
  appear in the same port poll start both stations in one render, before any
  busy flag reaches the page. The port list is one poll for the whole page
  (`watchSerialPorts`).
- **Abort, Abort during Erase and "Stop waiting" stop the agent's esptool**
  (`Station.cancelEsp`, `POST /esp/cancel`), and so does the end of a run
  however it ended (`RunClient`). Abort reaching the engine alone left the
  agent writing a unit the record called aborted.
- **The PASS and FAIL sounds play once per press**, after every selected step
  has ended, never for an Abort (`flasher/sound.ts`, Web Audio, no file to
  fetch). "Play a sound when a device is finished" on the page turns them off.
- **Firmware and artwork are kept in the browser** (`flasher/fileCache.ts`):
  firmware by SHA-256, checked again on every use, artwork by set and name.
  Both are immutable under those keys. The agent keeps its own copy of each
  image, so a flash names images by hash and sends bytes only for the ones
  the agent answers `missing`.
- **A VERDICT BELONGS TO THE DEVICE THAT EARNED IT** (user report 2026-09-17).
  PASS, FAIL and ABORTED used to survive a device swap — `syncPort` only ever
  promoted `empty` to `ready` — so the next unit arrived under the last one's
  result. A third arm beside the marking read and the automatic start clears
  the verdict, the step label, the progress, the engraved/printed readouts and
  the run link when the NEXT device ARRIVES — an arrival as Automatic counts
  it, so a C6 back from the reset that ends its run keeps its PASS — not when
  the finished one is taken out: the operator still reads PASS with the part
  in their hand. Both benches get it, because both are `BenchStation`. **The
  log is NOT cleared** — it is the station's record and a failure is usually
  read after the part is out — so a separator line marks where one device ends
  and the next begins. An arrival is handled only once the station is idle,
  so a verdict that lands while a device is already in the socket still clears
  on the next arrival.
- **The socket picker WATCHES, because a port name identifies nothing**
  (`SocketPicker.tsx`, user request 2026-09-17). Four identical CH340s give
  four `/dev/cu.usbserial-*` names an operator cannot tell apart, so the picker
  opens with whatever is there — including nothing — polls the agent while it
  is open, and marks anything that ARRIVES as `new`, sorted to the top. Plug
  the device in with the dialog open and take the row that appears; that is how
  Chrome's own picker solved the same problem. It never auto-assigns: two
  cables can arrive at once, and appearing is a hint rather than a decision.
  Both benches use it — the marking station needs a socket for exactly the same
  reason, to read the device's serial.
- **A station owns a SOCKET, chosen BY NAME from the agent's list**
  (2026-09-16, simplified by 0023 on 2026-09-17). `Assign socket…` shows the
  agent's `/dev/cu.*` nodes with who holds each, and stores `slot -> node` in
  the browser; after that the station takes that node and no other, across
  replugs and reloads. An unassigned station stays empty however many devices
  appear, and cannot run at all — the agent addresses a port by its name.
  **Arrival order is gone** — it handed station 1 whatever turned up, so moving
  a cable silently moved the station. **So is `identifyPort`**, the
  open-the-port-and-compare trick that existed only because Web Serial would
  not name a port; the agent simply names it.
- **Without the agent the bench does NOT work, and says so.** That is the
  trade 0023 made deliberately: one implementation, no fallback. The page
  keeps a heartbeat (`useBenchAgent`: `/hello` every 10 s, and the laser and
  the printers every 2 s while a marking step is ticked) so the strip is
  honest, and a station whose socket has no cable in it reads empty rather
  than ready.
- **One station gets a different LAYOUT, not a different component.**
  `.bench-station.is-mark` re-flows the same markup into two columns through
  named grid areas — what the operator acts on at the left, what they read at
  the right. The four-up card is a narrow column because four have to fit side
  by side; with one laser that shape wastes the page and pushes the log below
  the fold. Any conditional block (the BOOT notice, an error) spans both
  columns, so it never lands in a lane whose width depends on which column drew
  it. The marking station also carries a **large mono readout of what was
  engraved** (`results.marked`): the operator's check is against the part in
  their hand, so it is the biggest text on the page.
- **The marking station's NAME is keyed `"mark"`, not by slot.** It shares
  `BenchStation` with flashing slot 0, so keying both by index meant renaming
  one renamed the other.
- **The manual mark and a marking run share ONE implementation**
  (`runMarkJob` in `flasher/benchAgent.ts`). Both fetch the artwork the version
  pins, patch every text and QR shape that holds the placeholder and hand the
  finished job to the agent; the only difference is where the string came
  from — the device's own topic, or
  the operator's keyboard. Two copies would drift the moment one of them
  learned something. The manual card reads the template and the placeholder off
  the version's `mark_laser` STEP, so it cannot disagree with the run about
  which drawing a unit gets.
- **A TYPED mark or label is not recorded at all** (user decision 2026-09-17).
  It names no run and proves nothing: the operator is replacing a spoiled label
  or engraving a bare part. A history row saying a unit was marked, with nobody
  able to say against what, is worse than no row. Everything the button does
  runs the procedure, and that still records.
- **The marking station is two columns, split by SUBJECT**
  (`.bench-mark-cols`). Left is the device — serial, port, what the station is
  doing. Right is ONE box (decision 0076): the status of each machine the
  ticked steps need (a machine they do not use is not shown), because
  "LightBurn is not answering" and "the printer has no roll" are fixed in
  different rooms; then the ONE button ("Mark + label", "Mark", "Print label",
  or the whole selection when it programs first); then "Engrave again" and
  "Print again" to redo one action. The link toggle and the two Automatic
  boxes it replaced are gone. The shared hop, the agent itself, stays on the
  page strip above.
- **The marking station reads the device when it ARRIVES, not when a button is
  pressed** (`preRead`, user decision 2026-09-17). Two reasons, and the second
  is the better one: a press no longer waits 0.7-1.1 s for `wait_boot`, and the
  operator sees the serial and can check it against the part BEFORE committing
  a label or a burn. What it asks comes off the version's own `command` step —
  the command, the expect key, the capture path — and the value is put through
  the action step's `take_after`, so the box cannot show a different string
  from the one that goes on the part. **The probe closes the port again.** An
  open reader is how the rest of `station.ts` recognises "a run is using this
  port": `noteDisconnect` will not release a held port while one exists, and
  `identifyPort` learns a station's socket by OPENING the port, which fails on
  one that is already open. A probe that stayed open cost the station its
  socket on the next replug (found on the bench, 2026-09-17).
- **A serial is 8 to 12 characters with no whitespace**, checked in BOTH modes
  (`serialProblem`): what the operator typed, and what the device answered. A
  device that answers with something else is not an identified device, and the
  station says which rule it broke rather than only greying the buttons. The
  engine enforces the same bounds, so this is the early, readable half of the
  rule and not the only one.
- **Until the device has answered, the button stays disabled** (user decision
  2026-09-17), when the press starts with marking, and the box says why:
  waiting, reading, or the error. A press that cannot name the part is not
  worth the label. Manual is the way past it. A press that programs first
  reads the serial inside its own runs.
- **One marking run, and the redo links differ only by `skipOps`**, which
  travels in the run's hello. One procedure reads the device once; which action
  this press wanted is the bench's business, not the version's. The engine
  honours it for `mark_laser` and `print_label` and nothing else, so a bench
  can never quietly change what a unit was made under (decision 0021).
- **The label roll is the PROCEDURE's** (decision 0076): the `print_label`
  step's `roll`. The station shows it in one line with "Change…", which sets a
  bench override (`mark.roll.override`, empty = the procedure's) and a printer
  when there is more than one. The roll list in the override comes from the
  agent's PPD report, drawn by `RollSelect` (the step editor uses it too): one
  row per label SIZE to the whole mm, because the PPD lists one size under
  several DYMO numbers and a roll on sale names its size, not a number. The
  sizes a 12-character serial fits come first, narrowest to widest, the rest
  below and disabled. The stored value stays the PPD key. **An overridden roll also overrides the step's
  `rotate`** (`rotateFor`), in the run's relay AND the typed label, or the
  57 × 32 mm roll refuses every serial — why, in
  [label-printing.md](../../../../docs/reference/label-printing.md#which-roll-and-why-the-bench-has-to-be-told).
- **The agent's two hops are reported SEPARATELY** (the page's `AgentStrip`
  and the station's machine pills).
  "Agent down" is fixed on the bench machine and "LightBurn is not answering" is
  fixed in LightBurn, so an operator told only "marking unavailable" would not
  know which. The first failure also reads as the second: a page on a public
  origin reaching `127.0.0.1` trips Chrome's Local Network Access check and
  fails with `ERR_BLOCKED_BY_LOCAL_NETWORK_ACCESS_CHECKS`, not a timeout — which
  is why `markAgent.ts` says so in the error text rather than "not running".
- The vite dev proxy has `ws: true` for `/api` — required by the run
  WebSocket; keep it when touching `vite.config.ts`.

## The "Planned as" column is the step EDITOR, not a label

Every non-header invoice line renders a step select (catalog from
`GET /api/cost-steps`, grouped by stage) writing `plan_key` directly. The split
dialog carries the same select per row, and
picking a step back-fills the row's kind from the catalog default. The run
panel's "Where the money goes" table shows per-step plan-vs-billed with
supplier chips whose data comes from `RunActuals.steps[].sources` — computed
server-side in `run_actuals`, never re-derived in the browser.


