# Open questions

The schema is implemented as described in [data-model.md](data-model.md).
The remaining questions are triaged by their impact on it.

- **Category 1** needs your input, but only for future features. None of
  them blocks the implemented schema.
- **Category 2** can be added later as columns or tables, without
  restructuring existing data.
- **Category 3** is decided in services and selectors during implementation,
  with no schema change.

## Category 1: needs your input (future features)

| # | Question | Blocks |
| --- | --- | --- |
| Q1 | **Fixed/task pay.** What is a task? Who sets its amount (the employee's rate, or a price on the task)? Can several employees share one? Who approves it? | Task-pay tables |
| Q2 | **Daily pay and rate history.** When should compensation types and effective-dated rates replace the single `Employee.hourly_rate`? | Adding `EmployeePayRate` |
| Q3 | **Client access.** What may a client see: hours, costs, worker names? *(The job–client relationship is decided in ADR 012: at most one client per job.)* | Client users (ADR 010) |

## Category 2: additive schema changes, when needed

| Topic | How it would be added | Assumption until then |
| --- | --- | --- |
| Punch corrections | **Implemented 2026-12-09** ([ADR 013](../decisions/013-attendance-corrections.md)): an append-only `AttendanceCorrection` that overrides the punch time when approved; punches are never edited | Pay adjustments after a run is paid are still not available. |
| **Lunch paid or unpaid (confirmed requirement)** | At clock-out the user says whether lunch was paid or unpaid. This needs a field, most likely on the clock-out batch or the session, plus payroll rules. | Not built; needs its own migration |
| Overtime and holiday pay | Payroll line fields or a line type | Not calculated |
| Mock-location and clock-skew flags | New `LocationStatus` values; skew is already computable from `captured_at` and `received_at` | Not flagged |
| **Offline notes (confirmed requirement)** | A `client_uuid` on `JobNote` (ADR 009 update) | Notes milestone |
| **Note categories (confirmed requirement)** | A `category` column on `JobNote` showing urgency | Notes milestone |
| Company-wide default geofence radius, or runtime timezone | Columns on `CompanySettings` | 100 m per job; timezone from deployment settings |
| Manager note permissions | Deferred (D21) | Everyone can create notes; authors cannot edit or delete them (ADR 009 update) |
| Runtime-editable permissions | Back `ROLE_CAPABILITIES` with Django Groups and Permissions | Fixed in code (D7) |
| Currency | A `CompanySettings` column | Single currency, CAD |

## Category 3: implementation rules, no schema change

| Topic | Current assumption |
| --- | --- |
| Do Admins and Managers use the mobile app? | **Resolved:** yes (D5). Placeholder sections exist. |
| Account provisioning | **Implemented (service only):** guarded `create_account` with an unusable password. Sending the password-set link waits for email delivery. |
| Clocked in to two jobs at once | **Implemented:** not allowed (`already_clocked_in`) |
| LeadHand clocking out employees who clocked themselves in, or were clocked in by others | **Implemented:** allowed on jobs they manage |
| LeadHand's own punches | **Implemented:** need an active assignment; none is created automatically |
| Who reviews sessions, and does pending review block payroll? | **Implemented:** Managers and Admins decide, never on their own timesheet. LeadHands view the jobs they manage. **Since 2026-12-09 (ADR 012, CB9):** flags no longer set `pending`, and payroll counts every closed, non-rejected session; approval is not required. An unreviewed `clock_out_rejected` session holds its day back (ADR 005). |
| Events queued under user A, synced after user B signs in on the same device | Not allowed. They wait for user A. |
| Shift crossing midnight | **Implemented:** counts toward the clock-in's work date |
| Rounding of worked hours | None. `hours_paid` is the exact duration, to 4 dp. |
| Pay period lock rules | Sessions in an approved run are not changed; corrections are adjustments |
| A job without a geofence | Punches are not sent to review for that reason alone |
| Automatic logout after 10 minutes of inactivity, only when not clocked in | **Confirmed requirement, deferred:** mobile only, no schema change |

## Raised by timekeeping Phase 1

| # | Question | Current behaviour |
| --- | --- | --- |
| T1 | ~~**Stuck open sessions.**~~ | **Resolved 2026-12-09 (ADR 013):** the employee requests `close_open_session` (or a Manager or Admin applies it directly); approval closes the session and the employee can clock in again. There is still no automatic closing after N hours. |
| T2 | ~~Can LeadHands make review decisions?~~ | **Resolved:** no. Managers and Admins review. |
| T3 | **Clock-ins on non-active jobs.** Should `planned` or `on_hold` jobs accept clock-ins? | Only `active` jobs accept clock-ins; clock-outs work for any status |
| T4 | **Very old offline events.** Should events captured, say, more than 7 days before sync be flagged? | Not flagged |
| T5 | ~~Admin manual entry~~ | **Implemented:** Admin and Manager entries for others are `admin_entry` and must be current (ADR 011) |

## Deferred by the role restructuring (2026-11-10)

All confirmed as future work; nothing implemented yet.

| Item | Notes |
| --- | --- |
| Attendance correction requests and correction audit | **Implemented 2026-12-09** ([ADR 013](../decisions/013-attendance-corrections.md)). Employees and Crew Leaders request corrections for **their own sessions only** (D20, revised by Q2); Managers and Admins decide them, or correct someone else's session directly, never their own. **Possible follow-up:** Crew Leaders requesting on behalf of their crew (workers without the app). |
| Backdated attendance | Through the correction workflow (ADR 013). Administrative entries must still be within 15 minutes of capture. |
| Job number generation | Format and timing undecided (D12) |
| Job-to-client relationship | **Implemented 2026-12-02 (ADR 012, Phase 2):** a job has at most one client, or none (client-pending); see CB2 to CB5 (D13) |
| Detailed GPS authorization | Locations are captured only at punch time; no background tracking (D14) |
| Payroll visibility, employee self-payroll setting, pay-rate restrictions | Deferred (D15). Pay is hourly only. |
| Report permissions | Deferred (D16) |
| Travel hours | **Implemented 2026-12-09:** the travel duration is asked at every clock-out and paid at the normal rate (CB8, `docs/api/timekeeping.md` "Travel time"). The yes/no answer planned for ADR 012 Phase 4 is replaced. (D17) |
| Invoicing | **Backend built (ADR 015, CP-11b to CP-11e):** hours-only invoices per (client, Client Manager, pay period) from the job sign-offs, drafts, issue with gapless numbers, credit notes and reissue, a CSV per invoice. PDF and email stay deferred; the mobile screens are CP-11f and CP-11g. (D18) |
| Settings, permission-management and audit-log restrictions for Managers; a comprehensive audit log | Deferred (D19) |
| Runtime-editable permissions | Deferred (D7) |
| Manager team-note permissions | Deferred (D21) |
| Automatic mobile logout after 10 minutes of inactivity when not clocked in | Deferred |
| Role-change workflow | None. Roles are fixed at account creation (D9); only superusers can change them, in the Django admin. |

## Jobs and Assignments API decisions (approved 2026-11-10)

| # | Decision |
| --- | --- |
| Q1 | A LeadHand creating a job becomes its LeadHand and gets an active assignment |
| Q2 | Job numbers are entered by hand |
| Q3 | LeadHands edit only name, address, start date and end date on jobs they manage. **Amended 2026-12-02 (ADR 012):** `site` is added to these fields. |
| Q4 | Designation auto-assigns; replacing keeps the previous LeadHand on the crew; ending the LeadHand's assignment clears the designation |
| Q5 | An assignment can end while the employee is clocked in; clock-out still works |
| Q6 | Offline punches captured before an assignment ended, and dated on or before its end date, are accepted |
| Q7 | Cancel only without work sessions; otherwise end |
| Q8 | Planned, active and on-hold jobs accept assignments; completing or cancelling a job doesn't end assignments |
| Q9 | Employees see only their own assignment |
| Q10 | Bulk assignment with per-employee results |
| Q11 | **Deferred:** `ended_by` and `end_reason` columns, and the audit log |
| Q12 | Capabilities `jobs.edit_any`, `jobs.edit_managed` and `assignments.view_crew` |
| Q13 | Offline events with equal device times: clock-outs before clock-ins, then submission order |
| Q14 | No cross-job LeadHand takeover of open sessions |
| Q15 | **Deferred:** database-level one-open-session-per-employee rule; the service rule plus the lock is used instead |

### Raised by the Jobs API (unresolved)

| # | Question | Current behaviour |
| --- | --- | --- |
| J1 | **Offline clock-in on a job whose status changed before sync.** Q6 covers ended assignments, not job status. A punch captured while the job was active, but synced after it was put on hold or completed, is rejected `job_not_active`. | Rejected. It stays visible in rejected events for staff. |
| J2 | **Superuser Django admin bypasses the services.** It can, for example, designate a LeadHand without an assignment. | Superuser-only; route it through the services if needed. **Partly addressed 2026-12-02 (ADR 012, Phase 2 D6):** `Job.client` and `Job.kind` are read-only in the admin, so the admin cannot bypass the audited client-change workflow. Other job fields are unchanged. |

## Mobile Jobs & Assignments integration decisions (approved 2026-11-10)

| # | Decision |
| --- | --- |
| M1 | Real email and password sign-in form |
| M2 | Role-prefixed paths inside the four role groups (`/worker`, `/leadhand`, `/manager`, `/admin`); each group contains only the screens that role may use |
| M3 | `/auth/me/` returns `capabilities`; the app reads them to decide which actions to offer, and the server enforces them |
| M4 | Read-only `GET workforce/employees/` for Managers and Admins (`employees.view_any`), with search, role and active filters, and no pay data |
| M5 | Punches are written to the outbox first, then submitted online; if the server can't be reached they stay queued under the same `event_id`. New punches queue behind older unsent ones. |
| M6 | Cached reference data older than 24 hours shows a warning; it never blocks clock-in |
| M7 | Manager and Admin group punches are online-only; a retry reuses the same `event_id` |
| M8 | If the clock-in at the new job is refused after the clock-out at the old one, the app shows the refusal and offers "Clock back in"; nothing is reversed automatically |
| M9 | jest-expo and React Native Testing Library |
| M10 | Signing out with unsent punches warns and asks for confirmation; punches are never deleted |
| M11 | Company timezone `America/Toronto` for display and work dates |
| M12 | Geofence entry with latitude and longitude fields and a "use my current location" button; no map library |
| Ownership | Every outbox event stores the user id of the account that recorded it. Events sync only while that account is signed in, never with another account's token. Sign-out never deletes them. Events queued before ownership existed have no owner and are never synced automatically. |

### Raised by the mobile integration (unresolved)

| # | Question | Current behaviour |
| --- | --- | --- |
| MB1 | **Ownerless legacy events.** Events queued before local migration 002 have no owner. No released app version queued punches, so none should exist. | Kept and shown as waiting for another account; never synced or deleted. A manual recovery path could be added if one is ever found. |
| MB2 | **Clock-back-in after a refused switch that was synced later.** M8's offer appears when the refusal arrives online. For a switch queued offline, the refusal appears later in History. | The employee clocks in again by hand from the Time screen. |
| MB3 | **Crew status after an offline group punch.** The LeadHand's cached roster does not reflect queued group punches until they sync. | The result message says so; the roster refreshes after sync. |
| MB4 | **Offline access to another account's cached data.** Cached reference data is cleared at sign-out, so a user who signs in must be online. | Sign-in always needs the server. |

## Job visibility and creation changes (2026-11-21)

| # | Decision |
| --- | --- |
| F1 | LeadHands see every job (`jobs.view_any`) and may join one as ordinary crew (`assignments.self_assign`, `POST jobs/{id}/assignments/self/`). Joining never designates them or moves their crew, so it grants no management. Online only in the app. |
| F2 | Employees may create jobs (`jobs.create`) with the LeadHand field set (number, name, address, dates). They are not designated or assigned, see the job through `Job.created_by`, and cannot edit it. No schema change. |

### Raised by F1/F2 (open)

| # | Question | Current behaviour |
| --- | --- | --- |
| F-a | Status of an Employee-created job | The model default (`active`), as for LeadHand creators. It accepts clock-ins once someone is assigned. |
| F-b | A self-assigning LeadHand who is already the job's designated LeadHand (only possible through the superuser admin, J2) | Joining makes them manage it, by the designated-and-assigned rule |
| F-c | Bringing the LeadHand's crew when joining | Not implemented; the response shape allows it later |

## Finished workday and lunch (approved 2026-11-21)

| # | Decision |
| --- | --- |
| W1 | New table `WorkdayClosure(employee, work_date, lunch, final_item, created_at)`, unique per employee and work date (migration `timekeeping/0004`). Existing tables unchanged. |
| W2 | **Revised 2026-12-09:** unpaid lunch → `payable = elapsed − min(30 min, elapsed)`; paid lunch → no deduction and no credit; once per workday; no closure → elapsed, no deduction; no minimum day length. *(Was: `elapsed − min(1 h, elapsed) + (1 h if paid)`.)* |
| W3 | Employees finish their own day; LeadHands (managed jobs) and Managers/Admins finish others' days through group clock-out, with one lunch choice per employee |
| W4 | Clock-in at or after the finish time on that work date → `workday_finished`; earlier late punches still processed; no automatic reopening |
| W5 | A pure calculation function only; no payroll-run generation or per-day payroll storage yet |

### Raised by the workday feature (open)

| # | Question | Current behaviour |
| --- | --- | --- |
| W-a | **Correcting a finished workday's lunch** (wrong lunch choice) | **Implemented (CP-9, ADR 013's lunch addendum).** The paid/unpaid lunch of an employee-day can be corrected through the correction workflow (request, approve, direct); it changes pay only. The final clock-out *time* (and its travel) are corrected the same way. A session closed by `close_open_session` does not finish the workday, so no lunch is deducted for it unless a lunch correction adds one. A day whose unpaid lunch could not be fully deducted is flagged `lunch_not_fully_deducted` (display only, ADR 005). |
| W-b | ~~Paid lunch on a day shorter than one hour~~ | **Resolved 2026-12-09:** there is no paid-lunch credit any more, so a paid lunch never adds time |
| W-c | ~~Where the daily deduction and credit are stored in payroll~~ | **Resolved 2026-12-09:** on each `PayrollLine` (`lunch_deduction_seconds`, plus elapsed, travel and payable seconds), allocated per R7 (ADR 005) |
| W-d | **Retry of a rejected finishing clock-out with a different lunch** | Replays the rejection; the intent of rejected items is not stored |
| W-e | ~~Billing formula still assumes the old paid-lunch credit~~ | **Resolved by ADR 015 (accepted 2026-12-20):** there is no billing formula. Billable hours are the payroll payable hours (lunch deducted by the payroll rule, travel included), copied from the job sign-off. |

## Client billing decisions (approved 2026-12-02)

The full design is in [ADR 012](../decisions/012-client-billing.md). It is
delivered in Phases 1 to 6, each with its own approval gate.

- **Implemented (2026-12-02):** Phase 1 (clients and Client Managers) and
  Phase 2 (a job's client, kind and site; client reassignment through
  `apps/workflows`; the client change history API).
- **Implemented (Phase 2d):** the read-only reconciliation report.
- **Implemented (Phase 2e):** the mobile screens for jobs (2026-12-22).
- **Not implemented:** Phases 3 to 6.

Labels such as `D2` or `A1` are reused by different decision sets. ADR 012's
[Label index](../decisions/012-client-billing.md#label-index) says which set
each belongs to; this section writes the set ("Phase 2 D2").

The design review's labels map to the decisions below as follows (ADR 012,
"Decision labels"):

| Label | Decision | Entry |
| --- | --- | --- |
| K1 | Raw requested Client Manager id kept for replay comparison, alongside the validated FK | CB6 |
| K2 | Client-pending jobs allowed; only internal jobs must have no client | CB2 |
| K3 | All sessions rejected → `lunch=None`, so no lunch deduction applies (the paid-lunch credit was removed 2026-12-09) | CB10 |
| K4 | `flagged=true` filter added; pending-review `exceptions/` queue kept | CB9 |
| K5 | `location.requires_review` kept for API compatibility, documented as informational | CB9 |
| K6 | `apps/workflows/` for job client changes; no jobs ↔ billing imports or signals | CB4 |
| K7 | Employee and Crew Leader payloads expose only permitted Client Manager information; contact details restricted | CB7 |
| K8 | Biweekly schedule defined once in `common/pay_periods.py` | CB19 |

| # | Decision |
| --- | --- |
| CB1 | Clients gain `uses_client_managers` and Client Managers (name, optional email and phone, active flag). Names are unique per client, ignoring case and surrounding spaces; reusing a name reactivates the record. Nothing is deleted. **Implemented 2026-12-02 (Phase 1)** with D1–D7: an active duplicate is a 409 with the existing id (D1); reactivation keeps the stored name and replaces email or phone only with non-blank values, and clearing needs `PATCH` (D2); inner spaces are kept (D3); Client deletion is disabled in the admin (D4); database checks for non-blank (D5) and trimmed (D7) names, using Python's whitespace set; `db_default` on both booleans (D6). D8 (a delete-blocking trigger) declined. |
| CB2 | A job is `client` or `internal`. A client job may be **client-pending** (no client yet). That's a legitimate state, so the database only checks that internal jobs have no client (K2), plus that `kind` is valid (Phase 2 P1). Optional `site` text of up to 200 characters. **Implemented 2026-12-02 (Phase 2, migration `jobs.0002`).** Every existing job became a client job with no client and an empty site, so all are client-pending; none was classified automatically. |
| CB3 | Client changes are audited in the append-only `JobClientChange`. Crew Leaders set an active client at creation and change it on **client** jobs they manage (never clearing it, never changing `kind`); Managers and Admins on any job; only Managers and Admins set `internal` or clear a client. A reason is required for any actual change once the job has any work session, in any state (kind-only changes included). **Implemented 2026-12-02 (Phase 2b).** |
| CB4 | Client changes run through the `apps/workflows/` orchestration package (a plain package, not a Django app), through `PUT jobs/{id}/client/`. No jobs ↔ billing imports and no signals (K6). **Implemented 2026-12-02 for the jobs steps:** one transaction that locks the job and applies the change and its audit row. **Not implemented (Phase 5):** the billing steps, so a change is not yet refused because an invoice locked an allocation, and allocations are not yet flagged. **ADR 015 (2026-12-19):** the billing step of a client change is now: refused (409 `job_has_issued_invoice`) while an issued, uncredited invoice has lines of the job; no allocations to flag. **Implemented in CP-11d.** |
| CB5 | Lock order everywhere (Phase 2 R1, which amends the earlier order that omitted the client rows): Job → Client → Client Manager → billing allocations → invoice drafts → `DocumentSequence`. A path takes only the locks it needs, always in this order. **Implemented today:** Job → Client (the workflow) and Client → Client Manager (the Phase 1 services). The billing locks arrive with Phases 5 and 6. **ADR 015 (accepted 2026-12-20):** amended lock order: payroll lock (exclusive for issue and credit, shared otherwise) → Job → Client → Client Manager → Employee → WorkSession → Invoice → `InvoiceSessionClaim` → `DocumentSequence`. No allocation locks. |
| CB6 | **Revised 2026-12-17 (CP-10):** whoever performs the clock-in chooses the Client Manager (Employees, Crew Leaders, Managers and Admins; self and group; one choice per group punch). The app requires an answer when the client uses Client Managers and has an active one, with an explicit "Not sure" (null); no preselection. An invalid choice never rejects a punch: the validated FK stays null and the raw id is kept for replay checks (K1). *(Was: Manager and Admin choices ignored, A1.)* |
| CB7 | **Employee access to Client Managers.** Employees receive the client name and the **active Client Manager names** only through `assignments/mine/` and the job payloads they can already see (**Implemented, CP-10b:** `client_managers: [{id, name}]` beside `client`). They get no `clients.view`, no client browsing and no email or phone. Contact details are for Managers and Admins only (`clients.manage`); job, assignment and attendance payloads never include them for Employees or Crew Leaders (K7). |
| CB8 | **Revised 2026-12-09:** travel is a **duration** (`travel_minutes`, 0–480 in 5-minute steps) asked at every clock-out, one per group, before lunch. It is paid at the employee's normal rate, added after the lunch deduction, and not paid on rejected sessions. *(Was: a yes/no answer, informational only.)* Billing can't edit it (A2). **Status:** captured since 2026-12-09 (`timekeeping/0005`); paid from payroll CP-3. |
| CB9 | Flags no longer set `pending`; they stay recorded, and `location.requires_review` is kept for API compatibility but is informational (K5). Eligibility for payroll and billing is "closed and not rejected". Historical data is unchanged. A new `flagged=true` filter is added, and the existing pending-review `exceptions/` queue is kept (K4). **Status:** implemented 2026-12-09 for payroll (payroll MVP CP-1); the billing side waits for Phase 5. |
| CB10 | When every session of a day is rejected, there's no eligible session: `lunch=None`, so no lunch deduction applies (K3, U2). **Status:** implemented 2026-12-09. `calculate_workday_hours` was changed separately by the 2026-12-09 lunch rule (W2). |
| CB11 | Billing calculates once per employee and day: B = min(E, E − D + C). The non-billable remainder is spread across sessions by largest remainders, internal sessions included. Calculations are versioned (`BillingWorkday`, `SessionBillable`). **ADR 015 (accepted 2026-12-20):** **superseded.** No billing formula: an invoice copies the sign-off snapshots, which are the payroll lines (hours only; I2, I3). |
| CB12 | `BillingAllocation` references both `work_session` and the exact `session_billable` version (PROTECT). Recalculation never silently changes manual allocations: only untouched defaults are rebuilt; others are flagged `needs_attribution`. **ADR 015 (accepted 2026-12-20):** **superseded.** No `BillingAllocation`: the clock-in Client Manager and ADR 013 corrections decide the group; sign-off covers every session. |
| CB13 | **Billing → Payroll dependency.** Billing uses only payroll's pure `calculate_workday_hours`. It never uses `PayrollRun`, `PayrollLine` or payroll run workflows. `InvoiceRun` is independent of `PayrollRun`. Enforced by an import-graph test. **ADR 015 (accepted 2026-12-20):** **superseded.** Billing reads payroll sign-offs and lines and issues only against an approved or paid run; it never writes payroll tables, and payroll never imports billing (I4, I5). |
| CB14 | Invoice readiness is per job and period, across **all** of the job's Client Manager groups. Unrelated and client-pending jobs never block other jobs (A3). **ADR 015 (accepted 2026-12-20):** **superseded.** Readiness is per (client, Client Manager, period): every job group of that manager signed off and current, run approved or paid; other managers' invoices are never blocked (I5, I10). |
| CB15 | **Draft idempotency.** One original invoice per InvoiceRun + client + job + Client Manager (partial unique constraint, `nulls_distinct=False`). Repeating draft generation reuses the existing draft and rebuilds its lines under the lock order; an issued original is never duplicated or changed. Supplementary invoices, credit notes and replacements are excluded from that constraint, with at most one open draft each per group or credited invoice. **ADR 015 (accepted 2026-12-20):** **superseded.** One draft or issued original per (client, manager, period); refresh is idempotent; a mistake is a whole-invoice credit note then a new invoice. No supplementary invoices or replacements (I1, I7). |
| CB16 | Numbers `INV-YYYY-NNNN` and `CRN-YYYY-NNNN`, gapless, from a locked `DocumentSequence`. The year is the issue date's year in America/Toronto (A5). **ADR 015 (accepted 2026-12-20):** **kept**, with the sequence taken inside the issue or credit transaction (gapless, I9). |
| CB17 | Invoices are viewed **in the app only**: no PDF, CSV, email or external delivery (U1, A6). Hours only: no money, rates or tax. **ADR 015 (accepted 2026-12-20):** **amended.** Invoices are viewed in the app, plus one CSV per invoice in the TIME LOG layout; still no PDF, email or money (I12). |
| CB18 | Crew Leaders have no invoicing access, read or write. They allocate time only on jobs they manage (A4). **ADR 015 (accepted 2026-12-20):** **amended.** There are no allocations. Admins build, issue and credit; Managers view; Crew Leaders have no invoicing access (I11). |
| CB19 | Pay periods: Sunday to Saturday, 14 days, anchored on 2026-11-22, defined once in the shared `common/pay_periods.py` (K8) |
| CB20 | Existing jobs become client-pending. A read-only reconciliation command suggests internal jobs; people resolve them in the app. No historical attendance, review, closure or payroll data is modified. **Status:** the migration made every existing job client-pending (done, 2026-12-02). The reconciliation command (Phase 2d) is implemented and advisory; the app screens (Phase 2e) are implemented (2026-12-22): Managers and Admins classify jobs in "Jobs to classify" and Change client. |

### Phase 2 implementation decisions (approved and implemented 2026-12-02)

Written with their decision set, as ADR 012 defines them. The operational detail
is in [jobs.md](../api/jobs.md); the rules are in ADR 012.

| Decision | Summary | Status |
| --- | --- | --- |
| Phase 2 D1 | Assignment items carry the client only; Client Manager names wait for Phase 4 | Client-only payloads implemented. **Client Manager names: Phase 4, not implemented.** |
| Phase 2 D2, Correction B | Only active clients can be newly selected; a job keeps a client deactivated later; a no-op to the same client succeeds without checking it | Implemented |
| Phase 2 D3 | Managers and Admins may clear a client; Crew Leaders may switch to another active client but not clear it | Implemented |
| Phase 2 D4 | A no-op reassignment is 200 and writes no audit row | Implemented |
| Phase 2 D5, history D1 to D3 | History: Managers and Admins company-wide, Crew Leaders on jobs they manage now (client or internal); gated by `jobs.set_client`; clients shown as `{id, name}` | Implemented |
| Phase 2 D6 | `Job.client` and `Job.kind` are read-only in the admin; `site` is editable | Implemented |
| Phase 2 D7, R2 | `client_change_requires_reason` is always present: boolean if the viewer may change the client, otherwise `null` | Implemented |
| Phase 2 D8 | No audit row when a job is created | Implemented |
| Phase 2 D9 | The reconciliation command may suggest internal jobs and never writes | Implemented (Phase 2d) |
| Phase 2 R1 | The unified lock order (see CB5) | Implemented as far as it applies today |
| Phase 2 R3 | A reason is also required for kind-only changes when the job has sessions | Implemented |
| Phase 2 P1 to P4 | Database kind checks; the null-safe no-change check on audit rows; `site` at most 200 characters; internal to client-pending is not allowed and the previous client is never restored | Implemented |
| Phase 2 C2 | Job presentation lives in `apps/jobs/selectors/presentation.py`, shared with workflows | Implemented |
| Phase 2 A1 (field authorisation) | Restricted fields are refused with 403 before validation, even for `null` or invalid values; the service repeats the check. Accepted consequence: `lead_hand_id: null` from an Employee or Crew Leader is 403. | Implemented |
| Phase 2b-3 confirmations | A Crew Leader clearing a client gets 403 `client_clear_forbidden`; `client_id: null` on an already-pending job is a 200 no-op; reasons are stored stripped with no length limit | Implemented |

### Raised by job sign-off (CP-8, ADR 014; open, not blocking)

| # | Question | Current behaviour |
| --- | --- | --- |
| SO-a | What invoicing does with **no-Client-Manager** groups | Signable with `warning: no_client_manager`; invoicing decides |
| SO-b | A group that goes stale **after** its run is approved or paid | **Resolved (ADR 015 A1, 2026-12-20):** an Admin can re-sign (replace) a stale sign-off while the run is approved or paid; only a manual revoke stays locked until a reopen |
| SO-c | Should Managers be able to sign off | No (S3): Admins only. Approval itself stays with `payroll.manage` |
| SO-d | Turning the gate on | `JOB_SIGNOFF_REQUIRED_FROM` is unset, so it is **off** until set to a pay-period start |

### Raised by client billing (open, not blocking)

| # | Question | Current behaviour |
| --- | --- | --- |
| CB-a | Client portal or client user accounts | Not planned (ADR 010, Q3) |
| CB-b | Invoice delivery: PDF, CSV, email | **Partly resolved (ADR 015, I12):** viewed in the app plus a CSV per invoice (TIME LOG layout), also for credit notes (negative hours). PDF and email stay deferred. |
| CB-c | Travel billing rules | **Resolved (ADR 015, I3):** travel is billed as part of the payable hours and shown separately (Work Hours, Travel, Total Hours). |
| CB-d | Correcting the clock-in Client Manager choice in attendance | **Implemented (CP-10b, ADR 012 Phase 4 revised):** a `client_manager` correction through the ADR 013 workflow, pay-neutral, allowed on paid sessions, never refused because of a job sign-off, which goes stale instead (ADR 014, S6); Managers and Admins can correct a whole crew at once (`apply_to_batch`). *(Was: not possible.)* |
| CB-e | A Crew Leader screen for browsing clients | Crew Leaders hold `clients.view`, but in Phase 1 it is API-only (names, no contact details). The mobile Clients screens are Manager and Admin only. |
| CB-f | **Existing jobs still need manual classification.** Every job that existed before `jobs.0002` is client-pending. | **Still open.** No job is classified automatically. Managers and Admins classify jobs with `PUT jobs/{id}/client/` (API only until Phase 2e); every change is audited. The report helps but decides nothing. |
| CB-g | **Reconciliation report** that lists client-pending jobs and suggests internal candidates | **Implemented (Phase 2d)**: see the [runbook](job-reconciliation.md). Read-only, no `--apply`. **Limits:** the rules come from the workbook and may need tuning on the real job list (run `--scope all` on a copy first); ADMIN/office, Training and Demo are always ambiguous until the business rules are set; only `job_number` and `name` are matched; command-line only, no app screen. |
| CB-h | **Mobile integration for jobs**: client picker, internal switch, `site`, reassignment, history | **Phase 2e, not implemented.** The app does not send or show the new fields; older app versions keep working because the new fields are additive. |
| CB-i | **Client Manager selection at clock-in**, and Client Manager names in assignment payloads | **Backend implemented (CP-10b)**: the punch field, K1 replay, `client_managers` in assignment and job payloads, corrections, job view, TIME LOG and readiness. **Mobile: CP-10c, not yet:** the app does not send or show the choice, so sessions from the current app have no Client Manager until it ships. |
| CB-j | **Billing allocations and invoice protections** | **Reshaped by ADR 015 (accepted):** no allocations; issuing locks Client Manager corrections (`correction_invoice_locked`) and refuses client or kind changes of the job (`job_has_issued_invoice`, I8). **Implemented in CP-11d.** *(Was: Phases 5 and 6, not implemented.)* In particular, **client reassignment does not yet check billing allocations**: no allocations exist, so nothing can be locked by an invoice. The check (refusing a change once any allocation is locked, flagging unlocked ones) is added to the workflow in Phase 5. |
| CB-k | **Historical client names are current names.** The audit row stores only the client's id, so a client renamed later appears under its new name in old history rows. | By decision there are no name snapshots (no schema change). History clients are `{id, name}`; `uses_client_managers` is left out because it is a current setting. |

## Resolved

| Topic | Decision | Recorded in |
| --- | --- | --- |
| Worker logins | Every worker has an Employee record; the User link is optional | ADR 007 |
| Login identifier | Email and password | ADR 007 |
| Job geofence | Optional circle. 100 m default, customisable per job. | ADR 004 |
| GPS thresholds and bad data | 30 m accuracy threshold. Bad GPS data flags the punch, never rejects it. Invalid coordinates are discarded. | ADR 004 |
| Rates | Hourly only, `Employee.hourly_rate`, with snapshots on payroll lines | ADR 005 |
| Rounding | Final amount rounded to 2 dp with `ROUND_HALF_UP` | ADR 005 |
| Work-day timezone | Company timezone, `America/Toronto` | ADR 008 |
| Team notes | Notes are per job, everyone can create them, authors can't edit or delete them, they have urgency categories and work offline. The `workers_can_create_notes` setting is superseded. | ADR 009 (2026-11-10 update) |
| How a LeadHand is linked to a job | They manage a job when they are its `lead_hand` **and** hold an active assignment on it | ADR 011 |
| Clients | A separate table with no client logins. Client Managers (Phase 1) and job clients, kind, site, the client-change workflow and its history (Phase 2) are implemented. Billing allocations and in-app invoices are planned. | ADR 010, ADR 012 |
| Roles | Four roles (Admin, Manager, LeadHand, Employee = stored `worker`), one per user; all are employees | ADR 011 |
| Manager scope | Company-wide (D2). Manages LeadHand and Employee accounts, not Managers (D8). | ADR 011 |
| Admin and Manager attendance for others | Administrative entries: location stored but not flagged, optional reason, must be current (D3) | ADR 011 |
| Self-approval | Nobody reviews their own timesheet (D4) | ADR 011 |
| Django admin | Superuser-only | ADR 011 |
