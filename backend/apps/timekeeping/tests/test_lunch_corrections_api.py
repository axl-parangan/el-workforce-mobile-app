# ruff: noqa: F811  (fixtures are imported from test_lunch_corrections)
"""Lunch corrections over HTTP: the day endpoint, kind=lunch on the session endpoints, the
payload flags (C1) and the workday block."""

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from apps.timekeeping.services import corrections as svc
from apps.timekeeping.tests.test_lunch_corrections import (  # noqa: F401
    DAY,
    REASON,
    approve,
    ask,
    at,
    finished,
    job,
    payroll_clock,
    people,
    work,
)

pytestmark = pytest.mark.django_db


def api_for(employee):
    client = APIClient()
    client.force_authenticate(employee.user)
    return client


def url(name, **kwargs):
    return reverse(f"v1:timekeeping:{name}", kwargs=kwargs or None)


def staff_url(name, **kwargs):
    return reverse(f"v1:staff_attendance:{name}", kwargs=kwargs or None)


def day_url(day="2026-11-24"):
    return url("workday-lunch-correction", work_date=day)


def session_body(worker, session):
    return api_for(worker).get(url("session-detail", pk=session.pk)).json()


# --- The endpoints --------------------------------------------------------------------------------


def test_the_day_endpoint_creates_a_pending_lunch_request(people, job):
    worker = people["worker"]
    session = finished(worker, job, "unpaid")

    response = api_for(worker).post(
        day_url(), {"requested_lunch": "paid", "reason": REASON}, format="json"
    )

    assert response.status_code == 201
    body = response.json()
    assert (body["kind"], body["status"], body["session_id"]) == ("lunch", "pending", session.pk)
    assert (body["requested_lunch"], body["original_lunch"]) == ("paid", "unpaid")
    assert body["requested_time"] is None
    assert body["travel_minutes"] is None
    assert body["original_time"] == "2026-11-24T16:30:00-05:00"
    assert isinstance(body["requested_after_seconds"], int)  # how late (A2)
    own = api_for(worker).get(url("corrections")).json()["results"]
    assert [c["id"] for c in own] == [body["id"]]


def test_the_day_endpoint_validates(people, job):
    worker = people["worker"]
    finished(worker, job)
    client = api_for(worker)

    assert (
        client.post(day_url("soon"), {"requested_lunch": "paid", "reason": REASON}).status_code
        == 404
    )
    bad = client.post(day_url(), {"requested_lunch": "half", "reason": REASON}, format="json")
    assert bad.status_code == 400
    short = client.post(day_url(), {"requested_lunch": "paid", "reason": "short"}, format="json")
    assert (short.status_code, short.json()["error"]["code"]) == (400, "validation_error")
    empty = client.post(day_url("2026-11-25"), {"requested_lunch": "paid", "reason": REASON})
    assert (empty.status_code, empty.json()["error"]["code"]) == (400, "correction_kind_invalid")
    assert APIClient().post(day_url(), {}).status_code == 401


def test_the_session_endpoint_takes_kind_lunch_and_the_server_picks_the_session(people, job):
    worker = people["worker"]
    first = work(worker, job, "08:00", "11:00")
    last = work(worker, job, "12:00", "16:00")

    response = api_for(worker).post(
        url("session-corrections", pk=first.pk),  # not the carrying session
        {"kind": "lunch", "requested_lunch": "unpaid", "reason": REASON},
        format="json",
    )

    assert response.status_code == 201
    assert response.json()["session_id"] == last.pk  # the latest closed session, not `first`


def test_the_session_endpoint_refuses_the_wrong_combinations(people, job):
    worker = people["worker"]
    session = finished(worker, job)
    client = api_for(worker)
    target = url("session-corrections", pk=session.pk)

    with_time = client.post(
        target,
        {
            "kind": "lunch",
            "requested_lunch": "paid",
            "requested_time": at("17:00").isoformat(),
            "reason": REASON,
        },
        format="json",
    )
    no_lunch = client.post(target, {"kind": "lunch", "reason": REASON}, format="json")
    no_time = client.post(target, {"kind": "clock_out", "reason": REASON}, format="json")
    lunch_on_time = client.post(
        target,
        {
            "kind": "clock_out",
            "requested_time": at("17:00").isoformat(),
            "requested_lunch": "paid",
            "reason": REASON,
        },
        format="json",
    )

    for response in (with_time, no_lunch, no_time, lunch_on_time):
        assert (response.status_code, response.json()["error"]["code"]) == (400, "validation_error")


def test_a_blocked_request_says_what_blocks_it(people, job):
    worker = people["worker"]
    session = finished(worker, job, "unpaid")
    time_request = svc.request_correction(
        actor=worker.user,
        session_id=session.pk,
        kind="clock_out",
        requested_time=at("17:00"),
        reason="Left later than the phone says.",
    )

    response = api_for(worker).post(
        day_url(), {"requested_lunch": "paid", "reason": REASON}, format="json"
    )

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "correction_already_pending"
    assert error["details"] == {"blocked_by": "time_correction", "correction_id": time_request.pk}


def test_a_manager_corrects_another_persons_lunch_directly(people, job):
    worker, manager = people["worker"], people["manager"]
    session = finished(worker, job, "unpaid")

    response = api_for(manager).post(
        staff_url("direct-correction", pk=session.pk),
        {"kind": "lunch", "requested_lunch": "paid", "reason": REASON},
        format="json",
    )

    assert response.status_code == 201
    body = response.json()
    assert (body["status"], body["requested_lunch"], body["decided_by"]["id"]) == (
        "approved",
        "paid",
        manager.user.pk,
    )
    own = api_for(manager).post(
        staff_url("direct-correction", pk=finished(manager, job).pk),
        {"kind": "lunch", "requested_lunch": "paid", "reason": REASON},
        format="json",
    )
    assert (own.status_code, own.json()["error"]["code"]) == (403, "cannot_correct_own_session")


def test_the_staff_list_and_detail_show_the_lunch_request(people, job):
    worker, manager = people["worker"], people["manager"]
    session = finished(worker, job, "unpaid")
    correction = ask(worker, "paid")
    client = api_for(manager)

    (row,) = client.get(staff_url("corrections")).json()["results"]
    detail = client.get(staff_url("correction", pk=correction.pk)).json()

    for body in (row, detail):
        assert (body["kind"], body["requested_lunch"], body["original_lunch"]) == (
            "lunch",
            "paid",
            "unpaid",
        )
        assert body["requested_time"] is None
        assert body["session"]["employee"]["name"] == "Wendy Worker"
        assert body["session"]["work_date"] == "2026-11-24"
        assert body["session"]["id"] == session.pk
    assert detail["late_refused_clock_outs"] == []
    decided = client.post(staff_url("correction-approve", pk=correction.pk), {}, format="json")
    assert decided.status_code == 200
    assert decided.json()["status"] == "approved"


# --- C1: times_corrected and lunch_corrected ------------------------------------------------------


def test_a_session_with_a_lunch_correction_has_lunch_corrected_only(people, job):
    worker, manager = people["worker"], people["manager"]
    session = finished(worker, job, "unpaid")
    approve(manager, ask(worker, "paid"))

    body = session_body(worker, session)

    assert (body["times_corrected"], body["lunch_corrected"], body["corrected"]) == (
        False,
        True,
        True,
    )
    assert body["effective_clock_out_at"] == body["clock_out"]["at"]  # the times are untouched


def test_a_session_with_a_time_correction_has_times_corrected_only(people, job):
    worker, manager = people["worker"], people["manager"]
    session = finished(worker, job, "unpaid")
    approve(
        manager,
        svc.request_correction(
            actor=worker.user,
            session_id=session.pk,
            kind="clock_out",
            requested_time=at("17:00"),
            reason="Left later than the phone says.",
        ),
    )

    body = session_body(worker, session)

    assert (body["times_corrected"], body["lunch_corrected"], body["corrected"]) == (
        True,
        False,
        True,
    )


def test_a_session_with_both_has_both(people, job):
    worker, manager = people["worker"], people["manager"]
    session = finished(worker, job, "unpaid")
    approve(
        manager,
        svc.request_correction(
            actor=worker.user,
            session_id=session.pk,
            kind="clock_out",
            requested_time=at("17:00"),
            reason="Left later than the phone says.",
        ),
    )
    approve(manager, ask(worker, "paid"))

    body = session_body(worker, session)

    assert (body["times_corrected"], body["lunch_corrected"], body["corrected"]) == (
        True,
        True,
        True,
    )
    assert {c["kind"] for c in body["corrections"]} == {"clock_out", "lunch"}


def test_an_uncorrected_session_has_neither(people, job):
    worker = people["worker"]
    body = session_body(worker, finished(worker, job))
    assert (body["times_corrected"], body["lunch_corrected"], body["corrected"]) == (
        False,
        False,
        False,
    )


def test_the_other_sessions_of_the_day_are_not_lunch_corrected(people, job):
    worker, manager = people["worker"], people["manager"]
    first = work(worker, job, "08:00", "11:00")
    last = work(worker, job, "12:00", "16:00")
    approve(manager, ask(worker, "unpaid"))

    assert session_body(worker, last)["lunch_corrected"] is True
    other = session_body(worker, first)
    assert (other["lunch_corrected"], other["corrected"]) == (False, False)
    # ... but the day's lunch is the same for every session of it.
    assert other["workday"]["lunch"] == "unpaid"
    assert other["workday"]["carries_lunch"] is False
    assert session_body(worker, last)["workday"]["carries_lunch"] is True


# --- The workday block and the pending flag -------------------------------------------------------


def test_the_workday_block_of_a_corrected_finished_day(people, job):
    worker, manager = people["worker"], people["manager"]
    session = finished(worker, job, "unpaid")
    approve(manager, ask(worker, "paid"))

    workday = session_body(worker, session)["workday"]

    assert workday == {
        "finished": True,  # a lunch correction does not change when the day finished
        "lunch": "paid",
        "recorded_lunch": "unpaid",
        "lunch_was_corrected": True,
        "finished_at": "2026-11-24T16:30:00-05:00",
        "is_final_session": True,
        "carries_lunch": True,
    }


def test_the_workday_block_of_a_never_finished_day_with_a_lunch(people, job):
    worker, manager = people["worker"], people["manager"]
    session = work(worker, job, "08:00", "12:00")
    assert session_body(worker, session)["workday"] is None  # no lunch recorded
    approve(manager, ask(worker, "unpaid"))

    workday = session_body(worker, session)["workday"]

    assert workday["finished"] is False
    assert workday["finished_at"] is None
    assert workday["is_final_session"] is False
    assert (workday["lunch"], workday["recorded_lunch"]) == ("unpaid", None)
    assert workday["carries_lunch"] is True


def test_every_session_of_the_day_shows_the_pending_lunch_request(people, job):
    worker = people["worker"]
    first = work(worker, job, "08:00", "11:00")
    last = work(worker, job, "12:00", "16:00")
    assert session_body(worker, first)["lunch_correction_pending"] is False

    ask(worker, "unpaid")

    for session in (first, last):
        assert session_body(worker, session)["lunch_correction_pending"] is True


def test_the_status_shows_the_effective_lunch_of_a_finished_day(people, job, monkeypatch):
    worker, manager = people["worker"], people["manager"]
    finished(worker, job, "unpaid")
    approve(manager, ask(worker, "paid"))
    monkeypatch.setattr("apps.timekeeping.api.views.work_date_for", lambda _instant: DAY)

    body = api_for(worker).get(url("status")).json()

    assert body["finished_workday"]["lunch"] == "paid"
    assert body["finished_workday"]["work_date"] == "2026-11-24"
