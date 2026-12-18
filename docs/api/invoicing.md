# Invoicing API (CP-11c to CP-11e)

Base path `/api/v1/invoicing/`. Design: [ADR 015](../decisions/015-invoicing.md). This checkpoint has
**drafts, the period billing view, the invoice detail, the CSV, and issuing** (numbering, session claims
and the locks issuing imposes), **credit notes with reissue, and the "differs from current hours"
flag**.

- **Capabilities:** `invoicing.view` (Managers, Admins) for every `GET`; `invoicing.manage` (Admins)
  for `POST drafts/`, `POST invoices/{id}/refresh/`, `POST invoices/{id}/issue/`,
  `POST invoices/{id}/credit/` and `DELETE invoices/{id}/`. Employees and Crew
  Leaders get **403** everywhere.
- **Hours only.** Every figure is **seconds** plus hours to 2 decimals as strings, from the same
  rounding as the TIME LOG export. **No rate, amount, tax or money field exists.**
- **Figures object:** `{"session_count", "elapsed_seconds", "lunch_deduction_seconds",
  "travel_seconds", "payable_seconds", "work_hours", "travel_hours", "total_hours",
  "lunch_deducted_hours"}`. Work Hours = payable − travel (elapsed − lunch); Total Hours = payable.
  Totals are summed in seconds and rounded once, so a total can differ from the sum of its displayed
  lines by up to 0.01 h per line (as the TIME LOG notes).
- An invoice is one **(client, Client Manager, pay period)**: all that manager's jobs. A client that
  doesn't use Client Managers has `client_manager: null`.

## Endpoints

| Method | Path | Capability | Success | Errors |
| --- | --- | --- | --- | --- |
| GET | `periods/?around=` | view | 200 | 400 |
| GET | `periods/{period_start}/` | view | 200 | 400 (misaligned date, `payroll_period_before_start`) |
| GET | `invoices/?period_start=&client_id=&status=&kind=` | view | 200 (paginated) | 400 |
| GET | `invoices/{id}/` | view | 200 | 404 |
| GET | `invoices/{id}/export/` | view | 200 (CSV) | 404 |
| POST | `drafts/` | manage | 201 built, 200 refreshed | 400 (`validation_error`, `invoice_no_client_manager`, `invoice_manager_invalid`, `invoice_nothing_to_bill`, `payroll_period_before_start`), 409 `invoice_exists` |
| POST | `invoices/{id}/refresh/` | manage | 200 | 404, 409 `invoice_not_draft`, and the 400s above |
| POST | `invoices/{id}/issue/` | manage | 200 | 404, 409 (see below) |
| POST | `invoices/{id}/credit/` | manage | 201 | 400 `validation_error` (blank `reason`), 404, 409 `invoice_not_issued`, `invoice_already_credited` |
| DELETE | `invoices/{id}/` | manage | 204 | 404, 409 `invoice_not_draft` |

## `GET periods/`

The pay periods around `around` (default today): `{available, period_start, period_end, is_current,
has_ended, run: {id, status} | null, invoices: {draft, issued}}`.

## `GET periods/{period_start}/`: the period billing view

`{period_start, period_end, run, rows, unbillable}`. One **row per (client, Client Manager)** present in
the period's lines (payroll's job groups, ADR 014), sorted Client then Manager:

```json
{"client": {"id": 3, "name": "Acme Construction", "uses_client_managers": true},
 "client_manager": {"id": 9, "name": "Jane Smith"},
 "invoice_state": "draft",                       // none | draft | issued
 "invoice": {"id": 41, "status": "draft", "number": null, "totals": {"...figures": ""},
             "state": "stale", "state_reasons": ["group_changed"]},   // state: drafts only
 "groups": [{"job_id": 7, "job_number": "J-ACME", "state": "current", "reasons": [], "totals": {}}],
 "hours_in_period": {"...figures": "all the manager's groups, signed or not"},
 "blockers": [], "can_issue": false, "payroll_run_status": "approved"}
```

`unbillable` lists the groups no invoice can carry, each with a `reason` and its `fix`:
`no_client_manager` (a client that uses Client Managers, with no manager: correct the sessions' Client
Manager, then sign the groups off again), `no_client` (a client-pending job: assign its client) and
`internal` (never invoiced). They never hold back any row. It works with no payroll run, a draft run
and an approved or paid run.

## Draft state and blockers (live, never stored)

A draft is **current** when its recorded sign-offs equal the manager's current sign-offs, else
**stale** with `state_reasons`: `signoff_replaced`, `signoff_revoked`, `group_changed` (a source
sign-off is active but its group's hours changed), `group_removed`, `group_added`. Refresh fixes it.

`blockers` (issuing is refused while any exists):

| `code` | Meaning |
| --- | --- |
| `payroll_not_approved` | the period's payroll run isn't approved or paid (`run_status`: the status, or null) |
| `group_unsigned` / `group_stale` | a job group of this manager has no current sign-off (`job_number`, `client_manager`, `reasons`, `totals`) |
| `draft_stale` | the draft no longer matches the current sign-offs (`reasons`) |

`can_issue` is true only with no blockers (an approved or paid run and every group current).

## `POST drafts/` and refresh

Body `{"client_id", "client_manager_id": id | null, "period_start"}` (all required;
`client_manager_id` may be null only for a client that doesn't use Client Managers). It **builds or
refreshes in place** the one open draft of the key (idempotent: nothing changed leaves the same rows).
Lines are copies of the **current, active sign-offs'** snapshots of the manager's groups (hours are
never recalculated) plus employee name and effective start and finish; unsigned and stale groups are
blockers, not lines, so a draft may be partial or empty. Refusals: `invoice_no_client_manager`,
`invoice_manager_invalid` (not this client's manager), `invoice_nothing_to_bill` (none of the manager's
groups is in the period's lines), `payroll_period_before_start`, `invoice_exists` (**409**, an issued
invoice that isn't credited exists; `details.invoice_id`).

## `GET invoices/{id}/`

The invoice (`id, kind, status, number, client, client_manager, period_start, period_end, totals,
created_by, created_at, issued_by, issued_at`), `payroll_run`, `sources` (the sign-offs it was built
from), `jobs` (grouped by Job#, each with `totals` and `lines` sorted Date, Employee, Start), `total`,
and for a draft `state`, `state_reasons`, `blockers`, `can_issue`. A line is `{session_id, work_date,
employee_name, start, finish, prior_period, corrected, ...figures}`; `prior_period` is true when its work date is
before the period start (a session held back from its own period, ADR 015 A4); `corrected` is the TIME
LOG "Corrected" flag copied when the draft was built.

## `GET invoices/{id}/export/`: CSV

UTF-8 with a byte-order mark, the **TIME LOG columns** (header in row 1, built by the same row function
as the payroll export), one row per line sorted Job#, Employee, Date, Start. The file name carries the
identity, not extra rows: `DRAFT_{client}_{manager or no-manager}_{period start}.csv` (an issued
invoice will start with its number), slugified to ASCII. `Notes` says `Prior period` for such lines.
`Corrected` is blank: invoice lines don't store it. No totals, no marker rows (totals live in the app).

## `POST invoices/{id}/issue/`

Issues a draft: under the exclusive payroll lock, then the Job rows, Client, Client Manager and Invoice,
it **re-checks everything** (the draft is never trusted), claims every session, takes the number and
freezes the invoice. **200** with the invoice detail: `status: "issued"`, `number` (`INV-YYYY-NNNN`,
the year of the issue date in Toronto, wider past 9999; gapless, never reused; a rolled-back issue
consumes none), `issued_by`, `issued_at`, `payroll_run`. Its CSV file name now starts with the number.
Refusals (all **409**, nothing is changed and no number is used):

| Code | When |
| --- | --- |
| `invoice_not_draft` | not a draft invoice |
| `invoice_payroll_not_approved` | the period's run isn't approved or paid (`details.run_status`: its status, or null) |
| `invoice_blocked` | a group of the manager is unsigned or stale (`details.blockers`) |
| `invoice_draft_stale` | its sources no longer equal the current sign-offs, or its lines differ from what a build would give now (`details.reasons`, including `lines_changed`); refresh it |
| `invoice_session_already_billed` | a session is already on another issued invoice (`details.session_ids`, `invoice_numbers`) |

Issued invoices, their lines, sources and session claims never change. `corrected` on a line copies the
TIME LOG "Corrected" flag when the draft is built; the CSV's `Corrected` column shows it (`true` or
`false`). It is not part of staleness.

## What an issued invoice locks

- **Client Manager corrections** (ADR 013): **409** `correction_invoice_locked`, see
  [timekeeping.md](timekeeping.md).
- **A job's client or kind**: **409** `job_has_issued_invoice`, see [jobs.md](jobs.md).

## `POST invoices/{id}/credit/`

Body `{"reason": "...", "reissue": false}` (`reason` required; `reissue` optional). Credits an **issued
invoice in full**, whatever the payroll run's status. In one transaction (exclusive payroll lock, the
invoice's Job rows, Client, Client Manager, Invoice, its claims, the `CRN` sequence) it creates the
**credit note**: `kind: "credit_note"`, `credits` pointing at the original, the same client, manager,
period and names, one line per original line (same session, job, sign-off, display fields and
`corrected`) with **negative seconds**, totals negated, the reason stored, numbered `CRN-YYYY-NNNN`
(its own gapless series, the issue date in Toronto) and issued. The original becomes `credited` and its
session claims are released, which unlocks its sessions and jobs again. A credit note is immutable and
can never be credited. **201**:

```json
{"credit_note": {"...invoice detail": "", "number": "CRN-2026-0001", "credits": {"id": 41, "number": "INV-2026-0001"}, "credit_reason": "..."},
 "credited": {"...invoice detail": "", "status": "credited", "credited_by": {"id": 52, "number": "CRN-2026-0001", "reason": "..."}},
 "draft": null, "refusal": null}
```

With `"reissue": true` the credit commits, then a new draft is built for the same (client, manager,
period) in a savepoint: `draft` is that draft's detail. If the build is refused (for example
`invoice_nothing_to_bill`, or `invoice_no_client_manager`), **the credit stands**, `draft` is null and
`refusal` is `{"code", "message"}`. The new draft is issued later through the normal issue path, after
any fix (a Client Manager correction, then sign the groups off again).

The detail and list items of an original carry `credited_by`, and a credit note's carry `credits`.
Credit note CSVs use the same columns with negative hours and the `CRN-...` number in the file name.

## "Differs from current hours"

Computed live, never stored, for **issued invoices that aren't credited** (never for a draft, a credit
note or a credited invoice). Every invoice payload (detail, list item, and the invoice of a period row)
has `differs` (bool) and `differs_reasons`:

| Reason | Meaning |
| --- | --- |
| `signoff_revoked` | a source sign-off was revoked and nothing replaced it |
| `signoff_replaced` | a source sign-off was re-signed |
| `hours_changed` | a source group is now stale (its hours differ from the sign-off) |
| `group_added` | a group of this client, manager and period exists that isn't on the invoice (including a job that moved into the client after issue) |
| `group_removed` | a source group is no longer in the period's lines |
| `payroll_reopened` | the run the invoice was issued against is no longer approved or paid |

The fix is always **credit and reissue**. After a credit, the period view shows the manager's new draft
or `invoice_state: "none"`.
