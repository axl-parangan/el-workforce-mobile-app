# Clients API

Base path: `/api/v1/`. Requires `Authorization: Bearer <access token>`.
Design: [ADR 012](../decisions/012-client-billing.md), Phase 1.

| Method | Path | Admin | Manager | Crew Leader | Employee |
| --- | --- | --- | --- | --- | --- |
| GET | `clients/` | ✓ | ✓ | ✓ (names only) | 403 |
| POST | `clients/` | ✓ | ✓ | 403 | 403 |
| GET | `clients/{id}/` | ✓ | ✓ | ✓ (names only) | 403 |
| PATCH | `clients/{id}/` | ✓ | ✓ | 403 | 403 |
| GET | `clients/{id}/client-managers/` | ✓ | ✓ | ✓ (names only) | 403 |
| POST | `clients/{id}/client-managers/` | ✓ | ✓ | 403 | 403 |
| PATCH | `client-managers/{id}/` | ✓ | ✓ | 403 | 403 |

- Reading needs the capability `clients.view` (Crew Leaders, Managers,
  Admins). Writing needs `clients.manage` (Managers, Admins).
- **Client Manager `email` and `phone` are returned only to
  `clients.manage`.** For everyone else these keys are absent.
- Employees can't browse clients. From Phase 2 they receive the client name
  and active Client Manager names only through their own job and assignment
  payloads (ADR 012, K7).
- **Nothing is deleted.** There are no `DELETE` endpoints (405). Clients and
  Client Managers are deactivated with `is_active: false`.
- Unknown ids return 404. Unknown body fields return 400.
- **Clients on jobs.** A job refers to at most one client, or none
  (client-pending); internal jobs never have one. Choosing a job's client,
  changing it later, and reading the change history are part of the jobs API:
  see [jobs.md](jobs.md#job-object) and
  [Change a job's client or kind](jobs.md#change-a-jobs-client-or-kind). Only
  **active** clients can be newly selected for a job; a job keeps a client that
  is deactivated later. Job and assignment payloads show a client as
  `{id, name, uses_client_managers}` and never include Client Manager names,
  emails or phone numbers.

## Clients

### `GET clients/`

Filters: `search` (name, case-insensitive), `is_active` (`true`/`false`).
Ordered by name; standard pagination.

```json
{"count": 1, "next": null, "previous": null, "results": [
  {"id": 3, "name": "Acme Construction", "is_active": true,
   "uses_client_managers": true, "active_client_manager_count": 2,
   "created_at": "2026-12-02T09:00:00-05:00", "updated_at": "2026-12-02T09:00:00-05:00"}
]}
```

Client names are not unique.

### `POST clients/`

```json
{"name": "Acme Construction", "uses_client_managers": true, "is_active": true}
```

`name` is required and stripped of surrounding whitespace. Both flags are
optional (`uses_client_managers` defaults to `false`, `is_active` to `true`).
Returns **201** with the client detail.

### `GET clients/{id}/`

The client, plus every Client Manager (active and inactive), ordered by name:

```json
{"id": 3, "name": "Acme Construction", "is_active": true, "uses_client_managers": true,
 "active_client_manager_count": 1, "created_at": "…", "updated_at": "…",
 "client_managers": [
   {"id": 8, "client_id": 3, "name": "Jane Smith", "is_active": true,
    "email": "jane@acme.example", "phone": "555-0100",
    "created_at": "…", "updated_at": "…"}
 ]}
```

### `PATCH clients/{id}/`

Any of `name`, `is_active`, `uses_client_managers`. Returns the client detail.

## Client Managers

### Names

- Stored stripped of leading and trailing whitespace, exactly as Python's
  `str.strip()` defines it (tabs, newlines, no-break and other Unicode
  spaces included). A name that is empty after stripping is a 400.
- Spaces **inside** a name are kept: "Jane  Smith" and "Jane Smith" are
  different names.
- **One name per client, ignoring case, including inactive records.** The
  same name may be used under another client.

### `GET clients/{id}/client-managers/`

Filter: `is_active`. Ordered by name; standard pagination. Same item shape as
in the client detail.

### `POST clients/{id}/client-managers/`

```json
{"name": "Jane Smith", "email": "jane@acme.example", "phone": "555-0100"}
```

`email` and `phone` are optional. The response is the Client Manager (with
contact details) plus `reactivated`:

| Situation | Status | Result |
| --- | --- | --- |
| New name for this client | **201** | Created; `reactivated: false` |
| Same name as an **inactive** Client Manager | **200** | That record is reactivated; `reactivated: true` |
| Same name as an **active** Client Manager | **409** | `client_manager_name_taken`, `details: {"client_manager_id": 8, "is_active": true}` |

On reactivation:

- the stored name and its capitalisation are kept;
- `email` and `phone` are replaced only by **non-blank** values. Blank or
  missing values never clear saved contact details. Use `PATCH` to clear
  them.

Concurrent requests for the same client are processed one at a time. Two
simultaneous creates of one name produce one record (201 and 409). Two
simultaneous reactivations produce one active record (200, then 409 because
it is already active).

### `PATCH client-managers/{id}/`

Any of `name`, `email`, `phone`, `is_active`. Returns the Client Manager.

- `"email": ""` or `"phone": ""` **clears** that detail. This is the only way
  to clear contact details.
- `is_active: false` deactivates; `true` reactivates.
- Renaming onto the name of another Client Manager of the same client,
  active or inactive, returns **409** `client_manager_name_taken` with that
  record's id. Reactivate that record instead.
