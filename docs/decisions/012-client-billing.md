# ADR 012: Clients, Client Managers, billing allocation and in-app invoicing

- Status: Accepted (design approved 2026-12-02). Phase 1 (clients and
  Client Managers) implemented 2026-12-02; Phases 2–6 not yet implemented.
- Date: 2026-12-02
- Supersedes: the "Future direction" section of ADR 010
- Amends: ADR 004 (location flags no longer set `pending`, from Phase 3)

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
| K3 | If no eligible sessions remain because all are rejected, `lunch=None` is passed and no paid-lunch credit is granted |
| K4 | A `flagged=true` filter is added, and the existing pending-review `exceptions/` queue is kept |
| K5 | `location.requires_review` stays for API compatibility, documented as informational |
| K6 | Cross-domain job client changes go through `apps/workflows/`, with no jobs ↔ billing imports and no signals |
| K7 | Employee and Crew Leader payloads expose only the permitted Client Manager information; contact details stay restricted |
| K8 | The biweekly schedule is defined once, in the shared `common/pay_periods.py` |

U1–U3 and A1–A6 are the confirmed answers on invoice delivery, rejected
days and the six operating assumptions, cited in the same way.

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
| Clients and Client Managers | `clients` | Master data. Depends on no other app. |
| Job client, site and kind; client-change rules and audit | `jobs` | |
| Clock-in Client Manager choice and travel answer | `timekeeping` | Immutable attendance facts |
| Pay | `payroll` | Unchanged, apart from the selector fix |
| Billing calculation, allocations, invoices and numbering | `billing` (new app) | Reads `jobs`, `timekeeping` and `clients`; never writes them |
| Cross-domain workflows | `apps/workflows/` (new plain package) | Calls domain services; owns no data |

Allowed production imports after this work (additions in bold):

```text
jobs        -> accounts, workforce, **clients**
timekeeping -> accounts, jobs, workforce, **clients**
payroll     -> timekeeping, workforce              (unchanged)
billing     -> clients, jobs, timekeeping, workforce, accounts,
               payroll.services.calculations only
workflows   -> jobs, billing                       (orchestration only)
```

**Billing's dependency on Payroll is limited to one pure function.**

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
- An import-graph test enforces these rules, in the style of
  `tests/test_authorization_centralized.py`:
  - `billing` imports only `payroll.services.calculations`;
  - `jobs` never imports `billing`;
  - `billing` never imports `apps.workflows`.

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

**How Employees get Client Manager names.** Employees must be able to choose
a Client Manager when they clock in on an assigned job.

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

### Job client, site and kind (Phase 2)

New `Job` fields:

- `kind`: `client` (default) or `internal`.
- `client`: a nullable FK (PROTECT).
- `site`: optional text.

The only database check is that **an internal job has no client**.

- A client job **without** a client is **client-pending**. That's a
  legitimate permanent state, not an error (K2).
- `JobClientChange` is an append-only audit row: job, old and new client,
  old and new kind, changed by, changed at, and reason.

| Action | Employee | Crew Leader | Manager / Admin |
| --- | :-: | :-: | :-: |
| Set the client at creation | | ✓ | ✓ |
| Change the client of an existing job | | Managed jobs only | Any job |
| Set or change `kind` (internal) | | | ✓ |
| Set `site` | at creation | creation; managed jobs | any job |

Changing a job's client requires a reason once the job has work sessions.

### Cross-domain job client change (K6)

`backend/apps/workflows/` is a **plain Python package, not a Django app**:
no models, no migrations and no `INSTALLED_APPS` entry. It holds
cross-domain workflow services and their thin API views. It's mounted in
`config/urls.py`.

- `common/` isn't used because it's domain-neutral infrastructure.
- Putting the workflow in `jobs` would make jobs import billing.
- Putting it in `billing` would make billing call jobs services.

`change_job_client(actor, job_id, client_id, kind, reason)` in
`apps/workflows/job_client.py` runs these steps:

1. Open `transaction.atomic()`.
2. **Jobs** locks the job row (`select_for_update`).
3. **Billing** runs `client_change_blockers(job_id)`. Any locked allocation
   refuses the change with 409, and nothing changes. *(This step is added in
   Phase 5.)*
4. **Jobs** runs `apply_client_change(...)`. It:
   - authorises the actor;
   - validates kind and client;
   - requires a reason when the job has sessions, which it checks through
     the existing reverse relation with no timekeeping import;
   - saves the job;
   - writes `JobClientChange`.
5. **Billing** runs `flag_allocations_after_client_change(job_id,
   new_client_id, change_id, actor, reason)`:
   - unlocked allocations whose client differs become
     `needs_attribution`;
   - a Client Manager that belongs to the old client is cleared;
   - each change is written to `BillingAllocationChange`.

   *(This step is added in Phase 5.)*
6. Commit. Both domains' changes succeed or fail together.

How this is exposed:

- The endpoint is `PUT /api/v1/jobs/{id}/client/` (`client_id`, `kind`,
  `reason`).
- `PATCH /jobs/{id}/` doesn't accept `client_id` or `kind`, so nothing can
  bypass the workflow.
- `POST /jobs/` may set them at creation, because a new job has no history.

**Lock order everywhere:**

1. `Job`
2. billing allocations
3. invoice drafts
4. `DocumentSequence`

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

- Only **Employees and Crew Leaders** choose a Client Manager. Manager and
  Admin punches (self or group) ignore any choice, and billing attributes
  that time later (A1).
- A group punch has one choice for the whole group.
- **An invalid, inactive or foreign Client Manager never rejects a punch.**
  The validated field stays null, the raw value is kept, and billing
  attributes the time later.

Travel:

- Travel is asked at **every** clock-out:
  - clock out of this job only;
  - the clock-out half of a job switch;
  - Finish workday;
  - Manager and Admin group clock-outs.
- A group gives one answer.
- Travel is asked **before** the lunch question.
- It's informational. Billing users can't edit it (A2).

Payloads and release order:

- Both fields are optional. Old queued events stay valid, and the offline
  queue, event ids, idempotency and account ownership are unchanged.
- **The server ships before the mobile app**, because the punch serializer
  silently drops unknown fields.

### Flags become informational (Phase 3)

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
- `payroll.selectors.workdays.workday_hours` excludes rejected sessions. If
  none remain, it passes `lunch=None`, which means no paid-lunch credit
  (K3, U2). `calculate_workday_hours` itself is unchanged.

### Billing calculation (Phase 5)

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
- **In the service.** Drafts are refreshed only after taking the lock order
  Job → allocations → invoice drafts. A draft for a job that is no longer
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

- One transaction locks Job → allocations → the draft →
  `DocumentSequence(series, year)`, all with `select_for_update`.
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
| `jobs.set_client` (Crew Leader: create, and change on managed jobs) | | ✓ | ✓ | ✓ |
| `attendance.choose_client_manager` | ✓ | ✓ | | |
| `billing.allocate_crew` (managed jobs) | | ✓ | | |
| `billing.allocate_any` | | | ✓ | ✓ |
| `invoicing.manage` (view, prepare, issue, correct) | | | ✓ | ✓ |

Notes:

- The existing `jobs.edit_any` also gates `kind`.
- **Crew Leaders have no invoicing access at all**, read or write (A4).

### Existing data

| Migration | Effect on existing data |
| --- | --- |
| `clients/0002` | Clients default to not using Client Managers |
| `jobs/000N` | Every job becomes a client-pending client job, and the check holds immediately |
| `timekeeping/0005` | New fields are null; nothing is rewritten |
| `billing/0001` | New tables only |

- A read-only `report_job_reconciliation` command lists client-pending jobs
  and suggests internal candidates (ADMIN, OFFICE, DEMO, TRAINING, N/A,
  vehicles). It never applies changes.
- Managers and Admins resolve those jobs in the app, and each change is
  audited.

### Phases and approval gates

| Phase | Scope | Gate |
| --- | --- | --- |
| 0 | This ADR and the documentation updates | Approved 2026-12-02 |
| 1 | Clients and Client Managers: models, API, capabilities, mobile screens (Manager and Admin only; Crew Leaders' `clients.view` is API-only for now) | **Implemented 2026-12-02**, awaiting review |
| 2 | Job client, site and kind; `JobClientChange`; `apps/workflows` (jobs step); reconciliation command | Phase 1; migration design shown |
| 3 | Flags informational; `flagged` filter; payroll selector fix | Can run alongside 1–2; updated tests approved |
| 4 | Clock-in Client Manager and travel (server first, then mobile) | Phases 1–3 deployed |
| 5 | Billing calculation, allocations, reconciliation; workflow billing steps | Phase 4; migration design shown |
| 6 | In-app invoicing | Phase 5 |

Every phase runs the full backend and mobile test and check suites. J1, J2,
npm audit and device QA remain separate tasks.

## Consequences

- Client billing becomes auditable end to end: from the clock-in choice,
  through each allocation edit and calculation version, to the immutable
  invoice line.
- `apps/workflows/` is a new kind of package. It's justified by one concrete
  need. Future cross-domain workflows go there too, rather than into either
  domain.
- From Phase 3, location problems no longer create review work. They stay
  visible as flags, and only explicit rejection excludes time.
- Billing duplicates no payroll logic, but it relies on
  `calculate_workday_hours` staying pure.
- Invoices can't be sent from the app yet. PDF, CSV, email and client portal
  access (ADR 010's original direction) are future enhancements.
- Correcting attendance itself (T1, W-a) is still the separate, future
  correction workflow. Billing corrections never edit attendance.
