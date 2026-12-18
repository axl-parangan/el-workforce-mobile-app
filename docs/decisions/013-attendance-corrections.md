# ADR 013: Attendance corrections

- Status: Accepted (2026-12-09), with decisions Q1 and Q2 and additions A1–A3.
  Backend implemented (CP-5b); the mobile app follows (CP-5c).
- Builds on:
  - ADR 003 (batches and punches are never modified);
  - ADR 008 (work dates);
  - ADR 005 (payroll, R4 and R8);
  - ADR 011 (capabilities).

## Context

Until now a wrong or missing punch could not be fixed. A forgotten clock-out
left a session open and blocked the next clock-in (T1). Office entries cannot
be backdated.

The capability `attendance.request_correction` existed but was unused.

## Decision

### Model: `AttendanceCorrection` (append-only)

- **Fields:**
  - `session`;
  - `kind`: `clock_in`, `clock_out` or `close_open_session`;
  - `original_time`: a snapshot of the effective time being replaced. It is
    null only for `close_open_session`.
  - `requested_time`;
  - `reason`: trimmed, at least 10 characters;
  - `travel_minutes` (nullable): `clock_out` and `close_open_session` only
    (never `clock_in`), 0–480 in steps of 5, as at a clock-out;
  - `requested_by`;
  - `status`: `pending`, `approved`, `rejected` or `withdrawn`;
  - `decided_by`, `decided_at` and `decision_note` (required to reject);
  - `created_at`.
- **Immutability:** a row leaves `pending` once and is then immutable. The
  model refuses `save()` and `delete()`, the QuerySet refuses `update()` and
  `delete()`, and the admin is read-only.
- **Database constraints:**
  - `timekeeping_correction_kind_valid`
  - `timekeeping_correction_status_valid`
  - `timekeeping_correction_reason_min_length`
  - `timekeeping_correction_travel_only_on_clock_out_kinds` (null for
    `clock_in`; migration `0007` replaced `…_travel_only_when_closing`)
  - `timekeeping_correction_travel_in_range_and_steps`
  - `timekeeping_correction_original_matches_kind`
  - `timekeeping_correction_one_pending_per_session` (a partial unique index)
  - `timekeeping_correction_decision_fields`:
    - pending: no decision fields set;
    - approved or rejected: `decided_by` and `decided_at` set;
    - withdrawn: only `decided_at` set.
  - `timekeeping_correction_reject_needs_note`

### Effective times

Punches and batches are never modified. A session's times are:

- **effective clock-in**: the `requested_time` of the latest **approved**
  `clock_in` correction (latest by `decided_at`, then `id`); otherwise the
  clock-in punch.
- **effective clock-out**: the latest approved `clock_out` or
  `close_open_session` correction; otherwise the clock-out punch; otherwise
  null.

`timekeeping.selectors.attendance.with_session_times` (it replaced
`with_punch_times`) is the **only** place that turns punches into session
times; a test enforces this. It annotates:

- `clock_in_at` and `clock_out_at` (effective);
- `punch_clock_in_at` and `punch_clock_out_at` (as recorded);
- `is_corrected`, `has_pending_correction` and `has_clock_out_correction`.

Every reader uses it:

- session payloads and ordering;
- crew status;
- the open-session checks;
- overlap checks on new punches;
- the workday selector and `evaluate_workday`;
- payroll lines;
- the CSV export;
- the **workday finish time**, which is the effective clock-out of the
  session that finished the day.

The work date is stored at clock-in and never changes, because a correction
may not move it (ADR 008 unchanged).

### `close_open_session`

- It applies to an **open** session only. Approval marks the session closed
  and its effective clock-out is the requested time. No punch is created.
- The employee can then clock in again.
- A late offline clock-out for that session is refused as `no_open_session`
  and listed on the correction detail (A3).
- A session closed this way does not finish the workday, so no lunch is
  deducted (a lunch correction can add one: see the lunch addendum).
- **Travel (revised for go-live, G2).** A request or direct correction of kind
  `clock_out` or `close_open_session` may carry `travel_minutes`, asked as at a
  clock-out. A wrong travel answer at clock-out can now be fixed without
  rejecting the whole session.
  - **Effective travel** (`effective_travel_minutes`) = the travel of the
    **latest approved** `clock_out` or `close_open_session` correction that set
    `travel_minutes`, otherwise the clock-out punch's answer. A correction that
    gives no travel never overrides the punch's answer. A session closed by
    correction has no punch, so only its correction supplies travel.
  - It is paid after approval, never while the request is pending, and never
    after a rejection or withdrawal. A draft run that was generated before the
    approval is stale (the line's travel changed) and must be regenerated.
  - A `clock_out` correction may keep the **same clock-out time** and change
    only the travel. `correction_no_change` applies only when neither the
    time nor the travel would change.
  - `clock_in` with travel is refused (`correction_travel_not_allowed`).
- **Rejected sessions (G1).** A rejected session is never paid, so it cannot
  clash with a correction: the overlap check ignores sessions whose review is
  `rejected` (a rejected mistaken punch must not block the real fix).
  The reverse is guarded: **re-approving** a rejected session (any decision
  other than `rejected`) is refused with **409 `session_overlaps_session`**
  (`details.overlapping_session_id`) when its effective times overlap another
  non-rejected session of the same employee, otherwise reversing the rejection
  would pay the same time twice. `review_session` now takes the employee row
  lock (payroll, employee, session: the same order as corrections and punches),
  so a correction and a review decision on the two sessions cannot both
  succeed.
- **Punches ignore rejected sessions too (T2).** The overlap check on new
  punches (`_sessions_overlapping`) uses the same rule
  (`selectors.attendance.exclude_rejected`, also behind the correction check),
  so a late offline clock-in inside a rejected session's window, or a clock-out
  that spans one, is accepted. A session that was approved or never reviewed
  still blocks. Re-approving the rejected session afterwards is refused with
  `session_overlaps_session`.

### Rules

| Rule | Refusal |
|---|---|
| Requests (`attendance.request_correction`) are for your **own** sessions only. Crew Leaders cannot request for their crew (Q2). | 404 |
| Approve, reject and direct corrections need `attendance.review` (Managers and Admins). | 403 `permission_denied` |
| Nobody decides, or directly applies, a correction to their own session. | 403 `cannot_correct_own_session` |
| Only the requester can withdraw a pending request. | 403 `correction_not_requester` |
| At most one pending request per session. A direct correction is also refused while one is pending. | 409 `correction_already_pending` |
| Deciding or withdrawing a request that is no longer pending. | 409 `correction_not_pending` |
| `close_open_session` is for an open session; `clock_out` is for a closed one. | 400 `correction_kind_invalid` |
| The time is not in the future. | 400 `correction_time_in_future` |
| The clock-out stays after the clock-in. | 400 `correction_out_of_order` |
| A corrected clock-in stays on the session's work date (Toronto). | 400 `correction_changes_work_date` |
| No overlap with the employee's other **non-rejected** sessions (touching is allowed). | 409 `correction_overlaps_session` |
| The session stays 16 hours or less. | 400 `correction_too_long` |
| The time or, for a `clock_out`, the travel must differ from the current effective one. | 400 `correction_no_change` |
| A reason of at least 10 characters; a note to reject; travel outside 0–480 or not in steps of 5. | 400 `validation_error` |
| Travel on a `clock_in` correction. | 400 `correction_travel_not_allowed` |
| Re-approving a rejected session whose times overlap another non-rejected session. | 409 `session_overlaps_session` (review) |
| Not a session with a line in an approved or paid run. A draft is allowed; approving it is then refused as stale (F1). | 409 `session_in_locked_payroll` |

- **When the rules are checked:** when a request is made, and again when it
  is approved. If approval fails a rule, the request stays pending.
- **Direct corrections:** a Manager or Admin may correct someone else's
  session directly, with a reason. It is recorded as requested and approved
  by them.

**Lock order:** the shared payroll lock, then the employee row, then the
session row, then the correction row. Punches lock the employee and then the
session, reviews take the shared payroll lock and then the session, and
payroll writes take the exclusive lock. So:

- corrections serialise with punches and reviews;
- a correction decision never interleaves with a payroll approval;
- approve, reject and withdraw of one request cannot both succeed.

### Payroll and review

- **A pending correction holds the whole day back** (the incomplete reason
  `correction_pending`).
- **An approved correction** changes hours only through the effective times.
- **A rejected or withdrawn correction** changes nothing.
- **Q1:** an approved `clock_out` or `close_open_session` correction releases
  a day held back by `clock_out_rejected`, exactly as a review decision does
  (ADR 005, R4). A `clock_in` correction does not release it.
- **`review_status` is independent.** A review decides whether a session is
  paid at all; a correction decides its times. Approving a correction never
  invents a review decision.
- **`needs_review` and the Reports count** include sessions with a pending
  correction. Sessions whose `clock_out_rejected` was resolved by a
  correction drop out.
- **Session payloads** show both sets of times and the correction history:
  - `effective_clock_in_at` and `effective_clock_out_at`;
  - the original punches (`clock_in`, `clock_out`);
  - `corrected` and `has_pending_correction`;
  - `corrections`.

### Payload additions

- **A1:** correction payloads name `requested_by` and `decided_by` as
  `{id, name}` only, never an email address or phone number, for every role.
- **A2:** `requested_after_seconds` is the request's `created_at` minus:
  - the original clock-in, for `clock_in`;
  - the original clock-out, for `clock_out`;
  - the session's effective clock-in, for `close_open_session`.
- **A3:** the staff correction detail lists `late_refused_clock_outs`:
  refused clock-outs of the session's employee, on the session's assignment
  or job, received after the request was made. Each has `captured_at`,
  `received_at` and the refusal code.

### API, migration and release

- **API:** see `docs/api/timekeeping.md`, "Attendance corrections". There are
  no new capabilities.
- **Migration:** `timekeeping/0006` adds the table only.
- **Release order:**
  1. Ship the backend first. The new payload fields are additive, and older
     apps ignore them.
  2. Ship the mobile update (CP-5c) soon after, because older apps show the
     original punch times.

## Consequences and follow-ups

- **Stuck open sessions (T1)** can now be closed, by a request or a direct
  correction.
- **Not covered, follow-ups:**
  - ~~lunch corrections (W-a)~~, done in the lunch addendum below;
  - pay adjustments after a run is paid;
  - moving a session to another work date;
  - Crew Leaders requesting on behalf of their crew.

## Addendum: Lunch corrections (W-a, CP-9; accepted 2026-12-17)

Status: **accepted** (CP-9a design, CP-9b built). L1–L5 are the brief's
decisions; C1–C4 below were added on approval. A lunch correction reuses everything above (request, withdraw,
approve, reject, direct, capabilities, "never your own", lock order,
append-only guards) and changes pay only.

### Model (migration `timekeeping/0008`, additive, no data change)

- `CorrectionKind.lunch`. New nullable `requested_lunch` and `original_lunch`
  (`paid`/`unpaid`; `original_lunch` null = the day had no choice).
- `requested_time` becomes **nullable** (a relaxed `NOT NULL`, see Q1).
  `original_time` for `lunch` is a snapshot of the carrying session's
  effective clock-out, used only for A2 ("N days after"), so
  `original_matches_kind` is unchanged.
- Checks: `kind_valid` gains `lunch`; new `…_lunch_fields_match_kind`
  (`lunch` ⇒ `requested_lunch` set and `requested_time` null; otherwise
  `requested_lunch` and `original_lunch` null and `requested_time` set); new
  `…_lunch_values_valid`. `…_travel_only_on_clock_out_kinds` already forbids
  travel on `lunch`. The one-pending-per-session index stays.

### Carrying session and effective values

- **Carrying session (L2):** chosen by the server, after the employee row
  lock: the closure's final session if it is closed and not rejected, else the
  day's closed, non-rejected session with the latest effective clock-out (then
  highest id). None ⇒ `correction_kind_invalid`.
- **Effective lunch (L3)** = latest approved `lunch` correction of the employee's
  sessions on that work date (by `decided_at`, `id`), else `WorkdayClosure.lunch`,
  else none. **Finishing session for R7** = the closure's final session, else the
  correction's session. SQL expressions next to `effective_clock_out`
  (`selectors/attendance.py`), exposed by `with_workday`, which becomes the one
  place. A correction attached to a session that is later rejected still counts:
  it is a day-level choice, and a rejected finishing session is skipped by R7.
- A lunch correction never creates or edits a `WorkdayClosure` and never
  affects `blocks_clock_in`.

### Readers of the lunch choice

| Reader | Change |
|---|---|
| `payroll.selectors.workdays.workday` | reads the annotated effective lunch (no closure query) |
| `payroll.selectors.runs.calculate_period` | lunch and final session from the day's sessions' `with_workday` annotations; its closure query goes |
| `runs.lunch_shortfall_days` | "unpaid" means effective unpaid |
| session payloads (`workday`) | `lunch` = effective; adds `recorded_lunch`, `lunch_corrected`, `carries_lunch`; present when a closure or an effective lunch exists; `finished`, `finished_at`, `is_final_session` stay closure-based; new `lunch_correction_pending` |
| status `finished_workday` | display `lunch` = effective; finishing logic stays raw |
| readiness, job view, run summary, detail and TIME LOG CSV | via the lines and `is_corrected` (counts `lunch`), so "Corrected" is true for the carrying session |
| unchanged (raw closure, by design) | the finishing clock-out itself: `item_result_data`, idempotent-retry check (`attendance.py`), `closure_for`, `blocks_clock_in`, `finished_at` |

A guard test fails if any other module under `apps/` reads `WorkdayClosure.lunch`.

### Payroll effects and rules

- Pay moves through `lunch_deduction_seconds` per line, so the stale-draft check
  catches an approved lunch change. A **pending** lunch correction holds the whole
  day back (`correction_pending`).
- **Locked runs (L4):** if **any** session of the employee-day has a line in an
  approved or paid run, request, approve and direct are refused
  (`session_in_locked_payroll`, run in `details`). A draft is allowed.
- **One pending per employee-day:** checked under the employee row lock (the
  per-session index still applies). `correction_no_change` when the requested lunch
  equals the effective one.

### Edge cases

- **Attached session later rejected:** the correction stays effective (above).
  A new request picks the next eligible session.
- **Time and lunch corrections on one day:** independent. A pending time
  correction on the carrying session blocks a lunch request
  (`correction_already_pending`); on another session it does not. The deduction is
  `min(30 min, elapsed)` of the corrected times.
- **Group clock-out:** each employee has their own closure, so each day is
  corrected alone; the batch is untouched.
- **`lunch_not_fully_deducted`:** a day with a session in a locked run cannot be
  lunch-corrected, so a flagged day keeps its flag. A corrected, unlocked day is
  recalculated in one go and has none.

### API, mobile, errors

- **API:** `POST timekeeping/workdays/{work_date}/lunch-correction/`
  `{requested_lunch, reason}` (employee, own day; the server picks the session).
  The session endpoints (request and direct) also accept `kind=lunch` with
  `requested_lunch` and no `requested_time`; the session only identifies the day.
  Payloads add `requested_lunch`, `original_lunch`; `session_id` is the carrying
  session; `requested_time` is null.
- **Mobile:** session details get a "Lunch for this day" card (current choice,
  "Change lunch", Paid or Unpaid with nothing preselected, reason, status,
  withdraw). Corrections list and detail show "Lunch: Unpaid → Paid". Staff
  session screen: direct correction. Online only.
- **Errors:** no new codes: `correction_already_pending`, `session_in_locked_payroll`,
  `correction_no_change`, `correction_kind_invalid` (no eligible session),
  `cannot_correct_own_session`, `validation_error` (lunch missing, or a time sent).

### Changes made on approval (C1–C4), and what was built

- **Q1 approved:** migration `timekeeping/0008` makes `requested_time` nullable (a
  relaxed `NOT NULL`, no data change) together with the lunch fields and checks. Every
  existing check is kept (`kind_valid` is re-created with `lunch`); the new
  `lunch_fields_match_kind` makes `requested_time` required for every other kind.
- **C1, `corrected` split:** `times_corrected` (an approved `clock_in`, `clock_out` or
  `close_open_session` correction) and `lunch_corrected` (an approved `lunch` correction
  attached to this session). `corrected` = either (unchanged meaning for the CSV
  "Corrected" column). Mobile: "Corrected (was …)" only for `times_corrected`; a separate
  "Lunch corrected" badge, with "was Unpaid/Paid" when a choice had been recorded.
- **C2, re-checks:** approving or directly applying a lunch correction re-checks, at that
  moment, the day lock, `correction_no_change` against the current effective lunch, and that a
  carrying session exists. A refused approval leaves the request pending.
- **C3, blocked requests:** a lunch request refused because the carrying session has a
  pending time correction (or the day a pending lunch correction) answers
  `correction_already_pending` with `details {blocked_by: "time_correction" | "lunch_correction",
  correction_id}`. The app says "A time correction for this day is waiting for a decision.
  Change the lunch after it is decided."
- **C4:** a day with no closure and no lunch correction shows "No lunch recorded (the day
  was not finished)"; a request then adds the choice.
- **Built as designed, with one rename:** the day-level flag in the `workday` block is
  `lunch_was_corrected` (the session-level `lunch_corrected` means "attached to this
  session"). `with_effective_lunch` (payroll) and `with_workday` (payloads) are the one place
  the lunch is worked out; `payroll.selectors` no longer reads the closure at all. The guard
  tests (`apps/payroll/tests/test_lunch_readers.py`) pin every place that may read
  `WorkdayClosure` and where `closure.lunch` may be read raw.

## Addendum: Client Manager corrections (CP-10b, 2026-12-17)

A fourth correction kind, `client_manager`, changes which Client Manager a session's time is for
([ADR 012](012-client-billing.md), Phase 4 revised). Same workflow, capabilities and "never your
own" rule; differences:

- **Attached to the session itself**, with `requested_client_manager` and
  `original_client_manager` (`requested_time` is null; `original_time` is the clock-in, for A2).
  It can only pick a manager, never clear one.
- **Pay-neutral.** It is never refused for a payroll lock (allowed on paid sessions), never holds a
  day back, is not part of `has_pending_correction` or "Needs review", is not in `is_corrected`,
  and never makes a draft stale. The one-pending index is split in two so it neither blocks nor is
  blocked by a pay correction.
- Needs `Client.uses_client_managers` and an **active** manager of the job's client
  (`correction_client_manager_invalid`, `correction_kind_invalid`), differing from the effective
  one (`correction_no_change`); all re-checked at approval, where a refusal leaves it pending.
- A job sign-off never blocks a correction: it goes stale and an Admin re-signs (ADR 014, S6).
  Issued invoices will lock in the invoicing phase.
- **Direct, crew-wide:** `apply_to_batch` (see ADR 012). Checks: `timekeeping_correction_kind_fields_match`
  (each kind has exactly its own fields; replaces `lunch_fields_match_kind`),
  `…_one_pending_per_session` (pay kinds) and `…_one_pending_client_manager_per_session`.
