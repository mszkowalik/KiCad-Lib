# Reference

Long-form topic documents. An `AGENTS.md` next to the code links to the page it
needs, so a rule is written once and read where it applies. Keep a page here
when the rule is too long to sit in an `AGENTS.md` without crowding out
everything else in that directory.

These pages state the current fact. They are not a history: when a rule changes,
edit the sentence. A decision that is expensive to reverse belongs in
[../decisions/](../decisions/) instead, and an accepted decision record is never
edited.

| Page | Holds | Read it before you change |
|---|---|---|
| [ui-map.md](ui-map.md) | The site map, where a new function goes, and the rules of a screen | Any screen, tab, button or API route |
| [glossary.md](glossary.md) | Which "run", which "order" — the two words that each name two unrelated things, every entity once, and what `qty` / `plan_qty` / `qty_good` / `qty_sold` each mean on a production run | saying "run" or "order" to anyone, and any quantity on a batch |
| [writing-instruction-files.md](writing-instruction-files.md) | The six rules for an `AGENTS.md` or a page here: line budget, the derivability test, link-never-summarise, narrowest file wins, no `@path` imports, no edit narration | any `AGENTS.md` or a page in this directory |
| [backend-invariants.md](backend-invariants.md) | Deep backend rules: `AuthGate`, tokens/LDAP, role gates, auto-publish, rename, mirror cache, change feed, cost-pool/closed-batch/supplier-parts invariants, MCP server | `authgate.py`, `publish.py`, `mirror.py`, `run_actuals.py`, `supplier_parts.py`, `mcp_server/` |
| [web-ui.md](web-ui.md) | Deep web UI rules: stylesheet/controls, `SiInput`, `DataTable`, pills/modals/previews, Account/Admin, Reviews/Checklists, Batches, Run materials, Invoices, Orders/Shipments | `web/src/components/`, `web/src/pages/` |
| [web-simulator.md](web-simulator.md) | Deep browser simulator rules: mm overlay, wire/pin current probes, linear terms, live uPlot scope, `SchematicView`, live sketch netlister, field solver UI | `web/src/sim/` |
| [flasher-and-bench.md](flasher-and-bench.md) | Deep production flasher, macOS bench agent (esptool subprocess, CUPS, Tk 8.5, LightBurn UDP) and bench UI rules | `api/app/services/flasher/`, `api/app/services/bench_agent/`, `web/src/components/flasher/` |
| [kicad-plugins.md](kicad-plugins.md) | Shared KiCad 10 IPC plugin rules, sandbox KiCad test recipe, Sync plugin canonical comparison/conflict UI/stray sweep, Select Similar plugin | `api/app/services/pcm_plugin/`, `select_similar_plugin/`, `workbench_plugin/` |
| [datasheets.md](datasheets.md) | Document identity, the fetch ladder, classification, the page index | `services/datasheet_store.py`, `datasheet_pages.py` |
| [production-economics.md](production-economics.md) | Cost plans, invoices, stock, orders, sales, the built rule | `services/cost_state.py`, `material.py`, `stock.py`, `orders.py` |
| [processes.md](processes.md) | Production processes and twins (decisions 0058, 0059, 0060): the step library and its needs, stacks, crafting a batch, the assembly step from the supplier's order, invoice positions linked to steps, rebuilding old batches into twins, bench steps and their deployments, the project's materials from the process, twin prices, prepared parts as lots, conversion costs read on replay | `services/process.py`, `services/twins.py`, `services/twin_rebuild.py`, `routers/process.py`, anything that replays the pool, `line_destination`, the bench's `_finalize` and `bench_checks`, `consume_from_bom`, hand-made draws, extra BOM items, the shipment guard |
| [material-ledger.md](material-ledger.md) | The storage of stock, work and units (decisions 0097, 0098): the ledger's tables and classes, signed moves, every move's event, the API's kept field names, the read-only legacy tables, the one-time migration and the golden-answer proof | anything that reads or writes draws, adjustments, lots, clicks, units or their cost links |
| [organizers.md](organizers.md) | The office organizers (decision 0104): what a take, a count and a move write, free pieces, how the Stock page leaves the boxes out of the JLC comparison | `services/organizers.py`, `run_actuals.parts_stock` |
| [companies.md](companies.md) | The two companies (decisions 0063, 0064): what names a company on a project, batch, order, document, draw and adjustment, moving a project on a date, memberships and the header scope, stock per company and the switch, in-house transfers, the backfills, seller data | `services/companies.py`, `company_backfill.py`, `transfers.py`, any list route that follows the company scope, any caller of the pool replay |
| [sales-invoices.md](sales-invoices.md) | The sales invoices a company issues (decision 0066): the rules that keep an issued invoice fixed, exact amounts, the series, the FA(3) schema check, the QR code, the import of the old register | `services/invoicing/`, `routers/sales_invoices.py` |
| [company-books.md](company-books.md) | Company overhead as a position destination, and the company page's estimates beside the accountant's figures (decision 0068) | `services/company_books.py`, the `overhead` destination in `run_actuals.py`, `routers/run_costs._one_destination` |
| [ksef.md](ksef.md) | Reading both companies from KSeF (decision 0067): the token rules, the inbox, linking sales, importing purchases, rate limits, the agents' invoice tools | `services/ksef/`, `routers/ksef.py`, the invoice tools in `services/agent_tools.py` |
| [planning.md](planning.md) | Plans of a contract (decision 0107): what a plan owns, draft orders outside every figure, fixed and following dates, designs and planned batches, the balance of a part, lead times and proposals, cash, deleting a plan | `services/planning.py`, `plans.py`, `routers/plans.py`, any new reader of `sales_orders` |
| [suppliers.md](suppliers.md) | The supplier register, component-to-supplier links, and the dated supplier order that decides which source prices a part — and why a past run keeps its price | `services/suppliers.py`, `ladder.effective_points`, any price resolution, decision 0055 |
| [review-axis.md](review-axis.md) | Production sign-off, verification, the review record and what carries | `services/signoff.py`, `review.py` |
| [publish-sanitization.md](publish-sanitization.md) | What a publish corrects for you, the two rules that decide what may go in, and why one field is emptied where another is deleted | `services/geometry_proposals.py` |
| [what-a-check-can-hold.md](what-a-check-can-hold.md) | Which convention rules a check can enforce, which must stay prose, and the order to move one | `services/validator.py`, the convention skills |
| [projects-module.md](projects-module.md) | Git-tracked designs, mirrors, snapshots, exports, credentials | `services/gitrepo.py`, `project_ops.py` |
| [spice-runs.md](spice-runs.md) | Netlists, ngspice, verdict harnesses, the live sketch | `services/sim_spice.py`, `project_ops.py`, `sch_lib.py` |
| [simulation-models.md](simulation-models.md) | Model storage, generated package wrappers, composition | `services/simmodel.py`, `sim_store.py`, `simcompose.py` |
| [agent-tools.md](agent-tools.md) | The agent tool implementation (reached over MCP only) | `services/agent_tools.py` |
| [remote-mcp.md](remote-mcp.md) | The remote MCP endpoint at `/mcp`, its OAuth server and the Google sign-in (decision 0111) | `services/mcp_remote.py` |
| [pcm-packaging.md](pcm-packaging.md) | Package retention, per-package versioning, the personal repository URL | `services/pcm.py` |
| [kicad-integration.md](kicad-integration.md) | How the library reaches KiCad, the HTTP catalog, field visibility | `services/generator.py`, `mirror.py`, the plugin |
| [deployment.md](deployment.md) | Images, GHCR, the build cache, the server | a Dockerfile, a compose file, the workflow |
| [bench-serial-ports.md](bench-serial-ports.md) | How a bench station is bound to a USB socket — the node name IS the socket, the V2 bridge has no serial number, and why this needs the agent | `web/src/flasher/station.ts`, `SocketPicker.tsx`, the bench port rules |
| [mqtt-presence.md](mqtt-presence.md) | What the fleet MQTT broker carries, why the subscription is LEAF topics only, the three presence states, and the rule that the broker may fill a missing MAC but never change one | `services/mqtt_monitor.py`, `mqtt_config.py`, `routers/mqtt.py`, the topic list |
| [laser-marking.md](laser-marking.md) | Running a marking bench, authoring a marking procedure, what the BSL controller is and why the platform drives LightBurn instead | `api/app/services/bench_agent/`, `mark_laser`, decision 0020 |
| [label-printing.md](label-printing.md) | How a serial becomes a Code 128 label, why the agent lays it out, the roll table, and the four measurements that make a label scannable | `api/app/services/bench_agent/`, `print_label`, decision 0022 |
| [simulator-audits.md](simulator-audits.md) | Two read-throughs of the simulator and what they found | `web/src/sim/` |
| [change-tracking.md](change-tracking.md) | The request log, the audit stamp and the change log: what each records, how they join on `request_id`, and six rules for new code (client-supplied names, threads, Core statements, secrets) | `services/tracking.py`, `authgate.py`, any new who-column, thread or secret column, decision 0050 |
