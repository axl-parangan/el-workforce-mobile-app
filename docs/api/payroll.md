# Payroll API

Base path: `/api/v1/payroll/`. Every endpoint requires
`Authorization: Bearer <access token>` **and the capability
`payroll.manage`** (Managers and Admins). Employees and Crew Leaders get
**403** `permission_denied` on every endpoint, before anything is looked up.

Design: [ADR 005](../decisions/005-mixed-pay-structures.md). Errors use the
standard envelope ([README](README.md)).

- **Hourly pay only.** No overtime, deductions, taxes or net pay.
- **Pay periods** are 14 days, Sunday to Saturday, anchored on Sunday
  2026-11-22. Periods are ranges of company-timezone (America/Toronto) work
  dates.
- **Payroll start date** (`PAYROLL_START_DATE`, default 2026-12-06, the first
  period paid through this system; [ADR 005](../decisions/005-mixed-pay-structures.md)).
  Attendance on earlier work dates was paid outside the system, so payroll
  ignores it completely: no lines, no exclusions, no prior-period pickup. A
  period that ends before the start date is refused with **400**
  `payroll_period_before_start` (`details`: `period_start`,
  `payroll_start_date`) by `POST runs/`, `GET preview/` and the commands.
  Reviews and corrections of earlier sessions stay allowed and do not affect
  payroll.
- **Decimals are strings.** Hours (`hours_paid`) and rates (`hourly_rates`)
  have 4 decimals; money (`gross_pay`, `adjustment_amount`, `final_amount`)
  has 2. Time components are whole **seconds** (integers).
- **People** are `{id, name}`. No email addresses.
- **Who sees money.** Managers run payroll but **never see money**: `payroll.view_pay`
  (Admins only) is needed for `hourly_rate`, `hourly_rates`, `gross_pay`,
  `adjustment_amount`, `final_amount` and every money total. Without it the server
  **omits those keys entirely** (not null, not `"0.00"`) from every payload below: the
  run list (`final_amount`), the preview, the run detail (employee, job, day and session
  levels, and totals) and the run events (`summary_totals.final_amount`). Every hour,
  second, warning, held-back item and sign-off field is unchanged. The payloads below
  show the Admin form. Redaction lives in `apps/payroll/redaction.py`; any key ending in
  `_amount`, `_pay`, `_rate` or `_rates` counts as money, so a new field is covered.

## Endpoints

| Method | Path | Capability | Success | Errors |
| --- | --- | --- | --- | --- |
| GET | `periods/` | `payroll.manage` | 200 | 400, 401, 403 |
| GET | `preview/?period_start=` | `payroll.manage` | 200 | 400 (also `payroll_period_before_start`), 401, 403 |
| GET | `signoffs/?period_start=` | `payroll.manage` | 200 | 400, 401, 403 |
| POST | `signoffs/` | `payroll.sign_off_jobs` (Admins) | 201 | 400 (also `signoff_group_empty`, `payroll_period_before_start`), 401, 403 |
| POST | `signoffs/{id}/revoke/` | `payroll.sign_off_jobs` (Admins) | 200 | 400 (blank `reason`), 401, 403, 404, 409 `signoff_locked`, `signoff_not_active` |
| GET | `runs/` | `payroll.manage` | 200 | 401, 403, 404 (page past the end) |
| POST | `runs/` | `payroll.manage` | 201 | 400 (also `payroll_period_before_start`), 401, 403, 409 `payroll_run_exists` |
| GET | `runs/{id}/` | `payroll.manage` | 200 | 401, 403, 404 |
| POST | `runs/{id}/regenerate/` | `payroll.manage` | 200 | 401, 403, 404, 409 `payroll_run_not_draft` |
| POST | `runs/{id}/approve/` | `payroll.manage` | 200 | 401, 403, 404, 409 `payroll_run_not_draft`, `payroll_period_not_ended`, `payroll_run_stale`, `job_signoff_required` |
| POST | `runs/{id}/mark-paid/` | `payroll.manage` | 200 | 401, 403, 404, 409 `payroll_run_not_approved` |
| POST | `runs/{id}/cancel/` | `payroll.manage` | 200 | 401, 403, 404, 409 `payroll_run_not_draft` |
| POST | `runs/{id}/reopen/` | `payroll.manage` | 200 | 400 (blank or missing `reason`), 401, 403, 404, 409 `payroll_run_not_approved` |
| GET | `runs/{id}/export/?kind=summary\|detail\|timelog` | `payroll.manage` | 200 (CSV) | 400 (bad `kind`), 401, 403, 404 |

`OPTIONS` is answered on every path. Other methods are **405**.

## What a run pays

- **One line per eligible session**: closed and not rejected. Approval is
  not required. Session times are the **effective** times: an approved
  attendance correction overrides the punch
  ([ADR 013](../decisions/013-attendance-corrections.md)).
- **What a run for period P picks up:** every eligible session not yet on any
  payroll line with a work date on or before P's end. Earlier dates are
  included and marked `is_prior_period: true`.
- **Payable time** per line, in seconds:
  `payable = elapsed − lunch deduction + travel`.
  - An unpaid lunch deducts 30 minutes, once per employee-day. The lunch is the day's
    **effective** lunch: an approved lunch correction ([timekeeping.md](timekeeping.md)),
    else the choice recorded when the day was finished. A day with an unfinished
    lunch correction is held back like any pending correction, and a draft run goes stale
    when one is approved.
  - Travel is answered at each clock-out. A session closed by an approved
    `close_open_session` correction takes the travel given on that
    correction instead ([ADR 013](../decisions/013-attendance-corrections.md)).
- **`hours_paid`** is `payable_seconds / 3600` rounded to 4 decimals, so that
  a day's lines add up to the day's rounded hours.
- **`gross_pay`** is `hours_paid × rate`, rounded half-up to cents per line.
  - The rate is the employee's hourly rate when the lines were generated.
  - An employee's total is the sum of their lines. It may differ by a cent
    from total hours × rate.
- **Excluded employee-days** are listed, never paid:
  - `incomplete`, with one or more `incomplete_reasons`:
    - `open_session`: a session is still open;
    - `clock_out_rejected`: a refused clock-out has not been resolved, by a
      review or by an approved clock-out correction;
    - `correction_pending`: an attendance correction is waiting for a
      decision ([ADR 013](../decisions/013-attendance-corrections.md)), labelled
      "A correction is waiting for a decision".
  - `no_hourly_rate`: the employee's rate is 0.

  Inactive employees are paid for the sessions they worked.
- **Review warnings** are for display only and never change pay. They are
  given per employee-day, when the value is strictly over its threshold:
  - `travel_over_3h`: the day's travel is over 180 minutes;
  - `payable_over_14h`: the day's payable time is over 14 hours;
  - `session_over_16h`: one session is longer than 16 hours;
  - `lunch_not_fully_deducted`: the day's unpaid lunch could not be fully
    deducted because part of the day was already paid (in an earlier run,
    without enough lunch) and the unpaid sessions were too short to carry the
    rest. The lines are paid as shown; the warning only tells a reviewer.

## Lifecycle

`draft` → `approved` → `paid`; only a draft can be `cancelled`. An approved
run that is **not yet paid** can be **reopened** to draft, with a reason.

- **At most one non-cancelled run per period.**
- **Regenerate** a draft to rebuild its lines from current attendance and
  rates. The rate change applies only then.
- **Approve** is refused:
  - until the period is over: from 00:00 America/Toronto on the Sunday after
    its last day (`approvable_from` in every run payload);
  - when the draft is **stale**: a line would be added or removed, or any
    seconds, hours, rate or gross would differ if it were regenerated now.
    Regenerate, check it, then approve. The approver may be the creator;
  - when the run's period starts on or after `JOB_SIGNOFF_REQUIRED_FROM` and a job group
    of the run is not signed off, or its sign-off is stale: `job_signoff_required`
    ([Job sign-off](#job-sign-off)). Checked last, after the two checks above.
- **Approved and paid runs and their lines are read-only.** Their sessions can
  no longer be reviewed (`session_in_locked_payroll` from
  `POST staff/attendance/{id}/review/`). Corrections after approval are a
  future adjustment workflow.
- **Cancel** deletes a draft's lines, so their sessions can be paid by a new
  run.
- **Reopen** (approved → draft) clears the approval and keeps the lines.
  - The run can then be regenerated, and its sessions reviewed again.
  - Approving again applies the period-end and stale checks again.
  - A paid run can never be reopened.
- **History.** Every action appends one event, which can never be edited or
  deleted. The run detail lists them newest first.

Staff session payloads show where each session stands:
`payroll_status` = `unpaid`, `draft`, `approved` or `paid`, with no amounts
(see [timekeeping.md](timekeeping.md#staff-attendance-and-review)).

## Job sign-off

An Admin signs off each **job group** (job, effective Client Manager; a null Client Manager is its
own group) for a pay period ([ADR 014](../decisions/014-job-signoff.md)). The group's hours are
its payroll lines: per session the work date and the elapsed, lunch, travel and payable seconds.
**Hours only: no rate and no money anywhere in a sign-off.** "The period's lines" are the draft's
would-be lines, an approved or paid run's stored lines, or a preview when there is no run.

A sign-off is `current` while those lines equal its snapshot and `stale` otherwise (a session
added or removed, any seconds changed); a group with none is `missing`. A rate change never makes
it stale, and a sign-off **never blocks** a correction or review: it goes stale instead.

`GET signoffs/?period_start=YYYY-MM-DD` (`payroll.manage`):

```json
{"period_start": "2026-11-22", "period_end": "2026-12-05",
 "gate": {"applies": true, "required_from": "2026-11-22"},
 "run": {"id": 7, "status": "draft"},
 "results": [
  {"job_id": 721, "job_number": "J-100", "client_id": 31, "client_name": "Acme Construction",
   "client_uses_client_managers": true, "client_manager": {"id": 9, "name": "Jane Smith"},
   "state": "stale", "reasons": ["sessions_removed"], "warning": null,
   "session_count": 1, "signoff_id": 12,
   "totals": {"session_count": 1, "elapsed_seconds": 14400, "lunch_deduction_seconds": 0,
              "travel_seconds": 0, "payable_seconds": 14400},
   "signoff": {"id": 12, "status": "active", "signed_by": {"id": 3, "name": "Ada Admin"},
               "signed_at": "2026-12-09T10:00:00-05:00", "includes_own_sessions": false,
               "totals": {"...": "as signed"}, "warning": null, "...": "see below"}}],
 "history": ["every sign-off of the period, newest first, revoked ones included"]}
```

- `state`: `missing`, `current` or `stale`. `reasons` (stale only): `sessions_added`,
  `sessions_removed`, `hours_changed`, `group_empty` (an active sign-off whose group has no lines
  any more; `session_count` is 0 and it never blocks payroll).
- `warning`: `no_client_manager` for a null-manager group of a client that uses Client Managers.
  It can still be signed off (S8).
- `totals` is the group's hours now; `signoff.totals` is what was signed.

`POST signoffs/` (`payroll.sign_off_jobs`, Admins), body
`{"job_id": 721, "client_manager_id": 9, "period_start": "2026-11-22"}`. `client_manager_id` is
required and may be `null` (the no-manager group). **201** with the sign-off:
`{"id", "status", "job": {"id", "job_number"}, "client_manager", "period_start", "period_end",
"signed_by", "signed_at", "totals", "includes_own_sessions", "warning", "revoked_by",
"revoked_at", "revoke_reason"}`. `includes_own_sessions` is true when the group holds the signer's
own sessions (allowed, and recorded). Signing a group that is already current returns it
unchanged; signing a stale one revokes the old sign-off (reason `re-signed`) and creates a new one, also while the run is approved or paid.
Errors: **400** `signoff_group_empty` (no lines in the period for that group),
`validation_error` (unknown ids, a period that is not a pay-period start, a missing
`client_manager_id`), `payroll_period_before_start`. Replacing a stale sign-off is allowed while the period's run is
approved or paid (ADR 015, A1); only revoking is locked.

`POST signoffs/{id}/revoke/` (`payroll.sign_off_jobs`), body `{"reason": "..."}` (required):
**200** with the revoked sign-off. **409** `signoff_locked` while the period's run is approved or
paid (allowed again after a reopen), `signoff_not_active` when it was already revoked.

`job_signoff_required` (**409**, from approve): `details.groups` lists each blocking group as in
`results` above (`state`, `reasons`, `totals`, `session_count`, `warning`, `client_manager`, ...).

Preview and run detail add to each entry of `jobs`: `signoff_state` (`missing`, `current`,
`stale`), `signoff_id` and `signoff_warning`; and to the payload `signoff_gate`:
`{"applies": true, "required_from": "2026-11-22", "blocking": [...]}` where `blocking` lists the
groups that would hold approval (empty for an approved or paid run, which has passed the gate).

## `GET periods/`

The pay period around a date, with the 3 before and the 2 after, and each
one's non-cancelled run if any.

- `around` (optional, `YYYY-MM-DD`): defaults to today in the company
  timezone. An invalid date is **400** `validation_error`.
- `is_current` and `has_ended` are relative to `today`, not to `around`.
- `available` is `false` for a period that ends before the payroll start
  date: no run can be created or previewed for it. A run that already exists
  for such a period is still returned in `run` and can be opened.

```json
{"today": "2026-12-09",
 "results": [
  {"period_start": "2026-10-25", "period_end": "2026-11-07", "is_current": false, "has_ended": true, "available": false, "run": null},
  {"period_start": "2026-11-08", "period_end": "2026-11-21", "is_current": false, "has_ended": true, "available": false, "run": null},
  {"period_start": "2026-11-22", "period_end": "2026-12-05", "is_current": false, "has_ended": true,
   "available": false, "run": {"id": 260, "status": "draft"}},
  {"period_start": "2026-12-06", "period_end": "2026-12-19", "is_current": true, "has_ended": false, "available": true, "run": null},
  {"period_start": "2026-12-20", "period_end": "2027-01-02", "is_current": false, "has_ended": false, "available": true, "run": null},
  {"period_start": "2027-01-03", "period_end": "2027-01-16", "is_current": false, "has_ended": false, "available": true, "run": null}]}
```

## `GET preview/?period_start=YYYY-MM-DD`

What a new run for the period would hold now. **Nothing is stored.**

- The response has the same shape as a run's summary (below), with
  `period_start`, `period_end`, `employees`, `totals`, `warnings` and
  `excluded`.
- Sessions already on a line of another run, including a draft, are not
  previewed again.
- **400** `payroll_period_before_start` when the period ends before the
  payroll start date.
- **400** `validation_error` (details on `period_start`) when it is missing,
  not a date, or **not the first day of a period on the schedule**:

```json
{"error": {"code": "validation_error", "message": "Invalid input.",
  "details": {"period_start": ["2026-11-23 does not start a pay period. Periods are 14 days from Sunday 2026-11-22; the period containing 2026-11-23 starts on 2026-11-22."]}}}
```

## `GET runs/`

Runs, newest period first, with the standard pagination (`?page`,
`?page_size` up to 100). Each row has the run's line count and totals:

```json
{"count": 1, "next": null, "previous": null, "results": [
  {"id": 260, "period_start": "2026-11-22", "period_end": "2026-12-05", "status": "draft",
   "created_by": {"id": 6, "name": "Max Manager"}, "created_at": "2026-12-08T15:44:35.399448-05:00",
   "approved_by": null, "approved_at": null, "paid_at": null,
   "approvable_from": "2026-12-06T00:00:00-05:00",
   "line_count": 2, "payable_seconds": 29700, "final_amount": "206.25"}]}
```

Cancelled runs are listed too, with `line_count: 0`.

## `POST runs/`

Body: `{"period_start": "2026-11-22"}`. Creates a **draft** with its lines
and returns **201** with the run detail.

- **400** `validation_error`: `period_start` is missing, invalid or off the
  schedule.
- **400** `payroll_period_before_start`: the period ends before the payroll
  start date.
- **409** `payroll_run_exists`: a draft, approved or paid run already exists
  for the period. `details`: `{"run_id", "status"}`.

Drafts may be created for any period, including the current one and future
ones. Approval waits for the period's end.

## `GET runs/{id}/`

The run and its summary:

- `employees`: per employee, the totals, `hourly_rates` (the rate snapshots
  used), per-job subtotals (`jobs`: `job_number` and the job's
  `client_name`, `""` without a client), and per-day detail (`days`, with
  `is_prior_period` and `warnings`).
- `totals`: the run's totals.
- `warnings`: every employee-day that has a warning.
- `excluded`: **draft runs only.** These are the employee-days up to the
  period's end that cannot be paid yet, recalculated at request time **with
  the draft's own lines counted as unpaid**, so a day that became incomplete
  after the draft was generated (for example a correction requested later) is
  listed, even though the draft still holds its old lines.
  - For approved and paid runs the key is **left out**: exclusions are not
    stored, so a list recalculated later would not say what was held back at
    approval.
  - Each entry has `reasons` and `incomplete_reasons` (codes), plus
    `reason_labels` and `incomplete_labels` (text).

- `events`: the run's history, newest first. Each event has `id`, `action`
  (`created`, `regenerated`, `approved`, `reopened`, `paid` or `cancelled`),
  `user` (`{id, name}`), `at`, `reason` (`""` except for `reopened`) and
  `summary_totals`.
  - `summary_totals` is the run right after the action:
    `{"line_count": 1, "payable_hours": "8.2500", "final_amount": "206.25"}`.

The time and money fields are `elapsed_seconds`, `lunch_deduction_seconds`,
`travel_seconds`, `payable_seconds`, `hours_paid`, `gross_pay`,
`adjustment_amount` and `final_amount`.

```json
{"id": 260, "period_start": "2026-11-22", "period_end": "2026-12-05", "status": "draft",
 "created_by": {"id": 6, "name": "Max Manager"}, "created_at": "2026-12-08T15:44:35.399448-05:00",
 "approved_by": null, "approved_at": null, "paid_at": null,
 "approvable_from": "2026-12-06T00:00:00-05:00",
 "employees": [
  {"employee_id": 991, "employee_name": "Ana Crew", "hourly_rates": ["25.0000"],
   "elapsed_seconds": 30600, "lunch_deduction_seconds": 1800, "travel_seconds": 900,
   "payable_seconds": 29700, "hours_paid": "8.2500", "gross_pay": "206.25",
   "adjustment_amount": "0.00", "final_amount": "206.25",
   "jobs": [
    {"job_id": 721, "job_number": "J-100", "client_name": "Acme Construction",
     "elapsed_seconds": 14400, "lunch_deduction_seconds": 0, "travel_seconds": 900,
     "payable_seconds": 15300, "hours_paid": "4.2500", "gross_pay": "106.25",
     "adjustment_amount": "0.00", "final_amount": "106.25"},
    {"job_id": 722, "job_number": "J-200", "client_name": "",
     "elapsed_seconds": 16200, "lunch_deduction_seconds": 1800, "travel_seconds": 0,
     "payable_seconds": 14400, "hours_paid": "4.0000", "gross_pay": "100.00",
     "adjustment_amount": "0.00", "final_amount": "100.00"}],
   "days": [
    {"work_date": "2026-11-24", "is_prior_period": false,
     "elapsed_seconds": 30600, "lunch_deduction_seconds": 1800, "travel_seconds": 900,
     "payable_seconds": 29700, "hours_paid": "8.2500", "gross_pay": "206.25",
     "adjustment_amount": "0.00", "final_amount": "206.25", "warnings": []}]}],
 "totals": {"elapsed_seconds": 30600, "lunch_deduction_seconds": 1800, "travel_seconds": 900,
            "payable_seconds": 29700, "hours_paid": "8.2500", "gross_pay": "206.25",
            "adjustment_amount": "0.00", "final_amount": "206.25"},
 "warnings": [],
 "excluded": [
  {"employee_id": 992, "employee_name": "Bo Field", "work_date": "2026-11-25",
   "reasons": ["incomplete"], "reason_labels": ["Incomplete day"],
   "incomplete_reasons": ["open_session"], "incomplete_labels": ["A session is still open"]}]}
```

**Job view and sessions** (preview and run summaries alike). `jobs` has one
entry per job group, a **(job, client manager)** pair built from the same lines
as `employees`, so every total agrees whichever way it is added up. `client_manager` is
the sessions' **effective Client Manager** (`{id, name}`: the latest approved Client Manager
correction, else the choice made at clock-in), or `null` for sessions with none (the "No Client
Manager" group; `client_uses_client_managers` says whether the client uses them, so the app can
flag a null as fixable by a correction before invoicing). Groups are ordered by client name, job number, then manager (named ones first,
then none). It is display only: **pay never depends on it**, so a Client Manager change never
makes a draft stale; a paid run's job view follows the current effective manager. No pay rate
appears here.

```json
"jobs": [
 {"job_id": 721, "job_number": "J-100", "client_id": 31, "client_name": "Acme Construction",
  "client_manager": {"id": 9, "name": "Jane Smith"}, "client_uses_client_managers": true,
  "elapsed_seconds": 14400, "lunch_deduction_seconds": 0, "travel_seconds": 900,
  "payable_seconds": 15300, "hours_paid": "4.2500", "gross_pay": "106.25",
  "adjustment_amount": "0.00", "final_amount": "106.25",
  "employees": [
   {"employee_id": 991, "employee_name": "Ana Crew", "...totals": "as above",
    "days": [{"work_date": "2026-11-24", "is_prior_period": false, "...totals": "as above",
              "sessions": ["..."]}]}]}]
```

Each day, in either view, also lists its `sessions` (the lines, ordered by
start):

```json
{"session_id": 5501, "job_id": 721, "job_number": "J-100", "client_name": "Acme Construction",
 "clock_in": "2026-11-24T07:00:00-05:00", "clock_out": "2026-11-24T11:00:00-05:00",
 "corrected": false,
 "elapsed_seconds": 14400, "lunch_deduction_seconds": 0, "travel_seconds": 900,
 "payable_seconds": 15300, "hours_paid": "4.2500", "gross_pay": "106.25",
 "adjustment_amount": "0.00", "final_amount": "106.25"}
```

`clock_in` and `clock_out` are the **effective** times in Toronto time;
`corrected` says an approved correction changed either. In a job group a day
holds only that job's sessions.

A warning entry looks like:
`{"employee_id": 991, "employee_name": "Ana Crew", "work_date": "2026-11-24", "warnings": ["travel_over_3h"]}`.

## Actions: `POST runs/{id}/regenerate/`, `approve/`, `mark-paid/`, `cancel/`, `reopen/`

No body. Each returns **200** with the run detail after the change.

| Action | From | To | Refused with (409) |
| --- | --- | --- | --- |
| `regenerate/` | draft | draft (lines rebuilt) | `payroll_run_not_draft` |
| `approve/` | draft | approved | `payroll_run_not_draft`; `payroll_period_not_ended` (`details`: `period_end`, `approvable_from`); `payroll_run_stale` (`details`: `added_session_ids`, `removed_session_ids`, `changed_session_ids`; see below) |
| `mark-paid/` | approved | paid | `payroll_run_not_approved` |
| `cancel/` | draft | cancelled (lines deleted) | `payroll_run_not_draft` |
| `reopen/` | approved | draft (approval cleared, lines kept) | `payroll_run_not_approved` (draft, paid or cancelled) |

`reopen/` takes `{"reason": "Rate was wrong"}`. A missing or blank reason is
**400** `validation_error`, with details on `reason`.

Every 409 that comes from the run's status has `details: {"status": "<current status>"}`.
Approval checks, in order: status, then the period's end, then staleness.

**Staleness and money.** The check always compares rates and gross too (F1). For a caller
without `payroll.view_pay` the `details` lists name only sessions whose hours or dates
differ, so they never reveal a rate-only change; the error and its code are unchanged (a
rate-only change gives three empty lists).
Nothing changes when an action is refused.

**Concurrency.** Payroll writes take one exclusive lock, so runs change one
at a time. Session reviews take the same lock in shared mode. So a review and
an approval never interleave:
- either the review commits first, and the approval sees it as stale;
- or the approval commits first, and the review is refused.

## `GET runs/{id}/export/?kind=summary|detail|timelog`

The run as a CSV download.

- **Response:** `Content-Type: text/csv; charset=utf-8`, with
  `Content-Disposition: attachment; filename="payroll_<period_start>_<period_end>_<kind>_<status>.csv"`.
  - The status part is `DRAFT` for drafts; otherwise `approved`, `paid` or
    `cancelled`.
  - `kind` is `summary` (the default), `detail` or `timelog`; anything else is
    a 400.
- **Format:**
  - UTF-8 with a byte-order mark, so Excel reads accents.
  - **Formula-injection protection:** a text cell starting with `=`, `+`, `-`,
    `@`, a tab or a carriage return gets a leading apostrophe. Numbers,
    including negative amounts, are written as numbers.
  - Hours have 4 decimals and money 2.
- **Drafts and cancelled runs** (kinds `summary` and `detail`; not `timelog`)
  start with a one-cell row saying the figures
  are not final (`DRAFT: …` or `CANCELLED: …`).
- **`summary`** columns:
  - `period_start`, `period_end`, `run_status`;
  - `employee_number`, `employee_name`, `job_number`, `client`, `days_worked`;
  - `elapsed_hours`, `lunch_deducted_hours`, `travel_hours`, `payable_hours`;
  - `hourly_rate`, `gross`, `adjustment`, `final`.

  The rows are:
  - one row per employee per job;
  - then each employee's total (`job_number` = `ALL JOBS`);
  - then a grand total (`employee_name` = `ALL EMPLOYEES`, `days_worked` =
    employee-days).

  `hourly_rate` is empty when a row covers several rates.
- **`detail`** columns, one row per line:
  - `work_date`, `is_prior_period` (`true`/`false`);
  - `employee_number`, `employee_name`, `job_number`, `client`;
  - `clock_in`, `clock_out`: the **effective** times (America/Toronto,
    ISO 8601), after any approved attendance correction. A session closed by
    an approved `close_open_session` correction takes its `travel_hours` from
    that correction;
  - `corrected` (`true`/`false`): whether an approved correction changed
    either time;
  - the same hours and money columns as the summary;
  - `review_status`;
  - `warnings` (codes separated by `;`, for the line's employee-day).
- **Totals match the run summary exactly.**
  - `payable_hours` is the sum of the lines' `hours_paid`, and money is the
    sum of the lines' amounts.
  - `elapsed_hours`, `lunch_deducted_hours` and `travel_hours` are each row's
    seconds ÷ 3600, rounded half-up to 4 decimals. They are informational, so
    the rows may not add up to the total row in the last decimal.

### `timelog`

One row per line (session), in the layout of the company's TIME LOG
spreadsheet (Client → Manager → Job# → Employee → Start / Finish / Travel),
sorted by client, **Manager** (named ones first, sessions with none after them), job number,
employee, date and start. The first columns,
in this order, match the spreadsheet:

`Date, Day, Month, Year, Client, Manager, Job#, Employee, Start, Finish,
Travel, Work Hours, Total Hours, Notes`

then the extras `Lunch Deducted, Corrected, Session ID`.

- `Date` is the **work date** (`YYYY-MM-DD`): an overnight session is dated by
  its clock-in. `Day` is the short weekday (`Tue`), `Month` the full month
  name, `Year` four digits.
- `Start` and `Finish` are `HH:MM`, 24-hour, **Toronto time**, the effective
  times (an approved correction overrides the punch). `Finish` of an overnight
  session is the next morning's time.
- `Travel`, `Work Hours` (elapsed − lunch), `Total Hours` (Work + Travel) and
  `Lunch Deducted` are decimal hours with **2 decimals**, from the line's own
  seconds. Rows are rounded individually, so a job's rows add up to the job
  view's seconds only to within the rounding (exactly when times are multiples
  of 36 s, e.g. quarter hours).
- `Manager` is the session's effective Client Manager's name (blank when none); `Notes` is always
  empty. `Corrected` is `true` or `false`; `Session ID` links the row to the
  staff session screen.
- The same CSV protections as the other kinds, but **no** `DRAFT`/`PREVIEW`/
  `CANCELLED` row: the header is always row 1, for drafts, previews and
  cancelled runs too (the file name carries the status, e.g.
  `…_timelog_DRAFT.csv`), so the file imports straight into the spreadsheet.

### Layouts without money

For a caller without `payroll.view_pay` (Managers), `summary` and `detail` **remove** the
money columns (`hourly_rate`, `gross`, `adjustment`, `final`), not blank them. The other
columns keep their order, the draft row stays, and the totals rows stay (hours only).
Admins get the layouts above, with every column. `timelog` is hours only and
**identical for everyone**.

| Kind | Admin | Manager |
| --- | --- | --- |
| `summary` | period_start … `payable_hours`, `hourly_rate`, `gross`, `adjustment`, `final` | period_start … `payable_hours` |
| `detail` | work_date … `payable_hours`, `hourly_rate`, `gross`, `adjustment`, `final`, `review_status`, `warnings` | work_date … `payable_hours`, `review_status`, `warnings` |
| `timelog` | the TIME LOG columns | the same |

The `payroll_preview` command is run from the server and writes the full layouts.

## Dry runs: `python manage.py payroll_preview`

```bash
python manage.py payroll_preview --period-start 2026-11-22                       # summary to stdout
python manage.py payroll_preview --period-start 2026-11-22 --kind detail --output /tmp/p.csv
python manage.py payroll_preview --period-start 2026-11-22 --kind timelog --output /tmp/timelog.csv
```

- **Output:** the same CSV as the export, built from the preview (what a new
  run for the period would hold now).
  - For `summary` and `detail` the first row is `PREVIEW: …` and `run_status` is
    `preview`; `timelog` starts with its header, with no marker row.
  - With `--output`, the file is UTF-8 with a byte-order mark; an existing
    file is kept unless `--overwrite` is given.
- **Read-only:** it runs in a PostgreSQL `READ ONLY` transaction that is
  always rolled back, stores nothing and takes no locks.
- It is meant for dry runs on a copy of real data.
- A period that ends before the payroll start date is refused with a
  `CommandError`.

## Go-live readiness: `python manage.py payroll_readiness`

```bash
python manage.py payroll_readiness --period-start 2026-12-06
```

A plain-text report for one pay period. **It changes nothing** (it runs in a
PostgreSQL `READ ONLY` transaction that is always rolled back, and takes no
locks). It looks at attendance from `PAYROLL_START_DATE` to the period's end
and lists:

- employees who have (non-rejected) sessions but `hourly_rate = 0`;
- open sessions, with how long each has been open;
- pending corrections, and days held back by an unreviewed refused clock-out
  (`clock_out_rejected`);
- job groups **not signed off, or changed since sign-off**: blocking (`NOT READY`) **only** when
  the job sign-off gate applies to the period (`JOB_SIGNOFF_REQUIRED_FROM`), otherwise information
  only;
- sessions on Client Manager clients with **no Client Manager** (information only, never blocking:
  pay does not depend on it, but invoicing groups by it, and a correction can fix it);
- days with review warnings (`travel_over_3h`, `payable_over_14h`,
  `session_over_16h`, `lunch_not_fully_deducted`), for information;
- per employee, the payable hours and gross pay `preview_period` computes,
  and the totals.

When a non-cancelled run already exists for the period, the report says so
(`A payroll run already exists for this period: #12 (draft).`) and summarises
**that run's lines** instead of a preview, which would count the draft's own
lines as already paid. A draft's held-back days are recalculated with its lines
counted as unpaid; for an approved or paid run they are the days not on any
line.

It ends with `READY` (none of the blocking lists has anything) or
`NOT READY`. Warnings and figures never block.

**Exit status:** 0 when `READY`, **1** when `NOT READY` (the report is still
written to stdout), so a release script can stop on it. A bad
`--period-start` (not a date, off the schedule, or before the start date) is a
`CommandError`: the message goes to stderr, also with status 1.
