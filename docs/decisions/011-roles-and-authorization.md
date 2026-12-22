# ADR 011: Roles and centralised authorization

- Status: Accepted (role foundation implemented 2026-11-10; jobs capabilities split for the Jobs API).
  Amended 2026-12-02 by [ADR 012](012-client-billing.md): client capabilities,
  new scope selectors and field-level authorisation (see below).
- Date: 2026-11-10
- Supersedes: the role parts of ADR 006, ADR 007 and the timekeeping
  reviewer assumption

## Context

A Manager role was introduced and the LeadHand role was redefined.
Before this change, role names were compared in six places: services,
selectors, a view, model validation, permission classes and the mobile app.
Each new role would have meant editing all of them.

## Decision

### Four roles, one per user

| Role | Stored value | Summary |
| --- | --- | --- |
| Admin | `admin` | Full company-wide access. Uses the mobile app. |
| Manager | `manager` | Company-wide operations. Uses the mobile app. Manages no accounts (Admins invite and manage users, ADR 016). |
| LeadHand | `leadhand` | An ordinary employee with crew responsibilities on the jobs they manage. **Not** a junior Manager. |
| Employee | `worker` | Personal access only. |

- **The Employee role keeps the stored value `worker`**; only its display
  label changed. There was no data migration and no API change. The
  `workforce.Employee` model, which is the employment record, is unrelated
  and unchanged.
- **Admins, Managers and LeadHands are also employees.** Accounts created
  through the account service always get an Employee record. They clock in
  and out for themselves through the normal flow, with an active
  assignment.

### Capabilities, not role names

`apps/accounts/authorization.py` is the **only** place that maps roles to
abilities:

- `Capability` is an enum of named abilities, such as
  `attendance.record_any`.
- `ROLE_CAPABILITIES` is the fixed role-to-ability map.
- `has_capability(user, ability)` is the check everyone else calls.
- `common.permissions.requires(...)` is the DRF permission class built on
  the same check.
- `manageable_roles(actor)` and `can_manage_role(actor, role)` say which
  accounts an actor may create or manage.

The map:

| Capability | Employee | LeadHand | Manager | Admin |
| --- | :-: | :-: | :-: | :-: |
| `attendance.record_self` | ✓ | ✓ | ✓ | ✓ |
| `attendance.view_own` | ✓ | ✓ | ✓ | ✓ |
| `attendance.request_correction` (future workflow) | ✓ | ✓ | ✓ | ✓ |
| `jobs.view_assigned` | ✓ | ✓ | ✓ | ✓ |
| `attendance.record_crew` | | ✓ | | |
| `attendance.view_crew` | | ✓ | | |
| `jobs.lead` (may be a job's `lead_hand`) | | ✓ | | |
| `jobs.create` (Employees: not designated or assigned; 2026-11-21) | ✓ | ✓ | ✓ | ✓ |
| `jobs.edit_managed` (jobs they manage; name, address, dates and `site` only; `site` added 2026-12-02) | | ✓ | | |
| `assignments.view_crew` (assignments on jobs they manage) | | ✓ | | |
| `assignments.self_assign` (join a job as ordinary crew; 2026-11-21) | | ✓ | | |
| `attendance.record_any` | | | ✓ | ✓ |
| `attendance.view_any` | | | ✓ | ✓ |
| `attendance.review` | | | ✓ | ✓ |
| `jobs.edit_any` (any job, all fields; also marks company-wide access to client changes and gates `kind` and clearing a job's client, ADR 012) | | | ✓ | ✓ |
| `jobs.view_any` (LeadHands from 2026-11-21) | | ✓ | ✓ | ✓ |
| `assignments.manage` | | | ✓ | ✓ |
| `employees.view_any` (employee list without pay, for pickers) | | | ✓ | ✓ |
| `accounts.manage_staff` (2026-12-22, ADR 016: **Admins only**; invite and manage LeadHand and Employee accounts. Managers held it before) | | | | ✓ |
| `accounts.manage_managers` (invite and manage Manager accounts) | | | | ✓ |
| `jobs.set_client` (2026-12-02, ADR 012): choose a client when creating a job; change it on **client** jobs they manage, never clearing it or changing `kind`; read the client change history of jobs they manage | | ✓ | ✓ | ✓ |
| `clients.view` (2026-12-02, ADR 012): browse clients and Client Manager names, never contact details | | ✓ | ✓ | ✓ |
| `clients.manage` (2026-12-02, ADR 012): create and edit clients and Client Managers; see Client Manager email and phone | | | ✓ | ✓ |
| `attendance.choose_client_manager` (2026-12-17, ADR 012 Phase 4 revised): choose the Client Manager a clock-in is for, self or group | ✓ | ✓ | ✓ | ✓ |
| `payroll.manage` (2026-12-09, ADR 005): preview, create, regenerate, approve, mark paid and cancel payroll runs; read their lines and hours (not money: see `payroll.view_pay`); see job sign-off status | | | ✓ | ✓ |
| `invoicing.view` (2026-12-20, ADR 015): see invoices and the billing view (hours only) | | | ✓ | ✓ |
| `invoicing.manage` (2026-12-20, ADR 015): build, refresh, issue and credit invoices | | | | ✓ |
| `payroll.sign_off_jobs` (2026-12-19, ADR 014): sign off and revoke a job group's hours for a pay period (Admins only; Managers see the status through `payroll.manage`) | | | | ✓ |
| `payroll.view_pay` (2026-12-22, ADR 005): see money in payroll (hourly rates, gross, adjustments, final amounts and money totals, in payloads and in the Summary and Detail CSVs). Without it the server omits those keys and columns; hours are never hidden (Admins only) | | | | ✓ |

- The client capabilities are implemented (`clients.*` in Phase 1,
  `jobs.set_client` in Phase 2). The rest of ADR 012's capabilities
  (`billing.*`, `invoicing.manage`) arrive with their phases and are not in the map
  yet; `attendance.choose_client_manager` is (all four roles).
- Employees hold none of the client capabilities. A Crew Leader holds
  `jobs.set_client` but acts only on jobs they manage; the capability alone
  never grants access to a particular job.
- The map is **fixed in code**. Runtime-editable permissions are deferred.
  The map could later be backed by Django's Group and Permission tables
  without changing any caller.
- **Inactive users, anonymous users and unknown roles have no
  capabilities.**
- A test (`tests/test_authorization_centralized.py`) fails if role names
  are compared anywhere else in application code.

### Object-level scope

`apps/jobs/selectors/scope.py` is the single definition of which jobs and
crews a user may act on. Capabilities say *whether* someone may do
something; scope says *which records*.

- **A LeadHand manages a job only when both of these hold:**
  - the job's `lead_hand` is their employee record, **and**
  - they have an **active `JobAssignment`** on that job.

  Being named, or being assigned, is not enough on its own. No ownership
  table was added.
- **A LeadHand's crew** is everyone actively assigned to the jobs they
  manage.
- **Managers and Admins** act company-wide (decision D2).
- **Employees** only see their own records.
- **Out-of-scope records return 404**, so changing an id reveals nothing.
- **Selectors for the jobs API** (added 2026-11-10):
  - `jobs_editable_by`: any job for `jobs.edit_any`, or the jobs a LeadHand
    manages
  - `can_view_crew`
  - `assignments_visible_to`: all; or a LeadHand's managed-job crew plus
    their own; or an employee's own
- **Selectors for job clients** (added 2026-12-02, ADR 012):
  - `managed_jobs` / `manages_job`: unchanged; still the single definition of
    "manages" (designated **and** actively assigned).
  - `may_change_client(user, job)`: needs `jobs.set_client`. With `jobs.edit_any`
    (Managers, Admins): any job. Otherwise (Crew Leaders): only a **client** job
    they manage; on an internal job they can change nothing, because leaving
    internal is a kind change that needs `jobs.edit_any`. It takes an optional
    `manages=` hint so a page of jobs can be evaluated without a query per job;
    **write paths must not pass it** and must call the function on the freshly
    locked row.
  - `client_history_jobs(user)`: the jobs whose client change history `user` may
    read. It needs `jobs.set_client`; `jobs.edit_any` gives every job; Crew
    Leaders get `managed_jobs` (client or internal jobs), evaluated on every read.
- **Scope can be narrower than visibility.** A LeadHand sees every job
  (`jobs.view_any`) but may read client change history only for jobs they
  manage. A job they can see but may not edit is **403** `job_not_editable` on
  `PATCH`; the same job on the history endpoint is **404**, because that scope is
  narrower.

### Field-level authorisation (added 2026-12-02)

Besides *which records* and *whether at all*, some endpoints limit **which
fields** a role may send. For jobs this is `authorize_job_fields` in
`apps/jobs/services/jobs.py`, still driven by capabilities (`jobs.edit_any`,
`jobs.edit_managed`, `jobs.set_client`, `assignments.manage`) and never by
comparing role names.

- It is checked **before** the request body is validated. The **presence** of a
  field is what is authorised, so an unauthorised field is refused with
  403 `field_not_editable` whatever its value (`null`, a default, an unknown id
  or an invalid value). Authorised callers keep the normal 400 validation.
- The services repeat the check, as defence in depth.
- Unknown fields are still 400 from the strict serializer; if a body has both,
  the 403 is reported.
- Operational contract: [docs/api/jobs.md](../api/jobs.md#who-may-send-which-fields).

### Attendance rules by role

| Operation | Employee | LeadHand | Manager | Admin |
| --- | --- | --- | --- | --- |
| Clock self in or out (needs an active assignment) | ✓ | ✓ | ✓ | ✓ |
| Group clock-in or out | ✗ | Crew of jobs they manage | Anyone, any job | Anyone, any job |
| Own status and history | ✓ | ✓ | ✓ | ✓ |
| Staff attendance, exceptions and rejected events | ✗ | Jobs they manage | All | All |
| Crew status | ✗ | Jobs they manage | Any job | Any job |
| Review timesheets | ✗ | ✗ | ✓ except their own | ✓ except their own |

**Administrative entries.** These are Admin or Manager punches for anyone
other than themselves:

- They are stored with `source = admin_entry`. The actor is
  `performed_by`; each employee has their own result, punch and session.
- An optional `reason` is stored in `AttendanceBatch.entry_reason`.
- The location is **stored for reference but never flags the session**,
  because these punches are often made from an office. The API shows
  `requires_review: false`.
- Each employee's active assignment is still validated.
- **They must be current.** A `captured_at` more than
  `ATTENDANCE_ADMIN_ENTRY_MAX_AGE_SECONDS` (15 minutes) before receipt is
  refused (`admin_entry_not_current`), online or through sync. The new
  company-wide access therefore can't be used to backdate attendance;
  backdating belongs to the correction workflow.
- A Manager or Admin punching only themselves is a normal self punch, and
  the normal location rules apply.

**Reviews.** Nobody can review their own timesheet
(`cannot_review_own_timesheet`). This blocks both approving and rejecting.

### Account management and privilege protection

These rules are enforced in `apps/accounts/services/accounts.py`:

| Actor | Can create and manage |
| --- | --- |
| Superuser | Every role, including Admin (normally through the Django admin) |
| Admin | Manager, LeadHand and Employee accounts |
| Manager | None (changed 2026-12-22, ADR 016: only Admins invite and manage users) |
| LeadHand, Employee | None |

- No one manages their own account through the service.
- Only superusers can touch superuser accounts.
- The service never sets `is_staff` or `is_superuser`.
- Roles are fixed when an account is created (decision D9). There is no
  role-change operation.
- New accounts get an unusable password until the invited user sets one through the emailed
  link ([ADR 016](016-user-invitations.md)).
- **The Django admin is superuser-only** (`config/admin_site.py`). Neither
  the application role nor `is_staff` grants access.

### Mobile

- The app recognises all four roles and routes them to `(admin)`,
  `(manager)`, `(leadhand)` and `(worker)`. The last shows "Employee".
- A role the app doesn't know becomes `unknown` and shows an
  "update the app" screen instead of failing sign-in.

## Consequences

- Adding a role, or changing what a role may do, is a change to one file
  plus its matrix test.
- Database changes:
  - `accounts.0002` changes the role choices only; it runs no SQL.
  - `timekeeping.0003` adds the empty-by-default `entry_reason` column.
  - `clients.0002` (2026-12-02) adds `Client.uses_client_managers` and the
    `ClientManager` table. `jobs.0002` (2026-12-02) adds `Job.kind`,
    `Job.client`, `Job.site` and the append-only `JobClientChange` table.
    Both are additive with database defaults.

  No existing rows were changed.
- If a user without the `jobs.lead` capability is named as a job's
  `lead_hand`, the job fails validation.
- Deferred: runtime permission editing, the correction workflow,
  payroll and pay-rate visibility, reports, GPS authorization details,
  settings restrictions and an audit log. See
  `docs/development/open-questions.md`.
