"""Fixtures for the workflows tests: the jobs fixtures, plus work sessions."""

from datetime import date

import pytest
from django.utils import timezone

from apps.clients.models import Client
from apps.jobs.models import Job
from apps.jobs.tests.conftest import (  # noqa: F401  (re-exported fixtures)
    acme,
    admin,
    client_for,
    inactive_client,
    leadhand,
    managed_job,
    manager,
    other_job,
    url,
    worker,
)
from apps.timekeeping.models import ReviewStatus, SessionStatus, WorkSession


@pytest.fixture
def beta(db):
    return Client.objects.create(name="Beta Builders")


@pytest.fixture
def client_job(managed_job, acme):  # noqa: F811
    """A client job (client: Acme) that ``leadhand`` manages."""
    Job.objects.filter(pk=managed_job.pk).update(client=acme)
    return Job.objects.get(pk=managed_job.pk)


@pytest.fixture
def add_session(make_assignment, make_employee):
    """``add_session(job, state)``: a work session on ``job`` in the given state."""

    def _add(job, state: str = "closed") -> WorkSession:
        assignment = make_assignment(employee=make_employee(), job=job)
        fields = {"assignment": assignment, "work_date": date(2026, 11, 30)}
        if state != "open":
            fields["session_status"] = SessionStatus.CLOSED
        if state in ("approved", "rejected"):
            fields.update(
                review_status=ReviewStatus(state),
                reviewed_by=job.created_by,
                reviewed_at=timezone.now(),
            )
        return WorkSession.objects.create(**fields)

    return _add
