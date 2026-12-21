# ADR 012: Clients, Client Managers, billing allocation and in-app invoicing

- Status: Accepted (design approved 2026-12-02). Implemented so far, all on
  2026-12-02:
  - **Phase 1**: clients and Client Managers.
  - **Phase 2**: a job's client, kind and site; client reassignment through
    `apps/workflows`; the client change history API.
  - **Phase 2d**: the read-only `report_job_reconciliation` command
    ([runbook](../development/job-reconciliation.md)).

  - **Phase 2e** (2026-12-22): the mobile screens (job form, Client section, Change client,
    client history, Jobs to classify, job-list filters).

  **Not yet implemented here:** see the phase table for Phases 3–6.
- Date: 2026-12-02
- Supersedes: the "Future direction" section of ADR 010
- Amends:
  - ADR 004 (location flags no longer set `pending`, from Phase 3);
  - ADR 001 (cross-domain workflows, `apps/workflows`; see its 2026-12-02
    amendment);
  - ADR 011 (capabilities `clients.view`, `clients.manage` and
    `jobs.set_client`; scope selectors; field-level authorisation).

## Context

The company bills its clients for the hours its crews work, but the app
stores no relationship between jobs and clients. Some clients split their
work between several **Client Managers**, and each manager is invoiced
separately. Billing currently happens outside the app, in a spreadsheet
(`docs/design-reference/`).

This ADR covers:

- client master data and Client Managers;
- the job's client, site and kind;
- the Client Manager chosen at clock-in, and a travel answer at clock-out;
- hours-only billing allocations;
- invoices that are viewed in the app.

Payroll stays a separate concern.

Terminology: **Crew Leader** is the display name of the stored role
`leadhand`, and **WorkForce** is the display name of `worker`. Stored
values, capability names and APIs are unchanged (ADR 011).

### Decision labels

The design review used these labels; they are cited where each decision is
described below.

| Label | Decision |
| --- | --- |
| K1 | The raw requested Client Manager id is kept for the replay comparison, alongside the validated Client Manager FK |
| K2 | Client-pending jobs are allowed; the only database rule is that internal jobs have no client |
| K3 | If no eligible sessions remain because all are rejected, `lunch=None` is passed, so no lunch rule applies (the paid-lunch credit itself was removed on 2026-12-09, ADR 005) |
| K4 | A `flagged=true` filter is added, and the existing pending-review `exceptions/` queue is kept |
| K5 | `location.requires_review` stays for API compatibility, documented as informational |
| K6 | Cross-domain job client changes go through `apps/workflows/`, with no jobs ↔ billing imports and no signals |
| K7 | Employee and Crew Leader payloads expose only the permitted Client Manager information; contact details stay restricted |
| K8 | The biweekly schedule is defined once, in the shared `common/pay_periods.py` |

U1–U3 and A1–A6 are the confirmed answers on invoice delivery, rejected
days and the six operating assumptions, cited in the same way.

#### Label index

Several sets of decision labels reuse the same letters and numbers. Code
comments cite **bare** labels (for example `D2` or `A1`) and were deliberately
not changed, so this index says which set each citation belongs to. **Documents
should always write the set**, for example "Phase 2 D2" or "field
authorisation (A1)".

| Set | Labels | Defined | Cited in |
| --- | --- | --- | --- |
| Design review | K1–K8, U1–U3, A1–A6 | The tables above | `apps/jobs`, `apps/clients`, `apps/workflows` (K2, K6, K7) |
| Phase 1 (clients) | D1–D8 | "Phase 1 decisions" below | `apps/clients/` services, models and serializers |
| Phase 2 (jobs) | D1–D9, R1–R3, P1–P4, C2, "A1" (field authorisation), "Correction B" | "Phase 2 decisions" below | `apps/jobs/`, `apps/workflows/`, and `lock_client_for_reference` in `apps/clients/services/clients.py` |
| Phase 2b-4 (history) | D1–D3 | "Phase 2 decisions" below (last rows) | `selectors/presentation.py`, `_client_identity` |
| Role restructuring (2026-11-10) | D1–D21 | ADR 011 and `docs/development/open-questions.md` | `apps/accounts/services/accounts.py` ("decision D9": roles are fixed at account creation) |

**Collisions to watch for**

- `D1`–`D8` mean different things in `apps/clients/` (Phase 1) and in
  `apps/jobs/`, `apps/workflows/` (Phase 2). Even inside one file
  (`selectors/presentation.py`) `D2` can mean "inactive clients" (Phase 2 D2) or
  the history client shape (history D2).
- `A1` in `apps/jobs/` and `apps/workflows/` is **field-presence
  authorisation**, not the design-review assumption A1 (Manager and Admin group
  punches ignore the Client Manager).

**Phase 1 decisions (clients)**

| Label | Decision |
| --- | --- |
| D1 | Creating a Client Manager whose name matches an **active** one is 409 `client_manager_name_taken`, with the existing record's id |
| D2 | Reactivating an inactive Client Manager keeps its stored name and capitalisation; email and phone change only for non-blank values, and clearing needs an explicit `PATCH` |
| D3 | Spaces inside names are not collapsed |
| D4 | Clients are deactivated, never deleted: deletion is disabled in the admin |
| D5 | A name must contain at least one non-whitespace character (database check) |
| D6 | `db_default` on both boolean fields |
| D7 | Stored names are trimmed (database check) |
| D8 | No PostgreSQL `BEFORE DELETE` trigger (declined) |

**Phase 2 decisions (jobs)**

| Label | Decision |
| --- | --- |
| D1 | Assignment items carry the **client only**; Client Manager names wait for Phase 4 |
| D2 | Inactive clients cannot be newly selected, at creation or when changing a job's client. A job keeps a client that is deactivated later. |
| D3 | Managers and Admins may clear a job's client (making it client-pending), with a reason if the job has sessions. Crew Leaders may switch to another active client but not clear it. |
| D4 | A no-op reassignment returns 200 and writes no audit row |
| D5 | Client change history: Managers and Admins company-wide; Crew Leaders only on jobs they manage |
| D6 | In the Django admin `Job.client` and `Job.kind` are read-only and `site` stays editable; every client or kind change goes through the audited workflow |
| D7 | `client_change_requires_reason` is in every job payload; the app uses it as guidance and the server re-checks |
| D8 | Creating a job writes no `JobClientChange` row |
| D9 | The reconciliation command may **suggest** internal jobs from a keyword list but never writes or classifies. **Implemented (Phase 2d)**, see the [runbook](../development/job-reconciliation.md). |
| R1 | Unified lock order: Job → Client → Client Manager → billing allocations → invoice drafts → `DocumentSequence` *(amended by ADR 015: payroll lock first; no allocations; Employee → WorkSession → Invoice → claims → `DocumentSequence`)* |
| R2 | `client_change_requires_reason` is always present: a boolean for viewers who may change the job's client, otherwise `null` |
| R3 | A reason is also required for kind-only changes when the job has sessions |
| P1 | Database checks restrict `Job.kind`, `old_kind` and `new_kind` to `client` or `internal` |
| P2 | `jobs_clientchange_is_a_change` (null-safe, built-in expressions with explicit NULL handling) rejects audit rows that change nothing |
| P3 | `Job.site` is at most 200 characters |
| P4 | Internal to client-pending is not allowed; returning to a client job needs an explicit active client, and the previous client is never restored |
| C2 | Job presentation lives in `apps/jobs/selectors/presentation.py`, shared by the jobs API and workflows; workflows never import `apps/jobs/api` |
| A1 (field authorisation) | Restricted fields are authorised by presence **before** serializer validation, for all restricted fields (403 `field_not_editable`, even for null or invalid values); the service repeats the check. Accepted consequence: Employees and Crew Leaders sending `lead_hand_id: null` get 403. |
| Correction B | A job may keep an inactive client; a no-op to the same client succeeds without checking it; a **different** client is locked and must be active; clearing follows D3 |
| Phase 2b-3 confirmations | A Crew Leader clearing an existing client gets 403 `client_clear_forbidden`; `client_id: null` on an already client-pending job is a 200 no-op; reasons are stored stripped with no length limit |
| History D1 | The history endpoint reuses `jobs.set_client`; `jobs.edit_any` marks company-wide access |
| History D2 | History clients are exactly `{id, name}`; the name is the client record's current name (no snapshots) |
| History D3 | Crew Leaders may read the history of **managed internal** jobs |

**Where bare labels appear in code**

| Where | Labels and what they mean |
| --- | --- |
| `apps/clients/services/client_managers.py`, `apps/clients/api/serializers.py`, `apps/clients/models.py` | D1–D8: Phase 1 |
| `apps/clients/services/clients.py` (`lock_client_for_reference`) | D2: Phase 2 D2; R1: lock order |
| `apps/jobs/services/jobs.py` | A1: field authorisation; D2, D8, R1: Phase 2 |
| `apps/jobs/services/client_changes.py` | D2: Phase 2 D2; R3 |
| `apps/jobs/api/views.py`, `apps/jobs/api/serializers.py`, `apps/workflows/api.py` | A1: field authorisation; C2 |
| `apps/jobs/models/client_change.py` | D4, D8, R3, P2: Phase 2 |
| `apps/jobs/selectors/jobs.py` | D7, R2 |
| `apps/jobs/selectors/presentation.py` | D7/R2, D1 (assignment client), C2, K2, K7: Phase 2; **D2 at `_client_identity` is history D2** |
| `apps/jobs/admin.py` | D6: Phase 2 |
| `apps/workflows/` | K6, D4 |
| `apps/accounts/services/accounts.py` | D9: role restructuring |

## Decision

### Principles

- **Additive only.** New tables, nullable columns and new capabilities. No
  renames, no ERD redesign and no new third-party dependencies.
- **History is never rewritten.** These records are never modified:
  - punches, batches and batch items;
  - `WorkSession` history (times, review status, flags);
  - `WorkSessionReview` and `WorkdayClosure` rows;
  - issued invoice snapshots and locked allocations.
- **Hours only.** Billing has no money, rates, tax or payments. Pay rates
  are never exposed by billing.
- **Payroll is unchanged**, apart from the eligibility fix in Phase 3.
  `PayrollLine` gets no client, Client Manager or billing fields.
- **Modular monolith (ADR 001)** and **capability authorisation
  (ADR 011)** are kept. There are no signals and no hidden side effects.

### Data ownership and dependencies

| Area | Owner | Notes |
| --- | --- | --- |
| Clients and Client Managers | `clients` | Master data. Depends only on `accounts` (capabilities and actors); never on `jobs`. |
| Job client, site and kind; client-change rules, audit (`JobClientChange`) and history | `jobs` | |
| Clock-in Client Manager choice and travel answer | `timekeeping` | Immutable attendance facts |
| Pay | `payroll` | Unchanged, apart from the selector fix |
| Billing calculation, allocations, invoices and numbering | `billing` (new app) | Reads `jobs`, `timekeeping` and `clients`; never writes them |
| Cross-domain workflows | `apps/workflows/` (plain package, implemented in Phase 2) | Calls domain services in the approved lock order; owns no data |

Production imports **implemented today** (checked against the code on
2026-12-02):

```text
clients     -> accounts
jobs        -> accounts, clients, workforce   (clients: models and clients.services only)
workflows   -> accounts, jobs                 (jobs services, selectors and models; never jobs.api)
timekeeping -> accounts, jobs, workforce
payroll     -> timekeeping, workforce         (unchanged)
accounts <-> workforce                        (pre-existing cycle)
```

Planned, **not implemented**:

```text
timekeeping -> + clients                      (Phase 4)
billing     -> see ADR 015 (reads payroll sign-offs and lines; supersedes
               "payroll.services.calculations only")
workflows   -> + billing                      (Phase 5: the workflow's billing steps)
```

**Billing's dependency on Payroll (superseded by ADR 015: billing reads payroll sign-offs and lines; the rules below are history).** It was limited to one pure function.

- Billing imports `calculate_workday_hours` from
  `apps/payroll/services/calculations.py`. That function holds the lunch
  rule (W2), so there is a single source of truth for elapsed time,
  deduction and credit.
- Billing **never** imports or queries `PayrollRun` or `PayrollLine`, and
  never calls payroll selectors, services or run workflows (generation,
  approval or payment).
- Billing never waits for a payroll run, and payroll never waits for
  billing. An `InvoiceRun` is independent of any `PayrollRun`.
- If `calculate_workday_hours` ever needs database access, it must stay
  pure for billing. The other option is to move it to a shared module, as
  a separate decision.
- Import-graph tests enforce these rules, in the style of
  `tests/test_authorization_centralized.py`.
  - **Implemented** in `tests/test_import_boundaries.py` (Phase 2):
    - `jobs` and `clients` never import `apps.workflows`;
    - `workflows` never imports `apps.jobs.api`;
    - `clients` never imports `apps.jobs`;
    - `apps.workflows` is a plain package (not installed, no models or
      migrations), and these packages use no signals.
  - **Added with billing in Phase 5** (not implemented): `billing` imports only
    `payroll.services.calculations` from payroll; `jobs` never imports
    `billing`; `billing` never imports `apps.workflows`.

The existing `accounts` ↔ `workforce` import cycle predates this work and is
left as it is.

### Clients and Client Managers (Phase 1, implemented 2026-12-02)

Implemented in `apps/clients` (migration `clients.0002`), with decisions
D1–D7 approved and D8 declined. API: [docs/api/clients.md](../api/clients.md).

**Model.**

- `Client.uses_client_managers`: `BooleanField(default=False,
  db_default=False)`. Existing clients read `false`.
- `ClientManager`:
  - `client` (FK, PROTECT, `related_name="client_managers"`), `name`
    (200), `email` (optional), `phone` (optional, 40);
  - `is_active` (`default=True, db_default=True`), and timestamps.
- `db_default` keeps `DEFAULT` values in PostgreSQL, so a code rollback that
  leaves the schema in place can still insert rows (D6).

**Names.**

- The service strips names with Python's `str.strip()`, and an empty result
  is a 400.
- Spaces inside a name are kept, so "Jane  Smith" ≠ "Jane Smith" (D3).
- Three database constraints, generated by `makemigrations` inside
  `CreateModel(options=…)`:

| Constraint | Rule |
| --- | --- |
| `clients_manager_name_not_blank` (D5) | `name ~ '[^<WS>]'`: at least one non-whitespace character |
| `clients_manager_name_trimmed` (D7) | `name ~ '^[^<WS>](.*[^<WS>])?$'`: no leading or trailing whitespace |
| `clients_manager_client_name_ci_unique` | Unique index on (`client_id`, `lower(trim(name))`), covering inactive records |

  `<WS>` is `models.WHITESPACE`: an explicit list of the 29 characters for
  which Python's `str.isspace()` is true. It doesn't depend on the database
  locale; `[[:space:]]` would miss the no-break space. A test checks it
  against every Unicode code point.

**Creating and reactivating (D1, D2).**

- `create_client_manager` locks the client row, then looks the name up
  with `Lower(Trim(name))`, so it matches the index exactly:

| The name… | Result |
| --- | --- |
| is new for this client | **201**, created |
| matches an **inactive** record | **200**, `reactivated: true` |
| matches an **active** record | **409** `client_manager_name_taken`, `details: {"client_manager_id", "is_active"}` |

- **On reactivation**, the stored name and its capitalisation are kept.
  `email` and `phone` are replaced **only by non-blank values**; blank or
  missing values never clear saved contact details.
- **Clearing contact details** needs an explicit `PATCH
  client-managers/{id}/` with `""`.
- **Concurrency.** The client-row lock runs writes for one client one at a
  time:
  - two simultaneous creates of one name → 201 and 409;
  - two simultaneous reactivations → 200, then 409, because the record is
    already active (D1).
- **Fallback.** If the unique index still reports a duplicate (a write that
  skipped the lock), the insert's savepoint is rolled back and the request
  takes the reactivate-or-409 path. It never returns a 500.
- **Renaming** onto any other record's name (active or inactive) returns
  409 with that record's id.

**Deletion protection.** Clients and Client Managers are deactivated, never
deleted.

| Path | Protection |
| --- | --- |
| `client_manager.delete()` | Raises `ClientManagerDeletionError` |
| `ClientManager.objects…delete()`, `client.client_managers.all().delete()` | `ClientManagerQuerySet.delete()` raises |
| Deleting a `Client` that has Client Managers | `PROTECT` → `ProtectedError` |
| Django admin | `Client` has no delete view or bulk action (D4). `ClientManager` has no admin page and is shown in a **read-only inline**: no add, change or delete, so admin writes can't bypass the service. |
| API | No delete endpoints (405) |

Not covered, and documented in `apps/clients/models.py` (D8 declined: no
`BEFORE DELETE` trigger):

- raw SQL, `QuerySet._raw_delete` and `ClientManager._base_manager`;
- historical models in data migrations, which don't use the custom manager;
- `TRUNCATE`, as used by test flushes;
- reversing `clients.0002`, which drops the table.

No application code uses any of these paths.

### Who may see client data (K7 and clarification 1)

| Data | Employee (WorkForce) | Crew Leader | Manager | Admin |
| --- | :-: | :-: | :-: | :-: |
| Browse clients (`clients.view`) | | ✓ | ✓ | ✓ |
| Create and edit clients and Client Managers (`clients.manage`) | | | ✓ | ✓ |
| Client Manager **email and phone** | | | ✓ | ✓ |
| The client name and active Client Manager names **of their own assigned jobs** | ✓ (scoped) | ✓ (scoped) | ✓ | ✓ |

**Status.** Since Phase 2, job and assignment payloads carry a job's client as
`{id, name, uses_client_managers}` to everyone who can see the job (Crew
Leaders, Managers and Admins see every job; Employees see the jobs they are
assigned to or created). **Client Manager names in those payloads are not
implemented**: they arrive with Phase 4, together with the clock-in choice.
Email and phone never appear in any job, assignment or history payload.

**How Employees will get Client Manager names (Phase 4).** Employees must be
able to choose a Client Manager when they clock in on an assigned job.

- They receive this data **only through payloads already scoped to them**:
  - `assignments/mine/` items;
  - the job payloads of jobs they may already see.
- These payloads include:
  - the client as `{id, name, uses_client_managers}`;
  - the job's **active** Client Managers as `{id, name}`.
- This **doesn't** grant `clients.view`. Employees can't list, search or
  open clients, or see any client that isn't on their assigned jobs.
- **Email and phone never appear** in job, assignment or attendance
  payloads, for any role. They come only from the `clients/` endpoints,
  which require `clients.manage`. A serializer test asserts this.
- The mobile app caches these names with the assignment list, so the
  Client Manager picker also works offline.

### Job client, site and kind (Phase 2, implemented 2026-12-02)

Implemented in `apps/jobs`. The operational API contract (requests, responses,
errors, check order) is in [docs/api/jobs.md](../api/jobs.md); this section
records the decisions and rules.

**Model.** Migration `jobs.0002_job_kind_client_site_jobclientchange`, which
depends on `clients.0002` (Django also recorded a redundant dependency on
`workforce.0001`, which `jobs.0001` already has).

- `Job.kind`: `client` (default) or `internal`. `default` and `db_default` are
  both `'client'`.
- `Job.client`: a nullable FK to `clients.Client` (PROTECT, `related_name="jobs"`).
- `Job.site`: optional text of up to 200 characters (P3), separate from `name`
  and `address`. `db_default` is `''`.
- `db_default` keeps the defaults in PostgreSQL, so code that predates the
  columns can still insert jobs.

**Database constraints.** (This replaces the earlier statement that the only
database check is internal-has-no-client.)

| Table | Constraint | Rule |
| --- | --- | --- |
| `Job` | `jobs_job_kind_valid` (P1) | `kind` is `client` or `internal` |
| `Job` | `jobs_job_internal_has_no_client` | `kind = 'client'` or no client. **"A client job must have a client" is deliberately not a rule:** client-pending is a legitimate, permanent state (K2). |
| `JobClientChange` | `jobs_clientchange_kinds_valid` (P1) | `old_kind` and `new_kind` are `client` or `internal` |
| `JobClientChange` | `jobs_clientchange_old_internal_no_client`, `jobs_clientchange_new_internal_no_client` | An internal kind never has a client on either side |
| `JobClientChange` | `jobs_clientchange_is_a_change` (P2) | A row must record a change: the kind changed, **or** exactly one client side is NULL, **or** both are set and differ |

`jobs_clientchange_is_a_change` is built from Django's own expressions with
explicit NULL handling, because a CHECK passes when its condition is NULL.
NULL → NULL and A → A with the same kind are therefore rejected, and it backs
up the no-op rule (D4).

**`JobClientChange`.** Append-only: job, old and new kind, old and new client,
`changed_by`, `changed_at` and `reason` (blank by default; the workflow requires
one only for jobs with attendance, so the database doesn't).

- Rows are written only by the job-client workflow. **None is written when a job
  is created (D8) or when a request changes nothing (D4).**
- The previous client stays in `old_client` when a job becomes internal or is
  cleared, and is **never restored automatically**.
- Protections: `save()` on an existing row, `delete()`, and the QuerySet's
  `update()` and `delete()` (also through `job.client_changes`) all raise; the
  admin is read-only; every foreign key is PROTECT. Not covered, and never used
  by application code: raw SQL, `_base_manager`, historical models in
  migrations, `TRUNCATE`, and reversing `jobs.0002`.

**Existing data.** Every job that existed before the migration reads
`kind = client`, no client and an empty site, so all are client-pending. No job
was classified automatically, and no historical attendance, review, closure or
payroll data was touched.

**Who may do what.**

| Action | Employee | Crew Leader (stored role `leadhand`) | Manager / Admin |
| --- | :-: | :-: | :-: |
| Create a job (client-pending unless a client is chosen) | ✓ | ✓ | ✓ |
| Choose an active client at creation (`jobs.set_client`) | ✗ (403) | ✓ | ✓ |
| Create an internal job, or send `kind` (`jobs.edit_any`) | ✗ (403) | ✗ (403) | ✓ |
| Change an existing job's client | ✗ | Client jobs they manage, to another active client | Any job |
| Clear a job's client (client-pending) | ✗ | ✗ (`client_clear_forbidden`) | ✓ |
| Change a job's `kind` | ✗ | ✗ | ✓ |
| Set `site` | At creation | At creation; jobs they manage | Any job |
| Read client change history | ✗ (403) | Jobs they manage, client or internal | Any job |

**Rules.**

- **Transitions.** Client → internal clears the client and records it in the
  audit row. Internal → client needs an explicit **active** client (P4).
  Internal → client-pending is not allowed. A job is client-pending only as a
  client job without a client.
- **Active clients (Phase 2 D2, Correction B).** Only active clients can be
  **newly** selected. A job keeps a client that is deactivated later, and
  re-sending that same client is a no-op that does not check whether it is
  active. A different client is locked and must be active.
- **Reason (R3).** For any actual client or kind change, a non-empty reason is
  required when the job has **any** work session on any of its assignments, in
  any state. The server decides this from the locked job; the
  `client_change_requires_reason` payload field (D7, R2) only guides the app.
  Reasons are stored stripped, with no length limit.
- **No-op (D4).** The same kind and client as now is 200 with no audit row,
  decided after authorisation and transition rules and before the client and
  reason checks. A Crew Leader sending `client_id: null` for an already
  client-pending job gets this 200, because there is nothing to clear.
- **Field authorisation (A1).** Who may send which field is decided **before**
  serializer validation, by `authorize_job_fields` in
  `apps/jobs/services/jobs.py`, and repeated in the services. An unauthorised
  field is 403 `field_not_editable` whatever its value (including `null` and
  invalid values). `PATCH jobs/{id}/` accepts `site` but never `client_id` or
  `kind`.
- **Admin (D6).** `Job.client` and `Job.kind` are read-only in the Django
  admin; `site` stays editable. Every client or kind change therefore goes
  through the audited workflow.

### Cross-domain job client change (K6, implemented in Phase 2b-3)

`backend/apps/workflows/` is a **plain Python package, not a Django app**:
no models, no migrations and no `INSTALLED_APPS` entry. It owns no data. It
holds cross-domain workflows and their thin API views, and is mounted in
`config/urls.py`.

- `common/` isn't used because it's domain-neutral infrastructure.
- Putting the workflow in `jobs` would make jobs import billing (Phase 5).
- Putting it in `billing` would make billing call jobs services.
- **Division of work:** the `jobs` service owns the rules and the audit
  persistence (`apply_client_change`); `clients` owns the lock helper
  (`lock_client_for_reference`); `workflows` owns the transaction boundary and
  the order of calls.
- Response bodies are built by the shared presentation module
  `apps/jobs/selectors/presentation.py` (C2), so `workflows` never imports
  `apps/jobs/api`.
- No signals and no hidden side effects.

**Signature.** `change_job_client(*, actor, job_id, kind, client_id, reason)` in
`apps/workflows/job_client.py` returns `JobClientChangeResult(job, change)`.
`change` is `None` for a no-op.

**Steps (implemented).**

1. Open `transaction.atomic()`.
2. **Jobs** `lock_job(job_id)`: `SELECT … FOR UPDATE` on the job, freshly read.
3. **Jobs** `apply_client_change(actor, job, kind, client_id, reason)` in
   `apps/jobs/services/client_changes.py`, always against the **locked** row:
   1. **Authorisation.** `may_change_client(actor, job)` (in
      `apps/jobs/selectors/scope.py`), called without any precomputed hint, so
      management is queried again: Managers and Admins (`jobs.set_client` and
      `jobs.edit_any`) on any job; Crew Leaders (`jobs.set_client` only) on
      **client** jobs they manage, otherwise 403 `job_not_editable`. A `kind`
      different from the job's needs `jobs.edit_any` (403
      `field_not_editable`). Nothing from `viewer_context`, and not the
      `client_change_requires_reason` value the app saw, is trusted.
   2. **Transition rules:** an internal job never has a client (400
      `internal_job_has_client`); internal → client needs a client (400
      `client_required`); clearing an existing client needs `jobs.edit_any`
      (403 `client_clear_forbidden`).
   3. **No-op:** same kind and client returns `None` before anything else.
   4. A **different** client is locked with `lock_client_for_reference`
      (`FOR NO KEY UPDATE`) and must be active (400 `client_inactive`; an
      unknown id is 400 `validation_error`).
   5. **Reason rule:** 400 `client_change_reason_required` when the job has any
      work session and the stripped reason is empty.
   6. Save the job and write one `JobClientChange` row.
4. Commit: the job change and its audit row succeed or fail together.

**Steps added in Phase 5 (not implemented).**

- Before step 3, **Billing** `client_change_blockers(job_id)`: any locked
  allocation refuses the change with 409 and nothing changes.
- After step 3, **Billing** `flag_allocations_after_client_change(…)`:
  unlocked allocations whose client differs become `needs_attribution`; a
  Client Manager belonging to the old client is cleared; each change is written
  to `BillingAllocationChange`.

**Exposed as** `PUT /api/v1/jobs/{id}/client/` (`kind`, `client_id`, `reason`;
all required), served by `apps/workflows/api.py`. Check order: authentication;
`jobs.set_client` (Employees get 403 for every job); the job must be visible
(404); `may_change_client` (403 `job_not_editable`); a disallowed `kind` (403
`field_not_editable`, before body validation); strict body validation (400);
then the workflow, which repeats every check on the locked row.
`PATCH /jobs/{id}/` doesn't accept `client_id` or `kind`, so nothing can bypass
the workflow. `POST /jobs/` may set the client and kind at creation, because a
new job has no history.

**Lock order everywhere (Phase 2 R1, amended 2026-12-02):**

1. `Job`
2. `Client`
3. `ClientManager`
4. billing allocations
5. invoice drafts
6. `DocumentSequence`

- **Implemented today:** Job → Client (the workflow; job creation takes only the
  Client lock, since the new job is invisible to others) and Client → Client
  Manager (the Phase 1 clients services). Allocations, drafts and the sequence
  arrive with Phases 5 and 6.
- A path takes **only the locks it needs, always in this order, never in
  reverse.** This amends the earlier order, which omitted the client rows.
- A newly chosen client is locked with `FOR NO KEY UPDATE`. It conflicts with
  the `FOR UPDATE` that deactivation takes and with any other `UPDATE` of the
  row, so a job is never **newly** assigned a client after that client was
  deactivated: whichever commits first wins, and a deactivation that loses
  simply proceeds afterwards (the job keeps the client, Phase 2 D2). It does
  not conflict with foreign-key inserts that merely reference the client.
- Concurrency tests on PostgreSQL cover these cases:
  `apps/workflows/tests/test_job_client_concurrency.py` and
  `apps/clients/tests/test_client_lock.py`.

### Client change history API (Phase 2b-4, implemented)

`GET /api/v1/jobs/{id}/client-changes/`, in the jobs API
(`JobClientChangesView`): read-only, paginated, newest first (`changed_at`
descending, then `id` descending). Operational detail is in
[docs/api/jobs.md](../api/jobs.md#client-change-history).

- **Access (Phase 2 D5, history D1 and D3).** It needs `jobs.set_client`;
  `jobs.edit_any` (Managers and Admins) reads any job; Crew Leaders read only
  jobs they manage **right now** (the existing management rule), client or
  internal. Employees never.
- **Order of checks.** The capability comes first, so Employees get 403 whether
  or not the job exists. Then one scope lookup: a job that doesn't exist and one
  outside the caller's scope return the same 404. A Crew Leader who stops
  managing a job loses access immediately (scope is checked on every read).
- **Response.** Each item carries the old and new kind, the old and new client,
  `changed_by`, `changed_at` and `reason`, read from the audit row, never from the
  job's current state. Clients are exactly `{id, name}` (history D2), and the name
  is the client record's **current** name because the row stores only the id.
  There are no Client Manager names, emails, phones or pay data.
- Implemented in `client_history_jobs` (scope), `client_change_list` (selector,
  with `select_related`, so the number of queries doesn't grow with the number
  of rows) and `client_change_data` (presentation).

### Attendance additions (Phase 4)

- `AttendanceBatch` gains:
  - `client_manager` (nullable FK, PROTECT), the **validated** clock-in
    choice;
  - `client_manager_requested_id` (nullable integer), the **raw** value
    sent. It's used only for the replay comparison (`same_event`) and
    audit (K1);
  - `includes_travel` (nullable boolean).
- `WorkSession.includes_travel` (nullable boolean) is copied from the
  accepted clock-out.

Clock-in rules:

- ~~Only Employees and Crew Leaders choose a Client Manager; Manager and Admin
  punches ignore any choice (A1).~~ **Revised (CP-10, see the amendment at the end):** whoever
  performs the clock-in chooses, in all four roles.
- A group punch has one choice for the whole group.
- **An invalid, inactive or foreign Client Manager never rejects a punch.**
  The validated field stays null, the raw value is kept, and billing
  attributes the time later.

Travel:

> **Superseded 2026-12-09 (payroll MVP, CB8).** Travel is now a duration,
> `AttendanceBatchItem.travel_minutes` (0–480 in 5-minute steps), and it is
> **paid** at the normal rate. It is already captured (`timekeeping/0005`),
> so Phase 4 no longer adds `includes_travel` to `AttendanceBatch` or
> `WorkSession`. The rules below about *when* it is asked still apply.

- Travel is asked at **every** clock-out:
  - clock out of this job only;
  - the clock-out half of a job switch;
  - Finish workday;
  - Manager and Admin group clock-outs.
- A group gives one answer.
- Travel is asked **before** the lunch question.
- ~~It's informational.~~ It is paid (see the note above). Billing users
  can't edit it (A2).

Payloads and release order:

- Both fields are optional. Old queued events stay valid, and the offline
  queue, event ids, idempotency and account ownership are unchanged.
- **The server ships before the mobile app**, because the punch serializer
  silently drops unknown fields.

### Flags become informational (Phase 3)

**Status:** implemented 2026-12-09 with the payroll MVP (CP-1), separately
from billing. The billing side of eligibility waits for Phase 5. The lunch
formula itself was changed on 2026-12-09 (ADR 005): an unpaid lunch deducts
30 minutes and there is no paid-lunch credit.

- `add_exception_flags` still records every flag, but **no flag sets
  `review_status = pending` any more**.
- Invalid clock-outs are still rejected, and the session stays open.
- Existing `pending` sessions, reviews, punches and flags are untouched.
- A new `flagged=true` staff filter drives the mobile "Flagged" view. The
  existing pending-review `exceptions/` queue is kept and keeps listing
  historical pending sessions (K4).
- `location.requires_review` stays in API output for compatibility and is
  documented as informational (K5).
- **Eligibility for payroll and billing is "closed and not rejected"**. It's
  a query rule: no status is written and no reviewer is invented.
  `WorkSession` requires a reviewer for approved or rejected sessions.
- `payroll.selectors.workdays` excludes rejected sessions. If none remain, it
  passes `lunch=None` (K3, U2). It also holds back incomplete days (an open
  session, or an unreviewed `clock_out_rejected` session); see ADR 005.

### Billing calculation (Phase 5)

> **Superseded by [ADR 015](015-invoicing.md) (proposed 2026-12-19, CP-11a).** Invoicing bills the hours of the Admin job sign-offs (ADR 014), which are the payroll lines; there is no separate billing formula (`BillingWorkday`, `SessionBillable`). The text below is kept as history and is not to be built.


Pay periods:

- Sunday to Saturday, 14 days, anchored on 2026-11-22.
- Defined once, in a shared `common/pay_periods.py` (K8).
- `InvoiceRun` uses them independently of `PayrollRun`.

Daily calculation, per employee and work date:

1. Take the eligible sessions: closed, not rejected, **internal jobs
   included**. Durations are integer seconds, truncated as in
   `calculate_workday_hours`.
2. Lunch is the `WorkdayClosure` value, or `None` when no eligible session
   remains.
3. E (elapsed), D (deduction) and C (credit) come from
   `calculate_workday_hours`, converted to exact whole seconds.
4. The billable time is **B = min(E, E − D + C)**. A paid lunch is never
   billed beyond the elapsed time.
5. The non-billable time N = E − B is spread across the sessions in
   proportion to their duration, using largest remainders. Ties go to the
   earliest clock-in, then the lowest session id.
6. Each session's billable time is its duration minus its share. It's never
   negative, and the sessions add up to exactly B.
7. Days with an open session are skipped.
8. Internal sessions get calculation rows but never allocations.

Models:

- `BillingWorkday`: employee, work date, E, D, C and B in seconds, lunch,
  method version, inputs hash, calculated at and by, and `superseded_at`.
  There is one current version per (employee, work date).
- `SessionBillable`: `workday`, `work_session` (PROTECT), duration, lunch
  share and billable seconds. Unique (`workday`, `work_session`).
- The inputs hash is SHA-256 of:
  - the method version;
  - the sorted session ids, starts, ends and eligibility;
  - the closure id and lunch.

  A different hash creates a **new version**. Old versions are kept, and
  protected because allocations refer to them.

### Billing allocations (Phase 5)

> **Superseded by [ADR 015](015-invoicing.md) (proposed 2026-12-19, CP-11a).** There are no billing allocations: the Client Manager is chosen at clock-in (Phase 4 revised) and corrected through ADR 013, and the sign-off covers every session. The text below is kept as history.


`BillingAllocation` fields:

- `work_session` (FK, PROTECT): the link to the attendance record.
- `session_billable` (FK, PROTECT): **the exact calculation version** used
  when the allocation was created or last edited. The service checks that
  `session_billable.work_session == work_session`.
- `job`, `client`, `client_manager` (nullable).
- `site_snapshot` and `includes_travel_snapshot`.
- `seconds` (positive), `billable`, `non_billable_reason`.
- `source`: `clock_in_default`, `split`, `manual` or `correction`.
- `status`: `draft`, `needs_attribution`, `locked` or `void`.
- `corrects` (FK to itself), plus created and updated by and at.

`BillingAllocationChange` is an append-only audit row: before and after
(JSON), action, actor (or "system"), time and reason.

**Why the calculation version is referenced.** Through `session_billable`,
an allocation keeps, after any number of recalculations:

- the billable seconds and lunch share that were available;
- the `BillingWorkday` it came from, with E, D, C, lunch, method version
  and hash.

Copying a few numbers onto the allocation would lose the per-session
distribution and duplicate data.

**Lifecycle:**

- **Preparation pulls data and is idempotent.** It creates a
  `clock_in_default` allocation for each eligible client-job session, using
  the clock-in Client Manager, the job's client and snapshots of the site
  and travel answer. The allocation is marked `needs_attribution` when:
  - the job is client-pending;
  - the client requires a Client Manager and none is set;
  - the client doesn't match.
- **Edits** go through `PUT billing/sessions/{id}/allocations/`, which
  replaces the session's allocations atomically. It:
  - locks the current `SessionBillable` and the session's allocations;
  - checks that the total is at most the billable time;
  - checks each Client Manager's client and that it's active;
  - requires a reason for non-billable time;
  - voids and recreates rows, referencing the **current** version.
- **Non-billable allocations** count towards reconciliation and never
  become invoice lines.
- **The remainder is calculated, never stored.**
- **Every action writes a `BillingAllocationChange`.**
- **Issuing an invoice locks its allocations.**
- **Crew Leaders** may view and edit allocations only on jobs they manage
  (`manages_job`). This is checked on every write.

**Recalculation never silently changes manual work:**

| Situation | Behaviour |
| --- | --- |
| The allocations still add up to the current billable time | They stay on their original version, and nothing changes |
| Mismatch, and the only allocation is a never-edited `clock_in_default` | It's voided and a new default is created on the current version (actor "system", reason "recalculated") |
| Mismatch, and any manual work exists | The allocations are flagged `needs_attribution`, and their values are kept |
| Locked allocations | Never touched. Extra time goes on a supplementary invoice; less time is flagged for a credit note. |

### Invoicing (Phase 6)

> **Superseded by [ADR 015](015-invoicing.md) (proposed 2026-12-19, CP-11a).** One invoice per (client, Client Manager, pay period), built from sign-offs; credit note and reissue instead of supplementary invoices and replacements; a CSV per invoice. Numbering (`INV-YYYY-NNNN`, `CRN-YYYY-NNNN`, gapless) is kept. The text below is kept as history.


Models:

| Model | Fields and rules |
| --- | --- |
| `InvoiceRun` | Period start and end, unique and validated against the pay schedule |
| `Invoice` | `document_type` (`invoice` or `credit_note`), `status` (`draft` or `issued`), `number` (null until issued, unique), `is_supplementary`, `credits` and `replaces` (FKs to Invoice), and client, job and Client Manager FKs. Snapshots: client and Client Manager names and contact details, job number and name, period, reason, and issued at and by. |
| `InvoiceLine` | Allocation (PROTECT), `credited_line`, work date, employee name, job number and name, site, seconds (negative on credit notes) and travel |
| `DocumentSequence` | Series and year, last number. Unique (series, year). |

**Grouping:**

- There is one invoice per (InvoiceRun, client, job, Client Manager or
  none).
- Site isn't part of the key. It's **subtotalled** from the immutable
  lines.
- Hours are summed in seconds and shown to two decimal places.

**Readiness is per job and period, across all of the job's Client Manager
groups (A3).** Job J is ready in period P only when all of these hold:

1. J is a client job with a client, so it isn't client-pending.
2. Every session of J with a work date in P is closed.
3. Each eligible session has a current `SessionBillable`. The readiness
   check re-hashes the inputs, so any pending recalculation blocks J.
4. Each session's non-void allocations add up to exactly its billable time.
5. None of J's allocations in P is `needs_attribution`.
6. If the client uses Client Managers, every billable allocation has one.
   Allocations made before a Client Manager was deactivated stay valid.
7. Every allocation's client is J's client, and each Client Manager belongs
   to that client.

When J is ready, every Client Manager group of J can be drafted, and each
document is issued separately. When J isn't ready, none of its groups can be
issued.

**Other jobs are never blocked**, client-pending jobs included. Those are
listed as unresolved.

**Draft generation is idempotent (clarification 2).**

`POST invoicing/runs/{id}/drafts/` can be repeated safely. For each group
(InvoiceRun, client, job, Client Manager) of a ready job:

| An original invoice for the group… | Result |
| --- | --- |
| doesn't exist | A draft is created |
| exists as a **draft** | **It is reused.** Its lines are rebuilt from the job's current ready allocations, in the same transaction. Header snapshots are refreshed. It never gets a number. |
| has been **issued** | No new original. It's reported as issued; unbilled time is offered as a supplementary invoice instead. |

How this is enforced:

- **In the database.** A partial unique constraint on `Invoice` covers
  (`invoice_run`, `client`, `job`, `client_manager`) where
  `document_type = invoice`, `is_supplementary = false` and `replaces` is
  null.
  - It uses `nulls_distinct=False` (Django 5.2 and PostgreSQL 17), so the
    no-Client-Manager group is unique too.
  - Duplicates that race hit this constraint and take the reuse path.
- **In the service.** Drafts are refreshed only after taking the locks it needs in
  the unified lock order (Job → allocations → invoice drafts; see "Lock order").
  A draft for a job that is no longer
  ready is left as it is and can't be issued until the job is ready again.

Legitimate correction documents stay possible:

- **Supplementary invoices** (`is_supplementary = true`) are created only
  by the explicit supplementary action, after the original is issued.
  - There may be any number of *issued* supplementary invoices.
  - There is at most one *draft* supplementary per group, and repeating
    the action reuses it.
- **Credit notes** (`document_type = credit_note`, `credits` set) are
  allowed for any issued invoice, with at most one draft credit note per
  credited invoice.
- **Replacements** (`replaces` set) are a full credit note plus a new
  invoice. They are excluded from the original constraint, with at most one
  draft replacement per replaced invoice.
- The net invoiced seconds of an allocation never exceed its seconds. This
  is checked in the service.

**Issuing.**

- One transaction takes the locks it needs in the unified lock order (see "Lock
  order"): Job → allocations → the draft → `DocumentSequence(series, year)`, all
  with `select_for_update`.
- It assigns `INV-YYYY-NNNN` or `CRN-YYYY-NNNN`, where the year comes from
  the issue date in America/Toronto (A5).
- It locks the allocations and freezes the snapshots.
- Numbers have no gaps and are never reused. Issued documents refuse
  changes.

**Snapshots.** Names, contact details, job number and name, and the period.
Each line keeps its date, employee name, site, seconds and travel answer.
There is no pay data, money or tax.

**Delivery is in the app only (U1, A6).** The list and details show:

- the number, status, client, job, Client Manager and period;
- the lines, with site subtotals;
- the links between originals, credit notes, replacements and supplementary
  invoices.

There is no PDF, CSV, email or external delivery, and no dependency for
them.

### Capabilities

These are added to `apps/accounts/authorization.py`:

| Capability | Employee | Crew Leader | Manager | Admin |
| --- | :-: | :-: | :-: | :-: |
| `clients.view` | | ✓ | ✓ | ✓ |
| `clients.manage` | | | ✓ | ✓ |
| `jobs.set_client` (implemented, Phase 2): choose a client at creation; change it on client jobs they manage (never clearing it, never changing the kind); read client change history on managed jobs | | ✓ | ✓ | ✓ |
| `attendance.choose_client_manager` (**revised 2026-12-17: all four roles**) | ✓ | ✓ | ✓ | ✓ |
| `billing.allocate_crew`, `billing.allocate_any` | *Dropped (ADR 015): no allocations* | | | |
| `invoicing.manage` (view, prepare, issue, correct) | *Replaced by ADR 015: `invoicing.view` (Managers, Admins) and `invoicing.manage` (Admins only)* | | | |

Notes:

- **Implemented:** `clients.view` and `clients.manage` (Phase 1) and
  `jobs.set_client` (Phase 2). The rest arrive with their phases. All are in
  the capability map in `apps/accounts/authorization.py` and in ADR 011.
- The existing `jobs.edit_any` also gates **`kind`** and **clearing** a job's
  client, and marks **company-wide access** to client change history
  (Managers and Admins). Crew Leaders hold `jobs.set_client` but act only on the
  jobs they manage.
- Employees hold none of the client capabilities, so every client endpoint and
  the history endpoint are 403 for them, checked before any record is looked up.
- **Crew Leaders have no invoicing access at all**, read or write (A4).

### Existing data

| Migration | Effect on existing data |
| --- | --- |
| `clients/0002` | Clients default to not using Client Managers |
| `jobs/0002_job_kind_client_site_jobclientchange` (implemented) | Every job becomes a client job with no client (client-pending) and an empty site; the checks hold immediately; no row is rewritten |
| `timekeeping/0005` | New fields are null; nothing is rewritten |
| `billing/0001` | New tables only |

- **Implemented (Phase 2d, Phase 2 D9):** a read-only, advisory
  `report_job_reconciliation` command
  ([runbook](../development/job-reconciliation.md)). It has no `--apply`
  option and never changes data. It examines only `job_number` and `name`, in
  a PostgreSQL `READ ONLY` transaction.
  - **Conservative rules:** ADMIN/office, Training and Demo/test matches are
    **always ambiguous**, even on an exact match. Placeholders such as N/A are
    never internal. An existing client or a client-style job number downgrades
    a match to ambiguous. Vehicles and company premises use the normal
    strong (exact) and possible (contained) tiers.
  - Its suggestions are not business decisions; a person reviews them.
  - The first operational review should use `--scope all`.
- **No job is classified automatically.** Managers and Admins resolve client-
  pending jobs, and each change is audited. In the app that is the
  Change client screen and "Jobs to classify" (Phase 2e); the API is
  `PUT jobs/{id}/client/`.

### Phases and approval gates

| Phase | Scope | Gate |
| --- | --- | --- |
| 0 | This ADR and the documentation updates | Approved 2026-12-02 |
| 1 | Clients and Client Managers: models, API, capabilities, mobile screens (Manager and Admin only; Crew Leaders' `clients.view` is API-only for now) | **Implemented 2026-12-02** |
| 2 | Job client, site and kind; `JobClientChange`; `apps/workflows` (jobs step); jobs API and client change history | **Implemented 2026-12-02** as 2a (model and migration), 2b-1 to 2b-4 (API, workflow, history). Documentation: 2b-5. |
| 2d | `report_job_reconciliation` command (Phase 2 D9) | **Implemented 2026-12-02** (advisory, read-only) |
| 2e | Mobile screens for job client, kind, site, reassignment and history | **Implemented 2026-12-22** (mobile CP-12) |
| 3 | Flags informational; `flagged` filter; payroll selector fix | **Implemented 2026-12-09** (payroll MVP CP-1) |
| 4 | Clock-in Client Manager and travel (server first, then mobile); Client Manager names in assignment payloads | Not started. Phases 1–3 deployed |
| 5 | Billing calculation, allocations, reconciliation; workflow billing steps | **Superseded by ADR 015** (never built) |
| 6 | In-app invoicing | **Superseded by ADR 015**: CP-11b onward, after approval |

Every phase runs the full backend and mobile test and check suites. J1, J2,
npm audit and device QA remain separate tasks.

## Consequences

- Client billing becomes auditable end to end: from the clock-in choice,
  through each allocation edit and calculation version, to the immutable
  invoice line.
- `apps/workflows/` is a new kind of package, implemented in Phase 2 and
  justified by one concrete need. Future cross-domain workflows go there too,
  rather than into either domain.
- **Until Phase 5, `PUT jobs/{id}/client/` has no billing steps.** It doesn't
  yet refuse a change because an invoice locked an allocation, or flag
  allocations; no allocations exist yet.
- **The Phase 2d report suggests candidates but classifies nothing.** People
  classify jobs in the app ("Jobs to classify").
- **Client change history shows each client's current name.** The audit row
  stores only the client id, so a renamed client appears under its new name in
  old rows; there are no name snapshots.
- From Phase 3, location problems no longer create review work. They stay
  visible as flags, and only explicit rejection excludes time.
- Billing duplicates no payroll logic. *(Amended by ADR 015: it reads the sign-offs, which are the payroll lines.)*
- Invoices can't be sent from the app yet. PDF, CSV, email and client portal
  access (ADR 010's original direction) are future enhancements.
- Correcting attendance itself (T1, W-a) is still the separate, future
  correction workflow. Billing corrections never edit attendance.

## Amendment: Phase 4 revised (CP-10, accepted 2026-12-17)

Status: **accepted**. CP-10b (backend) is built; the mobile app is CP-10c. It replaces "Attendance additions
(Phase 4)" **only** where stated; K1, K7 and the visibility table stand. Goal: every
session records the Client Manager the time is for, so the job view, TIME LOG and
invoicing group by Client Manager + Job. **Pay never depends on it.**

### Revisions

- **R-A (confirmed).** Whoever performs the clock-in chooses: Employees, Crew Leaders,
  Managers and Admins, self and group punches (admin entries too). This replaces A1/CB6.
  `attendance.choose_client_manager` goes to all four roles (ADR 011 updated at build).
- **R-B (confirmed, four refinements).** A new correction kind `client_manager`, same
  workflow, roles and "never your own". Not refused for payroll locks, and **never refused
  because of a job sign-off**: a sign-off goes stale; it never blocks a correction (ADR 014, S6;
  the `refuse_if_signed_off` seam was deleted). Issued invoices will lock in the invoicing phase.
  Replaces CB-d. Refinements: (1) it is **pay-neutral**, so a pending one never holds a
  day back or counts in `has_pending_correction` for payroll, and must not block a pay
  correction: the one-pending-per-session index is split in two (pay kinds; `client_manager`);
  (2) `corrected` stays "times or lunch" (the CSV column), with a separate
  `client_manager_corrected`; (3) a correction picks a manager, it cannot clear one (a null
  would fall through to the punch's choice); (4) it needs `uses_client_managers`, an active
  manager of the job's client, and re-checks both at approval.
- **R-C (confirmed).** Effective Client Manager = latest approved `client_manager`
  correction, else the clock-in batch's validated choice, else null.

### Model (migration `timekeeping/0009`, additive; no column altered or dropped)

- `AttendanceBatch`: `client_manager` (FK `clients.ClientManager`, null, PROTECT) and
  `client_manager_requested_id` (nullable integer: the raw value, K1). Clock-in batches only.
- `CorrectionKind.client_manager`; `AttendanceCorrection.requested_client_manager` and
  `original_client_manager` (FKs, null, PROTECT; original null = none chosen). For this kind
  `requested_time` is null and `original_time` is the session's clock-in (A2 lateness).
- Checks replaced (constraints only, as in 0007/0008): `kind_valid`; `lunch_fields_match_kind`
  becomes `kind_fields_match` (each kind has exactly its own fields, travel excepted); the
  pending index is split as above.

### The one expression and its readers

`effective_client_manager_id()` in `selectors/attendance.py` (Coalesce of the latest approved
correction and the clock-in punch's batch choice), with names looked up in one extra query.
A guard test pins every module that reads a batch's or correction's Client Manager.

| Reader | Switches to |
|---|---|
| payroll `calculate_period` → `PlannedLine.client_manager_id` → `job_group` | effective id; job view groups are (job, manager) |
| run/preview summaries (`jobs[].client_manager`) | `{id, name}` or null; groups ordered client, job, manager |
| TIME LOG "Manager" | the manager's name, blank when null; sorted Client, Manager, Job#, Employee, Date, Start (proposal: the spreadsheet's order) |
| readiness | new information-only section: sessions on Client-Manager clients with none |
| session payloads | `client_manager` `{id, name}`, `client_manager_corrected` |
| correction payloads | `requested_client_manager`, `original_client_manager` as `{id, name}` |
| crew status, status | not needed (open sessions use the session payload) |
| stale-draft F1 | unchanged: `comparable()` has no manager, so a change never stales a draft (tested) |

### Punches, replay and visibility

- `_EventSerializer` accepts `client_manager_id` on a clock-in (a clock-out with it is 400)
  and never rejects on its value: a non-integer is kept as null; an unknown, inactive or
  foreign id leaves the validated FK null and the raw id stored. It is validated only when the
  job's client `uses_client_managers`. One choice per group punch.
- Replay (K1): `same_event` also compares the raw id (`None == None` for old events), so a
  retry with a different id is `IdempotencyConflictError`.
- K7: `assignments/mine/` and job payloads get `client_managers: [{id, name}]` (active only)
  beside `client`, prefetched (no N+1). Never email or phone outside `clients.manage`
  endpoints; serializer tests assert it for assignment, job, attendance, correction and
  payroll payloads. No `clients.view` is granted.

### Mobile and correction flow

- Picker (names only), nothing preselected, for jobs whose client uses managers and has an
  active one: **individual clock-in**, **group clock-in** (one for the group), and **Switch
  here** (the new job's clock-in). It uses the names cached with the assignment list, so it
  works offline; the queued event carries `client_manager_id`; old queued events without it stay
  valid. Cached shape: `assignment.job.client_managers: [{id, name}]`.
- Correction: session details → "Change Client Manager" (picker of that job's active
  managers), then the usual request, withdraw, decide and direct screens, "Client Manager:
  A → B". Online only. Errors: `correction_no_change`, `correction_kind_invalid`, new
  `correction_client_manager_invalid` (400); `job_signoff_active` (409) arrives with CP-8.

### Release order

Server first (migration, then the new field; old apps send none), then the app.

### Decisions (approved) and the crew-wide correction

- **D1.** The app **requires** the Client Manager question when the job's client uses
  Client Managers and has at least one active one. "Not sure" is an explicit answer, sent as an
  explicit `null` (so the app can tell it from an old queued event with no field) and stored as
  null. On the server an explicit null and a missing field are the same: no choice, and they
  replay each other. Nulls are listed by readiness, shown in the job view as a "No Client
  Manager" group, and fixable by a correction.
- **D2.** No preselection, even when a client has exactly one active Client Manager.
- **D3.** TIME LOG sort: Client, Manager, Job#, Employee, Date, Start; rows with no Manager sort
  after the named ones within a client.
- **A1 (crew-wide correction).** A direct `client_manager` correction takes
  `apply_to_batch: true` and then corrects **every session the same clock-in batch created**:
  one approved correction (its own audit row) per session, in one transaction, under the
  documented lock order (shared payroll lock, employee rows in id order, session rows in id
  order). A session already on the requested manager is **skipped** (listed as
  `already_on_requested_manager`); if every session would be skipped the call is refused with
  `correction_no_change`. The other refusals are all or nothing: if any session would be refused
  (the actor's own, a pending Client Manager correction, a client that does not use Client
  Managers, a manager not active for it), nothing is written and `409 correction_batch_blocked`
  lists each blocked session with its reason. Managers and Admins only; request, approve and
  reject stay per session.

### As built (CP-10b)

- Migration `timekeeping/0009`; capability `attendance.choose_client_manager` for all four
  roles (ADR 011); `effective_client_manager_id` in `selectors/attendance.py` is the only
  reader of a batch's choice, pinned by `test_client_manager_readers.py`.
- `has_pending_correction` now means a pending correction that can change **pay**;
  `client_manager_correction_pending` is the other. `is_corrected` is times or lunch;
  `client_manager_corrected` is the new flag. "Needs review" counts pay-kind pending
  corrections only; Client Manager requests are in the Corrections list.
- New codes: `correction_client_manager_invalid` (400), `correction_batch_blocked` (409). A job
  sign-off never refuses a correction (ADR 014, S6): there is no `job_signoff_active` error.
- The job and assignment payloads carry `client_managers: [{id, name}]` beside `client`
  (active managers of a client that uses them); email and phone appear only in the `clients/`
  endpoints.
