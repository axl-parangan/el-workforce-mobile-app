"""Explicitly finished workdays and lunch (WorkdayClosure), approved 2026-11-21."""

from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.utils import timezone

from apps.accounts.models import Role
from apps.payroll.selectors.workdays import workday
from apps.timekeeping.models import AttendanceBatch, TimePunch, WorkdayClosure, WorkSession

from .conftest import AFTERNOON, EVENING, MORNING, NOON, event, url

pytestmark = pytest.mark.django_db

SWITCH = "2026-03-10T11:00:00-04:00"
DAY = date(2026, 3, 10)


def clock_in(client, job, at=MORNING, **extra):
    return client.post(url("clock-in"), event(job, at, **extra), format="json")


def clock_out(client, job, at=EVENING, lunch=None, **extra):
    if lunch is not None:
        extra["finish_workday"] = {"lunch": lunch}
    return client.post(url("clock-out"), event(job, at, **extra), format="json")


def sync(client, *events):
    return client.post(url("sync"), {"events": list(events)}, format="json")


# --- Finishing one's own workday --------------------------------------------------------


def test_finishing_a_single_job_day_records_one_closure(worker_client, worker, job):
    clock_in(worker_client, job)
    response = clock_out(worker_client, job, lunch="unpaid")

    assert response.status_code == 201
    result = response.json()["results"][0]
    assert result["code"] == "clocked_out"
    assert result["workday"] == {"work_date": "2026-03-10", "lunch": "unpaid"}
    closure = WorkdayClosure.objects.get(employee=worker)
    assert (closure.work_date, closure.lunch) == (DAY, "unpaid")
    assert closure.final_item.batch.captured_at.isoformat() == "2026-03-10T21:00:00+00:00"


def test_a_job_switch_clock_out_never_finishes_the_day(
    worker_client, worker, job, other_job, assign
):
    assign(worker, other_job)
    clock_in(worker_client, job)
    response = clock_out(worker_client, job, at=SWITCH)

    assert response.json()["results"][0]["workday"] is None
    assert not WorkdayClosure.objects.exists()
    # The employee can move on to another job.
    assert clock_in(worker_client, other_job, at=SWITCH).status_code == 201


@pytest.mark.parametrize("route", ["A-B", "A-B-A"])
def test_multi_job_days_get_exactly_one_closure(
    worker_client, worker, job, other_job, assign, route
):
    assign(worker, other_job)
    clock_in(worker_client, job, at=MORNING)
    clock_out(worker_client, job, at=SWITCH)
    clock_in(worker_client, other_job, at=SWITCH)
    if route == "A-B":
        clock_out(worker_client, other_job, at=EVENING, lunch="paid")
    else:
        clock_out(worker_client, other_job, at=AFTERNOON)
        clock_in(worker_client, job, at=AFTERNOON)
        clock_out(worker_client, job, at=EVENING, lunch="paid")

    assert WorkdayClosure.objects.filter(employee=worker, work_date=DAY).count() == 1
    hours = workday(worker, DAY).hours
    assert hours.elapsed_hours == Decimal(9)
    assert hours.lunch_deduction_hours == Decimal(0)  # paid lunch: no deduction
    assert hours.payable_hours == Decimal(9)


def test_an_unpaid_lunch_is_deducted_once_on_a_multi_job_day(
    worker_client, worker, job, other_job, assign
):
    assign(worker, other_job)
    clock_in(worker_client, job, at=MORNING)
    clock_out(worker_client, job, at=SWITCH)
    clock_in(worker_client, other_job, at=SWITCH)
    clock_out(worker_client, other_job, at=AFTERNOON)
    clock_in(worker_client, job, at=AFTERNOON)
    clock_out(worker_client, job, at=EVENING, lunch="unpaid")

    hours = workday(worker, DAY).hours
    assert hours.elapsed_hours == Decimal(9)
    assert hours.lunch_deduction_hours == Decimal("0.5")  # once, not per job
    assert hours.payable_hours == Decimal("8.5")


def test_actual_times_are_never_changed(worker_client, worker, job):
    clock_in(worker_client, job)
    clock_out(worker_client, job, lunch="paid")

    session = WorkSession.objects.get(assignment__employee=worker)
    times = sorted(
        p.batch_item.batch.captured_at.isoformat()
        for p in TimePunch.objects.filter(session=session)
    )
    assert times == ["2026-03-10T12:00:00+00:00", "2026-03-10T21:00:00+00:00"]
    body = worker_client.get(url("session-detail", pk=session.pk)).json()
    assert body["duration_seconds"] == 9 * 3600
    assert body["workday"]["lunch"] == "paid"
    assert body["workday"]["is_final_session"] is True


# --- After finishing ---------------------------------------------------------------------


def test_clock_in_after_finishing_is_rejected(worker_client, job):
    clock_in(worker_client, job, at=MORNING)
    clock_out(worker_client, job, at=NOON, lunch="unpaid")

    later = clock_in(worker_client, job, at=AFTERNOON)
    same_instant = clock_in(worker_client, job, at=NOON)

    for response in (later, same_instant):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "workday_finished"
    assert WorkSession.objects.count() == 1


def test_next_day_is_not_affected(worker_client, job):
    clock_in(worker_client, job)
    clock_out(worker_client, job, lunch="unpaid")

    assert clock_in(worker_client, job, at="2026-03-11T08:00:00-04:00").status_code == 201


def test_earlier_offline_punches_arriving_later_are_still_accepted(worker_client, worker, job):
    clock_in(worker_client, job, at=MORNING)
    clock_out(worker_client, job, at=EVENING, lunch="unpaid")

    # An early session recorded offline, before the finish time, uploaded afterwards.
    body = sync(
        worker_client,
        event(job, "2026-03-10T06:00:00-04:00", action_type="clock_in"),
        event(job, "2026-03-10T07:00:00-04:00", action_type="clock_out"),
    ).json()

    assert [r["batch"]["results"][0]["code"] for r in body["results"]] == [
        "clocked_in",
        "clocked_out",
    ]
    assert WorkdayClosure.objects.filter(employee=worker).count() == 1
    assert workday(worker, DAY).hours.elapsed_hours == Decimal(10)


def test_a_finished_day_cannot_be_finished_again(worker_client, worker, job):
    clock_in(worker_client, job, at=MORNING)
    clock_out(worker_client, job, at=EVENING, lunch="unpaid")
    sync(worker_client, event(job, "2026-03-10T06:00:00-04:00", action_type="clock_in"))

    second = clock_out(worker_client, job, at="2026-03-10T07:00:00-04:00", lunch="paid")

    assert second.status_code == 409
    assert second.json()["error"]["code"] == "workday_already_finished"
    closure = WorkdayClosure.objects.get(employee=worker)
    assert closure.lunch == "unpaid"
    # The session stays open; a plain clock-out still closes it.
    assert clock_out(worker_client, job, at="2026-03-10T07:00:00-04:00").status_code == 201


def test_status_reports_todays_finished_workday(worker_client, job):
    clock_in(worker_client, job)
    clock_out(worker_client, job, lunch="paid")

    with mock.patch("apps.timekeeping.api.views.work_date_for", return_value=DAY):
        body = worker_client.get(url("status")).json()

    assert body["clocked_in"] is False
    assert body["finished_workday"] == {
        "work_date": "2026-03-10",
        "lunch": "paid",
        "finished_at": "2026-03-10T17:00:00-04:00",
    }


# --- Validation ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "finish",
    [
        {},  # no choice: never defaulted
        {"lunch": "maybe"},
        {"employees": [{"employee_id": 1, "lunch": "paid"}]},  # group shape on a self punch
    ],
)
def test_finish_requires_one_explicit_lunch_choice(worker_client, job, finish):
    clock_in(worker_client, job)
    response = worker_client.post(
        url("clock-out"), event(job, EVENING, finish_workday=finish), format="json"
    )

    assert response.status_code == 400
    assert not WorkdayClosure.objects.exists()
    assert not AttendanceBatch.objects.filter(action_type="clock_out").exists()


def test_only_a_clock_out_can_finish(worker_client, job):
    response = worker_client.post(
        url("clock-in"), event(job, MORNING, finish_workday={"lunch": "paid"}), format="json"
    )
    assert response.status_code == 400
    assert "finish_workday" in response.json()["error"]["details"]


def test_older_clients_without_the_field_are_unaffected(worker_client, job):
    clock_in(worker_client, job)
    response = worker_client.post(url("clock-out"), event(job, EVENING), format="json")
    assert response.status_code == 201
    assert not WorkdayClosure.objects.exists()


# --- Retries and offline -------------------------------------------------------------------


def test_retrying_the_final_clock_out_never_duplicates(worker_client, worker, job):
    clock_in(worker_client, job)
    final = event(job, EVENING, finish_workday={"lunch": "paid"})

    first = worker_client.post(url("clock-out"), final, format="json").json()
    retry = worker_client.post(url("clock-out"), final, format="json").json()
    synced = sync(worker_client, {**final, "action_type": "clock_out"}).json()["results"][0]

    assert retry["replayed"] is True
    assert retry["results"] == first["results"]
    assert synced["status"] == "processed"
    assert synced["batch"]["replayed"] is True
    assert WorkdayClosure.objects.count() == 1
    assert workday(worker, DAY).lunch == "paid"
    assert workday(worker, DAY).hours.payable_hours == Decimal(9)


@pytest.mark.parametrize(
    "changed", [{"finish_workday": {"lunch": "unpaid"}}, {"finish_workday": None}]
)
def test_reusing_the_event_id_for_a_different_finish_is_a_conflict(worker_client, job, changed):
    clock_in(worker_client, job)
    final = event(job, EVENING, finish_workday={"lunch": "paid"})
    worker_client.post(url("clock-out"), final, format="json")

    response = worker_client.post(url("clock-out"), {**final, **changed}, format="json")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "idempotency_key_conflict"
    assert WorkdayClosure.objects.get().lunch == "paid"


def test_offline_day_synced_together_and_repeatedly(worker_client, worker, job):
    events = [
        event(job, MORNING, action_type="clock_in"),
        event(job, EVENING, action_type="clock_out", finish_workday={"lunch": "unpaid"}),
    ]

    first = sync(worker_client, *reversed(events)).json()["results"]
    again = sync(worker_client, *events).json()["results"]

    assert [r["batch"]["results"][0]["code"] for r in first] == ["clocked_out", "clocked_in"]
    assert all(r["batch"]["replayed"] for r in again)
    assert WorkSession.objects.filter(assignment__employee=worker).count() == 1
    assert WorkdayClosure.objects.filter(employee=worker).count() == 1
    assert workday(worker, DAY).hours.payable_hours == Decimal("8.5")


def test_another_users_token_cannot_replay_a_final_clock_out(
    worker_client, client_for, job, leadhand
):
    clock_in(worker_client, job)
    final = event(job, EVENING, finish_workday={"lunch": "paid"})
    worker_client.post(url("clock-out"), final, format="json")

    response = client_for(leadhand.user).post(url("clock-out"), final, format="json")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "idempotency_key_conflict"


# --- Group finishes ---------------------------------------------------------------------------


@pytest.fixture
def crew(make_employee, assign, job):
    """Two crew members on ``job``; ``field_hand`` has no app account."""
    member = make_employee(role=Role.WORKER, name="Ana Crew")
    field_hand = make_employee(role=None, name="Field Hand")
    for employee in (member, field_hand):
        assign(employee, job)
    return member, field_hand


def group(client, action, job, employees, at, **extra):
    body = event(job, at, employee_ids=[e.pk for e in employees], **extra)
    return client.post(url(f"group-{action}"), body, format="json")


def test_leadhand_finishes_each_crew_members_day_with_their_own_lunch(leadhand_client, job, crew):
    member, field_hand = crew
    group(leadhand_client, "clock-in", job, crew, MORNING)
    response = group(
        leadhand_client,
        "clock-out",
        job,
        crew,
        EVENING,
        finish_workday={
            "employees": [
                {"employee_id": member.pk, "lunch": "paid"},
                {"employee_id": field_hand.pk, "lunch": "unpaid"},
            ]
        },
    )

    assert response.status_code == 201
    lunches = {r["employee"]["id"]: r["workday"]["lunch"] for r in response.json()["results"]}
    assert lunches == {member.pk: "paid", field_hand.pk: "unpaid"}
    assert workday(member, DAY).hours.payable_hours == Decimal(9)
    assert workday(field_hand, DAY).hours.payable_hours == Decimal("8.5")


def test_group_finish_needs_a_choice_for_every_selected_employee(leadhand_client, job, crew):
    member, _ = crew
    group(leadhand_client, "clock-in", job, crew, MORNING)

    missing = group(
        leadhand_client,
        "clock-out",
        job,
        crew,
        EVENING,
        finish_workday={"employees": [{"employee_id": member.pk, "lunch": "paid"}]},
    )
    one_for_all = group(
        leadhand_client, "clock-out", job, crew, EVENING, finish_workday={"lunch": "paid"}
    )

    assert missing.status_code == 400
    assert one_for_all.status_code == 400
    assert not WorkdayClosure.objects.exists()


def test_leadhand_cannot_finish_days_on_a_job_they_do_not_manage(
    client_for, make_employee, make_job, assign, crew
):
    other_lead = make_employee(role=Role.LEADHAND, name="Other Lead")
    member, _ = crew
    response = group(
        client_for(other_lead.user),
        "clock-out",
        member.job_assignments.first().job,
        [member],
        EVENING,
        finish_workday={"employees": [{"employee_id": member.pk, "lunch": "paid"}]},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "not_job_lead_hand"


def test_manager_office_entry_finishes_a_day(client_for, make_employee, job, crew):
    manager = make_employee(role=Role.MANAGER, name="Max Manager")
    _, field_hand = crew
    now = timezone.now()
    client = client_for(manager.user)
    group(client, "clock-in", job, [field_hand], (now - timedelta(minutes=5)).isoformat())

    response = group(
        client,
        "clock-out",
        job,
        [field_hand],
        now.isoformat(),
        finish_workday={"employees": [{"employee_id": field_hand.pk, "lunch": "unpaid"}]},
        reason="Phone left at the yard",
    )

    body = response.json()
    assert body["source"] == "admin_entry"
    assert body["results"][0]["workday"]["lunch"] == "unpaid"
    closure = WorkdayClosure.objects.get(employee=field_hand)
    assert closure.final_item.batch.performed_by == manager.user


def test_manager_review_shows_the_workday(client_for, make_employee, worker_client, worker, job):
    clock_in(worker_client, job)
    clock_out(worker_client, job, lunch="paid")
    manager = make_employee(role=Role.MANAGER, name="Max Manager")
    session = WorkSession.objects.get(assignment__employee=worker)

    body = client_for(manager.user).get(url("staff:detail", pk=session.pk)).json()

    assert body["workday"] == {
        "finished": True,
        "lunch": "paid",
        "recorded_lunch": "paid",
        "lunch_was_corrected": False,
        "finished_at": "2026-03-10T17:00:00-04:00",
        "is_final_session": True,
        "carries_lunch": True,
    }
    review = client_for(manager.user).post(
        url("staff:review", pk=session.pk),
        {"decision": "approved", "reason": "Checked"},
        format="json",
    )
    assert review.status_code == 201
    assert WorkdayClosure.objects.get().lunch == "paid"  # reviews never change the closure
