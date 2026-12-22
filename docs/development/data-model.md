# Data model

This document describes the implemented schema. It follows the ERD provided
on 2026-11-06, with the additions and assumptions listed below. Each table
maps to a Django model in the owning app.

```mermaid
erDiagram
    APP_USER |o--o| EMPLOYEE : "has_profile (optional)"
    EMPLOYEE |o--o{ JOB : leads
    EMPLOYEE ||--o{ JOB_ASSIGNMENT : receives
    JOB ||--o{ JOB_ASSIGNMENT : has
    APP_USER ||--o{ JOB : creates
    APP_USER o|--o{ JOB : updates
    JOB_ASSIGNMENT ||--o{ WORK_SESSION : authorizes
    APP_USER ||--o{ ATTENDANCE_BATCH : initiates
    JOB ||--o{ ATTENDANCE_BATCH : applies_to
    ATTENDANCE_BATCH ||--|{ ATTENDANCE_BATCH_ITEM : contains
    EMPLOYEE ||--o{ ATTENDANCE_BATCH_ITEM : selected
    JOB_ASSIGNMENT o|--o{ ATTENDANCE_BATCH_ITEM : validates_against
    ATTENDANCE_BATCH_ITEM ||--o| TIME_PUNCH : generates
    WORK_SESSION ||--o{ TIME_PUNCH : contains
    APP_USER o|--o{ WORK_SESSION : reviews
    PAYROLL_RUN ||--o{ PAYROLL_LINE : contains
    WORK_SESSION ||--o| PAYROLL_LINE : included_in
    APP_USER ||--o{ PAYROLL_RUN : creates
    APP_USER o|--o{ PAYROLL_RUN : approves
    JOB ||--o{ JOB_NOTE : contains
    APP_USER ||--o{ JOB_NOTE : creates
    APP_USER o|--o{ COMPANY_SETTINGS : updates
    WORK_SESSION ||--o{ WORK_SESSION_REVIEW : "review history"
    APP_USER ||--o{ WORK_SESSION_REVIEW : decides
    CLIENT ||--o{ CLIENT_MANAGER : "has 0..n"
    CLIENT |o--o{ JOB : "client jobs (null = client-pending)"
    JOB ||--o{ JOB_CLIENT_CHANGE : "append-only audit"
    CLIENT |o--o{ JOB_CLIENT_CHANGE : "old client"
    CLIENT |o--o{ JOB_CLIENT_CHANGE : "new client"
    APP_USER ||--o{ JOB_CLIENT_CHANGE : changes
```

A job refers to **at most one client** (`Job.client`), or none: a client job
without a client is **client-pending**, and an internal job never has one
(ADR 012, Phase 2). `CLIENT_MANAGER`s have no relationships to other tables yet;
their links to attendance and billing are approved but not implemented
(Phases 4 and 5). See
[Planned: client billing](#planned-client-billing-adr-012).

## Table → model mapping

| ERD table | Model | App |
| --- | --- | --- |
| APP_USER | `User` | accounts |
| EMPLOYEE | `Employee` | workforce |
| CLIENT | `Client` | clients |
| *(added 2026-12-02, ADR 012)* CLIENT_MANAGER | `ClientManager` | clients |
| JOB | `Job` | jobs |
| JOB_ASSIGNMENT | `JobAssignment` | jobs |
| *(added 2026-12-02, ADR 012)* JOB_CLIENT_CHANGE | `JobClientChange` | jobs |
| ATTENDANCE_BATCH | `AttendanceBatch` | timekeeping |
| ATTENDANCE_BATCH_ITEM | `AttendanceBatchItem` | timekeeping |
| WORK_SESSION | `WorkSession` | timekeeping |
| TIME_PUNCH | `TimePunch` | timekeeping |
| *(added 2026-11-06, Phase 1)* WORK_SESSION_REVIEW | `WorkSessionReview` | timekeeping |
| *(added 2026-11-21, approved)* WORKDAY_CLOSURE | `WorkdayClosure` | timekeeping |
| PAYROLL_RUN | `PayrollRun` | payroll |
| PAYROLL_LINE | `PayrollLine` | payroll |
| JOB_NOTE | `JobNote` | team_notes (ADR 009; unused, no API) |
| *(added 2026-12-23, ADR 017)* JOB_NOTE, JOB_NOTE_REVISION | `jobs.JobNote`, `jobs.JobNoteRevision` | jobs (`jobs.0003`) |
| *(added)* COMPANY_SETTINGS | `CompanySettings` | company |

Column names follow Django conventions. For example, `JobID` becomes `id`,
`LeadHandEmployeeID` becomes `lead_hand`, and `PerformedByUserID` becomes
`performed_by`.

## Additions to the ERD

Each addition is backed by an earlier accepted decision.

| Where | Added | Why |
| --- | --- | --- |
| `COMPANY_SETTINGS` (new, single row) | `workers_can_create_notes` (default `false`), `updated_at`, `updated_by` | An Admin-controlled company setting (ADR 009) |
| `APP_USER` | `role` (`admin`, `manager`, `leadhand`, `worker` = Employee), `first_name`, `last_name`, `is_staff`, `is_superuser`, `last_login`, `date_joined` | The application role (ADR 007, ADR 011) plus Django's auth fields. Password hashing is Django's. `manager` was added on 2026-11-10 by `accounts.0002`, which changes choices only and runs no SQL. |
| `EMPLOYEE` | `employee_number` (unique, optional), `created_at`, `updated_at` | The separate, non-secret employee identifier (ADR 007) |
| `JOB` | `created_at`, `updated_at` | Audit |
| `JOB_ASSIGNMENT` | `updated_at` | Audit |
| `ATTENDANCE_BATCH` | `distance_meters`, `location_flags` (array) | ADR 004: store the distance from the geofence centre, and every location condition, not just the primary one |
| `WORK_SESSION` | `created_at`, `updated_at` | Audit |
| `JOB_NOTE` | `updated_by`, `deleted_at`, `deleted_by` | ADR 009: soft deletion with audit information, and moderation |
| `WORK_SESSION_REVIEW` (new, approved for timekeeping Phase 1) | `session`, `decision`, `reason`, `reviewed_by`, `reviewed_at` | An append-only audit trail; every review decision requires a reason |
| `WORK_SESSION` (approved for Phase 1) | `exception_flags` (array, no duplicates) | Why the session needs review: location flags from its punches, `future_timestamp` or `clock_out_rejected` |
| `ATTENDANCE_BATCH` (approved 2026-11-10, ADR 011) | `entry_reason` (text, empty by default) | The optional reason for an administrative entry |
| `CLIENT` (ADR 012, `clients.0002`) | `uses_client_managers` (default `false`, kept as a database default) | Whether the client splits its work between Client Managers |
| `CLIENT_MANAGER` (new, ADR 012, `clients.0002`) | `client`, `name`, `email`, `phone`, `is_active` (database default `true`), `created_at`, `updated_at` | The client's managers, invoiced separately. Deactivated, never deleted. |
| `JOB` (ADR 012, `jobs.0002`) | `kind` (`client` or `internal`; default and database default `client`), `client` (nullable FK to `CLIENT`, PROTECT, `related_name="jobs"`), `site` (text up to 200 characters; database default empty) | Which client a job is billed to, whether it is an internal job, and where on the site the work is. Existing jobs became client jobs with no client and an empty site. |
| `JOB_CLIENT_CHANGE` (new, ADR 012, `jobs.0002`) | `job`, `old_kind`, `new_kind`, `old_client` and `new_client` (both nullable, PROTECT), `changed_by` (PROTECT), `changed_at`, `reason` (blank by default) | Append-only audit of every actual change of a job's client or kind. |
| `ATTENDANCE_BATCH_ITEM` (approved for Phase 1) | `result_code` | A stable, machine-readable outcome, so retries return exactly the original result |
| `ATTENDANCE_BATCH_ITEM` (approved 2026-12-09, `timekeeping.0005`) | `travel_minutes` (nullable small integer) | Travel to the site answered at clock-out, paid at the normal rate (ADR 005, CB8). Null when not answered. |
| `PAYROLL_LINE` (approved 2026-12-09, `payroll.0002`) | `work_date`, `is_prior_period`, `elapsed_seconds`, `lunch_deduction_seconds`, `travel_seconds`, `payable_seconds` (whole seconds) | The time breakdown behind `hours_paid`, the day's lunch allocation (R7) and prior-period pickup (R9). The migration refuses to run if lines already exist. |
| `PAYROLL_RUN_EVENT` (new, approved 2026-12-09, `payroll.0003`) | `run` (PROTECT), `action`, `user` (PROTECT), `at`, `reason` (blank by default), `summary_totals` (JSON: line count, payable hours, final amount) | Append-only history of each payroll run: created, regenerated, approved, reopened, paid, cancelled |
| `ATTENDANCE_BATCH` (CP-10, `timekeeping.0009`) | `client_manager` (FK, PROTECT, nullable), `client_manager_requested_id` (nullable integer) | The Client Manager a clock-in is for: the validated choice and the raw id sent (K1). Clock-ins only (check `timekeeping_batch_client_manager_clock_in_only`). |
| `ATTENDANCE_CORRECTION` (new, approved 2026-12-09, `timekeeping.0006`) | `session` (PROTECT), `kind`, `original_time`, `requested_time`, `reason`, `requested_lunch` and `original_lunch` (nullable; `lunch` kind only, `timekeeping.0008`), `requested_client_manager` and `original_client_manager` (FKs, nullable, PROTECT; `client_manager` kind only, `timekeeping.0009`), `travel_minutes` (nullable; `clock_out` and `close_open_session` only, go-live `timekeeping.0007`), `requested_by` (PROTECT), `status`, `decided_by` (PROTECT, nullable), `decided_at`, `decision_note`, `created_at` | ADR 013: requests to change a session's clock-in or clock-out time (and, for a clock-out, its travel), or to close an open session. Approved ones override punch times as effective times; punches are never edited. |

## Deviations from the ERD notation

| ERD | Implemented | Reason |
| --- | --- | --- |
| `APP_USER \|\|--o\| EMPLOYEE`: every employee has exactly one user | `Employee.user` is nullable and unique (an optional one-to-one link) | ADR 007: employees can exist without an account |
| `EMPLOYEE \|\|--o{ JOB : leads`: every job has a LeadHand | `Job.lead_hand` is nullable | Confirmed 2026-11-06: an Admin can create a job and assign the LeadHand later |

## Constraints enforced by the database

| Table | Constraint |
| --- | --- |
| User | Email is unique, case-insensitively |
| Employee | `user` is unique; `employee_number` is unique when set; `hourly_rate` ≥ 0 |
| Job | `job_number` is unique; latitude and longitude are both set or both empty and within range; radius > 0; `end_date` ≥ `start_date` |
| Job (client and kind) | `jobs_job_kind_valid`: `kind` is `client` or `internal`. `jobs_job_internal_has_no_client`: an internal job has no client. A client job **without** a client is allowed on purpose: it is client-pending, a legitimate permanent state. |
| JobClientChange | `jobs_clientchange_kinds_valid`: old and new kind are `client` or `internal`. `jobs_clientchange_old_internal_no_client` and `jobs_clientchange_new_internal_no_client`: an internal kind never has a client on that side. `jobs_clientchange_is_a_change`: the row must record a change, meaning the kind changed, or exactly one client side is NULL, or both are set and differ (a NULL-safe expression: NULL → NULL and A → A with the same kind are rejected). Rows are append-only: model `save()` on an existing row and `delete()` refuse, the QuerySet refuses `update()` and `delete()` (also through `job.client_changes`), and the admin is read-only. |
| JobAssignment | One **active** assignment per (employee, job); `end_date` ≥ `start_date` |
| AttendanceBatch | `idempotency_key` is unique; coordinates both set or both empty; accuracy and distance only with coordinates, and ≥ 0 |
| AttendanceBatchItem | One item per (batch, employee); an accepted item must have an assignment and a `processed_at`; an accepted item has an accepted code (`clocked_in` or `clocked_out`); a rejected item has a rejection code; `timekeeping_item_travel_in_range_and_steps`: `travel_minutes` is NULL, or 0–480 and a multiple of 5 |
| WorkSession | One **open** session per assignment; reviewer and review time set together; an approved or rejected review needs a reviewer |
| TimePunch | `batch_item` is unique (one punch per item); one clock-in and one clock-out per session |
| PayrollRun | `period_end` ≥ `period_start`; approver and approval time set together; approved or paid status needs an approval; `paid_at` needs an approval |
| PayrollLine | `session` is unique (paid once); hours and rate ≥ 0; `final_amount = gross_pay + adjustment_amount`; `payroll_line_payable_is_elapsed_minus_lunch_plus_travel`; `payroll_line_lunch_within_elapsed`; the four second counts ≥ 0. Lines of approved or paid runs are refused by the model's `save()`/`delete()` and the QuerySet's `update()`/`delete()`. |
| AttendanceCorrection | `timekeeping_correction_kind_valid` (now includes `lunch`); `timekeeping_correction_status_valid`; `timekeeping_correction_reason_min_length` (trimmed length ≥ 10); `timekeeping_correction_travel_only_on_clock_out_kinds` (`travel_minutes` null for `clock_in`; replaced `…_travel_only_when_closing` in `0007`, no data change); `timekeeping_correction_travel_in_range_and_steps` (0–480, steps of 5); `timekeeping_correction_original_matches_kind` (`original_time` null exactly for `close_open_session`); `timekeeping_correction_kind_fields_match` (each kind has exactly its own fields: `lunch` has `requested_lunch`, `client_manager` has `requested_client_manager`, both with `requested_time` null; the others have `requested_time` and none of those; replaced `…_lunch_fields_match_kind` in `0009`); `timekeeping_correction_lunch_values_valid` (paid or unpaid); `timekeeping_correction_one_pending_per_session` (partial unique index, pay kinds) and `…_one_pending_client_manager_per_session` (the same for `client_manager`); `timekeeping_correction_decision_fields`; `timekeeping_correction_reject_needs_note`. A row leaves `pending` once, then the model refuses `save()`; `delete()` and the QuerySet's `update()`/`delete()` always refuse; the admin is read-only. |
| PayrollRunEvent | `payroll_run_event_action_valid`; `payroll_run_event_reopen_needs_reason` (a reopened event has a non-blank reason). Rows are append-only: model `save()` on an existing row and `delete()` refuse, the QuerySet refuses `update()` and `delete()`, and the admin is read-only. |
| JobPeriodSignOff (`payroll.0004`, ADR 014) | `job_signoff_one_active_per_group_and_period` (partial unique on job, client manager, period start where `status = 'active'`, nulls equal); `job_signoff_period_ordered`; `job_signoff_status_valid`; `job_signoff_revoked_needs_who_when_and_reason`; `job_signoff_active_has_no_revocation`. Immutable except one `active → revoked` change: model `save()` refuses anything else, `delete()` and the QuerySet's `update()`/`delete()` always refuse, the admin is read-only. `job`, `client_manager`, `signed_by` and `revoked_by` are PROTECT. |
| Invoice, InvoiceSource, InvoiceLine, DocumentSequence (`billing.0001`, ADR 015); InvoiceSessionClaim and `InvoiceLine.corrected` (`billing.0002`) | `billing_invoice_one_open_per_client_manager_period` (partial unique on client, client manager, period start where `kind = 'invoice'` and `status` is draft or issued, nulls equal); `…_kind_valid`, `…_status_valid`, `…_period_ordered`; `…_credit_note_shape` (an invoice has no `credits`; a credit note has one and is never credited; `credits` is one-to-one, so one note per invoice); `…_number_and_issue_set_when_not_draft` (number, issued at and issued by set exactly when the status isn't draft, number not blank); `…_run_set_when_issued`. Lines: one per (invoice, session); `billing_line_payable_is_elapsed_minus_lunch_plus_travel`; `billing_line_seconds_all_positive_or_all_negative` (credit-note lines are negative; lunch within elapsed either way). Sources: one per (invoice, sign-off). `billing_sequence_unique` (series, year), series `INV` or `CRN`. `InvoiceSessionClaim.session` is unique (a session is billed once, I6); claims are inserted only while their invoice is being issued, never updated, and released only by crediting (CP-11e): the model and QuerySet refuse everything else. Drafts are free; an issued invoice changes only by being credited, and its lines and sources never change: model `save()`/`delete()` and the QuerySets refuse; a counter never goes down; the admin is read-only. |
| `team_notes.JobNote` (ADR 009, unused) | Content is not empty; `deleted_at` and `deleted_by` set together |
| `jobs.JobNote` (`jobs.0003`, ADR 017) | `jobs_jobnote_text_not_blank` (a non-whitespace character); `jobs_jobnote_text_max_length` (≤ 2,000); `jobs_jobnote_deleted_by_and_at_together`; `jobs_jobnote_version_positive` (≥ 1). Soft delete only. |
| `jobs.JobNoteRevision` (`jobs.0003`, ADR 017) | One row per (note, version) (`jobs_noterevision_unique`); `…_version_positive`; `…_action_valid` (created, edited, deleted). Append-only: model `save()` on an existing row and `delete()` refuse, the QuerySet refuses `update()` and `delete()`, the admin is read-only; `note` and `edited_by` are PROTECT. |
| CompanySettings | Exactly one row (`id = 1`) |
| ClientManager | `clients_manager_name_not_blank`: the name has a non-whitespace character. `clients_manager_name_trimmed`: no leading or trailing whitespace. Whitespace is exactly Python's `str.isspace()` set (`models.WHITESPACE`). `clients_manager_client_name_ci_unique`: unique (`client_id`, `lower(trim(name))`), covering inactive records. Deletion is refused by the model and its QuerySet (ADR 012). |
| WorkSessionReview | The reason must not be blank. Rows are append-only: model `save()` and `delete()` refuse to change existing rows, and the admin is read-only. |
| WorkdayClosure | One per employee and work date (`timekeeping_workday_one_closure_per_day`); `final_item` is one-to-one with the accepted clock-out item that finished the day. Lunch is required (`paid`/`unpaid`), with no default. |

Every foreign key uses `PROTECT`, so attendance and payroll history can't be
deleted from under its references. The one exception is
`PayrollLine → PayrollRun`, which cascades so that deleting a draft run
removes its lines. Approved and paid runs refuse deletion in the model and the services.

## How the flows map onto the tables

**Clock-in, individual or group (ADR 003, 006).**

1. The device sends one `AttendanceBatch` containing:
   - the action, the job, and the performer
   - the device time (`captured_at`) and the location
   - the `idempotency_key`
2. The server creates one `AttendanceBatchItem` per selected employee. An
   individual punch is a batch with one item.
3. Each employee is validated separately against their active
   `JobAssignment`. The item is `accepted` or `rejected`, with a message.
4. Each accepted item generates one `TimePunch` in that employee's
   `WorkSession`. A clock-in opens a session; a clock-out closes it.
5. Location is assessed once per batch by `assess_punch_location`. Its result
   (status, flags, sanitised coordinates and distance) is stored on the
   batch.
6. Flags are recorded on the affected sessions' `exception_flags` but never
   change `review_status` (ADR 004 amendment, implemented 2026-12-09).
   Sessions set `pending` before then keep that status.

**Changing a job's client or kind (ADR 012).**

1. One transaction, started by `apps/workflows/job_client.change_job_client`.
2. The `Job` row is locked and read again.
3. Permissions, the requested transition, the no-op test, the new client (locked,
   and it must be active) and the reason rule (a reason is needed when any
   `WorkSession` exists on any assignment of the job) are evaluated against that
   locked row.
4. The job's `kind`, `client` and `updated_by` are saved, and **one**
   `JobClientChange` row is inserted, in the same transaction. A request that
   changes nothing writes no row; creating a job writes none either.
5. Attendance is only checked for **existence** (to decide whether a reason is
   needed). Attendance, assignments, reviews and closures are never modified.

**Times and dates.**

- A punch's instant is its batch's `captured_at`, the device time.
- The server's `received_at` is kept alongside it, for audit and to detect
  clock skew.
- `WorkSession.work_date` is the clock-in instant converted to the company
  timezone (ADR 008).

**Payroll (hourly MVP).**

- A `PayrollLine` per eligible session (closed and not rejected; approval
  is not required) snapshots its seconds, `hours_paid` and
  `hourly_rate_applied`, where the rate is `Employee.hourly_rate` when the
  lines are generated (ADR 005).
- `gross_pay = round_money(hours × rate)` and
  `final_amount = gross_pay + adjustment_amount`.
- Approved runs keep their snapshot even if the employee's rate changes
  later.

## Assumptions (no schema impact, easy to change)

| Item | Assumption |
| --- | --- |
| `Job.status` values | planned, active (default), on_hold, completed, cancelled. Punching is intended for active jobs. |
| `Job.kind` values | `client` (default) or `internal`. **Client-pending** is not a stored value: it is `kind = client` with no client. |
| Client changes | A job keeps a client that is deactivated later; only an **active** client can be newly selected. The previous client is recorded in `JobClientChange` and never restored automatically. History shows a client's **current** name, because the row stores only its id (no name snapshots). |
| `JobAssignment.status` values | active, ended, cancelled |
| `AttendanceBatch.source` values | `mobile_online`, `mobile_offline_sync`, `admin_entry`. `admin_entry` marks an Admin or Manager recording attendance for someone else (ADR 011). |
| `AttendanceBatchItem.result_status` values | pending, accepted, rejected |
| `WorkSession` status values | `session_status` is open or closed. `review_status` is not_required, pending, approved or rejected. |
| `PayrollRun.status` values | draft, approved, paid, cancelled |
| Precision | Coordinates (9,6); accuracy and distance (10,2); `hourly_rate` and `hourly_rate_applied` (10,4); `hours_paid` (9,4); money (12,2); `GeofenceRadius` is a positive integer in metres, as in the ERD |
| The LeadHand on their own job | To clock in or manage the job, the LeadHand needs an active `JobAssignment`. It is created automatically **only** when they create the job (Q1) or a Manager or Admin designates them (Q4). Clocking in never creates assignments. |
| Assignment lifecycle | `active` → `ended` (keeps all history) or `active` → `cancelled` (only without work sessions, Q7). Rows are never reactivated or deleted; re-assigning creates a new row. Ending or cancelling the designated LeadHand's assignment clears `Job.lead_hand`. |
| When an assignment ended | `JobAssignment.updated_at` of an `ended` row is used as the moment it ended. Services never modify an ended assignment. Dedicated `ended_at`/`ended_by` columns are deferred (Q11). |
| Sessions per work date | Any number per employee, across jobs and on the same job. At most one open session per employee, enforced by the attendance service under the employee lock. |
| "Jobs they manage" (group clock, crew, notes) | **Confirmed 2026-11-10:** `Job.lead_hand` is the LeadHand's employee record **and** the LeadHand holds an active assignment on the job (`apps/jobs/selectors/scope.py`) |

## Deferred, by decision

- **Compensation types and effective-dated rate history.** The MVP is hourly
  only with `Employee.hourly_rate`, as in the ERD. Adding daily or fixed/task
  pay will need new columns or tables (ADR 005).
- **Client user accounts and client access to reports.** ADR 010.
  Client relationships for billing are planned in ADR 012.
- **Invoice delivery outside the app** (PDF, CSV, email). ADR 012.
- **Punch corrections.** The model is append-only. A correction design
  (for example a correcting batch that references the original) will be
  added when the correction rules are decided. Payroll-level corrections use
  `adjustment_amount`.

## Planned: client billing (ADR 012)

**Approved 2026-12-02.** Phase 1 (`CLIENT.uses_client_managers` and
`CLIENT_MANAGER`) and Phase 2 (`JOB.kind`, `JOB.client`, `JOB.site` and
`JOB_CLIENT_CHANGE`) are **implemented** and described in the sections above.
What remains here is **not implemented**: Phases 3 to 6. Everything is
additive: no existing table, column or row is renamed or rewritten. Move each
part into the sections above as its phase ships.

```mermaid
erDiagram
    CLIENT_MANAGER |o--o{ ATTENDANCE_BATCH : "validated clock-in choice"
    BILLING_WORKDAY ||--|{ SESSION_BILLABLE : "versioned calculation"
    WORK_SESSION ||--o{ SESSION_BILLABLE : "one row per version"
    WORK_SESSION ||--o{ BILLING_ALLOCATION : "attendance link"
    SESSION_BILLABLE ||--o{ BILLING_ALLOCATION : "calculation version (PROTECT)"
    JOB ||--o{ BILLING_ALLOCATION : "for"
    CLIENT ||--o{ BILLING_ALLOCATION : "billed to"
    CLIENT_MANAGER |o--o{ BILLING_ALLOCATION : under
    BILLING_ALLOCATION ||--o{ BILLING_ALLOCATION_CHANGE : "append-only audit"
    INVOICE_RUN ||--o{ INVOICE : period
    INVOICE ||--|{ INVOICE_LINE : contains
    INVOICE |o--o{ INVOICE : "credits / replaces / supplements"
    BILLING_ALLOCATION ||--o{ INVOICE_LINE : "charged / credited"
    DOCUMENT_SEQUENCE ||--o{ INVOICE : numbers
```

### Planned additions

| Phase | Where | Added |
| --- | --- | --- |
| 4 | `ATTENDANCE_BATCH` | `client_manager` (nullable, PROTECT, validated), `client_manager_requested_id` (nullable integer, raw, used for replay checks). *(`includes_travel` dropped: travel is now `ATTENDANCE_BATCH_ITEM.travel_minutes`, added 2026-12-09.)* |
| 5 | `BILLING_WORKDAY` (new, `billing`) | employee, work date, elapsed, deduction, credit and billable seconds, lunch, method version, inputs hash, calculated at and by, `superseded_at` |
| 5 | `SESSION_BILLABLE` (new, `billing`) | `workday`, `work_session` (PROTECT), duration, lunch share and billable seconds |
| 5 | `BILLING_ALLOCATION` (new, `billing`) | `work_session` (PROTECT), `session_billable` (PROTECT), `job`, `client`, `client_manager` (nullable), site and travel snapshots, `seconds`, `billable`, `non_billable_reason`, `source`, `status`, `corrects`, created and updated by and at |
| 5 | `BILLING_ALLOCATION_CHANGE` (new, `billing`) | before and after (JSON), action, actor (nullable = system), time, reason. Append-only. |
| 6 | `INVOICE_RUN` (new, `billing`) | period start and end |
| 6 | `INVOICE` (new, `billing`) | `invoice_run`, `document_type`, `status`, `number`, `is_supplementary`, `credits`, `replaces`, client, job, Client Manager, snapshots, issued at and by |
| 6 | `INVOICE_LINE` (new, `billing`) | allocation (PROTECT), `credited_line`, work date, employee name, job number and name, site, seconds, travel |
| 6 | `DOCUMENT_SEQUENCE` (new, `billing`) | series, year, last number |

`PAYROLL_RUN` and `PAYROLL_LINE` get no client, Client Manager or billing
fields, and billing never reads them. *(`PAYROLL_LINE` gained its time
breakdown in `payroll.0002`, for payroll only.)*

### Planned database constraints

| Table | Constraint |
| --- | --- |
| SessionBillable | Unique (`workday`, `work_session`) |
| BillingWorkday | One current version (`superseded_at` null) per employee and work date |
| BillingAllocation | `seconds` > 0; a non-billable allocation needs a reason |
| InvoiceRun | Unique (period start, period end) |
| Invoice | `number` unique when set; an issued document has a number. **One original invoice per (`invoice_run`, `client`, `job`, `client_manager`)**: a partial unique constraint where `document_type = invoice`, `is_supplementary = false` and `replaces` is null, with `nulls_distinct=False`. Supplementary invoices, credit notes and replacements are excluded; at most one *draft* of each per group or credited invoice. |
| DocumentSequence | Unique (series, year) |

`BillingAllocationChange` and issued `Invoice` and `InvoiceLine` rows will
refuse changes, as `JobClientChange` already does. `BillingAllocation` rows are
voided, never deleted, and locked ones never change.

### Planned rules with no schema impact

- **Eligible session** (payroll and billing): closed and not rejected. This
  is a query rule; no status is written.
- **Lock order** in every service that touches these tables (ADR 012,
  Phase 2 R1): `Job` → `Client` → `ClientManager` → billing allocations →
  invoice drafts → `DocumentSequence`. A path takes only the locks it needs,
  always in this order. **Implemented today:** Job → Client (the job-client
  workflow) and Client → Client Manager (the clients services). The billing
  locks arrive with Phases 5 and 6.
- **Dependencies.**
  - Billing calls payroll's pure `calculate_workday_hours` and nothing
    else from payroll: not `PayrollRun`, `PayrollLine` or payroll
    workflows.
  - Jobs never imports billing.
  - Job client changes already run through `apps/workflows/` (a plain
    package, not a Django app; no tables). The workflow's **billing steps**
    (refusing a change once an invoice has locked an allocation, and flagging
    allocations for attribution) are Phase 5 and **not implemented**.
- **Client Manager contact details** (email and phone) appear only in
  `clients/` endpoints for Managers and Admins.
  - Client Manager **names** for Employees (on their assigned jobs) are
    Phase 4 and not implemented; today job and assignment payloads carry only
    the client.
