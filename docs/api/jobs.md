# Jobs and Assignments API

Base path: `/api/v1/`. Every endpoint requires `Authorization: Bearer <access token>`.
Errors use the standard envelope (`docs/api/README.md`). Lists use the
standard pagination.

- **Records outside your scope return 404,** the same as records that don't
  exist.
- **Records you can see but aren't allowed to change return 403.**
- **Unknown request fields are rejected with 400,** not silently ignored.
- **A field a role may not send is refused with 403 `field_not_editable`
  before its value is validated,** whatever the value. See
  [Who may send which fields](#who-may-send-which-fields).
- **Terminology.** The app shows the `leadhand` role as "Crew Leader". This
  document keeps the established "LeadHand" wording and writes "Crew Leader
  (stored role `leadhand`)" only where a new section needs the clarification.
  Stored role values, capability names, field names and URLs are unchanged.
- **Clients, kinds and sites** (ADR 012, Phase 2) are described under
  [Job object](#job-object). Changing a job's client or kind is a separate,
  audited operation: [Change a job's client or kind](#change-a-jobs-client-or-kind).
  Client Manager names (`client_managers`) are in job and assignment payloads (Phase 4). Not yet
  implemented: billing checks on client changes (Phase 5). The mobile screens (Phase 2e) exist.

## Endpoints and permissions

| Method | Path | Admin | Manager | LeadHand | Employee |
| --- | --- | --- | --- | --- | --- |
| GET | `jobs/` | all jobs | all jobs | all jobs | jobs they are assigned to, plus jobs they created |
| POST | `jobs/` | ✓ all fields, including `client_id`, `kind` and `site` | ✓ all fields, including `client_id`, `kind` and `site` | ✓ limited fields, plus `client_id` and `site`; becomes the job's LeadHand | ✓ limited fields, plus `site`, never a client; not designated, not assigned |
| GET | `jobs/{id}/` | ✓ | ✓ | ✓ | assigned or created jobs |
| PATCH | `jobs/{id}/` | ✓ all fields (never `client_id` or `kind`) | ✓ all fields (never `client_id` or `kind`) | jobs they **manage**, limited fields | 403 |
| PUT | `jobs/{id}/lead-hand/` | ✓ | ✓ | 403 | 403 |
| PUT | `jobs/{id}/client/` | ✓ any job | ✓ any job | client jobs they **manage**; cannot clear the client or change the kind | 403 |
| GET | `jobs/{id}/client-changes/` | ✓ any job | ✓ any job | jobs they **manage** (404 otherwise) | 403 |
| GET | `jobs/{id}/notes/` | ✓ every job | ✓ every job | jobs they are **assigned** to (404 otherwise) | jobs they are **assigned** to (404 otherwise) |
| POST, PATCH | `jobs/{id}/notes/`, `…/notes/{note_id}/` | only if assigned to the job | only if assigned to the job | assigned (incl. jobs they lead) | assigned |
| DELETE | `jobs/{id}/notes/{note_id}/` | ✓ every job (moderation) | ✓ every job (moderation) | assigned | assigned |
| GET | `jobs/{id}/assignments/` | ✓ | ✓ | jobs they manage | 403 |
| POST | `jobs/{id}/assignments/` | ✓ | ✓ | 403 | 403 |
| POST | `jobs/{id}/assignments/self/` | 403 | 403 | ✓ themselves only, as ordinary crew | 403 |
| GET | `assignments/` | all | all | crew of jobs they manage, plus their own | their own |
| GET | `assignments/mine/` | own | own | own | own |
| GET | `assignments/{id}/` | ✓ | ✓ | as for the list | own only |
| PATCH | `assignments/{id}/` | ✓ | ✓ | 403 | 403 |
| POST | `assignments/{id}/end/` | ✓ | ✓ | 403 | 403 |
| POST | `assignments/{id}/cancel/` | ✓ | ✓ | 403 | 403 |

**Key terms.**

- **A LeadHand manages a job** when they are its `lead_hand` **and** hold an
  active assignment on it (ADR 011).
- **Assigned to** means holding an active assignment.
- **Employees** never see other crew members' assignments.
- **Client job, internal job.** `kind` is `client` (the default) or
  `internal`. An internal job never has a client.
- **Client-pending** is a client job with no client yet (`kind: "client"`,
  `client: null`). It is a legitimate, permanent state, not an error. Every
  job that existed before Phase 2 started like this, and no job was
  classified automatically: Managers and Admins classify jobs with
  `PUT jobs/{id}/client/`.

**How permissions are enforced.**

- Capabilities come from `apps/accounts/authorization.py`:
  - `jobs.view_assigned`, `jobs.view_any`
  - `jobs.create`, `jobs.edit_any`, `jobs.edit_managed`
  - `jobs.set_client` (Crew Leaders, Managers, Admins; never Employees)
  - `assignments.manage`, `assignments.view_crew`
- Which records a user may touch is decided in
  `apps/jobs/selectors/scope.py`: `managed_jobs`, `jobs_editable_by`,
  `may_change_client` (who may change a job's client) and
  `client_history_jobs` (whose client history a user may read).
- `jobs.edit_any` marks company-wide access (Managers and Admins). Crew
  Leaders get `jobs.set_client` but only act on jobs they manage.

## Jobs

### Job object

```json
{"id": 12, "job_number": "J-100", "name": "Warehouse fit-out", "address": "1 Main St",
 "status": "active", "start_date": "2026-11-01", "end_date": null,
 "geofence": {"configured": true, "latitude": "43.642600", "longitude": "-79.387100", "radius_meters": 100},
 "lead_hand": {"employee_id": 7, "name": "Lee Lead"},
 "viewer": {"manages_job": true, "is_lead_hand": true, "my_assignment_id": 31},
 "kind": "client",
 "client": {"id": 3, "name": "Acme Construction", "uses_client_managers": true},
 "client_managers": [{"id": 9, "name": "Jane Smith"}],
 "client_pending": false,
 "site": "Tower B, level 3",
 "client_change_requires_reason": true,
 "created_by": {"id": 3, "name": "Max Manager"}, "updated_by": {"id": 3, "name": "Max Manager"},
 "created_at": "…", "updated_at": "…"}
```

- `viewer` describes the caller's relationship to the job.
- People are shown by id and name only. Emails and pay rates are never
  included.
- `radius_meters: null` means the default 100 m applies when coordinates are
  set.
- `kind`: `client` or `internal`.
- `client`: `{id, name, uses_client_managers}`, or `null` for client-pending
  and internal jobs. It never includes Client Manager names, emails or phone
  numbers.
- `client_managers`: the **active** Client Managers of the job's client as `{id, name}`, ordered by
  name (ADR 012, K7): `[]` when there is no client or it does not use Client Managers. Names only,
  so a crew member can choose one at clock-in, also offline; email and phone are never included
  (they come from the `clients/` endpoints, `clients.manage`).
- `client_pending`: `true` only for a client job without a client. Internal
  jobs are `false`.
- `site`: free text of up to 200 characters, separate from `name` and
  `address`. It is `""` when unset.
- **A job keeps its client if that client is deactivated later.** The job
  and assignment payloads still show it. A deactivated client just cannot be
  newly selected.
- **`client_change_requires_reason` is always present.** It tells an app
  whether to ask for a reason before changing this job's client or kind. The
  server decides this value and **re-checks it on every change**; the field
  is never accepted from a request.

  | Viewer and job | Value |
  | --- | --- |
  | Admin, Manager, any job | `true` if any work session exists on any assignment of the job, in any state (open, closed, pending, approved, rejected; ended assignments included); otherwise `false` |
  | Crew Leader, a **client** job they manage | The same boolean |
  | Crew Leader, an internal job they manage | `null`: they cannot change anything on it |
  | Crew Leader, a job they do not manage | `null` |
  | Employee | Always `null` |

### List: `GET jobs/`

Filters:
- `status`: `planned`, `active`, `on_hold`, `completed` or `cancelled`
- `search`: job number or name, case-insensitive
- `managed_by_me=true`
- `assigned_to_me=true`
- `client_id`: jobs of that client
- `kind`: `client` or `internal` (anything else is a 400)
- `client_pending`: `true` for client jobs without a client, `false` for every
  other job (with a client, or internal)

Filters only narrow what the caller may already see: an Employee filtering by
a client still sees only their own and created jobs. Results are ordered by
job number.

### Create: `POST jobs/`

```json
{"job_number": "J-101", "name": "New site", "address": "2 Side St",
 "start_date": "2026-12-01", "end_date": null,
 "latitude": "43.642600", "longitude": "-79.387100", "geofence_radius_meters": 150,
 "status": "planned", "lead_hand_id": 7, "client_id": 3, "site": "Tower B, level 3"}
```

- **Required fields:** `job_number` and `name`. The job number is entered by
  hand for now (Q2), and must be unique.
- **Field limits by role:**

  | Caller | May send |
  | --- | --- |
  | Admin, Manager | Every field: the job fields, `lead_hand_id`, `client_id`, `kind` and `site` |
  | LeadHand (Crew Leader) | `job_number`, `name`, `address`, `start_date`, `end_date` (Q3), plus `site` and `client_id` |
  | Employee | `job_number`, `name`, `address`, `start_date`, `end_date` and `site`. Never `client_id` or `kind`. |

  Any other field gets **403** `field_not_editable`, listing the fields,
  **even when its value is `null`, a default, an unknown id or invalid**. See
  [Who may send which fields](#who-may-send-which-fields).
- **Client** (`client_id`): needs `jobs.set_client`, so Crew Leaders, Managers
  and Admins. It must name an existing, **active** client; `null` or an
  omitted field creates a client-pending job. Employees always create
  client-pending jobs. An unknown id is **400** `validation_error` on
  `client_id`; an inactive client is **400** `client_inactive`. The client
  is locked while the job is created, so a client deactivated at the same
  moment is either chosen first (and kept) or refused.
- **Kind** (`kind`): `client` (the default) or `internal`. Only Managers and
  Admins may send it. `internal` together with a `client_id` is **400**
  `internal_job_has_client`.
- **Creating a job writes no client-change audit record.** The creator and
  creation time are already on the job.
- **`site`** is optional free text up to 200 characters.
- **An Employee who creates a job** (2026-11-21) is neither designated nor
  assigned. The job starts with no LeadHand and no crew; a Manager or Admin
  staffs it through designation and assignment. The Employee sees it in
  `GET jobs/` (it is not returned by `assigned_to_me=true`) but cannot edit
  it.
- **A LeadHand who creates a job** automatically becomes its `lead_hand` and
  gets an active assignment to it, so they manage it straight away (Q1).
- **`lead_hand_id`** designates a LeadHand and assigns them if needed (Q4).
  The job must accept assignments.
- **Validation errors (400):**
  - duplicate or blank `job_number`
  - latitude without longitude, or the reverse
  - latitude or longitude out of range
  - radius below 1
  - `end_date` before `start_date`
  - `kind` other than `client` or `internal`, or `client_id` below 1
  - unknown client, inactive client (`client_inactive`), or an internal job
    with a client (`internal_job_has_client`), as above
  - `site` longer than 200 characters
  - unknown fields
- **201** with the job object.

### Who may send which fields

Field permissions are checked **before** values are validated. If a caller
sends a field they may not send, the request fails with **403**
`field_not_editable`, whatever the value is:

```json
{"error": {"code": "field_not_editable",
           "message": "You are not allowed to set some of these fields.",
           "details": {"fields": ["client_id", "kind"]}}}
```

- **Presence is what is authorised.** `null`, a default, an unknown id and an
  invalid value are all refused the same way. For example, an Employee
  sending `"client_id": null`, `"kind": "client"` or `"status": "bogus"` gets
  403, and no client is looked up.
- **Authorised callers keep the normal validation.** A Manager sending
  `"status": "bogus"` still gets **400** `validation_error`.
- **Unknown fields** are still **400** `validation_error` (`"Unknown
  field."`). If a body has both a forbidden field and an unknown one, the 403
  is reported.
- **The service layer repeats the check** as defence in depth, so the rule
  holds even if a caller skipped the HTTP layer.
- **Order for `POST jobs/`:** authentication, the `jobs.create` capability,
  field authorisation, request validation, then the service (client lookup and
  lock, creation).
- **Order for `PATCH jobs/{id}/`:** the edit capability (Employees get 403
  `permission_denied`), the job must be visible (404), the caller must be
  allowed to edit this job (403 `job_not_editable`), field authorisation (403
  `field_not_editable`), then request validation (400).
- **`client_id` and `kind` are not `PATCH` fields at all:** sending them is
  **400** `Unknown field.` for every role, Managers and Admins included.

Behaviour that changed when this check was introduced:

| Request | Before | Now |
| --- | --- | --- |
| Employee or LeadHand creating with `"lead_hand_id": null` | 201 | 403 `field_not_editable` |
| Employee or LeadHand creating with an invalid `status`, geofence or other restricted value | 400 | 403 `field_not_editable` |
| LeadHand `PATCH`ing a job they do not manage with an invalid body | 400 | 403 `job_not_editable` |

Requests that were already refused for permission reasons keep their status
and code; only the error details and the order changed.

### Edit: `PATCH jobs/{id}/`

- Any subset of the create fields, except `lead_hand_id` (which has its own
  endpoint), `client_id` and `kind` (changed only through
  [`PUT jobs/{id}/client/`](#change-a-jobs-client-or-kind)).
- **Field limits by role:**
  - **LeadHand:** only on jobs they manage, and only `name`, `address`,
    `start_date`, `end_date` and `site`. Other fields get **403**
    `field_not_editable`.
  - **A job the LeadHand works on but doesn't manage:** **403**
    `job_not_editable`.
  - **Admin, Manager:** every field, including the job number, status,
    geofence and `site`.
- Changing the geofence affects only new punches. Stored location
  assessments are never recomputed.
- Changing the status to a non-active value blocks new clock-ins
  (`job_not_active`). Clock-outs still work.
- Completing or cancelling a job does **not** end its assignments (Q8).

### Designate the LeadHand: `PUT jobs/{id}/lead-hand/`

Body: `{"employee_id": 7}`, or `{"employee_id": null}` to clear.

- **The designee must be** an active employee with an active user account
  that has the LeadHand role. Otherwise the response is **400**
  `not_eligible_lead_hand`.
- **The job must accept assignments.** Otherwise the response is **409**
  `job_not_assignable`.
- **The designee is assigned automatically** if they don't already have an
  active assignment on the job, with the caller recorded as the assigner
  (Q4).
- **The previous LeadHand keeps their assignment** and stays on the crew.
- **Effect on timekeeping is immediate:** group punches, crew status and
  staff attendance follow the new designation.

### Change a job's client or kind

`PUT jobs/{id}/client/`. Capability `jobs.set_client`. This is the only way
to change `client` or `kind` after a job is created.

The body states the **full target state**; all three keys are required:

```json
{"kind": "client", "client_id": 5, "reason": "Contract transferred"}
```

- `kind`: `client` or `internal`.
- `client_id`: an active client's id, or `null`.
- `reason`: a string. It may be empty, but must not be empty when the job has
  attendance (see below). Surrounding whitespace is removed, and **a reason
  that is only whitespace counts as empty**. Reasons are stored stripped and
  have no length limit.
- Unknown fields, missing keys and invalid values are **400**
  `validation_error`.

**200** with the job object, exactly as `GET jobs/{id}/` returns it
(including a recalculated `client_change_requires_reason`). A request that
changes nothing is also **200**.

**Who may change what**

| Caller | Allowed |
| --- | --- |
| Manager, Admin | Any job; switch client, clear the client, change the kind |
| Crew Leader (stored role `leadhand`) | Only **client** jobs they manage (designated and actively assigned): switch to another active client. Never clear a client, never change the kind. On an internal job they manage they can change nothing. |
| Employee | Never |

**Order of checks**

1. Authentication (401).
2. `jobs.set_client`: Employees get **403** `permission_denied` for every job,
   including jobs that do not exist.
3. The job must be visible to the caller (**404**).
4. The caller must be allowed to change this job's client: Crew Leaders only
   on client jobs they manage, else **403** `job_not_editable`.
5. A `kind` different from the job's current kind needs `jobs.edit_any`, else
   **403** `field_not_editable` (`{"fields": ["kind"]}`), before the body is
   validated and whatever the value (even `"bogus"`).
6. Body validation (**400**).
7. The change itself, in one transaction. It checks everything again on the
   **locked** job: permissions, the transition, the no-op test, the new
   client, and the reason rule.

**Transitions** (the job's current state, the request, and the result)

| Job now | Request | Result |
| --- | --- | --- |
| client, client A | `client`, client B | Switched to B. Managers, Admins, and Crew Leaders (managed jobs). |
| client, client A | `client`, `null` | Cleared; the job becomes client-pending. Managers and Admins only; a Crew Leader gets **403** `client_clear_forbidden`. |
| client-pending | `client`, client A | Gets client A. |
| client-pending | `client`, `null` | No change (see no-op). |
| client (with or without a client) | `internal`, `null` | Becomes internal; the client is cleared and stays recorded in the audit row. Managers and Admins only. |
| client | `internal`, a client id | **400** `internal_job_has_client` |
| internal | `client`, client A | Back to a client job with client A. Managers and Admins only. **The previous client is never restored automatically.** |
| internal | `client`, `null` | **400** `client_required`: internal to client-pending is not allowed; choose an active client. |
| internal | `internal`, `null` | No change. |
| internal | `internal`, a client id | **400** `internal_job_has_client` |

**No change (no-op).** If the request's kind and client equal the job's
current ones, the response is **200** and **no audit record is written**.
This is decided after permissions and transition rules, but before the client
is checked and before the reason rule. So a job keeps a client that was
deactivated, re-sending that same client succeeds without a reason, and the
client row is not locked. A Crew Leader sending `client_id: null` for a job
that is already client-pending gets 200 with no audit record, because there
is nothing to clear.

**Clients.** A client that is **newly** selected (different from the job's
current one) is locked and must be active: an unknown id is **400**
`validation_error` on `client_id`; an inactive client is **400**
`client_inactive`. A job may keep an inactive client. A Manager or Admin
may clear it or make the job internal; a Crew Leader may move the job to
another active client but not clear it. The inactive-client error is reported
before the reason error.

**Reason.** For any **actual** change of client or kind (client only, kind
only, or both), a non-empty reason is required when the job has **any work
session** on any of its assignments, whatever the session's state. It is
**400** `client_change_reason_required` (details on `reason`) otherwise. Jobs
without work sessions need no reason, but a given reason is still stored.
The server evaluates this from the locked job's current attendance and ignores
what the app saw earlier: a session that appears after the app loaded
`client_change_requires_reason` still makes the reason mandatory.

**Audit.** Each actual change writes exactly **one** `JobClientChange` row
in the same transaction as the job update: the old and new kind, the old and
new client, who changed it, when, and the stripped reason. A failure rolls
back both. No row is written for no-ops, refused requests, or job creation.
Rows are append-only: the model, its QuerySet and the admin refuse updates and
deletes, and the clients and jobs they point to are protected from deletion.
Read them with [Client change history](#client-change-history).

**Transactions and locking.** One database transaction per request:

1. The job row is locked (`SELECT … FOR UPDATE`) and read again.
2. Permissions are evaluated against that locked row, not against earlier
   data such as the viewer flags in a job list.
3. A newly selected client is locked (`FOR NO KEY UPDATE`).
4. The job is saved and the audit row inserted; both commit together.

The lock order is **Job, then Client** (later phases add Client Manager,
billing allocations, invoice drafts and the document sequence after these;
ADR 012). Consequences:

- Concurrent `PUT`s (and a `PATCH` of `site`) on the same job run one after
  another, so the audit chain is continuous (A → B, then B → C). A repeated
  identical request becomes a no-op once the first commits.
- A client deactivated while it is being selected: if the deactivation
  commits first, the request fails with `client_inactive` and the job is never
  assigned to it; if the assignment commits first, the deactivation
  proceeds and the job keeps the client.
- A Crew Leader who stops managing the job, or a job that becomes internal,
  while a request waits for the lock gets **403** `job_not_editable`.

**Errors**

| Status and `code` | When |
| --- | --- |
| 401 | Not authenticated |
| 403 `permission_denied` | The caller lacks `jobs.set_client` (Employees) |
| 404 | The job does not exist or is not visible |
| 403 `job_not_editable` | The caller may not change this job's client (Crew Leader on an unmanaged or internal job) |
| 403 `field_not_editable` | A Crew Leader sent a `kind` other than the job's current kind |
| 403 `client_clear_forbidden` | A Crew Leader tried to clear an existing client |
| 400 `validation_error` | Missing or unknown fields, invalid values, or an unknown client (`details: {"client_id": ["Unknown client."]}`) |
| 400 `internal_job_has_client` | An internal job with a `client_id` |
| 400 `client_required` | Internal to client without a client |
| 400 `client_inactive` | The newly selected client is inactive |
| 400 `client_change_reason_required` | The job has any work session and the reason is empty |
| 409 `job_has_issued_invoice` | An issued, uncredited invoice has lines of the job (`details.invoice_numbers`) |
| 405 | `GET`, `POST`, `PATCH` and `DELETE` (`OPTIONS` is allowed) |

**Invoices lock it (ADR 015, I8).** A change that actually changes the job's client or kind is
refused with **409** `job_has_issued_invoice` (`details.invoice_numbers`) while an issued invoice that
isn't credited has lines of the job; nothing is saved and no audit row is written. A no-op is never
refused. Nothing in this endpoint reads or changes attendance.

### Client change history

`GET jobs/{id}/client-changes/`. Read-only history of a job's client and kind
changes, from the audit rows.

- **Who:**
  - Managers and Admins (`jobs.edit_any`): any job.
  - Crew Leaders: only jobs they manage **right now**, client or internal. The
    scope is checked on every read, so history disappears for them the moment
    they stop managing the job.
  - Employees: never.
- **Order of checks:** authentication (401); the `jobs.set_client` capability
  (Employees get **403** `permission_denied` before any lookup, even for
  jobs that do not exist); then a single scope lookup. A job that does not
  exist and one the caller may not read both return the same **404**, so ids
  reveal nothing. This differs from `PATCH`: a Crew Leader on a visible job
  they do not manage gets 404 here, not 403.
- **Read-only:** `POST`, `PUT`, `PATCH` and `DELETE` are **405**.
- **Pagination:** the standard one (`count`, `next`, `previous`, `results`;
  25 per page, `?page_size=` up to 100). Results are **newest first**: by
  `changed_at` descending, then `id` descending, so rows with equal
  timestamps and pages are stable. A page past the end is the standard 404.

```json
{"count": 2, "next": null, "previous": null, "results": [
  {"id": 14, "old_kind": "client", "new_kind": "internal",
   "old_client": {"id": 5, "name": "Beta Builders"}, "new_client": null,
   "changed_by": {"id": 6, "name": "Max Manager"},
   "changed_at": "2026-12-02T10:15:00-05:00", "reason": "Office overhead"},
  {"id": 9, "old_kind": "client", "new_kind": "client",
   "old_client": null, "new_client": {"id": 5, "name": "Beta Builders"},
   "changed_by": {"id": 3, "name": "Lee Lead"},
   "changed_at": "2026-11-20T09:00:00-05:00", "reason": ""}]}
```

- **Every value comes from the audit row**, never from the job's current
  kind or client. Later changes to the job do not alter existing rows.
- **Clients are `{id, name}` only.** The audit row stores just the client's
  id, so the `name` is that client's **current** name: if a client is renamed
  later, old rows show the new name. There are no historical name snapshots.
  `uses_client_managers` is left out because it is a current setting.
- `changed_by` is `{id, name}` (no email). `changed_at` is in the company
  timezone. `reason` is `""` when none was given.
- **No Client Manager names, emails or phone numbers, and no pay data,
  appear in any history response.**

## Job notes

Separate plain-text entries on a job ([ADR 017](../decisions/017-job-notes.md)): 1 to 2,000
characters after stripping, line breaks kept. No markdown, links, attachments or notifications.

**Who.** "Assigned" is exactly an **active** assignment of the caller's own employee record
(`scope.assigned_jobs`); a Crew Leader who leads a job has one.

| Caller | See | Add and edit | Delete |
| --- | --- | --- | --- |
| Assigned to the job (any role) | ✓ | ✓ any note on the job | ✓ |
| Manager or Admin, not assigned | ✓ every job | ✗ (403 `note_not_editable`) | ✓ (moderation) |
| Manager or Admin, assigned | ✓ | ✓ | ✓ |
| Anyone else: ended assignment, a Crew Leader who can see the job (`jobs.view_any`) but is not assigned, another job's crew | **404**, as for an invisible job | 404 | 404 |

Access is re-checked on every request, so it ends with the assignment.

### `GET jobs/{id}/notes/`

Paginated (newest first by `created_at`, then id; `?page_size=` up to 100), plus `can_add`:

```json
{"count": 2, "next": null, "previous": null, "can_add": true,
 "results": [
  {"id": 8, "text": "Concrete pour Friday 7:30am.\nBring boots.",
   "author": {"id": 4, "name": "Lee Lead"},
   "created_at": "2026-12-21T09:00:00-05:00",
   "last_edited_by": {"id": 3, "name": "Wendy Worker"}, "last_edited_at": "2026-12-21T09:30:00-05:00",
   "version": 2, "can_edit": true, "can_delete": true}]}
```

`last_edited_by` and `last_edited_at` are null until the first edit. `can_edit` and `can_delete`
are the caller's. A deleted note is not listed.

### `POST jobs/{id}/notes/` `{"text": "..."}`

**201** with the note. 400 `validation_error` (details on `text`) for empty, whitespace-only or
over-long text; 403 `note_not_editable` for a Manager or Admin who is not assigned.

### `PATCH jobs/{id}/notes/{note_id}/` `{"text": "...", "version": 2}`

`version` is the version the edit started from. **200** with the note (version + 1). Refusals, in
order: 403 `note_not_editable`, 409 `note_deleted`, **409 `note_edit_conflict`**:

```json
{"error": {"code": "note_edit_conflict", "message": "Someone else changed this note.",
 "details": {"text": "<current text>", "version": 3, "edited_by": {"id": 3, "name": "Wendy Worker"},
             "edited_at": "2026-12-21T09:40:00-05:00"}}}
```

Nothing is overwritten. An edit that leaves the text unchanged writes no new version.

### `DELETE jobs/{id}/notes/{note_id}/`

**204.** A soft delete: the note disappears from the list and can no longer be edited (409
`note_deleted`). There is no restore. Assigned users and Managers and Admins (moderation) may.

### The job object

`GET jobs/{id}/` (and the list) carry `can_view_notes` and `notes_count` (visible notes; `0` when
`can_view_notes` is false).

### Audit

Every change appends a `JobNoteRevision` (note, action, text, edited_by, edited_at, version): the
creation, each edit, and the deletion. Revisions are append-only, with model and queryset guards
and a read-only admin.

## Assignments

### Assignment object

```json
{"id": 31,
 "job": {"id": 12, "job_number": "J-100", "name": "Warehouse fit-out",
         "client": {"id": 3, "name": "Acme Construction", "uses_client_managers": true},
         "client_managers": [{"id": 9, "name": "Jane Smith"}]},
 "employee": {"id": 5, "name": "Ana", "employee_number": "E-5", "has_account": true},
 "status": "active", "start_date": null, "end_date": null, "is_lead_hand": false,
 "assigned_at": "…", "assigned_by": {"id": 3, "name": "Max Manager"}, "updated_at": "…"}
```

`job.client` is the job's client in the same `{id, name, uses_client_managers}`
shape as the job object, or `null` (client-pending and internal jobs). It
appears in every assignment response: `assignments/`, `assignments/mine/`,
`jobs/{id}/assignments/`, `assignments/{id}/`, and the assignments inside
assign results. `job.client_managers` lists the active Client Managers `{id, name}` of a
client that uses them, so Employees can choose one at clock-in (cached with the list, so it works
offline). Email addresses and phone numbers never appear.

### Assign: `POST jobs/{id}/assignments/` (Admin, Manager)

```json
{"employee_ids": [5, 6, 9], "start_date": "2026-12-01", "end_date": null}
```

- The job must be `planned`, `active` or `on_hold`. Otherwise the response
  is **409** `job_not_assignable` and nothing is created.
- `employee_ids` holds 1 to 100 unique, existing ids; anything else is a 400.
- Employees without app accounts can be assigned. Their LeadHand clocks
  them in and out.
- **201**, with one result per employee (Q10):

```json
{"job": {"id": 12, "job_number": "J-100"},
 "results": [
   {"employee_id": 5, "status": "assigned", "code": "assigned", "message": "…", "assignment": {…}},
   {"employee_id": 6, "status": "rejected", "code": "already_assigned", "message": "…", "assignment": {…existing…}},
   {"employee_id": 9, "status": "rejected", "code": "employee_inactive", "message": "…", "assignment": null}
 ]}
```

Two requests assigning the same employee at the same moment create one
assignment; the other request reports `already_assigned`.

### Join a job: `POST jobs/{id}/assignments/self/` (LeadHand)

Body: `{}` (no fields; any field, such as `employee_ids`, is a 400).
Capability `assignments.self_assign`, LeadHands only (2026-11-21).

- Creates a normal active assignment for the **caller only**, with no dates
  and the caller as `assigned_by`.
- It never designates the caller, never assigns their crew, and never
  changes their designation on other jobs. Because a LeadHand manages a job
  only when designated **and** assigned, joining grants no crew, editing or
  attendance rights on that job.
- The job must be `planned`, `active` or `on_hold` (**409**
  `job_not_assignable`).
- **201**, in the same shape as bulk assignment, with one result:
  `assigned`, or `rejected` with `already_assigned` (the existing assignment
  is returned) or `employee_inactive`.
- The result list leaves room for a later option to bring the caller's crew;
  that option is not implemented.

### List: `GET assignments/`, `GET jobs/{id}/assignments/`, `GET assignments/mine/`

- Filters: `status` (`active` by default, or `ended`, `cancelled`, or `all`
  for full history), `job_id` and `employee_id`.
- `assignments/mine/` returns only the caller's own assignments, even for
  Managers and LeadHands. It is the list the mobile app caches for offline
  use.

### Change dates: `PATCH assignments/{id}/` (Admin, Manager)

- Body: `start_date` and/or `end_date`. Send `null` to clear a date.
- Only active assignments can be changed (**409** `assignment_not_active`).
- The employee and job never change; send them and you get a 400.
- Timekeeping refuses clock-ins outside the dates
  (`assignment_not_in_effect`).
- A future end date schedules the end of an assignment.

### End: `POST assignments/{id}/end/` (Admin, Manager)

- Body: optional `{"end_date": "YYYY-MM-DD"}`, defaulting to today in the
  company timezone.
- **Errors:**
  - **400** `end_date_in_future`: use PATCH to schedule an end instead
  - **400** for an end date before the start date
  - **409** `assignment_not_active`
- **Sets** `status` to `ended`. The row and all attendance linked to it are
  kept.
- **If the employee is the job's designated LeadHand, the designation is
  cleared** (Q4).
- **An employee who is clocked in can still clock out** (Q5).
- **Offline punches** captured before the end, and dated on or before the
  end date, are still accepted when they sync later (Q6). Live clock-ins
  after the end are refused.

### Cancel: `POST assignments/{id}/cancel/` (Admin, Manager)

- No body. For assignments made in error.
- **Allowed only when the assignment has no work sessions** (Q7).
  Otherwise the response is **409** `assignment_has_sessions`; end it
  instead.
- Clears the LeadHand designation in the same way as ending.

### Lifecycle summary

| From | To | How |
| --- | --- | --- |
| *(none)* | active | assign, or LeadHand designation, or a LeadHand creating a job |
| active | ended | `end/` |
| active | cancelled | `cancel/`, only without sessions |
| ended or cancelled | anything | never; assign again to create a new row |

There is no DELETE for jobs or assignments. History is always kept.
**Moving between job sites never changes an assignment** (see
`docs/api/timekeeping.md`).
