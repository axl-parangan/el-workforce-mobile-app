# Invoicing API (CP-11c)

Base path `/api/v1/invoicing/`. Design: [ADR 015](../decisions/015-invoicing.md). This checkpoint has
**drafts, the period billing view, the invoice detail and the CSV**. Issuing, numbering, credit notes
and the issue-time locks arrive in CP-11d and CP-11e, so `number` is always `null` and no invoice can
be issued through the API yet.

- **Capabilities:** `invoicing.view` (Managers, Admins) for every `GET`; `invoicing.manage` (Admins)
  for `POST drafts/`, `POST invoices/{id}/refresh/` and `DELETE invoices/{id}/`. Employees and Crew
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
| GET | `invoices/?period_start=&client_id=&status=` | view | 200 (paginated) | 400 |
| GET | `invoices/{id}/` | view | 200 | 404 |
| GET | `invoices/{id}/export/` | view | 200 (CSV) | 404 |
| POST | `drafts/` | manage | 201 built, 200 refreshed | 400 (`validation_error`, `invoice_no_client_manager`, `invoice_manager_invalid`, `invoice_nothing_to_bill`, `payroll_period_before_start`), 409 `invoice_exists` |
| POST | `invoices/{id}/refresh/` | manage | 200 | 404, 409 `invoice_not_draft`, and the 400s above |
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

`blockers` (issuing is refused while any exists; **reported only until CP-11d**):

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
employee_name, start, finish, prior_period, ...figures}`; `prior_period` is true when its work date is
before the period start (a session held back from its own period, ADR 015 A4).

## `GET invoices/{id}/export/`: CSV

UTF-8 with a byte-order mark, the **TIME LOG columns** (header in row 1, built by the same row function
as the payroll export), one row per line sorted Job#, Employee, Date, Start. The file name carries the
identity, not extra rows: `DRAFT_{client}_{manager or no-manager}_{period start}.csv` (an issued
invoice will start with its number), slugified to ASCII. `Notes` says `Prior period` for such lines.
`Corrected` is blank: invoice lines don't store it. No totals, no marker rows (totals live in the app).
