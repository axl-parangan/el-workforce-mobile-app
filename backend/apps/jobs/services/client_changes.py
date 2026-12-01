"""Change a job's client or kind, with an append-only audit row (ADR 012).

``apply_client_change`` is the jobs side of the job-client workflow
(``apps/workflows/job_client.py``). The workflow opens the transaction and locks
the job; this function assumes both and **evaluates everything against that
freshly locked row**: authorisation, the transition, the no-op test and the
reason rule. Nothing computed earlier for display (``viewer_context``,
``client_change_requires_reason``) is trusted.

Approved transitions (a request always states the full target state):

- client -> client, another active client.
- client -> client-pending (``client_id`` null): Managers and Admins only.
- client -> internal: needs ``jobs.edit_any``; the client is cleared, and the
  previous one stays in the audit row. ``client_id`` must be null.
- internal -> client: an explicit **active** client is required. The previous
  client is never restored, and internal -> client-pending is refused.

Order of checks (the job is locked, so each sees current data):

1. May the actor change this job's client at all? (``may_change_client``)
2. Kind changes need ``jobs.edit_any``.
3. Is the requested state valid? (internal never has a client; internal ->
   client needs one; clearing a client needs ``jobs.edit_any``.)
4. **No-op?** Same kind and same client: return ``None``. Nothing is locked or
   validated further, so a job keeps an inactive client without complaint.
5. A *different* client is locked (``lock_client_for_reference``, lock order
   Job -> Client) and must be active (D2).
6. A reason is required for any actual change when the job has any work
   session, in any state (R3). Re-checked here, never taken from the client.
7. Save the job and write one ``JobClientChange`` row, in the same transaction.
"""

from __future__ import annotations

from django.db import transaction

from apps.accounts.authorization import Capability, has_capability
from apps.accounts.models import User
from apps.clients.services.clients import lock_client_for_reference
from apps.jobs.models import Job, JobClientChange, JobKind
from apps.jobs.selectors.jobs import jobs_with_sessions
from apps.jobs.selectors.scope import may_change_client

from .jobs import JobPermissionError, JobValidationError

CLIENT_FIELD = "client_id"
KIND_FIELD = "kind"


def apply_client_change(
    *, actor: User, job: Job, kind: str, client_id: int | None, reason: str
) -> JobClientChange | None:
    """Move ``job`` to the target (``kind``, ``client_id``); the audit row, or None for a no-op.

    ``job`` must be the row returned by ``lock_job`` in the caller's open
    transaction.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("apply_client_change must run in the workflow's transaction.")

    # 1-2. Authorisation against the locked row. No ``manages=`` shortcut: management
    # is queried again here.
    if not may_change_client(actor, job):
        raise JobPermissionError(
            "You are not allowed to change this job's client.", code="job_not_editable"
        )
    can_edit_any = has_capability(actor, Capability.JOBS_EDIT_ANY)
    if kind != job.kind and not can_edit_any:
        raise JobPermissionError(
            "You are not allowed to change a job's kind.",
            code="field_not_editable",
            details={"fields": [KIND_FIELD]},
        )

    # 3. The requested state.
    if kind == JobKind.INTERNAL and client_id is not None:
        raise JobValidationError(
            "An internal job cannot have a client.",
            code="internal_job_has_client",
            details={CLIENT_FIELD: ["An internal job cannot have a client."]},
        )
    if kind == JobKind.CLIENT and client_id is None:
        if job.kind == JobKind.INTERNAL:
            raise JobValidationError(
                "Choose an active client to make this job a client job.",
                code="client_required",
                details={CLIENT_FIELD: ["A client is required."]},
            )
        if job.client_id is not None and not can_edit_any:
            raise JobPermissionError(
                "Only Managers and Admins can clear a job's client.", code="client_clear_forbidden"
            )

    # 4. No-op: success without an audit row, before any client or reason check.
    if kind == job.kind and client_id == job.client_id:
        return None

    # 5. A different client is locked (after the job) and must be active.
    if client_id is not None and client_id != job.client_id:
        lock_client_for_reference(client_id, field=CLIENT_FIELD)

    # 6. Reason, whenever the job has any work session.
    reason = (reason or "").strip()
    if not reason and jobs_with_sessions({job.pk}):
        raise JobValidationError(
            "A reason is required to change the client or kind of a job with attendance.",
            code="client_change_reason_required",
            details={"reason": ["This field is required for jobs with attendance."]},
        )

    # 7. Save and audit together.
    old_kind, old_client_id = job.kind, job.client_id
    job.kind = kind
    job.client_id = client_id  # validated above; null for internal and for a cleared client
    job.updated_by = actor
    job.save(update_fields=["kind", "client", "updated_by", "updated_at"])
    return JobClientChange.objects.create(
        job=job,
        old_kind=old_kind,
        new_kind=kind,
        old_client_id=old_client_id,
        new_client_id=client_id,
        changed_by=actor,
        reason=reason,
    )
