"""``client_change_requires_reason`` in job payloads (ADR 012 Phase 2b-2; D7, R2).

Always present. A boolean only for viewers who may change the job's client:
Managers and Admins on every job, Crew Leaders on client jobs they manage.
``null`` for everyone else. True when any assignment on the job has a work
session, in any state.
"""

from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.jobs.models import Job, JobKind
from apps.timekeeping.models import ReviewStatus, SessionStatus, WorkSession

from .conftest import url

pytestmark = pytest.mark.django_db

FIELD = "client_change_requires_reason"


def add_session(assignment, state: str) -> WorkSession:
    """A work session on ``assignment`` in one of the states that must count."""
    fields = {"assignment": assignment, "work_date": date(2026, 11, 30)}
    if state != "open":
        fields["session_status"] = SessionStatus.CLOSED
    if state == "pending":
        fields["review_status"] = ReviewStatus.PENDING
    if state in ("approved", "rejected"):
        reviewer = assignment.job.created_by
        fields.update(
            review_status=ReviewStatus(state), reviewed_by=reviewer, reviewed_at=timezone.now()
        )
    return WorkSession.objects.create(**fields)


def reason_flag(api, job):
    body = api.get(url("jobs:detail", pk=job.pk)).json()
    assert FIELD in body
    return body[FIELD]


@pytest.fixture
def jobs(managed_job, other_job, make_job, make_assignment, leadhand, acme):
    """Jobs ``leadhand`` manages (client, client-pending, internal) and one they don't."""
    Job.objects.filter(pk=managed_job.pk).update(client=acme)
    managed_pending = make_job(job_number="J-PEND", lead_hand=leadhand)
    make_assignment(employee=leadhand, job=managed_pending)
    managed_internal = make_job(job_number="J-INT", lead_hand=leadhand, kind=JobKind.INTERNAL)
    make_assignment(employee=leadhand, job=managed_internal)
    return {
        "client": Job.objects.get(pk=managed_job.pk),
        "pending": managed_pending,
        "internal": managed_internal,
        "unmanaged": other_job,
    }


# Expected flag when no job has sessions; ``None`` means the viewer may not change it.
NO_SESSIONS = {
    "admin": {"client": False, "pending": False, "internal": False, "unmanaged": False},
    "manager": {"client": False, "pending": False, "internal": False, "unmanaged": False},
    "leadhand": {"client": False, "pending": False, "internal": None, "unmanaged": None},
    "worker": {"client": None, "pending": None, "internal": None, "unmanaged": None},
}


@pytest.mark.parametrize("role", NO_SESSIONS)
def test_flag_without_sessions_for_every_role_and_job_type(
    request, client_for, jobs, make_assignment, role
):
    actor = request.getfixturevalue(role)
    if role == "worker":  # Employees only see the jobs they are assigned to
        for job in jobs.values():
            make_assignment(employee=actor, job=job)
    api = client_for(actor.user)

    assert {name: reason_flag(api, job) for name, job in jobs.items()} == NO_SESSIONS[role]


@pytest.mark.parametrize("state", ["open", "closed", "pending", "approved", "rejected"])
@pytest.mark.parametrize("role", NO_SESSIONS)
def test_flag_is_true_with_a_session_in_any_state(
    request, client_for, jobs, make_assignment, make_employee, role, state
):
    actor = request.getfixturevalue(role)
    crew = make_employee()
    for job in jobs.values():
        add_session(make_assignment(employee=crew, job=job), state)
        if role == "worker":
            make_assignment(employee=actor, job=job)
    api = client_for(actor.user)

    expected = {
        name: (None if value is None else True) for name, value in NO_SESSIONS[role].items()
    }
    assert {name: reason_flag(api, job) for name, job in jobs.items()} == expected


def test_sessions_on_any_assignment_count_including_ended_ones(
    client_for, manager, managed_job, make_assignment, make_employee
):
    assignment = make_assignment(employee=make_employee(), job=managed_job)
    add_session(assignment, "closed")
    type(assignment).objects.filter(pk=assignment.pk).update(status="ended")

    assert reason_flag(client_for(manager.user), managed_job) is True


def test_sessions_on_other_jobs_do_not_count(
    client_for, manager, managed_job, other_job, make_assignment, make_employee
):
    add_session(make_assignment(employee=make_employee(), job=other_job), "closed")

    assert reason_flag(client_for(manager.user), managed_job) is False


def test_designated_but_unassigned_crew_leader_gets_null(client_for, leadhand, make_job, acme):
    """Managing needs designation AND an active assignment (ADR 011)."""
    job = make_job(job_number="J-DES", lead_hand=leadhand, client=acme)

    assert reason_flag(client_for(leadhand.user), job) is None


# --- Present everywhere ------------------------------------------------------------------


def test_field_is_present_in_lists_details_and_create_responses(
    client_for, admin, worker, jobs, make_assignment
):
    make_assignment(employee=worker, job=jobs["client"])
    for actor in (admin, worker):
        api = client_for(actor.user)
        results = api.get(url("jobs:list"), {"status": "active"}).json()["results"]
        assert results
        assert all(FIELD in job for job in results)

    created = client_for(worker.user).post(
        url("jobs:list"), {"job_number": "J-NEW", "name": "New"}, format="json"
    )
    assert created.status_code == 201
    assert created.json()[FIELD] is None  # Employees may not change clients

    created = client_for(admin.user).post(
        url("jobs:list"), {"job_number": "J-NEW2", "name": "New"}, format="json"
    )
    assert created.json()[FIELD] is False


def test_patch_response_reflects_the_flag(client_for, manager, leadhand, jobs):
    client_job = jobs["client"]
    body = (
        client_for(leadhand.user)
        .patch(url("jobs:detail", pk=client_job.pk), {"site": "A"}, format="json")
        .json()
    )
    assert body[FIELD] is False
    body = (
        client_for(manager.user)
        .patch(url("jobs:detail", pk=jobs["internal"].pk), {"site": "B"}, format="json")
        .json()
    )
    assert body[FIELD] is False


# --- Server-determined -------------------------------------------------------------------


@pytest.mark.parametrize("value", [True, False, None])
def test_the_flag_cannot_be_sent(client_for, manager, managed_job, value):
    api = client_for(manager.user)

    created = api.post(
        url("jobs:list"), {"job_number": "J-X", "name": "X", FIELD: value}, format="json"
    )
    patched = api.patch(url("jobs:detail", pk=managed_job.pk), {FIELD: value}, format="json")

    for response in (created, patched):
        assert response.status_code == 400
        assert response.json()["error"]["details"] == {FIELD: ["Unknown field."]}


# --- Payloads otherwise unchanged ----------------------------------------------------------


def test_assignment_items_do_not_carry_the_flag(client_for, manager, worker, jobs, make_assignment):
    make_assignment(employee=worker, job=jobs["client"])

    items = client_for(worker.user).get(url("assignments:mine")).json()["results"]
    crew = client_for(manager.user).get(url("jobs:assignments", pk=jobs["client"].pk)).json()

    for item in [*items, *crew["results"]]:
        assert FIELD not in item
        assert FIELD not in item["job"]
        assert set(item["job"]) == {"id", "job_number", "name", "client", "client_managers"}


# --- Query efficiency ----------------------------------------------------------------------


def _count_list_queries(api) -> int:
    with CaptureQueriesContext(connection) as queries:
        response = api.get(url("jobs:list"), {"page_size": 100})
    assert response.status_code == 200
    return len(queries)


@pytest.mark.parametrize("role", ["admin", "leadhand", "worker"])
def test_list_queries_do_not_grow_with_the_number_of_jobs(
    request, client_for, make_job, make_assignment, make_employee, role
):
    actor = request.getfixturevalue(role)
    api = client_for(actor.user)
    crew = make_employee()

    def add_jobs(count: int, start: int) -> None:
        """Jobs with sessions that ``actor`` can see (and, for Crew Leaders, manages)."""
        for index in range(start, start + count):
            lead = actor if role == "leadhand" else None
            job = make_job(job_number=f"J-Q{index:03d}", lead_hand=lead)
            add_session(make_assignment(employee=crew, job=job), "closed")
            if role != "admin":
                make_assignment(employee=actor, job=job)

    add_jobs(2, 0)
    few = _count_list_queries(api)
    add_jobs(8, 2)
    many = _count_list_queries(api)

    assert many == few


def test_reason_flag_adds_at_most_one_query_and_none_for_employees(
    client_for, admin, worker, make_job, make_assignment
):
    job = make_job()
    make_assignment(employee=worker, job=job)

    from apps.jobs.selectors.jobs import viewer_context

    with CaptureQueriesContext(connection) as admin_queries:
        viewer_context(admin.user, [job])
    with CaptureQueriesContext(connection) as worker_queries:
        viewer_context(worker.user, [job])

    # The flag costs one query, only for viewers who can change some job's client.
    assert len(admin_queries) == len(worker_queries) + 1
    assert not any("timekeeping_worksession" in q["sql"] for q in worker_queries.captured_queries)
    assert any("timekeeping_worksession" in q["sql"] for q in admin_queries.captured_queries)
