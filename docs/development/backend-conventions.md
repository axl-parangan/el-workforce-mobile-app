# Backend conventions

See [ADR 001](../decisions/001-modular-monolith.md) for the reasoning.

## Layout of a domain app

```text
apps/timekeeping/
├── apps.py
├── admin.py
├── models/__init__.py     # import model classes here so Django discovers them
├── migrations/
├── services/              # e.g. punches.py: record_punch(*, worker, job, ...)
├── selectors/             # e.g. sessions.py: sessions_for_worker(*, worker, ...)
├── api/
│   ├── serializers.py
│   ├── views.py
│   └── urls.py            # mounted under /api/v1/<domain>/
└── tests/
```

Create `serializers.py` and `views.py` when the first endpoint is added.
Don't create empty files in advance.

## Services

- Use plain functions with keyword-only arguments:
  `def record_attendance_batch(*, actor: User, job: Job, ...) -> AttendanceBatch`.
- Wrap multi-step writes in `transaction.atomic()`.
- Raise `ApplicationError` (or a subclass with a specific `status_code` and
  `default_code`) for rule violations. The API renders it in the standard
  error envelope automatically.
- Never accept a `request` object. Pass the acting user explicitly.

## Views

```python
class ClockInView(APIView):
    class InputSerializer(serializers.Serializer):
        ...

    def post(self, request):
        data = self.InputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        event = record_punch(actor=request.user, **data.validated_data)
        return Response(OutputSerializer(event).data, status=201)
```

## Cross-domain workflows (`apps/workflows`)

Use `apps/workflows/` when one operation must change **two domains in a single
transaction** (ADR 001 amendment; ADR 012, decision K6). A write that touches
one domain belongs in that domain's services.

It is a **plain Python package, not a Django app**: no models, no migrations
and no `INSTALLED_APPS` entry, and it owns no data. It doesn't follow the
domain layout above:

```text
apps/workflows/
├── job_client.py   # change_job_client(*, actor, job_id, kind, client_id, reason)
├── api.py          # the thin view for PUT /api/v1/jobs/{id}/client/
├── urls.py         # mounted under jobs/ in config/urls.py
└── tests/
```

- A workflow function opens **one** `transaction.atomic()`, calls the domain
  services in the approved lock order, and returns a small result object
  (`JobClientChangeResult`). It holds **no business rules**: the rules and the
  audit persistence stay in the owning domain's service (here
  `apps/jobs/services/client_changes.apply_client_change`).
- Its view stays thin, as elsewhere: the capability, visibility (404), any
  pre-checks, a strict serializer, the workflow, then the response. The check
  order for the client-change endpoint is in
  [jobs.md](../api/jobs.md#change-a-jobs-client-or-kind).
- Today it orchestrates the **jobs** steps only. The billing steps (refusing a
  change when an invoice locked an allocation, and flagging allocations) are
  Phase 5 and not implemented.

## Import boundaries

Production imports between apps, as implemented (checked 2026-12-02):

| App | Imports from other apps |
| --- | --- |
| `clients` | `accounts` |
| `jobs` | `accounts`, `clients` (models and `clients.services` only), `workforce` |
| `workflows` | `accounts`, `jobs` (models, services and selectors) |
| `timekeeping` | `accounts`, `jobs`, `workforce` |
| `payroll` | `timekeeping`, `workforce` |

Apps not listed import no other app, apart from the `accounts` ↔ `workforce`
import cycle, which predates this work and is left alone. Billing and the
Phase 4 and 5 imports are **planned, not implemented** (ADR 012).

Rules, enforced by `tests/test_import_boundaries.py`:

- `jobs` and `clients` **never import** `apps.workflows`: the workflow depends
  on the domains, never the reverse.
- `workflows` **never imports** `apps.jobs.api` (or any other app's `api/`
  package; ADR 001, rule 4). It reaches a domain through its services,
  selectors and models.
- `clients` **never imports** `apps.jobs`: the two domains stay independent.
- `apps.workflows` stays a plain package, and none of these packages uses
  signals.

When a new boundary matters, extend that test in the same change.

## Presentation selectors

The read-side shaping of a domain's data for responses lives in a **non-API
module** so that every caller can share it without importing another app's
`api/` package. For jobs this is `apps/jobs/selectors/presentation.py`
(`job_data`, `assignment_data`, `client_change_data`, `client_summary`), used by
both the jobs API and the workflows API.

- It formats output only: no request handling, no validation, no business
  rules.
- Request serializers, filter serializers and other API-specific code stay in
  each API package's `serializers.py`.
- Load related rows in the selector that builds the queryset
  (`select_related`), so a page costs the same number of queries however many
  rows it holds.
- Privacy is decided here once. Job and assignment data show a client only as
  `{id, name, uses_client_managers}`, history shows `{id, name}`, and **no
  Client Manager names, emails or phone numbers** appear (ADR 012, K7).

## No signals

Cross-domain business effects are **explicit calls inside one transaction**,
not Django signals (ADR 012, K6: no signals and no hidden side effects). The
reasons are practical:

- Lock order can only be guaranteed when the calls are written out in order.
- Signals fire from `save()`, not from bulk operations such as `bulk_create`
  or `QuerySet.update()`, so an effect would silently be skipped.
- A signal receiver is an invisible dependency between apps: neither the
  reader of the service nor the import-boundary test can see it.

## Locking

Writes that must not interleave lock rows with `select_for_update()` inside the
transaction. **Order** (ADR 012, Phase 2 R1):

`Job` → `Client` → `ClientManager` → billing allocations → invoice drafts →
`DocumentSequence`

A path takes **only the locks it needs, always in this order, never in
reverse.** What exists today and what does not:

| Lock | Taken by | Status |
| --- | --- | --- |
| `Job` (`FOR UPDATE`) | `lock_job` in the job-client workflow; `update_job`; `designate_lead_hand`; the assignment services | Implemented |
| `Client` | `lock_client_for_reference` (`FOR NO KEY UPDATE`) when job creation or the workflow **newly selects** a client; the clients services (`FOR UPDATE`) when they edit a client | Implemented |
| `ClientManager` | The clients services, after the client | Implemented |
| Billing allocations | Billing workflows | Phase 5, **not implemented** |
| Invoice drafts, `DocumentSequence` | Invoicing | Phase 6, **not implemented** |

Conventions:

- **Lock first, then read and decide.** Take the lock at the start of the
  transaction, re-read the row, and evaluate permissions, transitions and the
  reason rule against **that** row. Never reuse data computed before the lock,
  such as the `viewer_context` flags in a job list. Helpers with a precomputed
  hint (`may_change_client(..., manages=...)`) are for building pages, not for
  write paths.
- **Lock only what is being newly referenced.** A job keeps a client that is
  deactivated later, so a request that re-sends the job's current client is a
  no-op and does not lock or check that client.
- `FOR NO KEY UPDATE` on a client conflicts with deactivation (`FOR UPDATE`)
  and any other `UPDATE` of the row, so a client is never **newly** assigned
  after it was deactivated, but it does not block foreign-key inserts that
  reference it.
- Job creation takes only the Client lock: the new job row is invisible to
  anyone else.

## Money, time, coordinates

- Money, rates and hours use `DecimalField` and `Decimal`. Never use float.
- Coordinates use `DecimalField(max_digits=9, decimal_places=6)`.
- Datetimes are timezone-aware and stored in UTC (`USE_TZ = True`).
- Derive work dates with `common.timezones.work_date_for(instant)`, which
  uses the company timezone. Never use `instant.date()` or the device's
  offset (ADR 008).
- Round money only with `apps.payroll.services.money.round_money`
  (2 dp, `ROUND_HALF_UP`), and only on final amounts (ADR 005).
- Validate punch locations only with
  `apps.timekeeping.services.location_validation` (ADR 004).

## Tests

- Run `make test`, or `pytest` from `backend/` with a local virtualenv.
- Put tests for app code in `apps/<domain>/tests/`. Put cross-cutting tests
  (settings, error envelope, health) in `backend/tests/`.
- Service functions get the most test coverage. View tests check wiring,
  permissions and status codes.
- `tests/test_import_boundaries.py` and
  `tests/test_authorization_centralized.py` are architecture guards; keep them
  passing and extend them with new rules.

### Concurrency tests (PostgreSQL)

Tests of locking and races run on PostgreSQL with real commits, using
`@pytest.mark.django_db(transaction=True)`. The pattern, from
`apps/workflows/tests/test_job_client_concurrency.py`:

- A **holder** thread runs one operation inside a transaction and keeps it open
  until a `threading.Event` is set. A second thread (the **runner**) starts the
  competing request on its own database connection.
- The test waits until **PostgreSQL itself** reports the runner's backend as
  blocked (`pg_stat_activity.wait_event_type = 'Lock'`), then releases the
  holder and asserts the outcome. That poll ends the moment the condition
  holds (with a timeout); no fixed sleep decides the order of events.
- Close each thread's connection in a `finally` (`connection.close()`), and
  report errors back to the test thread instead of letting them vanish.
- Cover **both orders** of a race (for example deactivation commits first, then
  assignment commits first), and the case where authorisation changes while a
  request waits for the lock.
- To check a **lock mode**, use a second raw connection with a short
  `lock_timeout`, as in `apps/clients/tests/test_client_lock.py`.
- A concurrency test is only trustworthy if it fails without the lock. When you
  write one, confirm that once by removing the lock in a scratch copy.

## Authorization (ADR 011)

- **Never compare role names** outside `apps/accounts/authorization.py`.
  `tests/test_authorization_centralized.py` fails if you do.
- In views, use `common.permissions.requires(Capability.X, ...)`.
- In services, call `has_capability(user, Capability.X)`.
- For which records a user may touch, use `apps/jobs/selectors/scope.py`
  (`managed_jobs`, `crew_assignments`, `jobs_visible_to`,
  `attendance_jobs_for`, `can_record_attendance_for_others`,
  `may_change_client`, `client_history_jobs`). Return 404 for out-of-scope
  ids.
- For **which fields** a role may send, authorise the fields by **presence**
  before validating values, with `authorize_job_fields` (called by the view
  before the serializer and repeated in the service). Don't look up related
  objects for a restricted field in an input serializer; do it in the service
  after authorisation, so a forbidden field is 403 whatever its value (ADR 011).
- **Write paths re-evaluate scope on the locked row** (see "Locking"), never on
  data read earlier.
- Create or manage accounts only through
  `apps/accounts/services/accounts.py`. It decides which roles an actor may
  assign and never sets staff or superuser flags.
