<div align="center">

<img src="docs/images/banner-en.gif" alt="SmartMOM: open-source MOM / MES for discrete manufacturing" width="100%" />

<h3>Open-source smart MOM / MES for discrete manufacturing</h3>

<p>
  <a href="https://www.honeymeta.com/smartmom/trial/">Online trial</a> ·
  <a href="#making-production-more-transparent-and-efficient">Why SmartMOM</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="docs/getting-started.md">Docs</a> ·
  <a href="https://github.com/HoneyMeta/SimFactory">SimFactory</a>
</p>

<p>
  <a href="https://github.com/HoneyMeta/SmartMOM/stargazers"><img src="https://img.shields.io/github/stars/HoneyMeta/SmartMOM?style=flat-square&logo=github&color=yellow" alt="Stars" /></a>
  <a href="https://github.com/HoneyMeta/SmartMOM/releases"><img src="https://img.shields.io/github/v/release/HoneyMeta/SmartMOM?style=flat-square&color=blue" alt="Release" /></a>
  <a href="https://github.com/HoneyMeta/SmartMOM/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/HoneyMeta/SmartMOM/ci.yml?branch=main&style=flat-square&label=CI" alt="CI" /></a>
  <a href="https://github.com/HoneyMeta/SmartMOM/pkgs/container/smartmom"><img src="https://img.shields.io/badge/image-ghcr.io%2Fhoneymeta%2Fsmartmom-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/HoneyMeta/SmartMOM?style=flat-square" alt="License" /></a>
</p>

<p>
  <a href="README.md"><img src="https://img.shields.io/badge/简体中文-d9d9d9?style=flat-square" alt="简体中文" /></a>
  <a href="README.en.md"><img src="https://img.shields.io/badge/English-155EEF?style=flat-square" alt="English" /></a>
</p>

<a href="https://www.honeymeta.com/smartmom/"><img src="https://img.shields.io/badge/Commercial%20edition-trial%20%C2%B7%20quote%20%C2%B7%20contact-D9822B?style=for-the-badge" alt="Commercial edition: online trial, quote and contact (site in Chinese)" /></a>

</div>

**SmartMOM** (Chinese name 蜂元智能 MOM) is an open-source MOM / MES for discrete manufacturers, covering foundry,
machining, injection molding, assembly and other shop-floor scenarios. We work on bringing AI into every corner of
daily production, and give plants one production management platform for going digital.

SmartMOM is already running in production at several factories. It runs on the plant's own servers, so the data
stays with you. Whether you want to start with a free open-source shop-floor system or are evaluating the commercial
edition's industry solutions, a few minutes of reading below will show you what it can do for you.

<p align="center">
  <img src="docs/images/architecture-en.webp" alt="SmartMOM architecture" width="100%" />
</p>

---

## Making production more transparent and efficient

Plants that go digital usually worry about two things: a system so heavy that nobody really uses it, or departments
that each keep their own spreadsheets, so the books never match the shop floor.

**Core + industry packs + AI customization: from shared processes down to each plant's own needs**

The core system covers the processes every discrete manufacturer shares, from orders, planning, scheduling and
production reporting to quality, equipment, inventory and costing, and works as soon as it is deployed. Industry
packs sit on top of the core and add the operations, equipment types, defect codes, inspection templates and reports
of a specific industry: the open-source edition includes four industry templates (foundry, machining, injection
molding and assembly), and the commercial edition adds industry packs and extension kits such as die casting,
automotive parts (IATF 16949) and electronics SMT. Needs that neither the core nor the industry packs cover can be
handed to AI in plain language in the commercial edition: AI builds the customization inside the system, it is tested
in a sandbox and then released, so even the most specific shop-floor scenarios are covered.

<p align="center">
  <img src="docs/images/coverage-layers-en.webp" alt="Three layers: core, industry packs, AI customization" width="88%" />
</p>

**Thousands of pages, without page-by-page training: hand everyday operations to AI**

Systems of this kind typically have thousands of pages and thousands of business scenarios. They are complex to
operate, and training and implementation often cost as much as the software itself. SmartMOM cuts this cost in two
ways. First, functions are clearly organized: the menu is grouped into business systems (warehouse, quality,
manufacturing execution, assets and so on), and each role only sees the functions it has permission for, so people get
going quickly. Second, everyday operations can be handed to AI: ask for the data you need and AI retrieves it within your
permissions and explains it; repair orders, nonconformance reports, andon calls and schedule changes are drafted by
AI and carried out after the responsible person confirms; and a metric you want watched becomes an automatic alert
with one sentence. Implementation and support teams no longer have to walk users through every page, and training
and maintenance costs drop sharply.

<p align="center">
  <img src="docs/images/ai-task-en.gif" alt="Recorded: one sentence to the AI assistant, AI drafts a repair order, a person approves it" width="88%" />
</p>

SmartMOM connects the core of a plant's daily operations into one line:

* **Orders and schedules based on facts, not guesswork**: from sales orders, purchasing and MRP shortage
  calculation to finite-capacity scheduling and dispatching. Material shortages, machine downtime, missing molds and
  operator skill gaps are flagged in advance, so you know where you stand before work starts.
* **A live view of production progress and equipment efficiency**: data is collected straight from machines and
  shop-floor equipment. Which machine is running and which one has stopped on an alarm shows at a glance on the
  2D/3D plant map and the live shop-floor dashboard. OEE is calculated from real machine states and output, not
  estimated by a clerk or typed into forms.
* **Disciplined production reporting and end-to-end quality traceability**: workers report from a PC, a workstation
  screen or by scanning with a phone. The system blocks duplicate reports, over-reporting, skipped operations and work
  without first-article release, and held lots cannot be reported at all. Incoming, in-process, first-article and
  final inspections, nonconformance rework and 8D reports are all on record, so when a customer complains you can
  quickly lock down the affected lots still in stock.
* **Production, inventory and cost in one system**: receipts and issues, stocktaking, kitting, AGV transport and
  work orders are linked. Month-end no longer means the whole plant staying late to reconcile: actual work-order
  cost, standard cost variances and accounting vouchers are calculated and exported automatically.


## What we do differently

### 1. A shared core, with industry packs and AI customization added as needed
Many MES products either stop at generic dispatching and reporting or are built for a single industry, and struggle
as soon as they meet a different kind of shop floor. SmartMOM is built in layers: the core covers the production
management every industry shares, industry packs build the key processes of a specific industry into the system, and
AI customization fills in whatever is left. Foundries, machine shops, injection molding, assembly, die casting,
automotive parts and electronics plants can all be run on the same system.

Take foundry and machining as an example. On the foundry side, SmartMOM records each heat's chemistry, temperature,
power use and nodularization, and calculates the least-cost charge by linear programming. On the machining side, it
handles NC program approval and release and the tool register with tool life, and estimates tool wear from spindle
load. When a part only shows its defect in machining, SmartMOM traces it through the part's serial number back to the
heat, ladle, pouring temperature, residual magnesium and sand parameters in the foundry, and uses a chi-square test to
point out the most suspicious parameters. Cross-department quality problems take far less time to investigate and
discuss.

Needs that the industry packs don't cover can be handed to AI in the commercial edition: describe the requirement in
plain language, AI works out a development plan, builds the function and tests it in a sandbox, and it is released
once it checks out. The "SMT feeder loading error-proofing" kit in the commercial trial is an example built this way.

### 2. A built-in ERP that also works with your existing systems
Smaller plants without an ERP can use the built-in sales, purchasing, MRP, costing and receivables and payables, and
run the whole plant on one system. If the plant already runs a mature ERP, switch SmartMOM to external-ERP mode and
synchronize business data with it through standard interfaces, without disturbing existing finance and business
processes.

### 3. AI that is useful and stays within limits
We didn't just put a chat box in a corner of the screen. AI is built into day-to-day management: every page has an
assistant that knows the business and can query shop-floor data within the user's role permissions; the system writes
production daily reports with analysis, watches for quality and delivery exceptions around the clock, and lets you
build industrial agents in a visual flow editor.

The safety rules are strict. AI queries stay within the user's own permissions. Anything that opens a repair order,
raises a nonconformance, triggers an andon or changes the schedule is only drafted by AI and is carried out after a
person confirms it, and key flows can add human approval steps. The model can be a cloud service or one hosted in
your own plant. AI is off by default; turn it on when you want it.

### 4. Try the complete production flow without real equipment
The hardest part of choosing a system is having only a sales pitch to go on. You can
[request an online trial](https://www.honeymeta.com/smartmom/trial/) (page in Chinese) of the commercial edition,
which includes more industry packs such as die casting, automotive parts and SMT. Running the open-source edition on
your own computer is just as easy: the repository comes with a full 24-hour recording of a demo foundry and can also
connect to a live plant simulation that injects stops and faults, so you can watch the whole shop-floor flow without
connecting a single real machine.

---

## Screenshots

The clips show the demo plant **Northfield Castings** in the open-source edition (English demo data, default "by system" menu):

| | |
|---|---|
| ![Home: all systems at a glance, switch systems in the top bar](docs/images/home-en.gif) | ![Dispatching and reporting at the workstation terminal](docs/images/production-en.gif) |
| **Home**: every system on one screen, switch systems in the top bar | **Dispatch and report**: dispatch by skill and shift, report at the workstation terminal |
| ![Finite-capacity scheduling](docs/images/scheduling-en.gif) | ![Live equipment monitor and OEE](docs/images/equipment-en.gif) |
| **Finite-capacity scheduling**: by priority and due date, with constraint conflicts marked | **Equipment monitor and OEE**: live state of every machine, OEE calculated automatically |
| ![Quality overview and SPC](docs/images/quality-en.gif) | ![Warehouse overview and stock](docs/images/warehouse-en.gif) |
| **Quality overview and SPC**: defect Pareto, nonconformance disposition, control charts | **Warehouse**: receiving, warehouse tasks, stock ledger and shipping on one page |

<p align="center">
  <img src="docs/images/screen-en.gif" alt="Shop-floor display: production, equipment, quality and maintenance pages in rotation" width="100%" />
  <br /><b>Shop-floor display</b>: production, equipment status, quality and maintenance in rotation, live andon strip
</p>

**Mobile app (commercial edition only)**: scan-to-report, my tasks, repair requests and the AI assistant (Chinese UI shown; the
app can switch to English). The app is not open source and is not part of this repository.

<p align="center">
  <img src="docs/images/app-screens.webp" alt="Mobile app (commercial edition only): scan-to-report, my tasks, repair request, AI assistant" width="88%" />
</p>

---

## Quick start

### Docker demo

Requires Docker with Compose v2. The repository includes a 24-hour recording of the demo foundry; these commands run
everything locally:

```bash
git clone https://github.com/HoneyMeta/SmartMOM.git
cd SmartMOM
docker compose up
```

This starts three containers: `mom` (SmartMOM and the web UI), `db` (PostgreSQL 17) and `replayer` (plays back the
recording). The first build takes a few minutes; about a minute after start-up the cockpit, plant map and OEE fill
with data.

- **URL**: `http://localhost:8900`
- **Administrator**: `admin` / `honey123`
- **Other demo accounts**: `manager`, `planner`, `leader`, `operator`, `qc`, `maint`, `wh`, `engineer` (same password)
- **Demo data language**: English by default. For Chinese demo data, put `MOM_DEMO_LANG=zh` in `.env` before the
  first start; the language is fixed when the database is first created (`docker compose down -v` clears it).

### With the live plant simulator (SimFactory)

Requires Docker Compose 2.20 or later. Add `--profile factory` to use [SimFactory](https://github.com/HoneyMeta/SimFactory)
as the data source, a live simulation of the same plant where you can change the speed, inject faults and stop
machines:

```bash
docker compose --profile factory up
```

The SimFactory console is at `http://localhost:8800` (`admin` / `honey123`). It takes over the demo ports (MQTT
`1883`, OPC UA `4840`, Modbus TCP `5020`), so SmartMOM's data sources need no change.

<details>
<summary><b>Production deployment and development setup</b></summary>

#### Production (Docker)
No demo data; the first visit asks you to create the administrator. Backups and upgrades are described in
[docs/deployment.md](docs/deployment.md):

```bash
cp docker/env.example .env        # set POSTGRES_PASSWORD, TZ, ...
docker compose -f docker-compose.yml -f docker/compose.production.yml up -d
```

#### Development from source
Requires Python 3.12 and Node.js 20 or later:

```bash
python -m venv .venv
source .venv/bin/activate         # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r replayer/requirements.txt
cd web && npm ci && npm run build && cd ..

# terminal 1: plant data (or run SimFactory in demo mode on the same machine)
python -m replayer

# terminal 2: backend in demo mode (SQLite in data/mes.db)
MOM_DEMO=1 python -m smartmom serve
```

For front-end work run `npm run dev` in `web/` (Vite on port `5190`, `/api` is proxied to `8900`). Without
`MOM_DEMO=1` you get a clean production database; create the administrator in the browser or with
`python -m smartmom create-admin --username admin`. More in [docs/getting-started.md](docs/getting-started.md).

</details>

---

## Full feature list

Grouped by the ISA-95 (IEC 62264) activity areas. The left-hand menu of the web UI is grouped "by system" by default (as in
the clips above); under **Platform & Administration → Interface → Menu Scheme** it can be switched to the "by domain" menu,
which has the same structure as this list.

<details>
<summary><b>Show the feature matrix for all seven areas</b></summary>

| Area | Main functions |
|---|---|
| **Production operations** | • **Master data**: plants, workshops, lines, workstations, materials, BOMs, routings, shifts and teams<br>• **Scheduling and reporting**: finite-capacity scheduling (marks material, downtime, skill, mold and changeover conflicts; what-if analysis), dispatching; reporting from PC, workstation terminal (`/station`) and mobile PWA (`/m`) with gates against duplicate, over-quantity and out-of-sequence reports, missing first-article release and held lots<br>• **Traceability and shop floor**: serialized parts and lots with two-way traceability and reconciliation, andon, clock-in/out and labor hours, team-leader daily reports with approval, cycle-time baselines down to machine actions with drift detection<br>• **Execution**: parameter packs and electronic work instructions, loading checks for materials, line-side material, transfers and lot genealogy, shift handover and roster, piece rates, pre-production readiness checks, process engine for scan stations (`/ps`)<br>• **Foundry and machining**: heat and nodularization records, least-cost charge optimization, NC program approval and release, tool life and wear estimation from spindle load, casting-to-machining defect trace-back, coordinated scheduling<br>• **Packing and shipping**: ZPL/TSPL/SVG/PDF labels and laser marking, packing and palletizing, shipping notices (JSON, Excel, flat file, EDIFACT), subcontracting; label rules and label pool for raw materials and output |
| **Quality operations** | • Incoming, in-process, first-article and final inspection templates; nonconformance disposition, rework and re-inspection, 8D reports, SPC and process capability<br>• AIAG-VDA 2019 PFMEA → control plan → inspection templates; gauge calibration (release by electronic signature) and MSA (GR&R, bias, linearity)<br>• Controlled documents, engineering changes (ECN) with impact analysis, customer complaints, containment of affected stock and recall simulation<br>• Sampling plans with switching rules, skip-lot, concessions; system, process and product audits, management review, quality objectives and cost of poor quality; laboratory and retained samples, training and qualification, risk and product safety, warranty claims and satisfaction |
| **Maintenance and inventory** | • Equipment register, live monitor and alarms, inspection and preventive maintenance plans, repair orders, spare parts, hourly energy<br>• Receipts and issues, stocktaking, lot hold and release, material requests and kitting, AGV transport tasks<br>• **Warehouse**: receiving and put-away tasks, transfers and moves, cycle counts and recounts, waves and picking, replenishment rules, stock status and attribute changes, lot ledger and expiry, age / turnover / ABC reports, robot control system interface<br>• **Assets**: work pages for spot checks, patrols and maintenance with rectifications, tooling and mold register with life, fixed assets, work safety (permits, lock-out/tag-out, special equipment), equipment health and predictive maintenance |
| **Planning and business**<br>*(built-in ERP)* | • Sales (price lists, delivery schedules, credit checks, quotations, returns, statements); purchasing (approved suppliers, requisitions, orders, receiving with inspection, supplier ratings)<br>• Multi-level MRP (rough-cut capacity, one-click release of work orders and purchase orders); costing (moving average, actual, standard cost roll-up, variances, period close), receivables and payables, accounting vouchers<br>• Forecasts, master schedule, capacity load, capable-to-promise and what-if analysis; customer credit, quotations, contracts and dunning; supplier onboarding, requests for quotation, contracts, expediting, ratings and payment requests; outsourcing with material issue, progress, receipts, losses and settlement<br>• Product development: engineering BOM and variants, special characteristics, mold requests and trials, substances and regulatory compliance, projects and stages<br>• External ERP mode: REST API, signed webhooks with retries, staging database |
| **Equipment connectivity** | • MQTT (UNS), Sparkplug B, OPC UA (subscribe or poll, address-space browsing), Modbus TCP, HTTP push, staging database<br>• Delivery package import (`points.xlsx` point table, `layout.dxf` floor plan, `*.glb` 3D models): validation preview, tag-by-tag check and acceptance report<br>• Time series for every tag (raw values and 1 min / 1 h rollups, TimescaleDB when available), store-and-forward during database outages, 2D/3D live plant map<br>• IoT platform: thing models, devices, remote commands with permissions, firmware updates, linkage rules, video channels, SCADA pages |
| **Industrial AI** | • Permission-aware assistant panel, AI commentary on daily reports, AI watch over quality, equipment, schedule and material, one-sentence automations, knowledge-base Q&A, AI-assisted tag setup and PLC program reading<br>• Visual agent builder (chat, schedule, event and webhook triggers, human approval steps, step-by-step debugging, action allow-list), `/mcp` endpoint, daily call and token limits |
| **Platform** | • Page, button and API permissions with plant, workshop and line data scopes, hash-chained audit log, API keys with expiry and IP allow-list<br>• Versioned migrations, scheduled and manual backups with restore drills; custom fields, forms, approval flows, report designer, Excel import framework, four industry templates (foundry, machining, injection molding, assembly); interface in English, Simplified Chinese, Vietnamese and Traditional Chinese<br>• Master data governance and distribution, document flow (pull, push, quantity control, write-back), business rules and formulas, lifecycles, service-level and alert rules, electronic signatures, numbering rules, print templates<br>• Open platform (applications, event subscriptions, API monitor) and integration platform (connectors, jobs, mappings, message flows), single sign-on (OIDC), data masking, presentation mode |

</details>

---

## Architecture

Business time is the time of the server. When a simulator or a recording plays back faster than real time, it is recognized and
business time follows it, so reports stay correct (`MOM_DATA_CLOCK`, see [docs/configuration.md](docs/configuration.md)):

* `smartmom/schema*.py`: entity definitions. One definition creates the database table, the generic REST API
  (`/api/e/<entity>`) and the list and form pages in the UI.
* `smartmom/services/`, `erp/`, `factory/`, `impl/`, `agent/`: business services, built-in ERP, factory model and
  onboarding, configuration tools and the agent engine.
* `smartmom/collector.py`, `ingest.py`, `ts.py`: protocol connectors, mapping of tags to business records, and
  time-series storage for every tag.
* `smartmom/migrations/`, `web/`, `replayer/`, `tests/`: versioned automatic migrations, the Vue 3 single-page app,
  the recording replayer and the automated tests.

<details>
<summary><b>Environment variables and AI configuration</b></summary>

SmartMOM reads environment variables at start-up (the older `MES_*` / `HM_*` prefixes still work; `MOM_*` wins when
both are set):

| Variable | Default | Meaning |
|---|---|---|
| `MOM_DEMO` | off | `1`: demo accounts (`honey123`) and the demo plant. Off: production install |
| `MOM_DEMO_LANG` | `en` | Demo data language when the database is first created (`en`, `zh` or `vi`) |
| `MOM_LANG` | demo language, else `en` | Default language for requests without a language and for background texts |
| `MOM_DB` | `sqlite:///<data dir>/mes.db` | Database URL (e.g. `postgresql+psycopg://user:pass@host:5432/smartmom`) |
| `MOM_DATA` / `MOM_BACKUP_DIR` | `./data` / `<data dir>/backups` | Data directory and backup directory |
| `MOM_LLM_BASE_URL` / `API_KEY` / `MODEL` | – | OpenAI-compatible model endpoint (or `config/llm.local.json`) |
| `MOM_ADMIN_PASSWORD` | – | Password for `python -m smartmom create-admin` without a prompt |
| `MOM_LOGIN_MAX_FAILS` / `LOCK_MINUTES` | `5` / `15` | Sign-in lockout threshold and duration (per client address `MOM_LOGIN_IP_MAX_FAILS`, default `30`; `0` turns it off) |

Once the model settings are in place, an administrator turns on the master switch under **System → AI features**
(daily limits on calls and tokens, default 300 / 400,000). Details in [docs/configuration.md](docs/configuration.md)
and [docs/ai.md](docs/ai.md).

</details>

<details>
<summary><b>Latest release v2.0.11 (2027-01-01)</b></summary>

- Saving no longer waits for the language model: a shift handover, a start-up check explanation or a master-data exception is
  saved at once, and the model improves the text afterwards. Before, everybody else's saving waited on SQLite.
- The system works with the time of the server, whatever the clocks of the machines say. SimFactory and the replayer are
  recognized and still set the time when they run faster. `MOM_DATA_CLOCK` fixes one or the other.
- Material requests are issued by lot and location, by the rules of the warehouse, and count for the work order. The quantity
  that can be used is no longer too high.
- Received lots get a lot record with supplier, quantity and expiry date. A receiving line holds one lot, and after a short receipt
  the rest can be received again.
- Inspection values: nothing is filled in beforehand, open items leave the inspection pending, a first article needs every item.
  **API clients: an item without `value` and `ok` no longer counts as OK.**
- Ticking one permission of a role no longer opens *View* for the whole module; documents outside the data scope cannot be printed.
- Two small migrations that run at the first start: back up first. No new packages. Full history in [CHANGELOG.md](CHANGELOG.md).

</details>

---

## Open-source and commercial editions

| | Open source | Commercial |
|---|---|---|
| Version | 2.x, free under AGPL-3.0 | At least 3 versions ahead of the open-source edition |
| Industry packs | Four built-in industry templates: foundry, machining, injection molding, assembly | Additional exclusive industry packs and extension kits |
| Mobile app | Not available yet | Included |
| Services | Community support (GitHub issues) | Technical support, implementation, maintenance, customization and other services (implementation, maintenance and customization priced according to requirements) |

## How to use SmartMOM

- **Online trial**: [request a commercial-edition trial account](https://www.honeymeta.com/smartmom/trial/) (page in
  Chinese); we open it after review. It includes industry packs such as die casting, automotive parts and SMT, with
  fictional plant data.
- **Self-host the open-source edition**: deploy this repository as described in [Quick start](#quick-start) and run
  it on your own server under AGPL-3.0.
- **Commercial edition and licensing**: to build SmartMOM into a closed-source product, offer it as a hosted service
  without the AGPL obligations, or get SLA support and industry packs, see [COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md),
  the [product page](https://www.honeymeta.com/smartmom/) (in Chinese) or contact `dev@honeymeta.com`.

## Roadmap and contributing

- **Roadmap**: more industry and device templates, more languages, a Helm chart for Kubernetes and an official
  TimescaleDB image, OPC UA history and alarm-event replay in `replayer`, and Playwright browser walk-throughs in CI.
- **Contributing**: before opening an issue or sending a fix, translation or template, read
  [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md). Your first pull request asks you
  to sign the [CLA](CLA.md). Report security problems privately as described in [SECURITY.md](SECURITY.md).

## License

Copyright (C) 2026 蜂元科技（郑州）有限责任公司 (HoneyMeta Technology (Zhengzhou) Co., Ltd.)

SmartMOM is licensed under the **GNU Affero General Public License v3.0 or later** ([LICENSE](LICENSE)). Third-party
components and acknowledgements are listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
