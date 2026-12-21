# ADR 005: Pay structures and payroll arithmetic

- Status: Accepted. The **MVP is hourly only**, following the ERD.
  Daily and fixed/task pay and rate history are deferred.
- Date: 2026-11-06 (revised: ERD adopted as designed)

## Context

The business eventually needs hourly, daily and fixed/task pay, with
employee-specific rates that don't depend on the job. Payroll errors are
costly and must be explainable. The ERD of 2026-11-06 deliberately starts
with hourly pay only. That was confirmed when choosing between the ERD and a
rate-history table.

## Decision

### Rates (MVP)

- **`Employee.hourly_rate`** is the employee's current rate. Editing it
  overwrites the current value.
- **Approved payroll is protected by snapshots.** Each `PayrollLine` stores
  `hours_paid` and `hourly_rate_applied`. A later rate change never alters a
  calculated or approved line.
- Rates do not depend on the job.

### Arithmetic and rounding

- Use `decimal.Decimal` in Python and `DecimalField` in PostgreSQL. Never use
  floats.
- Calculate at full precision, then round the **final payable amount** to
  **2 decimal places** with **`ROUND_HALF_UP`**
  (`apps/payroll/services/money.py: round_money`).
- **Time is kept in whole seconds** (approved 2026-12-09). Each line stores
  `elapsed_seconds`, `lunch_deduction_seconds`, `travel_seconds` and
  `payable_seconds`; the database enforces `payable = elapsed − lunch +
  travel`, `lunch ≤ elapsed` and that none is negative.
- **`hours_paid`** is `payable_seconds / 3600` rounded half-up to 4
  decimals, per line. Within a day the lines' `hours_paid` must add up to
  the day's payable hours rounded the same way; where per-line rounding
  drifts, the largest-remainder method fixes it (each line is rounded down,
  and the missing 0.0001 h units go to the largest remainders, earliest
  clock-in first on ties). Without drift this equals per-line half-up.
- `gross_pay = round_money(hours_paid × hourly_rate_applied)`, per line
  (`calculate_hourly_pay`), so every line can be reproduced from what it
  stores.
- `final_amount = gross_pay + adjustment_amount`. The database enforces this.
- **An employee's total is the sum of their lines' `final_amount`.** It may
  differ by a cent from total hours × rate, because money is rounded per
  line. That is accepted. Example: two lines of 6.0833 h at 17.3333 are
  105.44 each, 210.88 in total, while 12.1666 h × 17.3333 = 210.8893 would
  round to 210.89.
- Calculations are plain functions, isolated from views and database access.

### Payroll structure

- A `PayrollRun` covers a pay period, with status draft, approved, paid or
  cancelled (`apps/payroll/services/runs.py`).
- It has one `PayrollLine` per work session, and a session can be paid only
  once. Each line stores its `work_date` and `is_prior_period`.
- **Lifecycle (R8, approved 2026-12-09):** draft → approved → paid. Managers
  and Admins (`payroll.manage`) create, regenerate, approve, mark paid and
  cancel; the approver may be the creator. API:
  [docs/api/payroll.md](../api/payroll.md).
- **Who sees money (2026-12-22):** Managers keep every payroll action and see every
  hour figure, but **never money**: hourly rates, gross, adjustments, final amounts
  and money totals need `payroll.view_pay` (Admins only, ADR 011). The server omits
  those keys from every payroll payload, and the rate and money columns from the
  Summary and Detail CSVs; the TIME LOG is hours only and the same for everyone.
  Calculations, stored data, readiness and the approval checks are unchanged:
  staleness (F1) still compares money internally, but its refusal details name only
  sessions whose hours differ when the caller can't see pay.
  - Drafts may be created and regenerated for any period. **Approval waits
    for the period's end:** it is refused (`payroll_period_not_ended`) until
    00:00 America/Toronto on the Sunday after the period's last day (F2).
  - **A stale draft is never approved (F1).** Approval recalculates the
    period as if the draft were regenerated; if any line would be added or
    removed, or any seconds, `hours_paid`, rate or gross would differ, it is
    refused (`payroll_run_stale`) and nothing changes.
  - **Reviews and payroll (R8):** a session on a line of an approved or paid
    run can no longer be reviewed (`session_in_locked_payroll`). A session
    in a draft can be; approval then catches the change as stale. Reviews
    take the payroll lock in shared mode, so a review and an approval never
    interleave.
  - At most one non-cancelled run per period. Every payroll write takes one
    PostgreSQL advisory lock, so runs are built one at a time.
  - Regenerating a draft deletes and rebuilds its lines from current
    attendance and rates.
  - Only a draft can be cancelled. Cancelling deletes its lines, so their
    sessions can be paid again.
  - Approved and paid runs and their lines are read-only: the services
    refuse, and the models refuse to save or delete them (only approved →
    paid is allowed); bulk updates and deletes of their lines are refused
    too.
- **What a run picks up (R9):** every eligible session not yet on any line
  with a work date on or before the period's end, including earlier dates
  (marked prior-period). Each employee-day is judged whole, already-paid
  sessions included.
- **Excluded employee-days** are listed, not paid: incomplete days (with
  their reasons) and employees with no hourly rate set (0). **Inactive
  employees are paid** for the eligible sessions they worked (F3); being
  inactive never affects eligibility.
- **Exclusions are reported for drafts only (F4).** They are not stored;
  for a draft they are recalculated on request. Approved and paid runs leave
  them out entirely, rather than show a recalculated list (or an empty one)
  that would not say what was held back at approval.
- **Review warnings (F5)** are display only and never block or change pay.
  They are reported per employee-day in previews and run summaries, when the
  value is strictly over its threshold: `travel_over_3h` (the day's travel
  over 180 minutes), `payable_over_14h` (the day's payable time over 14
  hours), `session_over_16h` (one session over 16 hours) and
  `lunch_not_fully_deducted` (go-live, G3: the day's unpaid lunch could not be
  fully deducted, because part of the day was paid in an earlier run without
  enough lunch and the unpaid sessions were too short to carry the rest, or
  there was no unpaid session to carry it; the lines are paid as computed). The
  thresholds are named constants in `apps/payroll/services/calculations.py`.
  For stored runs the lunch warning is derived from the lines of the
  employee-day (all runs) against `min(30 min, elapsed)`, so it needs no
  schema.
- **Lunch on the lines (R7):** the day's deduction comes off the session
  that finished the workday (`WorkdayClosure.final_item`), up to its
  elapsed time; the rest comes off the day's other eligible sessions, latest
  clock-in first. Travel stays on its own session. A day's lines add up
  exactly to its payable seconds. A session picked up later for an
  already-paid day takes only what the day's deduction still lacks.
- **Reopen and history (CP-4a, approved 2026-12-09).**
  - An approved run that is not yet paid can be reopened to draft, with a
    required reason. This clears the approval and keeps the lines.
  - Every run action appends one `PayrollRunEvent`, in the same transaction:
    the action, the user, the time, the reason, and the line count and
    totals right after the action.
  - Events can never be edited or deleted (model, QuerySet and database
    checks).
- **Export (CP-4b).** CSV summary and detail per run, UTF-8 with a BOM and
  formula-injection protection. Their totals equal the run summary.
  `payroll_preview` writes the same CSV from a read-only preview, for dry
  runs ([payroll.md](../api/payroll.md)).
- **Rates** are snapshotted when lines are generated. Editing
  `Employee.hourly_rate` changes a draft only when it is regenerated, and
  never changes approved or paid lines.
- Approved runs are never recalculated in place. Corrections go through
  `adjustment_amount`.

### Lunch (revised 2026-12-09; first added 2026-11-21)

- An explicitly finished workday (`WorkdayClosure`) records a paid or unpaid
  lunch. `calculate_workday_hours` applies it once per employee and workday,
  across all sessions and jobs, in whole seconds:
  - **unpaid** lunch: a deduction of `min(30 min, elapsed)`;
  - **paid** lunch: no deduction and no credit;
  - no closure: no deduction.
  - `payable = elapsed − deduction`.
- **Superseded (2026-11-21 rule):** a 1-hour deduction plus a 1-hour credit
  for a paid lunch. Both are removed; there is no paid-lunch credit.
- **Travel time** (approved 2026-12-09) is paid at the employee's normal
  rate and added after the lunch deduction:
  `payable = eligible elapsed − lunch deduction + travel`. It is captured at
  every clock-out (`AttendanceBatchItem.travel_minutes`); not answered counts
  as 0, and travel on a rejected session is not paid. Payroll uses it from
  CP-3.

### Eligibility and incomplete days (approved 2026-12-09)

Implemented in `apps/payroll/selectors/workdays.py`:

- **A session is payable when it is closed and not rejected** (ADR 012,
  CB9). Approval is not required. It is a query rule: no status is written.
- When no eligible session remains (every session rejected), the closure's
  lunch is ignored and nothing is deducted (CB10/K3).
- **A day is incomplete, and is held back from payroll as a whole,** when:
  - any of its sessions is still open (`open_session`); or
  - a closed session carries `clock_out_rejected` and it is not resolved yet
    (`clock_out_rejected`). It is resolved:
    - by a review decision: approving releases the day and the session
      counts; rejecting excludes the session;
    - or by an **approved `clock_out` or `close_open_session` correction**
      (ADR 013, Q1). A `clock_in` correction does not resolve it.

    The flag itself is never cleared.
  - a session has a pending attendance correction (`correction_pending`,
    ADR 013).
- **Session times are effective times** (ADR 013): an approved correction
  overrides the punch time in workday hours and payroll lines.
- Location and device-time flags never affect eligibility (ADR 004
  amendment).
- A session counts entirely on the work date of its clock-in (ADR 008),
  including one that crosses midnight.

### Pay periods

Biweekly, Sunday to Saturday, anchored on Sunday 2026-11-22 (ADR 012, CB19
and K8), defined once in `common/pay_periods.py` (`period_for`,
`current_period`, `next`, `previous`). Periods are ranges of company-timezone
work dates.

### Payroll start date (CP-6)

Attendance recorded before the app replaced the old process was paid outside
it. A run picks up every unpaid session up to its period's end (R9), so without
a lower bound the first run would pay all of that history again as
prior-period.

- `PAYROLL_START_DATE` (environment variable; default **2026-12-06**, the
  start of the first period paid through this system) is the first work date
  payroll considers. It must be the first day of a pay period: a Django
  system check (`payroll.E001`) fails on a misaligned date, and the app also
  refuses to start (`ImproperlyConfigured`), since gunicorn does not run
  checks. A value that is not `YYYY-MM-DD` stops startup too.
- Work dates **before** it are ignored completely by `calculate_period`,
  `preview_period`, the run and its draft exclusions, and the
  `payroll_preview` and `payroll_readiness` commands: no lines, no
  exclusions, no prior-period pickup. Those days are never judged.
- `create_draft` and `preview_period` refuse a period that ends before it
  (`payroll_period_before_start`, 400). `GET periods/` marks such periods
  `available: false`. A run that already exists for one stays readable.
- Reviews and corrections of those sessions stay allowed; they do not
  affect payroll.
- The setting is read at run time. Moving it **earlier** later would make
  older unpaid history eligible again; moving it later would hide days not yet
  paid. Change it only deliberately, before the affected period is paid.

### Job view (CP-7)

Payroll stays employee-first, one run per period. A **job view** sits on top of
the same lines, mirroring the company's TIME LOG spreadsheet (Client → Manager →
Job# → Employee → Start/Finish/Travel) and feeding invoicing later.

- A job's hours for a period are exactly the hours payroll attributes to that
  job's lines: the same elapsed, lunch, travel and payable seconds per line,
  with lunch on the session that finished the day (R7). There is no separate
  billing allocation, so the two views always add up to the same totals.
- A **job group** is the pair (job, client manager). The Client Manager is not
  captured yet, so it is always null and groups are per job; everything is keyed
  on the pair so capturing it later needs no redesign.
- Summaries list each employee-day's sessions, and the `timelog` CSV has one row
  per session in the spreadsheet's layout ([API](../api/payroll.md)).

### Job sign-off gate (CP-8, ADR 014)

Approval is refused with `job_signoff_required` (409) unless every job group (job, effective
Client Manager) that has lines in the run has a **current** sign-off by an Admin. It applies only
to runs whose `period_start >= JOB_SIGNOFF_REQUIRED_FROM` (unset: off). It is checked **after**
the period-ended and stale-draft checks, inside the same exclusive payroll lock. A sign-off is
about hours only, so an hourly rate change never makes it stale. See
[ADR 014](014-job-signoff.md).

## Deferred (requires schema additions when needed)

- **Rate history** (effective-dated) and **compensation types** (daily,
  fixed/task). The likely shape is an `EmployeePayRate` table, plus a
  compensation type on payroll lines.
- **Fixed/task pay.** It is based on approved tasks or deliverables, not
  attendance. It needs task tables, and the open question in
  `docs/development/open-questions.md`.
- **Business rules:**
  - daily qualifying day
  - overtime
  - breaks
  - shifts that cross midnight
  - time rounding
