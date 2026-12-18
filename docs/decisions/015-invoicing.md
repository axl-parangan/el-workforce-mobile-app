# ADR 015: Invoicing

- Status: **Accepted (2026-12-20)** with amendments A1 to A4 below. Designed in CP-11a (2026-12-19); built from CP-11b. Issue, numbering, claims and the locks: CP-11d (`billing/0002`, which also adds `InvoiceLine.corrected`). Credit, reissue and "differs from current hours": CP-11e. **The backend is complete**; the mobile screens are CP-11f and CP-11g.
- Supersedes ADR 012 Phases 5–6 (billing calculation, allocations, invoicing) and CB11 to CB15, CB17;
  amends CB4, CB5, CB16, CB18 (row by row in `open-questions.md`).
- Builds on ADR 005 (payroll lines), ADR 011 (capabilities), ADR 012 (Clients and Client Managers),
  ADR 013 (corrections), ADR 014 (job sign-off).

## Context

ADR 012 planned a billing calculation of its own (`BillingWorkday`, `SessionBillable`,
`BillingAllocation`) that "never reads payroll". Since then payroll lines, the Client Manager chosen at
clock-in and Admin job sign-off exist. For every (job, Client Manager, period) they give **signed-off
hours that cover every session**. Invoicing bills those hours. It never recalculates them.

## Decisions (confirmed by the product owner)

| # | Decision |
| --- | --- |
| I1 | One invoice per **(client, Client Manager, pay period)**, covering all of that manager's jobs. A client that doesn't use Client Managers has manager null: one invoice per (client, period). |
| I2 | Built from the **current, active `JobPeriodSignOff`** of each job group (job, that manager) in the period. Lines copy each sign-off's per-session snapshot (work date, elapsed, lunch, travel, payable seconds) plus display fields (job number, employee, start, finish). The invoice records its sign-offs. No allocations, no `BillingWorkday`, no `SessionBillable`. |
| I3 | **Hours only**: no rates, amounts or tax. Billable = payroll payable (lunch deducted by the payroll rule, travel included). Each line and total shows Work Hours (= payable − travel = elapsed − lunch), Travel, Total Hours (= payable) and Lunch Deducted. |
| I4 | A new `billing` app. |
| I5 | Issuing needs the period's payroll run **approved or paid** and a **current, active sign-off for every job group of that manager** in the period's lines (ADR 014 S4). A draft can be built and previewed any time and lists what blocks issuing. |
| I6 | A session is on **at most one issued, uncredited invoice**: a constraint. |
| I7 | An issued invoice never changes. A mistake is fixed by a **credit note for the whole invoice**, then a new invoice. |
| I8 | Issuing locks Client Manager corrections and job client changes (below). |
| I9 | Gapless numbers, assigned only at issue. Drafts have none. |
| I10 | A null-manager group on a client that uses Client Managers **can't be invoiced**; it blocks no other invoice. |
| I11 | Admins build, issue and credit. Managers view. Employees and Crew Leaders have no access. |
| I12 | In-app view plus one **CSV per invoice** in the TIME LOG layout. No PDF, no email. |
| I13 | Period list sorted Client, Manager. Detail grouped by Job#, then Date, Employee, Start, with job subtotals and a total. |

## Model (app `billing`; sketch)

- **`Invoice`**: `kind` (`invoice`/`credit_note`), `status` (`draft`/`issued`/`credited`), `client`,
  `client_manager` (nullable), `period_start`/`period_end`, `payroll_run` (the run it was issued against),
  header snapshots (client and manager names), `totals` (JSON, seconds), `number` (null for drafts, unique),
  `credits` (credit notes: one-to-one to the credited invoice), created/issued by and at.
- **`InvoiceSource`**: `invoice`, `signoff` (PROTECT), `job`. Unique (invoice, signoff). The sign-offs the
  invoice was built from.
- **`InvoiceLine`**: `invoice`, `session` (PROTECT), `job`, `signoff`, work date, job number, employee name,
  start, finish, and elapsed/lunch/travel/payable seconds (negative on credit notes).
- **`InvoiceSessionClaim`**: `session` (unique), `invoice`. Rows exist only while an issued invoice isn't
  credited: inserted at issue, deleted at credit. It is the one constraint-backed "billed once" rule (I6),
  because a partial index can't look through to the invoice's status.
- **`DocumentSequence`**: `series` (`INV`/`CRN`), `year`, `last_number`. Unique (series, year).
- **Constraints.**
  - I1 and "one open draft": partial unique on (`client`, `client_manager`, `period_start`) where
    `kind='invoice'` and `status IN ('draft','issued')`, `nulls_distinct=False`. A credited invoice leaves
    the index, so a new one can follow it.
  - A credit note has `credits`; an invoice doesn't. One credit note per invoice (unique `credits`). A credit
    note is never itself credited. It is created as a draft inside the credit transaction (so its lines can
    be added) and issued before that transaction commits; it is never visible as a draft.
  - `number`, `issued_at` and `issued_by` are set exactly when status isn't `draft`.
  - A null manager is allowed only for a client that doesn't use Client Managers (service, at build and issue).
  - Seconds identity `payable = elapsed − lunch + travel` on lines, as on `PayrollLine`.
- **Immutability.** Lines and sources are editable only while the invoice is a draft. An issued invoice
  changes once, `issued → credited`; the model refuses any other `save()` and every `delete()` of an issued,
  credited or credit-note row, as do the QuerySets (the `PayrollLine` pattern). Drafts may be discarded.
  The claims table changes only inside issue and credit. The admin is read-only.
- **Where rates would go later** (not built): a nullable `unit_rate` and `amount` on `InvoiceLine`, and
  currency and tax on `Invoice`, copied at issue from an effective-dated client rate table. Payroll rates
  are never reused. Adding them is additive.

## Services (`billing/services`) and refusals

| Service | Does | Refusals (HTTP, code) |
| --- | --- | --- |
| `build_draft(client, manager, period)` | Creates the draft, or **refreshes** the existing one: replaces its sources and lines with the *current* sign-offs of the manager's groups. Idempotent. | 400 `invoice_no_client_manager` (null manager on a client that uses them); 400 `invoice_manager_invalid`; 400 `invoice_nothing_to_bill` (no group in the period's lines); 400 `payroll_period_before_start`; 409 `invoice_exists` (an issued, uncredited invoice exists: credit it first) |
| `discard_draft(invoice)` | Deletes a draft. | 409 `invoice_not_draft` |
| `issue(invoice)` | Under the locks below: re-reads the period's lines, checks the blockers and that the draft is current, claims the sessions, numbers it, freezes it. | 409 `invoice_not_draft`; 409 `invoice_payroll_not_approved` (details: run status or none); 409 `invoice_blocked` (details: `blockers`, each a group with `unsigned` or `stale`, or `no_client_manager`); 409 `invoice_draft_stale`; 409 `invoice_session_already_billed` |
| `credit(invoice, reason)` | Creates and numbers a credit note that mirrors the lines, marks the original `credited`, releases the claims. Allowed whatever the payroll run's status. | 400 `validation_error` (reason); 409 `invoice_not_issued`; 409 `invoice_already_credited` |
| `reissue(invoice, reason)` | `credit`, then `build_draft` for the same key, in one transaction. The new draft is issued later, after any fix. | those of `credit` |

**Draft staleness (built in CP-11c).** The reasons are `signoff_replaced`, `signoff_revoked`, `group_changed` (a
source sign-off is still active but its group's hours changed: it is stale), `group_removed` and `group_added`. A draft is **stale** when its recorded sign-offs differ from the manager's *current*
sign-offs: one was replaced ("re-signed") or revoked, a group was signed since, or a group left the lines
(a Client Manager or client change moved its sessions). Stale groups, and groups with no current sign-off,
are blockers, never lines. Refresh rebuilds the draft from what is current; issue refuses a stale draft
instead of guessing. Blockers are computed live, never stored.

**Payroll reopen** stays allowed (built in CP-11e: the flag is `differs` with `differs_reasons`, computed live from the invoice's sources against the manager's current group states). An issued invoice keeps its copy. Any later difference appears as a stale or
revoked sign-off, and the billing view marks that invoice **"Differs from current hours"** with reasons
(`signoff_revoked`, `signoff_replaced`, `hours_changed`, `group_added`, `payroll_reopened`); the fix is
credit and reissue. A paid run can't be reopened, so it only needs the former.

## What issuing locks (I8)

- **Client Manager corrections** (request, approve, direct, crew-wide) are refused, 409
  `correction_invoice_locked`, when the session is on an issued, uncredited invoice, **or** when the target
  manager already has an issued, uncredited invoice for the session's period (otherwise a moved session
  would silently make that invoice differ). Time, lunch and travel corrections and reviews are already refused
  by the payroll lock while the run is approved or paid. This keeps the promise in ADR 012/013 R-B and
  ADR 014 S6.
- **A job's client or kind change** is refused, 409 `job_has_issued_invoice`, while an issued, uncredited
  invoice has lines of the job (CB-j). It runs in `apps/workflows` as ADR 012 planned (workflows may import
  billing).
- **How corrections see billing without importing it (I4):** `common` holds a small registry,
  `session_locks`: billing registers one checker in `BillingConfig.ready()`, and the timekeeping correction
  services call `refuse_if_locked(session_ids, target_manager)` in their existing transaction. It is
  synchronous and raises; it is not a signal. **It fails closed (A2):** if `billing` is installed and no
  checker is registered, startup fails (system check `billing.E001`, plus an assertion in
  `BillingConfig.ready()`), and `refuse_if_locked` with no registered checker raises instead of passing. A workflow wrapper around the correction API was rejected:
  corrections have several entry points, and a wrapper can be bypassed.
- **Lock order (amends CB5):** payroll lock (exclusive for issue and credit, shared for draft work and
  corrections) → Job (id order) → Client → Client Manager → Employee → WorkSession → Invoice (the draft or
  target) → `InvoiceSessionClaim` → `DocumentSequence`. A path takes only what it needs, in this order. Issue
  holds the payroll lock exclusively, so corrections and approvals wait; it also locks the jobs, so a
  concurrent client change either commits first (issue then sees it: `invoice_draft_stale`) or waits.
- **Boundaries (I4; the test arrives with CP-11b).** `billing` may import payroll selectors, payroll
  `services.signoffs` (read functions only) and models, and the timekeeping, clients, jobs, workforce and
  accounts read side. It never writes their tables. `payroll`, `timekeeping`, `jobs`, `clients`,
  `workforce` and `accounts` never import `billing`. `workflows` may import `billing`; `billing` never imports
  `workflows`. This replaces ADR 012's "billing imports only `calculate_workday_hours`" and "never reads
  `PayrollRun`/`PayrollLine`".

## Numbering (I9)

`INV-2026-0001` and `CRN-2026-0001`: series, year of the **issue date in America/Toronto**, four digits
(wider when needed). The number is taken inside the issue or credit transaction from a locked
`DocumentSequence` row (`INSERT … ON CONFLICT DO NOTHING`, then `SELECT … FOR UPDATE`), so a rolled-back
issue consumes none: **no gaps, never reused**. The counter restarts each January.

## API (`/api/v1/invoicing/`) and capabilities

New capabilities: `invoicing.view` (Managers, Admins) and `invoicing.manage` (**Admins only**). This replaces
ADR 012's `invoicing.manage` for Managers and drops `billing.allocate_*` (there are no allocations).

| Endpoint | Capability |
| --- | --- |
| `GET periods/` (pay periods with run status and counts) | view |
| `GET periods/{period_start}/` (per client and manager: invoice state, blockers, "differs"; plus unbillable groups: no Client Manager, no client, internal, with the fix) | view |
| `GET invoices/?period_start=&client_id=&status=`, `GET invoices/{id}/` (lines, job subtotals, totals, blockers or "differs") | view |
| `GET invoices/{id}/export/` (CSV) | view |
| `POST drafts/`, `POST invoices/{id}/refresh/`, `DELETE invoices/{id}/` (draft) | manage |
| `POST invoices/{id}/issue/`, `POST invoices/{id}/credit/` (`reason`, optional `reissue`) | manage |

**Rounding (A3).** Lines, sources and totals are kept in **seconds**. The display and the CSV show hours to
2 decimals per line with the same function as the TIME LOG export. Job subtotals and invoice totals come
from the summed seconds, rounded once. A displayed column can therefore differ from the sum of its displayed
lines by up to 0.01 h per line, as the TIME LOG already notes.

**Prior-period sessions (A4).** A session held back from its own period (an open session, a pending
correction, no rate) is paid, and so invoiced, by a **later** period's run. It appears on that later period's
invoice with its **original work date**. A line whose work date is before the invoice's period start is marked
"Prior period" in the invoice detail and in the CSV `Notes` column.

**CSV (I12).** The `TIMELOG_COLUMNS` of ADR 005, header in row 1, sorted Job#, Employee, Date, Start, built
by one shared row function so the two never drift. The number, client, manager and period are in the file
name (`INV-2026-0001_acme_jane-smith_2026-11-22.csv`; drafts start `DRAFT_`), not in extra rows.

## Mobile (CP-11f and CP-11g)

Replaces the Invoicing placeholder: **period list** → the period's **invoices per client and manager** (state,
number, what blocks it, the unbillable groups with their fix) → **invoice detail** (jobs with subtotals, total,
blockers or "differs"). Admins get Build or Refresh, **Issue**, **Credit** (reason, optional reissue) and
**Export CSV**; Managers see the same, read-only. Online only; no money anywhere.

## Checkpoint plan

| CP | Scope | Migration |
| --- | --- | --- |
| 11b (+ the ADR 014 S9 amendment) | `billing` app: models, constraints, immutability, capabilities, boundary test, fail-closed `session_locks` registry wired into the Client Manager corrections (a checker that allows everything until 11d) | `billing/0001` (Invoice, InvoiceSource, InvoiceLine, DocumentSequence) |
| 11c | `build_draft`, refresh, discard, blockers and draft state, period billing view and read API, CSV export | none |
| 11d | `issue`, numbering, claims, the I8 locks (registered checker, workflow step) | `billing/0002` (InvoiceSessionClaim) |
| 11e | `credit`, `reissue`, "differs" flags | none |
| 11f | Mobile read and draft screens | none |
| 11g | Mobile Issue, Credit, CSV; QA checklist | none |

**Credit notes may follow issuing** (11e after 11d) as long as issuing isn't used on real data until 11e is
merged: an issued invoice is immutable, so without credit a mistake has no fix. Until then, drafts and CSV
only.

## Amendments accepted with this ADR, and the findings

- **A1.** ADR 014 S9 is amended (done in CP-11b): while the period's run is approved or paid, `sign_off` may
  replace a stale active sign-off (the automatic "re-signed" revoke plus a new sign-off). A manual revoke stays
  refused (`signoff_locked`) until a reopen. Without it I10's fix path ("correct, then sign off again") would
  need a payroll reopen every time.
- **A2, A3, A4:** above (fail-closed registry, rounding, prior-period lines).
- **Confirmed findings.** After approval a Client Manager correction can still move a session, so a job group
  can change; this is safe because issue re-checks every group under the lock and I8 refuses moves into or
  out of an issued invoice. The two-periods case of I6 can't reach issue (a session has one payroll line); the
  claims table is a backstop. The target-manager check in I8 is part of the design. A **credited** invoice no
  longer locks the job's client or kind.

## Risks

- Issue holds the exclusive payroll lock briefly; it blocks approvals and corrections for that moment.
- Hours-only invoices can't be priced inside the app yet; rates are additive later.
- Credit-and-reissue of a locked period needs the run reopened if hours changed (paid runs can't be reopened):
  such a case has no in-app fix until payroll adjustments exist.
- `session_locks` is a deliberate indirection. A missing registration fails startup (A2); a missed *call site*
  is covered by a test that every Client Manager correction path calls it.
