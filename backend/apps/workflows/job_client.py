"""Change a job's client or kind (ADR 012, K6).

Phase 2b-3 orchestrates the jobs steps only:

1. Open one transaction.
2. Lock the job (``FOR UPDATE``) and re-read it.
3. ``apply_client_change`` against that locked row: authorisation, transition,
   no-op test, client lock and active check, reason rule, save and audit.
4. Commit: the job change and its audit row succeed or fail together.

Lock order: Job, then Client (taken inside step 3 for a newly chosen client).
The billing steps (blocking on locked allocations, flagging allocations) are
added in Phase 5, between and after these.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction

from apps.accounts.models import User
from apps.jobs.models import Job, JobClientChange
from apps.jobs.services import jobs as job_services
from apps.jobs.services.client_changes import apply_client_change


@dataclass(frozen=True)
class JobClientChangeResult:
    job: Job
    #: The audit row, or ``None`` when the request changed nothing (D4).
    change: JobClientChange | None


def change_job_client(
    *, actor: User, job_id: int, kind: str, client_id: int | None, reason: str
) -> JobClientChangeResult:
    with transaction.atomic():
        job = job_services.lock_job(job_id)
        change = apply_client_change(
            actor=actor, job=job, kind=kind, client_id=client_id, reason=reason
        )
    return JobClientChangeResult(job=job, change=change)
