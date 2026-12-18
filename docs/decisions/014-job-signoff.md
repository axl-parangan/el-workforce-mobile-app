# ADR 014: Job sign-off

- Status: Accepted (2026-12-19). Implemented in CP-8 (backend and mobile).
- Builds on:
  - ADR 005 (payroll lines, the job view, the approval checks);
  - ADR 011 (capabilities);
  - ADR 012 (Client Managers; invoices will bill signed-off hours);
  - ADR 013 (corrections).

## Context

Payroll stays employee-first, one run per period. Before invoicing exists, an Admin must be
able to say "these hours are right" for each job group of a period, and payroll approval must
not go ahead until they have. Invoices will later bill signed-off hours.

## Decision

- **S1. A job group** is (job, effective Client Manager), the `job_group` key of ADR 005 and
  ADR 012. A null Client Manager is its own group.
- **S2. A group's hours** are exactly the payroll lines attributed to it: per session, the
  elapsed, lunch (the payroll R7 rule), travel and payable seconds. There is no separate
  billing allocation.
- **S3. Who.** Only Admins sign off and revoke: the capability `payroll.sign_off_jobs`
  (Admin only). Managers see the sign-off status through `payroll.manage`.
- **S4. "The period's lines"** means what the period's run holds, or would hold:
  - a **draft** run exists: `calculate_period(period, replacing=draft)`;
  - an **approved or paid** run exists: its stored lines, each session grouped by its
    effective Client Manager now;
  - **no non-cancelled run**: `calculate_period(period)`.
  This includes prior-period lines picked up by the period. It is one function,
  `period_job_groups` (`apps/payroll/selectors/signoffs.py`), used for snapshots, staleness and
  the gate, so they can never disagree. A sign-off made while a draft exists is therefore not
  empty, and equals one made before the draft.
- **S5. Snapshot.** For each session of the group: its work date and its elapsed, lunch,
  travel and payable seconds; plus the group's totals. Hours only: no rate, no money. A sign-off
  is **current** when its snapshot equals the group's lines now and **stale** otherwise,
  including a session added to or removed from the group (a Client Manager correction, a review
  rejection, a newly closed session). An hourly rate change does **not** make it stale.
  A stale group says why: `sessions_added`, `sessions_removed`, `hours_changed`, or
  `group_empty` (an active sign-off whose group has no lines any more; listed so an Admin can
  see it, never blocking payroll).
- **S6. A sign-off never blocks a change.** Time, lunch, travel and Client Manager corrections
  and review decisions all proceed, and the affected sign-offs become stale. The
  `refuse_if_signed_off` seam of ADR 012/013 is deleted. *Issued invoices will lock in the
  invoicing phase.* (This replaces R-B's "refused while an active sign-off covers the session"
  and the planned `job_signoff_active` error, which does not exist.)
- **S7. Payroll gate.** `approve(run)` also requires a current, active sign-off for every job
  group with lines in the run, only for runs whose `period_start >= JOB_SIGNOFF_REQUIRED_FROM`
  (a pay-period start date, validated like `PAYROLL_START_DATE`; **unset = the gate is off**).
  A missing or stale group refuses approval with `job_signoff_required` (409), listing every
  group with its state, totals and reasons. The checks run in order: period ended, stale draft,
  then sign-off. An approved or paid run has passed the gate and is not judged again.
- **S8. No Client Manager.** A null-manager group of a client that uses Client Managers
  **can** be signed off; the sign-off and the status carry `warning: "no_client_manager"`.
  Invoicing will decide what to do with these.
- **S9. Revoke and re-sign.**
  - Revoking needs a reason and is refused while the period's run is approved or paid
    (`signoff_locked`, 409); it is allowed again after a reopen.
  - **Amended 2026-12-20 (ADR 015, A1):** while the run is approved or paid, signing **may replace
    a stale active sign-off** (the automatic "re-signed" revoke plus a new sign-off), because a
    sign-off is hours-only and changes nothing in the run, and a Client Manager correction after
    approval must be fixable without a payroll reopen. A group with no sign-off can be signed,
    and a current one returns as before. Only the **manual** revoke stays refused
    (`signoff_locked`) until a reopen.
  - A group with no lines cannot be signed (`signoff_group_empty`, 400).
  - A sign-off that includes the signer's own sessions is allowed and says so
    (`includes_own_sessions: true`, kept in the record).
  - Re-signing a stale group revokes the old sign-off (reason "re-signed") and creates a new
    one in one transaction. Signing a group that is already current changes nothing.

## Model

`JobPeriodSignOff` (`payroll.0004`, one additive migration): `job` (PROTECT),
`client_manager` (nullable, PROTECT), `period_start`, `period_end`, `status`
(`active`/`revoked`), `signed_by`, `signed_at`, `snapshot` and `totals` (JSON),
`includes_own_sessions`, `revoked_by`, `revoked_at`, `revoke_reason`.

- At most one **active** sign-off per (job, client manager, period start), nulls equal
  (`nulls_distinct=False`, a partial unique index).
- A revoked sign-off needs `revoked_by`, `revoked_at` and a non-blank reason; an active one has
  none of them.
- Immutable except one `active → revoked` change: the model refuses any other `save()` and every
  `delete()`; the QuerySet refuses `update()` and `delete()`; the admin is read-only.

## Concurrency

Sign-off and revoke take the **exclusive** payroll lock, like every payroll write. Two Admins
signing the same group at once give exactly one active sign-off (the second finds it current),
and a sign-off never interleaves with an approval.

## Consequences

- Approval is the Admin's checkpoint, and approval itself stays with `payroll.manage` (a Manager
  can approve once the Admin has signed everything).
- A correction after approval makes the sign-off stale but changes nothing in the run; an Admin
  re-signs the group (S9, amended), with no reopen. Only a manual revoke needs a reopen.
- Open for invoicing: what to do with no-manager groups, and with groups that became stale
  after approval.
