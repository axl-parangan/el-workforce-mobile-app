# Timekeeping API (Phase 1)

Base path: `/api/v1/`. All endpoints require `Authorization: Bearer <access token>`.
Errors use the standard envelope (`docs/api/README.md`).

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| POST | `timekeeping/clock-in/` | Every role, with an employee record | Clock yourself in |
| POST | `timekeeping/clock-out/` | Every role, with an employee record | Clock yourself out |
| POST | `timekeeping/group-clock-in/` | LeadHand (jobs they manage), Manager, Admin | Clock several employees in |
| POST | `timekeeping/group-clock-out/` | LeadHand (jobs they manage), Manager, Admin | Clock several employees out |
| POST | `timekeeping/sync/` | As for the event types above | Upload the offline queue |
| GET | `timekeeping/status/` | Every role, with an employee record | Am I clocked in? |
| GET | `timekeeping/sessions/` | Every role, with an employee record | My attendance history (paginated; always personal) |
| GET | `timekeeping/sessions/{id}/` | Every role, with an employee record | One of my sessions (404 if not mine) |
| GET | `timekeeping/jobs/{job_id}/crew/` | LeadHand (jobs they manage), Manager, Admin | Assigned crew and who is clocked in |
| GET | `staff/attendance/` | LeadHand (jobs they manage), Manager, Admin | Attendance records |
| GET | `staff/attendance/exceptions/` | LeadHand (jobs they manage), Manager, Admin | Sessions still pending review (left from before flags became informational) |
| GET | `staff/attendance/rejected-events/` | LeadHand (jobs they manage), Manager, Admin | Rejected punches (sync exceptions) |
| GET | `staff/attendance/{id}/` | LeadHand (jobs they manage), Manager, Admin | Session with review history |
| POST | `staff/attendance/{id}/review/` | Manager, Admin; **never your own timesheet** | Approve or reject a session |
| POST | `timekeeping/sessions/{id}/corrections/` | Every role (`attendance.request_correction`), **own sessions only** | Request a correction |
| GET | `timekeeping/corrections/` | Every role (`attendance.request_correction`) | Corrections of my sessions |
| POST | `timekeeping/corrections/{id}/withdraw/` | The requester | Withdraw a pending request |
| GET | `staff/attendance/corrections/` | Manager, Admin (`attendance.review`) | Corrections (`?status=`, `?employee_id=`) |
| GET | `staff/attendance/corrections/{id}/` | Manager, Admin | One correction, its session, late refused clock-outs |
| POST | `staff/attendance/corrections/{id}/approve/` | Manager, Admin; **never your own session** | Apply a pending correction |
| POST | `staff/attendance/corrections/{id}/reject/` | Manager, Admin; **never your own session** | Refuse it, with a note |
| POST | `staff/attendance/{id}/corrections/` | Manager, Admin; **never your own session** | Correct a session directly |

**A LeadHand manages a job** when they are its `lead_hand` **and** hold an
active assignment on it (ADR 011). Managers and Admins work company-wide.
Records outside the caller's scope return 404.

## Concepts

- **Event.** One clock-in or clock-out action performed on a device, with a
  client-generated `event_id` (UUID). It is stored as an `AttendanceBatch`.
- **Result.** The outcome for one employee in an event, stored as an
  `AttendanceBatchItem`. A result is `accepted` or `rejected`, and has a
  stable `code`.
- **Session.** One employee's attendance on one job, from clock-in to
  clock-out (`WorkSession`). A group punch always creates separate sessions:
  one per employee.
- **Times.**
  - `captured_at` is the device time of the punch. It must include a UTC
    offset, and it is the time used for the session.
  - `received_at` is when the server received the punch. It is stored
    separately and never replaces the device time.
  - `work_date` is `captured_at` converted to the company timezone
    (`America/Toronto`). The phone's timezone never matters.
  - Responses render times in the company timezone.

## Request body

The same fields are used by every punch endpoint and by each sync event.

```json
{
  "event_id": "6f1c1d2e-4b0a-4f57-9d55-1d0f3a2b7c10",
  "job_id": 12,
  "captured_at": "2026-03-10T08:00:00-04:00",
  "location": {"latitude": 43.6431, "longitude": -79.3871, "accuracy_meters": 8.5}
}
```

| Field | Rules |
| --- | --- |
| `event_id` | Required UUID, generated once per event on the device. It is the idempotency key. |
| `job_id` | Required, and must be an existing job. For clock-out, it is the job of the open session. |
| `captured_at` | Required ISO 8601 datetime **with** a UTC offset. Naive times are rejected with a 400. |
| `location` | Optional. Omit it or send `null` when no fix is available. It is **never** validated strictly: bad values are discarded and flagged (see Location flags below). |
| `employee_ids` | Group and sync events only: 1–100 unique employee ids. Individual endpoints **ignore** it, because the employee always comes from the token. |
| `action_type` | Sync events only: `clock_in` or `clock_out`. |
| `reason` | Group and sync events only. Optional, at most 500 characters, and stored as `entry_reason`. It is mainly for administrative entries. |
| `finish_workday` | Clock-outs only, optional (see *Finishing the workday*). Self punch: `{"lunch": "paid"\|"unpaid"}`. Group punch: `{"employees": [{"employee_id": 4, "lunch": "paid"}, …]}` with exactly one choice per `employee_ids` entry. Never defaulted; anything else is a 400. |
| `travel_minutes` | Clock-outs only, optional (see *Travel time*). How long the travel to the site took, in minutes: an integer from 0 to 480 in steps of 5; `0` means no travel, `null` or omitted means not answered. A group clock-out gives one value, copied to every employee's result. A non-null value on a clock-in is a 400. |
| `client_manager_id` | Clock-ins only, optional ([ADR 012](../decisions/012-client-billing.md), Phase 4 revised). The Client Manager the time is for; **one per group punch**. `null` ("Not sure") and an omitted field (old queued events) both mean no choice. **It never rejects a punch:** a value that is not a positive integer is ignored, and an unknown, inactive or another client's manager, or a job whose client does not use Client Managers, leaves the validated choice empty while the raw id is kept (K1). A non-null value on a clock-out is a 400. Whoever performs the clock-in may choose (`attendance.choose_client_manager`, all four roles). A retry (same `event_id`) with a different raw id is an idempotency conflict. |

A request is rejected with **400** only when it is structurally invalid:
- a missing or malformed `event_id`
- an unknown job
- a missing or naive `captured_at`
- bad `employee_ids`
- an unknown `action_type`

Nothing is stored for a 400.

## Response: the event result

All punch endpoints return the same shape, also used inside sync results.
It is built from stored data only, so a retry returns an identical body,
apart from `replayed`.

```json
{
  "event_id": "6f1c1d2e-4b0a-4f57-9d55-1d0f3a2b7c10",
  "batch_id": 431,
  "action_type": "clock_in",
  "source": "mobile_online",
  "job": {"id": 12, "job_number": "J-100", "name": "Warehouse fit-out"},
  "performed_by": {"id": 7, "email": "lee@example.com"},
  "captured_at": "2026-03-10T08:00:00-04:00",
  "received_at": "2026-03-10T08:00:02-04:00",
  "entry_reason": "",
  "location": {
    "status": "verified",
    "flags": [],
    "requires_review": false,
    "latitude": "43.643100",
    "longitude": "-79.387100",
    "accuracy_meters": "8.50",
    "distance_meters": "55.60"
  },
  "results": [
    {
      "employee": {"id": 3, "name": "Wendy Worker"},
      "status": "accepted",
      "code": "clocked_in",
      "message": "Clocked in at 2026-03-10 08:00 EDT.",
      "session_id": 88,
      "punch_id": 140,
      "processed_at": "2026-03-10T08:00:02-04:00"
    }
  ],
  "replayed": false
}
```

### Result codes

| Code | Status | Meaning |
| --- | --- | --- |
| `clocked_in` | accepted | A new session was opened |
| `clocked_out` | accepted | The open session was closed |
| `employee_inactive` | rejected | The employee is inactive (clock-in only) |
| `job_not_active` | rejected | The job's status is not active (clock-in only) |
| `no_active_assignment` | rejected | The employee has no active assignment to the job |
| `assignment_not_in_effect` | rejected | The work date is outside the assignment's start and end dates |
| `already_clocked_in` | rejected | The employee has an open session, on this job or another one |
| `no_open_session` | rejected | There is nothing to clock out of |
| `open_session_on_other_job` | rejected | The open session is on a different job |
| `clock_out_before_clock_in` | rejected | The clock-out time is before the session's clock-in time. The session is flagged `clock_out_rejected`. |
| `overlaps_existing_session` | rejected | The punch would overlap one of the employee's other sessions. On a clock-out, the session is flagged `clock_out_rejected`. |
| `workday_finished` | rejected | A clock-in at or after the finish time of that work date's finished workday |
| `workday_already_finished` | rejected | A finishing clock-out on a work date that is already finished. The session stays open; a plain clock-out still closes it. |

## Individual clock-in and clock-out

`POST timekeeping/clock-in/` and `POST timekeeping/clock-out/`

- The employee is always the authenticated user's employee record. A user
  without one gets **403** `no_employee_profile`.
- **201**: the event result, with one accepted result.
- A **rejected** punch is still stored, so retries are idempotent. It is
  returned as an error, with the full stored result in `details.result`:
  - **403** for `no_active_assignment`, `assignment_not_in_effect` and
    `employee_inactive`
  - **409** for every other rejection code

  ```json
  {"error": {"code": "already_clocked_in",
             "message": "Already clocked in to job J-100 since 2026-03-10 08:00 EDT.",
             "details": {"result": {"event_id": "...", "results": [{"status": "rejected", "...": "..."}]}}}}
  ```

## Group clock-in and clock-out

`POST timekeeping/group-clock-in/` and `POST timekeeping/group-clock-out/`,
with an `employee_ids` list in the body.

**Who may call it.**
- A **LeadHand**, for a job they manage. They must be the job's `lead_hand`
  and hold an active assignment on it. Otherwise the response is **403**
  `not_job_lead_hand` and nothing is stored.
- An **Admin or Manager**, for any employee on any job.
- **Employees** get **403** `permission_denied`. Through sync, they get
  `group_attendance_not_allowed`.

**How it works.**
- Each employee is validated independently against their own active
  assignment and attendance state. One failure never affects the others.
- Each accepted employee gets their own punch and session, and the batch
  records the caller as `performed_by`.
- The location is the caller's device fix, assessed once for the whole
  batch.
- To clock themselves in, a caller includes their own employee id, or uses
  the individual endpoint. They need an active assignment to the job either
  way; none is created automatically.
- **201** with one result per employee, including partial rejections.
  Repeating the request with the same `event_id` returns the same body,
  with `replayed: true`.

### Administrative entries (Admin and Manager)

When an Admin or Manager records attendance for **anyone other than
themselves**:

- The batch's `source` is `admin_entry`. This applies online and through
  sync, where it replaces `mobile_offline_sync`.
- An optional `reason` is stored and returned as `entry_reason`.
- The location is stored for reference, but **never flags the session**,
  because the entry may be made from an office. `location.requires_review`
  is `false`.
- Each employee's active assignment is still required.
- **The entry must be current.** If `captured_at` is more than 15 minutes
  (`ATTENDANCE_ADMIN_ENTRY_MAX_AGE_SECONDS`) before the server receives it,
  the response is **400** `admin_entry_not_current` and nothing is stored.
  Through sync, that event's result is an `error` with the same code. Past
  times will be handled by the future correction workflow.

An Admin or Manager punching only themselves is a normal self punch:
its source is `mobile_online` or `mobile_offline_sync`, and the normal
location flags apply.

## Offline synchronisation

`POST timekeeping/sync/` with a body of up to 100 events:

```json
{"events": [
  {"event_id": "…", "action_type": "clock_in",  "job_id": 12, "captured_at": "2026-03-10T08:00:00-04:00", "location": null},
  {"event_id": "…", "action_type": "clock_out", "job_id": 12, "captured_at": "2026-03-10T12:00:00-04:00", "location": {"latitude": 43.6431, "longitude": -79.3871, "accuracy_meters": 12}},
  {"event_id": "…", "action_type": "clock_in",  "job_id": 12, "captured_at": "2026-03-10T08:05:00-04:00", "employee_ids": [4, 5, 9]}
]}
```

- **Ordering.** Events are processed in **device-time order**, whatever
  order they were queued or received in. An 08:00 clock-in and a 12:00
  clock-out uploaded together at 15:00 produce an 08:00–12:00 session.
  - **Equal device times:** clock-outs are processed before clock-ins (Q13),
    so a job switch recorded at one instant always works.
  - **Then** submission order.
- **Isolation.** Each event is processed in its own database transaction.
  An invalid or failing event never affects the others.
- **Response.** Always **200** for a well-formed envelope. The results come
  back in **submission order**, one per event:

| `status` | Meaning | What the device should do |
| --- | --- | --- |
| `processed` | Stored. `batch` holds the event result, with per-employee `accepted` or `rejected` results. | Mark it synced. Show rejected employees to the user, because they won't succeed on retry. |
| `invalid` | Structurally invalid; `error.details` has field errors. Nothing was stored. | Stop retrying; this is a bug or data problem. |
| `error` | The event is not allowed (`not_job_lead_hand`, `group_attendance_not_allowed`, `attendance_not_allowed`, `no_employee_profile`, `admin_entry_not_current`) or its `event_id` conflicts (`idempotency_key_conflict`). Nothing was stored. | Stop retrying. |

- An envelope that isn't an object with a non-empty `events` list of at most
  100 items gets a **400**.
- A network error or 5xx means nothing was stored for any event that hadn't
  finished processing. Retry the whole upload: events that were already
  stored replay their results, and the rest are processed.

### Idempotency

- `event_id` is unique across all attendance. Sending the same event again,
  online or through sync, by the same user and with the same job, action,
  time and employees, returns the stored result with `replayed: true`. It
  never creates anything new. The original `source` is preserved.
- The `finish_workday` choice and `travel_minutes` are part of the event: a
  retry with a different lunch or travel value (including adding or dropping
  it) is a different event.
- Re-using an `event_id` for a **different** event, or from a different user,
  returns **409** `idempotency_key_conflict`. Another user's event is never
  revealed.
- **Concurrent duplicates are safe.** The unique index makes the second
  request wait for the first to commit, and it then replays the first
  request's result.
- **One employee at a time.** All writes for an employee are serialised with
  a row lock, so two devices punching the same employee at once produce
  exactly one accepted result.

### Reconciliation rules

| Situation | Result |
| --- | --- |
| A clock-in while a session is open (any job) | `already_clocked_in` |
| A clock-in whose time falls inside one of the employee's closed sessions, **not counting rejected ones** (a rejected session is never paid; re-approving it later over the new time is refused with `session_overlaps_session`) | `overlaps_existing_session` |
| A late-arriving earlier session that does not overlap anything | Accepted normally |
| A clock-out earlier than the open session's clock-in | Rejected `clock_out_before_clock_in`; the session stays open and is flagged `clock_out_rejected` |
| A clock-out that would make the session overlap another, non-rejected session | Rejected `overlaps_existing_session`; the session stays open and is flagged `clock_out_rejected` |
| A device time more than 5 minutes ahead of server time (`ATTENDANCE_FUTURE_TOLERANCE_SECONDS`) | Accepted; flagged `future_timestamp` |
| A clock-in captured while the assignment was active, synced after a Manager ended it (Q6) | Accepted, if the punch is dated on or before the end date and was captured before the end was recorded |
| A clock-in captured after the assignment was ended, or on a cancelled assignment | `no_active_assignment` |

Rejected events stay visible to staff in `staff/attendance/rejected-events/`.

## Moving between job sites

An employee may work at several job sites in one workday. For example: clock
in at A at 07:00, clock out of A and into B at 10:30, clock out of B at
17:00, then return to A later.

- **Only one open session per employee, ever,** across all jobs and
  assignments. A clock-in while another session is open is refused with
  `already_clocked_in`, naming the open job. The attendance service enforces
  this under a lock on the employee row, which every punch path takes. The
  database itself only guarantees one open session per assignment; a
  database-level rule per employee is deferred (Q15).
- **To move:**
  1. Clock out of A. The session closes against A's original assignment. A
     clock-out naming the wrong job is refused with
     `open_session_on_other_job`.
  2. Clock in at B. This needs an active assignment at B.

  The same instant (A until 10:30, B from 10:30) is allowed, because
  touching sessions don't overlap.
- **Several completed sessions per work date are normal,** including two or
  more on the same job and assignment when the employee returns. Each
  session keeps its own punches, times and location assessment.
- **Moving never ends, cancels or changes either assignment.**
- **Group punches.** A LeadHand can only close sessions on jobs they manage.
  The employee themselves, the LeadHand who manages the original job, or a
  Manager or Admin closes the session there (Q14).
- **Offline.** Queue the clock-out at A, then the clock-in at B. The upload
  can be in any order, and equal times are handled by the ordering rule
  above. Retries replay stored results and never create duplicate sessions
  or punches.

## Travel time

Approved 2026-12-09; it replaces the planned yes/no travel answer (ADR 012,
CB8).

- **Every clock-out asks how long the travel to the site took**: clock out
  of this job only, the clock-out half of a job switch, Finish workday, and
  group clock-outs. The app asks it before the lunch question.
- **Stored per employee** on the clock-out's batch item
  (`AttendanceBatchItem.travel_minutes`, migration `timekeeping/0005`). The
  database also enforces 0–480 in steps of 5.
- **Responses.** Each result has `travel_minutes`. Sessions (own and staff
  views) have `travel_minutes`: the value given at the clock-out that closed
  the session, or `null` (open sessions, no answer, older app versions).
- **A rejected clock-out keeps its answer** on its item, so a retry with a
  different value is an idempotency conflict, unlike a rejected
  `finish_workday` (W-d).
- **Pay** (payroll MVP): travel is paid at the employee's normal rate and
  added after the lunch deduction (`payable = eligible elapsed − lunch +
  travel`). Not answered counts as 0. Travel on a rejected session is not
  paid.
- **Older app versions** never send it; their clock-outs store `null`.

## Finishing the workday

Approved 2026-11-21. A clock-out that moves the employee to another job is a
plain clock-out. Only a clock-out that sends `finish_workday` finishes the
workday and records the lunch arrangement.

- **Who.** Employees finish their own workday with a self clock-out.
  LeadHands (jobs they manage) and Managers/Admins finish other employees'
  workdays with a group clock-out, giving **each** employee their own lunch
  choice. This covers employees without app accounts. Group permissions are
  unchanged.
- **Stored** as one `WorkdayClosure` per employee and work date, created only
  when the clock-out is accepted. Its work date is the closed session's
  work date. Punch and session times are never changed.
- **Responses.** Each result has `workday`: `{"work_date", "lunch"}` when
  that clock-out finished the day, otherwise `null`. Sessions have
  `workday`: `{"finished", "lunch", "finished_at", "is_final_session"}` or
  `null`. `GET timekeeping/status/` has `finished_workday`:
  `{"work_date", "lunch", "finished_at"}` for today (company time), or `null`.
- **After finishing.** A clock-in at or after the finish time on that work
  date is rejected `workday_finished`. Earlier punches uploaded later are
  processed by the normal rules. A second finish is rejected
  `workday_already_finished`. Nothing reopens a finished day; corrections
  are a future Manager/Admin workflow.
- **Idempotency.** `finish_workday` is part of the event. A retry with the
  same choice replays; the same `event_id` with a different or missing
  choice is `idempotency_key_conflict`. The intent of a *rejected* finishing
  clock-out is not stored, so its retry replays the rejection either way;
  nothing was finalised.
- **Payroll** (`apps/payroll/services/calculations.py:
  calculate_workday_hours`, rule approved 2026-12-09): an **unpaid** lunch
  deducts **30 minutes**, once per workday across all sessions and jobs,
  capped at the elapsed time. A **paid** lunch deducts nothing and credits
  nothing. Days without a closure keep elapsed time with no deduction.
  Only eligible sessions count (closed and not rejected); see ADR 005.
- **Older app versions** never send `finish_workday` and are unaffected.

## Location flags

The location is assessed once per event against the job's geofence (ADR 004).
The geofence is a circle around the job's coordinates, 100 m by default.

| Location status / flag | When | Coordinates | Review |
| --- | --- | --- | --- |
| `verified` | Inside the geofence, accuracy ≤ 30 m | kept | no |
| `outside_geofence` | Outside the geofence | kept | yes |
| `low_accuracy` | Accuracy worse than 30 m | kept | yes |
| `accuracy_unknown` | Accuracy missing or invalid | kept | yes |
| `location_unavailable` | No coordinates sent | none | yes |
| `invalid_coordinates` | Malformed, partial or out-of-range coordinates | **discarded** | yes |
| `geofence_not_configured` | The job has no coordinates | kept | no |

- A location problem **never** rejects a punch.
- **Flags are informational** (ADR 012; ADR 004 amendment, implemented
  2026-12-09). A flag that "requires review" in the table above, and the
  `future_timestamp` and `clock_out_rejected` flags, are added to each
  affected session's `exception_flags`, without duplicates, but **never
  change `review_status`**. Sessions left `pending` from before keep that
  status. `location.requires_review` stays in the output for compatibility
  and is informational.
- Payroll counts a session when it is **closed and not rejected**; approval
  is not required. A day with an open session, or with a closed session
  flagged `clock_out_rejected` that no Manager or Admin has reviewed yet, is
  held back from payroll (ADR 005).

## Status, history and crew

- `GET timekeeping/status/` returns
  `{"employee": {...}, "clocked_in": true, "open_session": <session>|null}`.
- `GET timekeeping/sessions/` lists your sessions, newest first. Filters:
  `work_date_from`, `work_date_to` (YYYY-MM-DD) and `job_id`. It returns the
  standard paginated shape.
- A session looks like this:

```json
{
  "id": 88, "employee": {"id": 3, "name": "Wendy Worker"},
  "job": {"id": 12, "job_number": "J-100", "name": "Warehouse fit-out"},
  "work_date": "2026-03-10", "session_status": "closed", "review_status": "not_required",
  "exception_flags": ["outside_geofence"],
  "clock_in":  {"punch_id": 140, "at": "2026-03-10T08:00:00-04:00", "received_at": "…", "event_id": "…",
                "source": "mobile_offline_sync", "performed_by": {"id": 7, "email": "…"}, "location": {"…": "…"}},
  "clock_out": {"…": "…"},
  "duration_seconds": 14400, "reviewed_by": null, "reviewed_at": null
}
```

- `GET timekeeping/jobs/{job_id}/crew/` lists employees with an active
  assignment to the job: `has_account`, `assignment_id`, `clocked_in`, and
  the open session's job and `clock_in_at`. It is for the LeadHand group-clock screen. A
  LeadHand who doesn't lead the job gets a 404.

## Staff attendance and review

- Staff sessions (lists and detail) carry `payroll_status`: `unpaid`, or the
  status of the payroll run holding the session (`draft`, `approved`,
  `paid`). No amount is ever included. A cancelled run holds no lines, so
  its sessions are `unpaid` again. Employees' own session payloads do not
  carry it.
- The staff lists add the filters `employee_id`, `review_status`,
  `session_status`, `flagged` and `needs_review`. Each session also includes `reviews`,
  newest first.
- `flagged=true` lists sessions with any exception flag, whatever their
  review status (K4). Any other boolean value, or leaving it out, applies no
  filter; a non-boolean value is a 400.
- `needs_review=true` lists the sessions a reviewer should decide:
  - sessions still `pending`;
  - closed sessions flagged `clock_out_rejected` that are not yet resolved,
    by a review or by an approved clock-out correction;
  - sessions with a pending correction.

  All of these hold their day back from payroll. The app's
  Reports "Needs review" tile counts this list. Like `flagged`, only `true`
  filters.
- `exceptions/` lists sessions with `review_status = pending`. Flags no
  longer create such sessions, so it holds only sessions left pending from
  before (K4).
- `rejected-events/` lists rejected results with their event's device time,
  source, performer and code. Filters: `job_id`, `employee_id`.
- `POST staff/attendance/{id}/review/` (Manager or Admin) takes
  `{"decision": "approved"|"rejected", "reason": "…"}`.
  - **No one may review their own timesheet:** **403**
    `cannot_review_own_timesheet`, for approving and for rejecting.
    A Manager's or Admin's own attendance is reviewed by someone else.
  - `reason` is required and must not be blank.
  - Only **closed** sessions can be reviewed; an open one gets **409**
    `session_open`.
  - A **rejected** session can be approved again only while its effective
    times do not overlap another non-rejected session of the same employee:
    otherwise **409** `session_overlaps_session`, with
    `{"overlapping_session_id"}` in `details`. Rejecting again is always
    allowed.
  - A session on a line of an **approved or paid payroll run** can no longer
    be reviewed: **409** `session_in_locked_payroll`, with
    `{"payroll_run_id", "payroll_run_status"}` in `details`. A session in a
    **draft** run can be reviewed; approving that draft is then refused as
    stale until it is regenerated (see [payroll.md](payroll.md)).
  - Each decision appends a `WorkSessionReview`. These rows can't be edited
    or deleted.
  - The session's `review_status`, `reviewed_by` and `reviewed_at` show the
    latest decision.
  - Punches, batches, GPS data and exception flags are never changed.
  - **201** with the session and its full review history.

### Permissions

Permissions are defined centrally (ADR 011, `apps/accounts/authorization.py`)
and applied in `apps/timekeeping/api/permissions.py` and the scope selectors:

- **LeadHands** can view attendance, exceptions and rejected events only for
  jobs they manage. They cannot review.
- **Managers and Admins** have company-wide access and can review anyone's
  timesheet except their own.
- **Employees** have no staff access.

## Attendance corrections

Design: [ADR 013](../decisions/013-attendance-corrections.md). Punches and
batches are never modified. An **approved** correction overrides the punch
time wherever session times are used: payloads, overlap checks, workday
hours, payroll lines and the CSV export.

### Effective times in session payloads

- `clock_in` and `clock_out` are the punches **as recorded**, with their
  location.
- `effective_clock_in_at` and `effective_clock_out_at` are the times every
  calculation uses. Each is the latest approved correction of that kind,
  otherwise the punch.
- `duration_seconds` is computed from the effective times.
- `corrected` is true when an approved correction that can change pay exists:
  `times_corrected or lunch_corrected` (a Client Manager correction is pay-neutral and has its
  own flag, `client_manager_corrected`). `times_corrected` is true when an
  approved `clock_in`, `clock_out` or `close_open_session` correction changed
  this session's times; `lunch_corrected` when an approved `lunch` correction
  is attached to this session. `has_pending_correction` is true when one is
  waiting for a decision (pay kinds only), `lunch_correction_pending` when a lunch
  correction of this session's **day** is, and `client_manager_correction_pending` for a
  Client Manager one.
- `clock_in_batch_sessions` is how many sessions this session's clock-in created: 1 for an individual
  clock-in, more for a group clock-in (the app offers a crew-wide Client Manager correction then).
- `client_manager` is the Client Manager the time is for, `{id, name}` or `null`: the latest
  approved `client_manager` correction, else the choice on the clock-in batch.
- `corrections` lists the session's corrections, newest first.
- A corrected final clock-out also moves the workday's `finished_at`. Clock-ins
  are refused from the effective finish time onwards.

### Request: `POST timekeeping/sessions/{id}/corrections/`

```json
{"kind": "close_open_session", "requested_time": "2026-11-24T16:00:00-05:00",
 "reason": "Forgot to clock out at the site."}
```

- `kind`:
  - `clock_in`: for an open or closed session;
  - `clock_out`: for a closed session;
  - `close_open_session`: for an **open** session. On approval it closes the
    session, so the employee can clock in again.
- `requested_time` needs a UTC offset.
- `reason` is trimmed and must have at least 10 characters.
- `travel_minutes` (optional, `clock_out` and `close_open_session` only):
  travel to the site, 0–480 in steps of 5, as at a clock-out. Anything else is
  **400** (`validation_error`, or `correction_travel_not_allowed` on
  `clock_in`). An **approved** correction's travel overrides the clock-out
  punch's answer (the latest one wins; a correction without travel never
  overrides it), and supplies the travel of a session closed by correction,
  which has no punch. It is not paid while the request is pending, or after a
  rejection. Session payloads show the effective value as `travel_minutes`.
- A `clock_out` correction may keep the same time and change only the travel.
- **201** with the correction, status `pending`.
- Only your own sessions: anyone else's session is a **404**, including your
  crew's.

```json
{"id": 31, "session_id": 88, "kind": "close_open_session", "original_time": null,
 "requested_time": "2026-11-24T16:00:00-05:00", "reason": "Forgot to clock out at the site.",
 "travel_minutes": 45, "status": "pending", "requested_by": {"id": 3, "name": "Wendy Worker"},
 "decided_by": null, "decided_at": null, "decision_note": "",
 "created_at": "2026-11-25T07:10:00-05:00", "requested_after_seconds": 83400}
```

- `original_time` is the effective time being replaced; it is null for
  `close_open_session`.
- People are `{id, name}` only, never an email address or phone number.
- `requested_after_seconds` is how long after the time being corrected the
  request was made:
  - after the original clock-in, for `clock_in`;
  - after the original clock-out, for `clock_out`;
  - after the session's effective clock-in, for `close_open_session`.

### Lunch corrections (`kind=lunch`)

The paid/unpaid lunch chosen when finishing the workday cannot be changed by
a time correction. A lunch correction is about the **employee-day**, not a
session ([ADR 013](../decisions/013-attendance-corrections.md), lunch
addendum). It changes pay only: it never creates or edits the day's closure and
never finishes a day, so clock-ins stay allowed on an unfinished day and
refused on a finished one.

- **Day endpoint (employees, own days):**
  `POST timekeeping/workdays/{work_date}/lunch-correction/`
  `{"requested_lunch": "paid"|"unpaid", "reason": "..."}` → **201**, the
  correction. An invalid date is **404**; a bad value or a short reason **400**
  `validation_error`.
- **Session endpoints** (`POST timekeeping/sessions/{id}/corrections/` for an
  employee, `POST staff/attendance/{id}/corrections/` for a Manager or Admin)
  also take `{"kind": "lunch", "requested_lunch": "...", "reason": "..."}`
  with **no** `requested_time`. The session only identifies the day: the server
  always attaches the correction to the day's own **carrying session**.
  Sending a time with `lunch`, a lunch with another kind, no lunch for
  `lunch`, or no time for another kind is **400** `validation_error`; travel
  with `lunch` is `correction_travel_not_allowed`.
- **Carrying session:** the closure's final session if it is closed and not
  rejected, else the day's closed, non-rejected session with the latest
  effective clock-out. None (no sessions, only open or rejected ones) is **400**
  `correction_kind_invalid`.
- **Payload:** `kind: "lunch"`, `requested_lunch`, `original_lunch` (null when
  the day had no choice), `requested_time: null`, `session_id` = the carrying
  session, `original_time` = that session's effective clock-out (only so
  `requested_after_seconds` can say how late it came). Other kinds have
  `requested_lunch` and `original_lunch` null.
- **Effective lunch** = the latest approved lunch correction among the day's
  sessions, else the recorded choice, else none. A correction on a session that
  is later rejected still counts (it is a day-level choice).
- **Rules** (request, approve and direct; approve re-checks them and a refused
  approval leaves the request pending):
  - no session of the day has a line in an **approved or paid** run: **409**
    `session_in_locked_payroll` with `payroll_run_id` and
    `payroll_run_status` in `details`. A draft run is allowed and goes stale;
  - the requested lunch differs from the effective one: **400**
    `correction_no_change`;
  - one pending lunch correction per employee-day, and none while the carrying
    session has a pending time correction: **409** `correction_already_pending`
    with `details` `{"blocked_by": "time_correction" | "lunch_correction",
    "correction_id": ...}`;
  - never your own day (`cannot_correct_own_session`), as for time corrections.
- A **pending** lunch correction holds the employee's whole day back from
  payroll, like any pending correction.

#### The `workday` block

Session payloads' `workday` is present when the day has a lunch (a closure or
an approved correction), else null:

| Field | Meaning |
|---|---|
| `lunch` | the **effective** lunch |
| `recorded_lunch` | what the finishing clock-out recorded, or null |
| `lunch_was_corrected` | a lunch correction overrides the recorded choice |
| `finished`, `finished_at`, `is_final_session` | about the finishing clock-out only: a lunch correction does not finish a day |
| `carries_lunch` | this session takes the day's deduction first (R7) |

The finishing clock-out's own result (`workday` in the event result) and the
status's `finished_workday.work_date` stay as recorded; `finished_workday.lunch`
shows the effective lunch.

### Client Manager corrections (`kind=client_manager`)

Changes which Client Manager a session's time is for ([ADR 012](../decisions/012-client-billing.md)).
**Pay-neutral:** not refused for payroll locks, never holds a day back, never makes a draft stale.

- Request: `POST timekeeping/sessions/{id}/corrections/`
  `{"kind": "client_manager", "requested_client_manager_id": 7, "reason": "..."}`, with no time,
  lunch or travel. Direct: `POST staff/attendance/{id}/corrections/` with the same body.
- It picks a manager, it cannot clear one. The job's client must use Client Managers
  (`correction_kind_invalid`), the manager must be an **active** one of that client
  (**400** `correction_client_manager_invalid`), and differ from the effective one
  (`correction_no_change`). One pending per session (`correction_already_pending`,
  `details.blocked_by: "client_manager_correction"`); it does not block, nor is blocked by, a time or
  lunch correction.
- Payload: `requested_client_manager` and `original_client_manager` as `{id, name}` (null = none);
  `requested_time`, `requested_lunch` null; `original_time` is the clock-in.
- **Crew-wide (Managers and Admins, direct only):** add `"apply_to_batch": true` to correct every
  session the same clock-in batch created → **201** `{"count": 3, "results": [...], "skipped": [...]}`,
  one approved correction per **changed** session. A session already on the requested manager is
  **skipped**, not blocked: `skipped` lists it as `{"session_id", "employee": {"id", "name"},
  "code": "already_on_requested_manager"}`. If every session would be skipped the call is **400**
  `correction_no_change` (`details.skipped`). Any other refusal is all or nothing: **409**
  `correction_batch_blocked`, `details {"session_count", "blocked": [...], "skipped": [...]}` (each
  blocked entry has a `code`: `cannot_correct_own_session`, `correction_already_pending`,
  `correction_kind_invalid`, `correction_client_manager_invalid`, `correction_invoice_locked`), and
  nothing is written.
  `apply_to_batch` with another kind is **400** `validation_error`.
- A job sign-off never refuses it: the sign-off goes stale instead ([ADR 014](../decisions/014-job-signoff.md)).
- **An issued invoice locks it (ADR 015, I8): 409 `correction_invoice_locked`**, on request, approval,
  direct and crew-wide (a blocked entry with that `code`), when the session is on an issued invoice that
  isn't credited (`details.reason: session_on_invoice`), or when the move would land it on an issued,
  uncredited invoice of the target manager for the same client and period
  (`target_manager_invoiced`; only for a session already in an approved or paid payroll run).
  `details` names `invoice_numbers` and `session_ids`. Credit the invoice first.

### Decisions

- **Approve:** `POST staff/attendance/corrections/{id}/approve/` with
  `{"decision_note": "optional"}`. Every time rule is checked again first; if
  one fails, the request stays pending.
- **Reject:** `POST …/reject/` with `{"decision_note": "required"}`. Nothing
  changes.
- **Withdraw:** `POST timekeeping/corrections/{id}/withdraw/`, by the
  requester, while pending.
- **Direct correction:** `POST staff/attendance/{session_id}/corrections/`,
  with the same body as a request. It is applied at once and recorded as
  requested and approved by the caller.
- **Staff list:** `GET staff/attendance/corrections/` rows also carry `session`
  (`id`, `employee`, `job`, `work_date`, `session_status`), so a list can name
  the employee without more requests.
- **Staff detail:** `GET staff/attendance/corrections/{id}/` adds `session`
  (employee, job, work date, status) and `late_refused_clock_outs`. These are
  refused clock-outs of the session's employee and job, received after the
  request (`captured_at`, `received_at`, `code`), for information only.

### Errors

| Status and `code` | When |
| --- | --- |
| 404 | Requesting on someone else's session; an unknown session or correction |
| 403 `permission_denied` | Deciding or correcting directly without `attendance.review` |
| 403 `cannot_correct_own_session` | Deciding, or directly applying, a correction to your own session |
| 403 `correction_not_requester` | Withdrawing someone else's request |
| 409 `correction_already_pending` | The session already has a pending request (also for direct corrections). For a lunch request `details.blocked_by` says `time_correction` (a time correction on the carrying session) or `lunch_correction` |
| 409 `correction_not_pending` | Deciding or withdrawing a request that is no longer pending |
| 400 `correction_kind_invalid` | `close_open_session` on a closed session, or `clock_out` on an open one; for `lunch`, a day with no closed, non-rejected session |
| 400 `correction_time_in_future` | The requested time is in the future |
| 400 `correction_out_of_order` | The clock-out would not be after the clock-in |
| 400 `correction_changes_work_date` | A corrected clock-in on another work date (America/Toronto) |
| 409 `correction_overlaps_session` | It would overlap another **non-rejected** session of the employee (touching is fine) |
| 400 `correction_too_long` | The session would be longer than 16 hours |
| 400 `correction_no_change` | Neither the time nor (for a `clock_out`) the travel would change |
| 400 `validation_error` | A reason shorter than 10 characters, a rejection without a note, travel outside 0–480 or not in steps of 5, or a bad body |
| 400 `correction_travel_not_allowed` | `travel_minutes` on a `clock_in` correction |
| 409 `session_in_locked_payroll` | The session has a line in an approved or paid payroll run (for a lunch correction: any session of the day) |

### Payroll and review effects

- **A pending correction holds the employee's whole day back** from payroll
  (the incomplete reason `correction_pending`). Approval releases it.
- **Approving a correction does not change `review_status`.**
- **An approved `clock_out` or `close_open_session` correction resolves
  `clock_out_rejected`**, as a review decision does (ADR 005, R4). A
  `clock_in` correction does not.
- **`needs_review=true`** also lists sessions with a pending correction.
