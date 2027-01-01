# Changelog

## 2.0.11 (2027-01-01)

A maintenance release: saving no longer waits for the language model, material requests are issued by lot, and the system time does
not depend on the clocks of the machines. The first start runs two small migrations (v5003, v5004) by itself. **Back up the
database before you upgrade.** No new packages.

### Saving while the model is thinking

- Submitting a shift handover, explaining a start-up check and assigning a master-data exception waited for the language model
  with the database locked. On SQLite everybody else's saving waited as well. The text made by rules is now saved at once, and the
  model improves it afterwards. A text somebody changed in the meantime is kept.
- The daily count of model calls is written without holding up those who ask for it.

### System time

- The system works with the time of the server. Before, it followed the time in the collected data: due dates, plans and reminders
  stood still when the machines stopped sending, and were wrong when the clock of a machine was wrong.
- SimFactory and the replayer still set the time when they run faster than real time. They are recognized by the run number in
  their messages, or because their time keeps running ahead. `MOM_DATA_CLOCK` = `data` or `wall` fixes one or the other, see
  [docs/configuration.md](docs/configuration.md).
- The top bar and the status bar call it "System time" (formerly "Data clock") and count the seconds.

### Warehouse and purchasing

- **Material requests are issued by lot**: the lots and locations are taken by the rules of the warehouse, each with its own stock
  movement. Before, the whole quantity was taken from stock without a lot, which went below zero while the lots stayed where they
  were, and the quantity that can be used came out too high. When there is not enough, the message says how much can be used.
- A request for a work order now counts for the work order: list of materials, material cost and lot tracing.
- Lots received on a purchase receipt get a lot record with supplier, accepted quantity and expiry date. Migration v5004 adds the
  missing records of earlier receipts, without an expiry date.
- Receiving: a line holds one lot. Entering a second lot used to rename what had already been counted; now it is refused, and
  "Count again" starts the line over. The number of serial numbers is checked when the line is finished. After a short receipt
  the rest of the order can be received again.
- Shipping: documents other than sales deliveries are no longer shipped while a line has nothing picked.
- Location codes are found in upper and lower case.

### Inspection

- Nothing is filled in beforehand. Items without limits used to be set to OK, and the first-article form proposed the middle of
  the limits as the measured value.
- An inspection with open items can be saved and stays pending. A first article is judged when every item is filled in.
- An item that is not OK has a red cross; it looked like an empty one. The standard and the text result are shown in full.
- **For API clients**: an item sent to `/api/quality/record/{id}/values` or `/api/quality/fai/{id}/inspect` without `value` and
  `ok` counts as not filled in. Before, it counted as OK.

### Roles and printing

- Ticking one permission no longer opens *View* for the whole module. It happened when a module had been switched off in a role
  that may view everything.
- Documents outside the data scope of a user can no longer be printed through their address.
- "Plain print (no template)" prints the fields. Before, it used the default template when there was one.

### Also

- The list of posts for employees offers the posts that are already in use, also without post records.
- Fifteen more counting units such as sheets, rolls, drums and bottles (migration v5003).
- An address that belongs to no page says so instead of showing an empty page.
- The text area that has the focus shows its frame. The path at the top of a page stays on one line on a phone.

Tests: `system_time_check`, `insp_values_check` and `lot_issue_check` (new, in CI, also on PostgreSQL).

## 2.0.10 (2026-12-31)

Reporting settings on a page of their own, tasks that can be handed to another person, and corrections of production reports
that leave a trace. The first start runs one small migration (v5002) by itself. **Back up the database before you upgrade.**
No new packages.

### Reporting Settings (new page, Manufacturing Execution)

- **Assigned tasks belong to the assignee**: an operation assigned to somebody is accepted, started and reported by that
  person only. Others need a permission to do it for them, and the record then names both.
- **Start the operation first**: nothing can be reported until the operation has been started, so every operation has an actual
  start time. Starting runs the start-up check (qualification, machine, material). The phone page has a Start button for it.
- **Clock in first** (off by default).
- **Overproduction allowed**: how many percent the good quantity may go beyond the plan (0 by default). A material can have its own
  percentage. The terminal, the phone and the server use the same limit. An operation still cannot report more than the
  previous one passed on.
- **After an upgrade reporting works as before.** The first two settings are on in a new installation; the migration switches
  them off in a database that already has production reports. Switch them on when you are ready. Reports made by machines are
  not affected.

### Dispatch

- Assigning and sending are one step. **Reassign** hands a task to another person, also when it has already been started:
  what has been reported stays, the new person reports the rest.
- Several tasks at once: as recommended (skill, shift, open tasks) or all to one person. A task somebody rejected is not
  offered to the same person again.
- Withdrawing a task clears the person it was assigned to.
- An operation that has not been dispatched can still be handed to a person after a machine has started it. Before, it could
  neither be assigned nor reassigned any more.
- The number next to each state no longer changes with the state you have picked.
- Work order details show operations and reports for reading, with links to Task Dispatch and Production Reports.

### Production reports

- **Correct quantities** is a button in the list and in the details. A reason is required, and the old value stays in the
  history. A report that is counted in an operation can no longer be deleted: correct it to 0.
- Correcting needs its own permission, and so does entering earlier work with its real start and end. The built-in planner
  and team leader roles get it, and so do roles you made that could change reports before. **An API client that changes
  reports has to send `reason` from now on.**
- The person who made a report and the person who entered it are two columns. The list can be searched and can show all
  reports of one work order.
- A paused, rejected or terminated operation does not take reports.
- `POST /api/e/report` and the assistant now report like the page does: same checks, and the quantity counts towards the
  operation. Before, they only wrote a record.

### Closing work orders

- The closing list also shows orders that reached the planned quantity by manual reports ("Production complete"). Before,
  only orders completed by machine data were listed.

Tests: `report_rules_check` (new, in CI, also on PostgreSQL).

## 2.0.9 (2026-12-30)

A schedule chart that can be read, columns that can be dragged, and validation rules put together from lists. The first
start runs one small migration (v5001) by itself. **Back up the database before you upgrade.** No new packages.

### Schedule chart

- The time axis has two lines, the day and the hours. The chart scrolls sideways when the period is long and can be zoomed;
  dates no longer overlap, and "Now" jumps to the current time.
- Planned machines are real machines. They are chosen from a list in the work-order operation, or taken from the
  workstations that can do the operation, by station group or by process. Scheduling keeps the machines you chose; clear the
  field to leave the choice to scheduling again.
- An operation without any workstation is still planned, and the chart says what is missing. Before, it showed a made-up
  machine name such as "P11". The migration clears those names.

### Lists and menu

- Columns of every list can be dragged wider or narrower, and a double-click on the edge fits the longest text. Widths
  are kept for each user in the browser. "Reset column widths" is in the View menu.
- Favourites can be dragged into any order, put into groups and given names of their own.

### Validation rules and custom fields

- A rule is put together from lists: field, comparison, value or another field, joined with "and" or "or". The formula is
  still there for anything more, and rules written before open in the list form when they can be shown that way.
- Rules also run when purchase, sales, invoice and payment documents are saved, with their lines and amounts. A document
  that breaks a "block" rule is not saved at all. **Rules that already exist for these documents start to work: look through
  them after the upgrade.**
- Rules on production reports can use fields of the work order, the operation and the person who reports.
- Deleting a rule takes effect at once.
- Custom fields of these documents, and of their lines, are shown in the form and in the list, and are saved. Fields the
  form settings make required or read-only for a role are respected there too.
- Objects, fields and actions in default-value tables, escalation rules and validation rules are drop-downs that follow
  the chosen object.

### Fixed

- Tool life: with the AI wear estimate switched on, a tool past its piece limit could stay at "OK" or "warning". The piece
  count now always counts: a warning at 90 %, a change at the limit, whatever the estimate says.

Tests: `schedule_machines_check`, `docs_rules_check` and `tool_life_check` (new, in CI, all three also on PostgreSQL).

## 2.0.8 (2026-12-29)

Less typing and a tidier audit trail: about 120 more fields are drop-downs, menu items can be marked as favourites, and
old log entries can be archived after a period you set. **No migration and no new packages: a 2.0.7 database can be used
as it is.**

### Fields

- 119 more text fields are drop-downs with a list behind them: the objects of validation rules, default values, list
  views and integration jobs, station groups, material types of count plans, source documents of warehouse tasks, reasons,
  scopes, purposes and more. Most of them are open lists: common values, what was entered before and what you added in
  Dictionaries, and a new value can still be typed. Data, imports and the API do not change.
- Fields that store a key show its name in lists and details: object names, option names, names of approval flows.
- Batches on receipts, opening stock and samples list the batches of the chosen material; a new batch is still typed.
- Five more linked drop-downs: the bins of a transfer line follow the warehouses in the document header; the line-side
  warehouse of a material list offers only line-side warehouses; the target warehouse of a stock transaction is in the same
  inventory organisation; a receiving task offers the materials and the source documents that belong to it.

### Audit trail (operation log)

- New filter by module; the object list shows only the objects of that module. Rows show the code or name of the record,
  also for records that have been deleted, and actions carry the name of their button.
- **Retention.** By default the log is kept for good, as before. With a period (30 days or more), entries older than that
  are written to `data/audit_archive` once a day and then removed. The cleanup is an entry of its own, and "Verify hash
  chain" still works, starting at the first entry left. Entries removed in any other way are still reported.
  It needs the new permission `system.audit.retention`.

### Menu, roles, copying

- Favourites: click the star next to a menu item, and it is listed at the top of the menu. Favourites belong to the
  account, so they are there on any computer.
- Resetting a built-in role to its default permissions asks first, and only the `admin` account can do it. If there is no
  active account with that name, every administrator can.
- "Copy" in the right-click menu copies the selected text, or the name of the record, and nothing else. Before, it added
  field names and the page address, which got in the way when pasting into a search box or a spreadsheet.

Tests: `object_picks_check` and `operation_log_check` (new, in CI, both also on PostgreSQL).

## 2.0.7 (2026-12-27)

Who changed what: every record shows who created it and who changed it last, and its change history lists the old and
new values. Operations of a released work order can be edited, added and removed, and dispatching follows one rule on
every page. **This version has one migration (v5000): back up the database before you upgrade.** No new packages.

### Who changed what

- Every business table has two new columns, `created_by` and `updated_by`. The details of a record show who created it
  and when, and who changed it last and when. Entry on screen, import, copy, API keys and agents are all recorded;
  background jobs are shown as "system", and values sent by a client are ignored.
- The migration fills existing records from the audit log. Records the log knows nothing about stay empty.
- New "History" button in the details: every change of the record and of its lines, deleted lines included, with
  who, when, the field, the old and the new value. It needs the read permission of the record; masked, hidden and
  secret fields stay masked. API: `GET /api/e/{entity}/{id}/history`.

### Dispatch and work-order operations

- One rule on every page, in batch dispatch, dispatch by plan and in the API: an operation that was sent or accepted has
  to be recalled before it goes to someone else, a rejected one can be dispatched again, and one that has started is not
  reassigned. When an operation cannot be dispatched, the message gives the reason and names the person who has it.
- New action "Recall dispatch", for operations that were sent or accepted and have not started. It uses the dispatch
  permission. The dispatch board has the same buttons in every row; the less common ones are under "More".
- Operations of a work order that has not started can be edited, added and deleted, and their order changed; the rest is
  scheduled again. Operations added to a draft are kept when the work order is released. Once the work order is in
  production, operations that have not started keep their order and quantity; workstation, machine, mold, shift and
  planned times can still change.
- A new work order offers only semi-finished and finished products.
- Progress of a work order that is reported by hand, by scanning or at a terminal is taken from the good quantity of its
  last operation. Before, it stayed at 0 and the work order was shown as late.
- The search on the dispatch board looks through all tasks. Before, it only saw the first 500.

### BOM

- Line numbers are unique in a BOM, and a component is listed once per operation. Lines with validity periods that
  follow each other are still allowed.
- The lines show the operation they belong to.
- "Copy as new version" asks for the version number and lists the ones that exist; V2.1 is allowed.

### Options and lists

- Dictionaries: any option can be hidden from drop-downs, built-in ones too. Records that use a hidden option still show
  its name.
- Larger sort arrows; status columns are wide enough for their texts.

### Fixed

- Planning counted the hours of overlapping shifts twice, so a machine could have more than 24 hours a day. The hours
  that shifts share now count once; rough-cut capacity and MRP change accordingly.
- Numbering rules chosen for batches and serial numbers were not applied; the default rule was used. The choice is a
  drop-down of the active rules now.
- PostgreSQL: list filters on columns that are not form fields (`f_id`, `f_created_at`) failed. Because of this, the linked
  drop-downs of 2.0.6 did not empty a field that no longer fits its parent. SQLite was not affected.

Tests: `record_stamps_check`, `dispatch_ops_check` and `shift_capacity_check` (new, in CI; the first two also on
PostgreSQL).

## 2.0.6 (2026-12-26)

Linked fields: when a form has a parent and a child field, the child's drop-down lists only what belongs to the chosen
parent. Batches follow the material, vouchers always balance, and the check of numbers in AI answers reads them the way
people write them. No migration and no new packages; the API, imports and stored data are unchanged.

### Linked drop-downs

- Plant > workshop > line / work centre > equipment / workstation / team; inventory organisation > warehouse >
  storage area > bin; product > route > operation; operation > workstation. This works on every form that has both
  fields: storage, picking, putaway, moves, counts, freezes, receipts and issues, scrap, equipment, teams, calendars,
  work orders, operation parameters and others.
- The nearest chosen parent filters the list (a bin follows its storage area, otherwise its warehouse). Where a form
  has two of a kind, the pairs follow the names (from / to, suggested / actual). A target warehouse is not limited to
  the document's own inventory organisation.
- Nothing linked to the chosen parent yet: the drop-down offers all records, so the field can still be filled.
- Changing a parent empties the fields under it that no longer fit; the others stay.
- Document pages (sales, purchasing, warehouse) use the same lists; a line without its own warehouse follows the
  header.

### Batches

- Batch fields of issues, moves, transfers, counts, adjustments, freezes, picks, returns, scrap, quality records and
  reservations offer the batches of the chosen material in stock, with the quantity, and only those in the chosen
  warehouse or bin when there is one. A batch can still be typed. Receipts keep typing new batches.

### Pick tasks, SLA and alert rules

- New pick task: choose the source document type, then the source document; its number and customer are filled in and
  can be changed.
- SLA rules: the object is a drop-down, and the timed statuses offer the status values of that object.
- Alert rules: dataset, measure and grouping field are drop-downs of the report datasets and their fields.

### Fixed

- Vouchers always balance. A cent lost to rounding when an amount was split over several lines goes to the last credit
  line; vouchers made earlier and not exported yet are corrected when that period is generated again. A voucher that
  does not balance cannot be exported: the message names it.
- AI answers: "143,433.50" was read as two numbers, 143 and 433.50, so correct answers were marked as having no source.
  Amounts in 万 and 亿, and sums, differences and percentages worked out from the figures in the answer, are recognised
  as well. A number without a source is still marked.

Tests: `fb411_check`, `fix206_check`, `fix212_check` and `fix214_check` (new, in CI).

## 2.0.5 (2026-12-24)

Kingdee Cloud (金蝶云星空): the connector was checked against a real 9.2 on-premises account set and rewritten where the
real system refused the documents. No migration and no new packages; existing connector settings keep working.

### Kingdee Cloud connector

- Before, production receipts, deliveries and purchase receipts were only tested against a mock, and the real system
  refused them. All documents now follow the real field order and links.
- Pulled from the ERP: materials, customers, suppliers, BOM versions, sales orders, purchase orders and, new, released
  production orders (they become work orders). Orders closed or cancelled in the ERP end in the MES as well.
- Written back, each linked to its order in the ERP: production receipts, material issues, returns and supplementary
  issues, purchase receipts, deliveries, sales returns and returns to suppliers. Three steps: save, submit, audit; the
  last one can be left to the ERP users (`auto_audit`: true, "submit" or false).
- No second document after a lost reply or a retry: every document has a fixed number and is looked up first.
- A connection that is down does not use up attempts, and one refused document no longer blocks the ones behind it.
- Stock differences are only listed. Posting them is a separate step that waits until all documents have been sent.
- If none of the open documents exist in the ERP, the account set is taken to be a different one and nothing is
  cancelled in the MES.

### Settings page (ERP integration > Kingdee / Yonyou)

- The Kingdee settings are form fields: account set, user, organisation, go-live date, minutes between pulls, what to
  pull and what to write back. The full JSON is still there.
- Go-live check: login, organisation, warehouses, materials, units, batch control, orders already under way and the
  rights for each document, with what is missing in plain words. It writes nothing to the ERP.
- Compare stock: materials whose quantity differs between the MES and the ERP.
- A failed delivery can be marked as handled when the document was entered in the ERP by hand; it is not sent again.
- The last pull shows its result and, if it failed, the reason.

Not checked on a real system: the public cloud edition, login with an app secret, settlement between organisations,
serial numbers, bins, outsourcing and customised account sets. Yonyou U8 and YonSuite were still only tested against a
mock. Run the go-live check and one complete flow on a test account set first.

### Start page after an upgrade

- The browser asks for a new version of the start page every time. Before, it could keep the old page after an upgrade
  and look for script files that no longer exist.

Tests: `kingdee_check` (new, in CI); the Kingdee mock follows the behaviour of the real system.

## 2.0.4 (2026-12-23)

Forms, second part: fields that mean the same thing now use the same kind of drop-down on every page. No migration and
no new packages; stored values, import and the API are unchanged. A 2.0.3 database starts as it is.

### Drop-down lists

- Owners, persons in charge, keepers and handlers (24 owner fields such as audit findings, containment, engineering
  changes, gauges, hazards, FMEA, 8D, risks and quality objectives, plus task assignees and stock transaction handlers)
  pick a person. Control plan, FMEA and audit teams pick several people.
- Departments, customers and suppliers pick from the organisation, customer and supplier lists, with the code beside
  the name; the search finds both. The name is stored as before, and a party without a master record can be typed.
  The names are listed only for accounts and API keys that may read those records.
- Periods offer the recent months, or months, quarters, halves and years where all of them make sense.
- Message channels of alert rules, message templates and purchase report subscriptions pick the in-app message or a
  channel that is set up. Lists and details show the channel name and the employee name instead of the code.
- Roles, job posts and operations are drop-downs in more places: alert persons, contacts, planning exceptions, supplier
  scoring, inspection frequency, training, box, gauge and tool types.
- Open lists (pick a value or type a new one) for about 90 more fields: 19 kinds of reasons, places and areas,
  measuring units, carriers, standards, inspection methods, contact posts, asset categories, contingency scenarios and
  others. Places offer the names of workshops and lines or the bin codes, units the units of measure, carriers the
  carrier list.
- The complaint form and the gauge form use the same drop-downs.

### Notices

- A quality notice addressed to a person's name reaches that person's account. Before, a name that was not a role or an
  account name got a notice nobody saw.

Text typed before stays as it is, is shown and saved as before, and is offered next time.

Tests: `fb410_check` (new, in CI).

## 2.0.3 (2026-12-21)

Forms: text fields whose hint named the usual values become drop-downs, reporters and report times fill themselves in
on new records, and date parameters of actions get a date picker. No migration and no new packages; stored values,
import and the API are unchanged. A 2.0.2 database starts as it is.

### Drop-down lists

- Fields whose hint listed the usual values offer them in a drop-down: severity method and rule, device template
  category and station group, route step and workstation group, job grade, receipt / issue type category, label element
  source field, maintenance cycle and normal result, inspection frequency and default judgement rule, payment stage,
  cost of quality item, equipment BOM part type, defect effect scope and PPE (several).
- These are open lists: pick a value or type a new one. The list holds a few built-in values, the values added under
  Dictionaries and the values already used in the field; station groups also offer the workstation codes and groups.
  Text typed before stays as it is and is offered next time.
- Inspection group scope picks inspection types (several), the stocktake plan ABC range picks the material ABC classes,
  and the purchase change item is an option list of the fields it changes.
- Reporter, requester, applicant, recorder and author fields pick a person: employees who have not left and accounts,
  stored by name as before. This covers fault reports, repair orders, spare part and material requests, purchase
  requisitions, first article requests, Andon, work order changes, work permits, bypass requests, scrap, warehouse
  requests, urgent orders, schedule proposals, planned downtime, drills, lessons learned, management reviews, document
  revisions, parameter packs, mould moves, process transfers, and spare part and tooling transactions.
- Dictionaries lists the open lists; values added there join the drop-down.

### Filled in for you

- New fault reports, repair orders, material requests, first article requests, Andon calls, work order changes and
  handover items start with the current user as reporter / applicant and the current time. The other reporter fields
  above start with the current user too.
- Application dates of outsourcing changes and deductions, supplier onboarding, payment requests, transfer requests, lab
  tests and compliance declarations start at today.
- All of them can be changed. Imports and the API are unchanged.

### Action dialogs

- Date parameters of actions are date pickers: capitalisation date, training renewals, outsourcing effective, invoice
  and promised dates, supplier audit arrangement, payment date, purchase and sales promised dates, proof of delivery
  sign-off, cycle count start and manufacturing date. Capitalisation, training, invoice, payment and sign-off dates
  start at today.
- Action dialogs also show switches and drop-downs for their parameters.

Tests: `fb409_check` (new, in CI).

## 2.0.2 (2026-12-19)

Fixes for stock, production and quality checks, for settings that were stored but did not work, and a few smaller
improvements. Migrations v0889 (item counts of inspection templates) and v0891 (base quantity of BOM lines). No new
packages. A 2.0.1 database is upgraded at startup.

### Stock and production

- Reservations, capable-to-promise, due-date warnings, the AI shortage watch, the home low-stock alert and the warehouse
  overview count usable stock only. Stock waiting for inspection, defective, frozen, on quality hold or in transit was
  counted as available, so shortages were missed.
- Production receipt under "passed final inspection before receipt": the passed final inspections must cover the
  quantity received, and an open nonconformance on the work order blocks the receipt. Before, one old passed
  inspection released every later receipt, and receipts posted from a receiving task were not checked.
- Changing or deleting a production report updates the operation totals and the nonconformance the report registered,
  with an audit entry. Before, only the report changed.
- BOM lines have their own base quantity (default 1): usage = quantity / line base / header base. Copy, compare and
  EBOM to MBOM follow it. Usage and base show every decimal they have.
- Scheduling: shifts switched off for scheduling are no longer planned when the calendar names them.
- Shift plans accept full-width commas and enumeration commas in the shift order. An unknown shift code is refused on
  save; before, the plan silently used all shifts.

### Purchasing and quality

- Supplier quality score: items without data no longer count as full marks. Without incoming deliveries in the period
  the score and grade stay empty ("insufficient data") and the supplier is not ranked.
- Sourcing comparison: quality, service and lead time without data are not scored (they defaulted to 80 or 100); the
  total uses the scored items and the remark says which were left out.

### Settings, notifications and integration

- Roles typed with a full-width comma or an enumeration comma work. Before, such a user lost all roles.
- Andon routing follows the andon types and channels set on an alert person.
- Connector operations: the idempotency key is used; a key that was already submitted successfully is skipped and the
  request carries an Idempotency-Key header. A request body template that is not valid JSON is refused instead of
  sending an empty body.
- IoT commands: a reply that arrives after the timeout leaves the command "timed out" and is kept as a late reply.

### Pages

- Employee: job post and skills are picked from job posts and operations; trade and skill level are option lists that
  can be extended under Dictionaries. Text entered before is kept.
- Number fields show their hint on hover.
- The command centre display (`/screen`) has its own dark mode switch (key D, `?dark=1`). It follows the main pages
  until it is switched there; high contrast wins over dark. The plant map and the Andon lamp are dark in dark mode too.
- Industry templates: the preview and the application record show the same totals, with system parameters counted
  separately. The kit menu "template data" counts records that still exist (inspection templates as templates, not
  import rows). Imported inspection templates get their item count; migration v0889 repairs existing databases.
- Copying a record starts task and check lines (handover open items, review actions, onboarding checklists and the
  like) at their default status again. History lines, label pool numbers and workstation bindings are not copied.

Tests: `fix202_check` (new, in CI); additions to `bp_check`, `bom_sync_check`, `copy_lines_check`, `cov_mes_check`,
`cov_purchase_check`, `cov_qms_check`, `cov_sales_check`, `cov_wms_check`, `iot_platform_check`, `nav_scheme_check` and
`pick_fields_check`.

## 2.0.1 (2026-12-17)

The operations base grows from a production core to the whole plant: full warehouse, purchasing, sales, planning,
outsourcing, asset, quality-system, product-development and IoT modules, plus the administration and integration tools
around them. 26 migrations, one new Python package. A 1.4.0 or 1.5.x database is upgraded at startup.

Not part of this edition: the die-casting, automotive and electronics industry packs, AI customization (plan mode and
the studio) and the mobile app.

### Plant and master data

- Customers, suppliers, manufacturers, countries, currencies, units, calendars, shift patterns, work centers, equipment
  and tooling structures, box and rack types, with review, publishing and version data on the master records.
- Governance: tasks and exceptions, duplicate search and merging, completeness rates, quality rules. Distribution to
  other systems with subscriptions, code mapping and reconciliation.
- Output and raw-material labels: label elements, numbering rules, customer and product labels, label pool, license
  plates. Pre-production readiness checks for work orders.
- Process engine for scan stations (`/ps`): processes of scan steps with checks and actions, bound to operations. The
  steps are edited as structured data; there is no visual designer in this edition.

### Warehouse

- Receiving tasks, put-away, transfers and transfer requests, moves, cycle and spot counts with recounts and
  adjustments, material issues and returns, miscellaneous receipts and issues, scrap.
- Waves and picking, replenishment rules, freezes, status and attribute changes, assembly and disassembly.
- Lot ledger, expiry, serial numbers in stock; age, turnover, ABC, slow-moving, in-transit and safety-stock reports.
- Interface to a robot control system (tasks, callbacks, device alarms) with a built-in simulation.
- Production receipts are proposed from the completed quantity. Pieces that an automated store has already booked in
  are left out, and a receipt that would book them a second time is refused.

### Quality

- Sampling plans with switching rules, skip-lot rules, inspection types, methods and frequencies.
- Concessions, containment, quality objectives, cost of poor quality, system, process and product audits, management
  review, contingency plans, risk register, product safety, recalls.
- Laboratory tests and scope, retained samples, warranty claims, satisfaction surveys, customer scores, training plans
  and evaluations.

### Production

- Dispatching and production commands, parameter packs and electronic work instructions with read confirmation, loading
  checks for materials, error-proofing devices, line-side material, transfers between operations, lot genealogy, shift
  handover, roster, piece rates, terminals and sign-in policies.
- Boards for production, team, performance, downtime, inventory, quality and SPC.

### Assets and equipment

- Spot checks, patrols and preventive maintenance with their own work pages and records, rectifications, fault reports,
  tooling life and movements, spare part requests.
- Fixed assets (acceptance, transfer, disposal, depreciation ledger), work safety (permits, lock-out/tag-out, special
  equipment, hazards, incidents).
- Equipment health: health index, degradation analysis, risk, predictions, maintenance suggestions and cases.
- IoT: thing models, devices, commands with permissions and receipts, firmware updates, linkage rules, video channels,
  SCADA pages, connection to external IoT platforms.

### Planning, sales, purchasing, outsourcing, product development

- Forecasts, master schedule, capacity load, capable-to-promise, what-if simulation, supply and demand balance, plan
  exceptions.
- Customer profiles, credit rules, inquiries, price rules, contracts, order changes, stock reservations, proof of
  delivery, dunning.
- Supplier onboarding, certificates, freezes, requests for quotation and comparison, price lists, contracts, order
  changes, shipping notices, expediting, evaluation, payment requests.
- Outsourcing with its own BOM, material issue and stock at the supplier, progress, receipts, losses, deductions and
  settlement.
- Engineering BOM, variants, special characteristics, mold requests and trials, substances, declarations, regulations
  and certificates, project stages and tasks.

### Platform

- **"By system" menu, now the default.** The pages are grouped into systems (warehouse, quality, execution, assets, ...)
  with a switcher in the top bar. It is shown while `MOM_NAV_SCHEME` is unset and no administrator has chosen a scheme, so
  databases upgraded from 1.x open with it too. The "by domain" menu of 1.x is still there: switch under Platform &
  Administration → Interface → Menu Scheme or set `MOM_NAV_SCHEME=domain`.
- Document flow: create documents from others (pull and push), quantity control, write-back, automatic closing.
- Rules, formulas, validation rules, lifecycles, service-level rules, alert rules, delegation, electronic signatures.
- Numbering rules, dictionaries, print templates, list views, feature flags, announcements, app switches.
- Open platform: applications with keys and scopes, event subscriptions, API monitor. Integration: connectors, jobs,
  mappings, message flows, certificates.
- `Idempotency-Key` header for requests that book quantities (stock and spare part transactions, issues by BOM,
  receiving, put-away, transfers, posting of warehouse documents, ...): a retry with the same key returns the first
  result and books nothing. The web interface sends the key by itself; `idem` in `/api/meta` lists the requests.
- Single sign-on (OIDC), masking rules, role conflicts, sessions and terminals, consent records, retention rules,
  health and job monitor.
- Presentation mode: a narrated walk through the menus (narration in Chinese only).
- The interface is also available in Vietnamese and Traditional Chinese; `MOM_DEMO_LANG=vi` creates Vietnamese demo data.
- Optional document search service (`rag/`) for the AI assistant. It needs its own models and a vector database and is
  off until you set it up, see [docs/ai.md](docs/ai.md).

### Security

- The credential protection of 1.5.1 covers the new modules: connectors, message channels, single sign-on, certificates,
  IoT platforms, webhook addresses, subscriptions and share links. Passwords and tokens can be replaced but not read;
  addresses are shown only to people who may edit the record, and never to the AI. Message traces, events sent to other
  systems and exported files follow the same rules.
- Scan steps of the process engine can't read or write users, roles, settings, open platform and configuration records.
- Opening an account for an employee outside demo mode creates a random password, shown once.

### Fixes

- When the connection drops and the request is sent again, a stock transaction, an issue by BOM or a spare part issue is
  booked once (see `Idempotency-Key`).
- Closing a nonconformance registered by a production report now corrects the quantities: pieces that passed the
  re-inspection after rework or were accepted count as good in that operation again, so the next operation can report
  them; scrapped pieces are added to the scrap of the work order. Every correction is in the audit log.
  Nonconformances closed before the upgrade are not changed.
- The account name is accepted in upper or lower case when signing in. Opening an account from an employee keeps the case
  of the employee code.
- The totals on the OEE page leave out counters of machines without an OEE (buffers, PLCs).
- The time-series roll-up releases its database lock only when it took it. On PostgreSQL the log showed "you don't own a
  lock" when two roll-ups met.
- Lookups of "the" warehouse of a type take the oldest one instead of any; on PostgreSQL the choice could change.
- Shop-floor display (`/screen`): the fourth row of the work order plan no longer runs into the Andon strip, operations
  that have not started are visible again, the hints on the metric cards use the free width, and a long station name in
  the open nonconformance list is cut short instead of running into the next row.

### Upgrade notes

- Back up first. The migrations run at startup and add tables and columns; no table, column or row is removed. Going
  back to 1.5.2 means restoring the backup.
- New package: `opencc-python-reimplemented` (Traditional Chinese). Run `pip install -r requirements.txt`; the Docker
  image has it.
- Built-in roles get the permissions for the new modules. Your own roles are not changed: give them access under
  System → Roles & Permissions.

## 1.5.2 (2026-12-16)

Fixes data collection that stopped silently. Please upgrade if you collect data over MQTT. No migration, no new packages.

- MQTT and Sparkplug data sources: after a network drop or a gateway restart of a few seconds, the status still said
  "Connected" but no data arrived until SmartMOM was restarted. All versions up to 1.5.1 are affected. The collector now
  connects and subscribes again by itself.
- A subscription the broker refuses (no permission for the topic) is shown as an error instead of "Connected".
- OPC UA data sources in polling mode reconnect after the server was away. Subscription mode was not affected.
- The log no longer contains the password of an MQTT broker address.
- Save is locked while its request runs. A double click on Save created a new record twice.
- Test: `mqtt_reconnect_check` (in CI).

## 1.5.1 (2026-12-15)

Security release. 1.5.0 and earlier let a signed-in user read stored credentials they should not see. Please upgrade.
No migration, no new packages.

### What was exposed

All of this needed a valid sign-in or API key; nothing could be read without one.

- Every role could read the address and options of the data sources, including a password in the address, and the
  values of the system parameters, including `vf_token` and the password in `erp_staging_url`: in lists, records, CSV
  export and the connectivity overview. The AI assistant and MCP tools returned the data source fields as well.
- The generic list accepted filters and sorting on the password hash, so any signed-in user could work out the hash of
  another account step by step.
- When an administrator reset a password, the audit log kept the new password in plain text.

### What changed

- Passwords and tokens in system parameters are shown as `******` to everyone. Data source options, and the password
  inside a data source address, are shown only to people who may change data sources. Host and port stay visible.
- Saving a form with `******` in it keeps the stored value. If you change an address whose password is hidden, type the
  password again; an address that still contains `******` is refused.
- Fields you cannot read can no longer be used to filter, sort or search.
- Whatever goes to an AI model (assistant, agents, MCP tools, read-only SQL, drafts) has these fields masked for every
  user, administrators included.
- The audit log no longer stores passwords. Entries written by earlier versions still hold them in the database,
  because audit entries cannot be changed, but the audit page and its export hide them.
- The CSV export on the audit log page works again; the button did nothing.
- The password reset dialog suggests the demo password `honey123` only in demo mode.
- Test: `secret_fields_check` (in CI, SQLite and PostgreSQL).

### After upgrading

- Change the passwords that an administrator has reset, and ask users who share a password between accounts to change it.
- Change the passwords used in data source addresses and in the ERP staging database address, and the SimFactory
  token, if people who should not know them have had an account.
- Database backups made with earlier versions contain the same plain-text audit entries. Keep them protected.

## 1.5.0 (2026-12-15)

The AI assistant reads attached files, drafts changes to any record and remembers what a conversation worked on. Pick
lists, copying with detail lines and clearer save errors in the forms. One migration (`v0835_assistant`), two new
Python packages.

### AI assistant

- Attachments: add Excel, CSV, Word, PDF, text or image files to a conversation (paper clip; 15 MB per file, 20 files
  per conversation). Tables are read as they come: title rows, merged and two-row headers,
  totals rows, notes below the table. `.xls` files need the `xlrd` package, which is not installed by default.
- Import from an attachment: the assistant maps the columns to the fields of the target record type, checks every row
  (missing references, wrong types, duplicates, existing records) and shows a draft with the counts. The rows are
  written in one transaction after you approve.
- Drafts for any record type: create, change, run an action, or a batch of up to 50 of these. The draft shows the
  values before and after; approving runs it with your permissions, through the same checks as the pages (required
  fields, data scope, approval flows), and writes the audit log. Before, the assistant could only draft a fixed set of
  operations.
- Follow-up questions know what the conversation has touched: "set the customers just imported to cash" changes exactly
  those records. Longer tasks show their steps, and the outcome of an approved draft is fed back to the assistant.
- "Where is ..." questions are answered from the menu with links to the pages, and "what does the foundry template add"
  from the industry template itself. Neither calls the model, and the first works with the AI master switch off.
- The assistant gets a short table catalogue and looks up fields when it needs them, instead of the full database
  schema in every request. This cuts the tokens per question.
- In demo mode a question without a recording is answered "not recorded", with the recorded questions as suggestions.
  Before, it got an unrelated KPI line.
- Deleting a conversation deletes its attachments.
- Tests: `nav_search_check`, `assistant_nav_check`, `assistant_ops_check`, `assistant_files_check` and
  `assistant_chat_check` (in CI, with a fake model), `assistant_ui.js` (browser).

### Forms

- Units, currencies and user roles are picked from a list instead of typed. The stored value is the same code as before,
  and values that are not in the list are kept. Units come from Units of Measure, currencies from ISO 4217. The English
  interface offers the built-in count units as pcs, sets, units, boxes and pallets. Lists and details show role names
  instead of role codes.
- Copy button in the record drawer: opens a new record with the same values and copies its detail lines when you save
  (inspection items, route steps, order lines with their delivery schedule, control plan rows and so on). Codes,
  status, quantities already shipped and the link to a generated work order are not copied. If a line can't be copied,
  nothing is saved. API: `POST /api/e/<entity>?copy_from=<id>`.
- Detail lines can be deleted in the drawer. Lines that other records refer to are refused, as before.
- Save errors name the field and, on PostgreSQL, the value ("Duplicate Code: T-001"). Before, every database
  constraint was reported as a duplicate code.
- Tests: `pick_fields_check`, `copy_lines_check` and `save_errors_check` (in CI).

### PostgreSQL

- Rows imported with their ids by a database tool leave the id sequence behind, and the next records could not be saved.
  Sequences are now moved past the highest id at startup (never back), and a save that still hits this is retried once.

### Upgrade notes

- Migration `v0835_assistant` adds the table `assistant_file` and one column to `assistant_thread`. It runs at startup.
- New packages for PDF attachments: `pypdfium2` and `pdfplumber`. Run `pip install -r requirements.txt`; the Docker image
  has them. Without them, everything except PDF attachments works.
- Attachments are stored under `assistant_files/` in the data directory. The built-in backup includes them.

## 1.4.0 (2026-12-13)

Outsourcing columns in the route import, menu entries for units of measure, and two layout fixes. No migration.

### Data import

- Route import reads three more columns per step: outsourced (yes / no), outsourcing supplier and outsourcing lead
  time in days. Outsourced steps no longer have to be edited one by one after the import; releasing a work order on
  such a route creates the draft subcontracting order, as for steps marked by hand. The import template has the new
  columns, and the Chinese headers 是否委外 and 委外周期 are recognised as well. The columns are optional, so older
  route files import as before.
- Test: two new checks in `tests/impl_check.py` (in CI).

### Menus and navigation

- Units of measure (`/e/uom`) and unit conversions (`/e/uom_conv`) have menu entries, in the Factory Model &
  Connectivity group after Material. The pages existed but could only be opened by typing their address.
- Menu search results show the full menu name; long names wrap instead of being cut off. The group name beside it is
  shortened when space is tight, and hovering a result shows the whole path.

### Industry templates page

- The KPI and application history tables no longer push the page sideways: long KPI descriptions wrap, and a table
  that is still too wide scrolls inside its card.

## 1.3.0 (2026-12-10)

Dark mode, a stock posting fix, tidier generic pages, and API docs that work offline. No migration.

### Stock transactions

- A stock transaction was posted again each time its row was saved after it was created (from the generic page or
  `PUT /api/e/stock_txn/<id>`) when the interface language was English (the default) or when the system had
  generated the transaction. The "already posted" check only knew the Chinese marker, so editing a transaction's
  reason five times added its quantity five more times. Transactions now post once, when they are created.
- Generic API: a posted transaction can no longer change its type, material, quantity, warehouse, location or lot,
  and can't be deleted. A stock row can't change its material, warehouse, location, lot or quantity directly, and can
  only be deleted at zero. Both answer 409. Correct stock with a reverse transaction, an adjustment or a cycle count
  (Stock page). If your own scripts edit `stock` or `stock_txn` rows, change them before upgrading.
- If transactions were edited after they were created on an English instance, balances may be wrong; a cycle count
  puts them right.
- Test: `tests/stock_ledger_check.py` (in CI).

### Dark mode

- A switch in the top bar, next to the language menu, turns the whole interface dark and back. The choice is kept in
  the browser; light is the default. Tables, cards, drawers, charts, the AI dock, the command palette and the side
  menu follow it; printouts and label previews stay white. Below 1600 px the switch shows only its icon.

### Generic pages and forms

- Fields hidden for a role in the form configuration were hidden only in the edit form. They are now also left out
  of the list columns, the filters, the detail panel and its child tables, and the CSV export for that role. The
  JSON API still returns them: hiding a field is not a permission.
- Clearing a dropdown, date or reference field and saving kept the old value; the field is now emptied. Emptying a
  required field, including a required custom field, is refused on edit as it already was on create.
- JSON fields (a route step's process parameters, for example) read as `name: value` lines in the detail panel and
  are edited the same way; the form showed `[object Object]` before. Nested data is still edited as JSON.
- Reference pickers show the dropdown arrow like the other selects.
- Sales and purchase order panel: the related-document tabs show status names instead of codes (`draft`).

### Data sources

- A failed connection (data sources, OPC UA browsing) showed the raw exception, e.g. `[WinError 1225] ...`. It now
  says what probably went wrong (refused, timed out, unknown host, query failed) and what to check; the raw error is
  under "Details".

### AI toolbar

- The toolbar over a hovered table row sat at the row's right end and covered the last columns. It now sits above
  the row (below it near the top bar), next to the pointer. It has a close button, and the user menu switches it off
  and on.

### Works offline

- `/api/docs` loaded Swagger UI from a public CDN, so the page was blank without internet. Swagger UI 5.17.14
  (Apache-2.0) is now bundled and served by the app, and the page no longer sends the API description to
  validator.swagger.io. New check `tests/offline_assets_check.py` (in CI): no scripts, style sheets or fonts from a
  public CDN in the shipped code.

### Smaller fixes

- On-screen hints no longer point to `docs/dev/...` files that are not in this repository (ERP connector note,
  voucher export, label-template import).

## 1.2.0 (2026-12-08)

Works with the runs and resets of SimFactory 5.3, two calculation fixes, and the `honeymom` alias is gone. No migration.

### SimFactory runs and resets

- SimFactory 5.3 starts a new run when a plant is reset or put "Back to now" and sends a `sim_reset` event first (run
  number, reason, previous simulation time). The data clock now follows it at once, also backwards; before, it waited
  for 30 earlier timestamps. Equipment states and alarms still open from the previous run are closed at the previous
  run's last time, and the per-equipment counters start over. A message of a newer run whose `sim_reset` was missed
  (SmartMOM was down) is handled the same way.
- A jump back of the data time no longer gives a state or alarm row an end before its start, and a serial seen again
  after a jump back archives the old part, as a repeated serial later in time already did.
- Part and event messages use `ts` when they have it (the time chosen in SimFactory's protocol settings: simulation or
  wall-clock time) and fall back to `t`.
- Test: `tests/sim_reset_check.py`.

### Fixes

- Data replayed from the collector's disk spool after a database outage goes into history (states, alarms) but no
  longer fires agent triggers (repair order drafts, andon) as if it had just happened. Test:
  `tests/ingest_replay_check.py`.
- OEE: without an ideal cycle time the performance rate was replaced by the running time, and without output the
  quality rate was 100 %, which inflated OEE. A factor without data is now empty, OEE is empty with a `reason`, and
  the OEE page, monitor, big screen, workbench and the assistant show "—" with the reason; averages only use machines
  with a complete OEE.

### Removed

- The `honeymom` alias package (deprecated in 1.0.0, removal announced in 1.1.0): use `import smartmom` and
  `python -m smartmom`. The old environment variable names (`HONEYMOM_*`, `HONEYMES_*`, `HM_*`) still work, and the
  replay format name `honeymom-replay/1` stays.

## 1.1.1 (2026-12-04)

Two security fixes and a calmer workbench. One migration (`v0883`, runs at start-up).

### Security

- Agent HTTP node: the URL can come from variables, i.e. from model output, and was only checked for an http(s)
  prefix, so an agent could make the server call its own API, cloud metadata (169.254.169.254) or devices on the
  plant network. Loopback, link-local, multicast, reserved and unspecified addresses are now refused; private-network
  addresses too, unless an administrator allows the host or network in the system parameter `agent_http_allow`
  (comma-separated host names or networks, e.g. `erp.local, 10.0.8.0/24`). Redirects are checked the same way. If
  your agents call internal services, add them to `agent_http_allow` after upgrading.
- Report exports: a scheduled report was generated once with the owner's rights and sent to every recipient, so a
  recipient with a narrower data scope got the owner's data; and anyone who could see a report could download another
  user's export by its id. Recipients (to_users plus the active users of to_roles) are now grouped by roles and data
  scope, each group gets its own export generated with one member's rights, and only that group can download it; a
  manual export is for the person who made it. Older exports: the person who made them and the report owner.
  `report_export.audience` (migration `v0883`).

### Calmer workbench and navigation

- Flatter cards without glass effects and gradients; the KPI row comes first on the workbench.
- Phones: the top bar no longer overflows (the language switch moved into the user menu), the page title no longer
  wraps one character per line, and the navigation drawer has `aria-expanded` / `aria-controls` and is inert while
  closed.
- Plain AI entry points, and design tokens instead of hard-coded colours.

## 1.1.0 (2026-12-02)

A security fix, sign-in protection, cost control for the AI features and PDF labels without PyMuPDF.

### Security

- The generic entity API (`GET /api/e/<entity>`, `GET /api/e/<entity>/<id>`, CSV export) returned
  `sys_user.password_hash` to every user with read permission on users (the default roles have read access to all
  entities). Password, key, token, PIN and secret hashes are no longer returned to anyone. Upgrade, and if your
  instance was reachable by people you do not fully trust, consider asking users to change their passwords.
- The client address was taken from the first `X-Forwarded-For` entry of any request, so a forged header could get
  past an API key's IP allow-list and put a wrong address into the audit trail. `X-Real-IP` / `X-Forwarded-For` are now
  used only when the request comes from `127.0.0.1` / `::1` or from an address in the new `MOM_TRUSTED_PROXIES`, and
  then the last `X-Forwarded-For` entry (the one the proxy added) is used. If your reverse proxy is not on the same
  machine (or reaches SmartMOM through a published Docker port), set `MOM_TRUSTED_PROXIES`, see
  [docs/deployment.md](docs/deployment.md#reverse-proxy-and-https).

### Sign-in protection

- After 5 failed sign-ins a user name is locked for 15 minutes; a client address is locked after 30 failed sign-ins
  (any user names) in that time. While locked, `POST /api/login` answers 429 without checking the password, the same
  way for existing and unknown user names. A successful sign-in resets the user name's counter.
- `MOM_LOGIN_MAX_FAILS`, `MOM_LOGIN_IP_MAX_FAILS`, `MOM_LOGIN_LOCK_MINUTES`; `0` turns a limit off. Counters are kept in
  memory. See [docs/configuration.md](docs/configuration.md#sign-in).

### AI cost control

- AI features are grouped as on demand (the model is called only when someone clicks or asks), background / scheduled
  (AI watch, automation and agents started by events, schedules or webhooks, the scheduled daily report, scheduled
  skills) and no LLM. With the master switch on, on-demand features are on by default and background features are off;
  System → AI features marks background features as using quota on their own.
- New background switches `daily_auto` (AI commentary of the scheduled daily report) and `skills_schedule` (AI
  conclusions of scheduled skills). Equipment anomaly explanations (`/api/ai/explain`) now follow the `ask` switch
  instead of `watch`.
- Daily limit: calls and tokens per day (default 300 / 400,000). When it is reached, AI calls are refused with a
  message that says so, features fall back to their rule-based versions and administrators get one inbox notice.
  System → AI features shows today's usage by feature and lets administrators change the limit; `GET /api/ai/usage`.
  Usage is stored in the new table `ai_usage` (migration `v0510`).
- "Turn on all on-demand features" replaces "Turn all on", which also switched on the background features.

Upgrading from 1.0.0: AI watch and automation are switched off once if they were on; turn them on again under
System → AI features if you want them. The scheduled daily report and scheduled skills run without AI commentary until
`daily_auto` / `skills_schedule` are turned on.

### No AGPL third-party code

- Label PDFs are written by SmartMOM itself with the standard PDF fonts, as before; the output renders the same.
  `pymupdf` is removed from `requirements.txt`. Images in label PDFs use Pillow.
- New check `tests/license_check.py` (in CI): no GPL / AGPL in the Python dependencies, including transitive ones; LGPL
  only for psycopg and asyncua.

### Other

- Login page: plain description of what the system does; the user name is not pre-filled with `admin` on installs
  without demo accounts.
- New offline checks in CI: `tests/login_guard_check.py`, `tests/ai_cost_check.py`; `foundation_check` checks that
  `/api/e/sys_user` returns no password hash.
- The deprecated `honeymom` alias (package and `python -m honeymom`) is kept in 1.1.0 so that this security update
  does not break existing scripts. It will be removed in 1.2.0; switch to `smartmom`.

## 1.0.0 (2026-11-23)

The first open-source release. The feature set is described in the [README](README.md).

### Renamed: HoneyMOM is now SmartMOM (智能 MOM)

SmartMOM was formerly called **HoneyMOM** (蜂元智能 MOM). The new name says what the product is: a manufacturing
operations management (MOM) system. Only the product name changes. The copyright holder and licensor are the same:
蜂元科技（郑州）有限责任公司 (HoneyMeta Technology (Zhengzhou) Co., Ltd.), dev@honeymeta.com.

- Repository: https://github.com/HoneyMeta/SmartMOM.
- README (en/zh), docs, NOTICE, COMMERCIAL-LICENSE, CLA, CONTRIBUTING, SECURITY, THIRD-PARTY-NOTICES, issue and pull
  request templates, CI job names.
- UI:
  - English: SmartMOM. Chinese: 智能 MOM, and the full title `SmartMOM 智能 MOM` on the login page and in the mobile
    app manifest.
  - This covers the page title, top bar, login page, status bar, command center, daily report, tour, the AI
    assistant's greeting, both web catalogues, the backend catalogue and the Chinese source strings that name the
    product.
  - The AI assistant, data Q&A and agent-node prompts, the MCP server (`smartmom`, title 智能 MOM / SmartMOM), the
    API docs title, the test label and the webhook test message.
- Python package `smartmom`: `python -m smartmom serve`, `python -m smartmom create-admin`, `python -m smartmom mcp`
  and so on.
  - `honeymom` stays as a **deprecated alias for one release**. `python -m honeymom ...`, `import honeymom` and
    `import honeymom.<module>` keep working and use the same module objects as `smartmom` (one copy of the
    application state). `python -m honeymom` prints a note on stderr. The alias will be removed in the next release.
- Environment variable for the stdio MCP key: `MOM_API_KEY`. The older names `HONEYMOM_API_KEY` and `HONEYMES_API_KEY`
  are still read; when several are set, the new name wins.
- Docker:
  - The image is `ghcr.io/honeymeta/smartmom` (local build `smartmom:local`), and the image variable is
    `SMARTMOM_IMAGE` (was `HONEYMOM_IMAGE`).
  - The Compose project is `smartmom`, and the default PostgreSQL user, password and database in
    `docker-compose.yml` are `smartmom`.
- Webhook `User-Agent`: `SmartMOM-Webhook/5.0`. Agent export files: `"format": "smartmom-agent"` (import does not
  check the format name, so older exports still import).
- The sister product HoneyFactory is now **SimFactory** (智能仿真工厂, https://github.com/HoneyMeta/SimFactory). Texts
  that name it were updated, including the delivery package README in `smartmom/fixtures/delivery/`.

### Kept unchanged for compatibility

These identifiers keep their names on purpose. Existing installations, scripts, clients and integrations need no
change.

| Kept | Why |
|---|---|
| Environment variables `MOM_*`, and the older `HM_*` / `MES_*` names they replaced | existing services and scripts |
| Data directory `data/`, SQLite file `mes.db`, uploads and backup archive names (`mes-<date>-*.zip`) | an upgraded server finds its data and backups |
| Database schema, table names, migration ids, system parameter and setting keys | existing databases need no migration for the rename |
| PostgreSQL advisory-lock names `honeymes.migrate`, `honeymes.audit.seal`, `honeymes.ts.rollup` | an old and a new server process on the same database still exclude each other |
| Browser storage keys `hm_lang` and the other `hm_*` keys; CSS classes and tokens `hm-*`, `--hm-*` | users keep their settings; internal identifiers |
| Webhook headers `X-HM-Event`, `X-HM-Delivery`, `X-HM-Timestamp`, `X-HM-Signature`; API key prefix `hmk_` | receivers verify these; keys already issued keep working |
| Replay recording format id `honeymom-replay/1` | the shipped recordings and recordings users made carry it |
| Delivery package format name `蜂元交付包 点表格式 v1` | the name SimFactory writes into its packages |
| Backend catalogue ids `蜂元 MES`, `蜂元智能 MES`, `蜂元智能 MOM`, the `测试打印` and `Webhook 测试` variants and the old agent-node prompts | existing databases store these texts (label templates, agent definitions, logs); they stay translatable |
| Demo data source endpoints (`mqtt://127.0.0.1:1883`, `opc.tcp://127.0.0.1:4840/vfactory/`, `127.0.0.1:5020`) and the MQTT topics `vfactory/<plant>/...` | SimFactory protocol identifiers |
| Demo password `honey123`, company name 蜂元科技 / HoneyMeta | not product names |

Upgrading an existing installation:

- Bare metal: change `python -m honeymom serve` to `python -m smartmom serve` in services, scheduled tasks and
  scripts, and `-m honeymom mcp` to `-m smartmom mcp` in MCP client configurations. The old commands keep working in
  this release.
- Docker: the volumes of a pre-release Compose run live under the old project name (`honeymom_mom-data`,
  `honeymom_pg-data`), and that database was created with user, password and database `honeymom`. To keep using them,
  run `docker compose -p honeymom ...` with `POSTGRES_USER=honeymom`, `POSTGRES_PASSWORD=<old password>` and
  `POSTGRES_DB=honeymom` in `.env`.

### New: run SmartMOM against the live plant simulator

- `docker compose --profile factory up` adds a `simfactory` container. It runs `ghcr.io/honeymeta/simfactory:latest`
  with `VF_DEMO=1`, so the same demo plant (foundry-housing) runs live, and its web UI is on port 8800
  (`SIMFACTORY_PORT`).
  - The replayer then relays the demo ports (MQTT 1883, OPC UA 4840, Modbus TCP 5020, web 8800) to SimFactory instead
    of playing back the recording. SmartMOM's demo data sources need no change.
  - Requires Docker Compose 2.20 or later.
- `docker/compose.factory-build.yml` builds SimFactory from a sibling checkout (`SIMFACTORY_SRC`, default
  `../SimFactory`) instead of pulling the image.
- Replayer: `python -m replayer --forward-to HOST [--forward-http-port 8800]` relays the ports to HOST when HOST
  resolves, and plays back the recording otherwise.
- Dockerfile: optional build arguments for mirrors (`NODE_IMAGE`, `PYTHON_IMAGE`, `NPM_REGISTRY`, `DEBIAN_MIRROR`,
  `PIP_MIRROR`), the same as SimFactory's.
- `tests/compat_check.py` (in CI) checks the `honeymom` alias and the old environment variable names.
