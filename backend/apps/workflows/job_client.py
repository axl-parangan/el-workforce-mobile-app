"""Change a job's client or kind (ADR 012, K6).

Phase 2b-3 orchestrates the jobs steps only:

1. Open one transaction.
2. Lock the job (``FOR UPDATE``) and re-read it.
3. ``apply_client_change`` against that locked row: authorisation, transition,
   no-op test, client lock and active check, reason rule, save and audit.
4. Commit: the job change and its audit row succeed or fail together.

Lock order: Job, then Client (taken inside step 3 for a newly chosen client).
Billing step (ADR 015, I8): after a real change, an issued, uncredited invoice with lines of the
job refuses it (``job_has_issued_invoice``) and the transaction rolls back. There are no
allocations to flag (ADR 012 Phases 5-6 were superseded).
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction

from apps.accounts.models import User
from apps.billing.services.locks import refuse_if_job_invoiced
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
        if change is not None:
            # An issued, uncredited invoice with lines of this job locks its client and kind
            # (ADR 015, I8). Raising rolls the whole change and its audit row back; authorisation
            # and validation errors still come first, and a no-op is never refused.
            refuse_if_job_invoiced(job.pk)
    return JobClientChangeResult(job=job, change=change)
