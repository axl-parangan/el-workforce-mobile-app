"""Travel time answered at clock-out (approved 2026-12-09; replaces the yes/no plan, CB8).

``travel_minutes`` is accepted on individual clock-out, group clock-out and
sync: 0-480 in 5-minute steps, null when not answered, refused on clock-ins.
A group clock-out copies its single value to every employee's item. A retry
with a different value is an idempotency conflict.
"""

import pytest
from django.db import IntegrityError, transaction

from apps.timekeeping.models import AttendanceBatchItem, WorkSession

from .conftest import EVENING, MORNING, NOON, event, url

pytestmark = pytest.mark.django_db


def clock_in(client, job, at=MORNING, **extra):
    return client.post(url("clock-in"), event(job, at, **extra), format="json")


def clock_out(client, job, at=EVENING, **extra):
    return client.post(url("clock-out"), event(job, at, **extra), format="json")


def sync(client, *events):
    return client.post(url("sync"), {"events": list(events)}, format="json")


def group(client, action, job, employees, at, **extra):
    body = event(job, at, employee_ids=[e.pk for e in employees], **extra)
    return client.post(url(f"group-{action}"), body, format="json")


@pytest.fixture
def crew(make_employee, job, assign):
    members = [make_employee(name="Ana Crew"), make_employee(name="Bo Crew")]
    for member in members:
        assign(member, job)
    return members


# --- Recording ---------------------------------------------------------------------------


@pytest.mark.parametrize("minutes", [0, 5, 45, 90, 480])
def test_individual_clock_out_stores_the_travel(worker_client, worker, job, minutes):
    clock_in(worker_client, job)

    response = clock_out(worker_client, job, travel_minutes=minutes)

    assert response.status_code == 201
    assert response.json()["results"][0]["travel_minutes"] == minutes
    item = AttendanceBatchItem.objects.get(employee=worker, batch__action_type="clock_out")
    assert item.travel_minutes == minutes


def test_travel_and_finishing_the_workday_together(worker_client, worker, job):
    clock_in(worker_client, job)

    body = clock_out(
        worker_client, job, travel_minutes=30, finish_workday={"lunch": "unpaid"}
    ).json()

    assert body["results"][0]["travel_minutes"] == 30
    assert body["results"][0]["workday"]["lunch"] == "unpaid"


def test_older_clients_without_travel_store_null(worker_client, worker, job):
    clock_in(worker_client, job)
    clock_out(worker_client, job)

    items = AttendanceBatchItem.objects.filter(employee=worker)
    assert [i.travel_minutes for i in items] == [None, None]


def test_a_group_clock_out_copies_one_value_to_every_employee(leadhand_client, job, crew):
    group(leadhand_client, "clock-in", job, crew, MORNING)

    response = group(leadhand_client, "clock-out", job, crew, EVENING, travel_minutes=60)

    assert response.status_code == 201
    assert [r["travel_minutes"] for r in response.json()["results"]] == [60, 60]
    items = AttendanceBatchItem.objects.filter(employee__in=crew, batch__action_type="clock_out")
    assert sorted(i.travel_minutes for i in items) == [60, 60]


def test_a_rejected_clock_out_still_records_the_answer(worker_client, worker, job):
    response = clock_out(worker_client, job, travel_minutes=15)  # nothing open

    assert response.status_code == 409
    assert AttendanceBatchItem.objects.get(employee=worker).travel_minutes == 15


def test_sync_accepts_travel_and_old_queued_events_without_it(worker_client, worker, job):
    body = sync(
        worker_client,
        event(job, MORNING, action_type="clock_in"),
        event(job, NOON, action_type="clock_out", travel_minutes=20),
        event(job, "2026-03-10T13:00:00-04:00", action_type="clock_in"),
        event(job, EVENING, action_type="clock_out"),  # queued by an older app version
    ).json()

    assert [r["status"] for r in body["results"]] == ["processed"] * 4
    travel = [r["batch"]["results"][0]["travel_minutes"] for r in body["results"]]
    assert travel == [None, 20, None, None]


def test_sessions_show_the_travel_to_their_owner_and_to_staff(
    worker_client, admin_client, leadhand_client, job
):
    clock_in(worker_client, job)
    clock_out(worker_client, job, travel_minutes=25)
    clock_in(worker_client, job, at="2026-03-10T18:00:00-04:00")
    session = WorkSession.objects.order_by("-id").first()  # still open

    own = {s["id"]: s for s in worker_client.get(url("session-list")).json()["results"]}
    staff = admin_client.get(url("staff:list")).json()["results"]
    crew_view = leadhand_client.get(url("staff:list")).json()["results"]

    assert [s["travel_minutes"] for s in own.values()].count(25) == 1
    assert own[session.pk]["travel_minutes"] is None
    assert sorted(s["travel_minutes"] or 0 for s in staff) == [0, 25]
    assert sorted(s["travel_minutes"] or 0 for s in crew_view) == [0, 25]
    closed = WorkSession.objects.get(session_status="closed")
    detail = admin_client.get(url("staff:detail", pk=closed.pk)).json()
    assert detail["travel_minutes"] == 25


# --- Validation ----------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [-5, 7, 481, 485, 1000, "abc", 12.5])
def test_out_of_range_or_off_step_values_are_refused(worker_client, job, bad):
    clock_in(worker_client, job)

    response = clock_out(worker_client, job, travel_minutes=bad)

    assert response.status_code == 400
    assert "travel_minutes" in response.json()["error"]["details"]


def test_travel_is_refused_on_clock_ins(worker_client, leadhand_client, job, crew):
    individual = clock_in(worker_client, job, travel_minutes=15)
    grouped = group(leadhand_client, "clock-in", job, crew, MORNING, travel_minutes=15)
    synced = sync(worker_client, event(job, MORNING, action_type="clock_in", travel_minutes=0))

    assert individual.status_code == 400
    assert individual.json()["error"]["details"]["travel_minutes"]
    assert grouped.status_code == 400
    result = synced.json()["results"][0]
    assert result["status"] == "invalid"
    assert "travel_minutes" in result["error"]["details"]
    assert not WorkSession.objects.exists()


def test_a_null_travel_on_a_clock_in_is_the_same_as_none(worker_client, job):
    assert clock_in(worker_client, job, travel_minutes=None).status_code == 201


def test_the_database_refuses_invalid_values(worker, job, make_batch):
    batch = make_batch(job=job, performed_by=worker.user, action_type="clock_out")
    for bad in (7, 485):
        with pytest.raises(IntegrityError), transaction.atomic():
            AttendanceBatchItem.objects.create(batch=batch, employee=worker, travel_minutes=bad)


# --- Idempotent replay ------------------------------------------------------------------------


def test_a_retry_with_the_same_travel_replays(worker_client, job):
    clock_in(worker_client, job)
    final = event(job, EVENING, travel_minutes=30)

    first = worker_client.post(url("clock-out"), final, format="json").json()
    retry = worker_client.post(url("clock-out"), final, format="json").json()
    synced = sync(worker_client, {**final, "action_type": "clock_out"}).json()["results"][0]

    assert retry["replayed"] is True
    assert retry["results"] == first["results"]
    assert synced["batch"]["replayed"] is True


@pytest.mark.parametrize("changed", [{"travel_minutes": 45}, {"travel_minutes": None}, {}])
def test_a_retry_with_a_different_travel_is_a_conflict(worker_client, job, changed):
    clock_in(worker_client, job)
    final = event(job, EVENING, travel_minutes=30)
    worker_client.post(url("clock-out"), final, format="json")
    retry = {key: value for key, value in final.items() if key != "travel_minutes"}

    response = worker_client.post(url("clock-out"), {**retry, **changed}, format="json")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "idempotency_key_conflict"


def test_a_rejected_clock_out_retried_with_different_travel_conflicts(worker_client, job):
    first = event(job, EVENING, travel_minutes=10)
    worker_client.post(url("clock-out"), first, format="json")  # rejected: nothing open

    response = worker_client.post(url("clock-out"), {**first, "travel_minutes": 20}, format="json")

    assert response.json()["error"]["code"] == "idempotency_key_conflict"


def test_a_group_retry_with_different_travel_conflicts(leadhand_client, job, crew):
    group(leadhand_client, "clock-in", job, crew, MORNING)
    body = event(job, EVENING, employee_ids=[e.pk for e in crew], travel_minutes=15)
    leadhand_client.post(url("group-clock-out"), body, format="json")

    same = leadhand_client.post(url("group-clock-out"), body, format="json")
    different = leadhand_client.post(
        url("group-clock-out"), {**body, "travel_minutes": 0}, format="json"
    )

    assert same.json()["replayed"] is True
    assert different.status_code == 409
