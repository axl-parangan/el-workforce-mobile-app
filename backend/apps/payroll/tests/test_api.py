"""Payroll API (CP-3b): permissions, every endpoint and error code, the review guard,
payroll_status on staff sessions, query counts, and one end-to-end flow."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.clients.models import Client
from apps.payroll.models import PayrollLine, PayrollRun
from apps.payroll.services import runs
from apps.timekeeping.models import WorkSession
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.services.review import SessionInLockedPayrollError, review_session
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
PERIOD = period_for(date(2026, 11, 24))  # 2026-11-22 to 2026-12-05 (ended on 2026-12-09)
TUE = date(2026, 11, 24)


def url(name, **kwargs):
    return reverse(f"v1:payroll:{name}", kwargs=kwargs or None)


def staff_url(name, **kwargs):
    return reverse(f"v1:staff_attendance:{name}", kwargs=kwargs or None)


def tk_url(name):
    return reverse(f"v1:timekeeping:{name}")


def at(day, hhmm):
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """The payroll clock (approval timing and "today"): ``clock(datetime)``."""
    current = {"value": datetime(2026, 12, 9, 12, tzinfo=TORONTO)}
    monkeypatch.setattr(runs, "now", lambda: current["value"])

    def _set(value):
        current["value"] = value

    return _set


@pytest.fixture
def client_for():
    def _client_for(user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    return _client_for


@pytest.fixture
def users(make_user, make_employee):
    return {
        "worker": make_employee(role=Role.WORKER).user,
        "leadhand": make_employee(role=Role.LEADHAND).user,
        "manager": make_user(role=Role.MANAGER),
        "admin": make_user(role=Role.ADMIN),
    }


@pytest.fixture
def manager_api(client_for, users):
    return client_for(users["manager"])


@pytest.fixture
def admin_api(client_for, users):
    return client_for(users["admin"])


@pytest.fixture
def job(make_job):
    return make_job(job_number="J-A", client=Client.objects.create(name="Acme Construction"))


@pytest.fixture
def hire(make_employee, make_assignment, job):
    def _hire(rate="25.00", **fields):
        employee = make_employee(role=Role.WORKER, hourly_rate=Decimal(rate), **fields)
        make_assignment(employee=employee, job=job)
        return employee

    return _hire


def work(employee, job, day, start, end=None, *, lunch=None, travel=None):
    def punch(action, when, **finish):
        record_attendance(
            actor=employee.user,
            event=AttendanceEvent(
                event_id=uuid.uuid4(), action_type=action, job=job, captured_at=when, **finish
            ),
        )

    punch("clock_in", at(day, start))
    if end is not None:
        punch(
            "clock_out",
            at(day, end),
            finish_workday=lunch is not None,
            lunch=lunch,
            travel_minutes=travel,
        )
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


@pytest.fixture
def worked(hire, job):
    employee = hire()
    session = work(employee, job, TUE, "08:00", "16:30", lunch="unpaid", travel=15)
    return {"employee": employee, "session": session}


def code(response):
    return response.json()["error"]["code"]


# --- Permissions ---


def endpoints(run_id):
    return [
        ("get", url("periods"), None),
        ("get", f"{url('preview')}?period_start={PERIOD.start}", None),
        ("get", url("runs"), None),
        ("post", url("runs"), {"period_start": str(PERIOD.start)}),
        ("get", url("run-detail", pk=run_id), None),
        ("post", url("run-regenerate", pk=run_id), {}),
        ("post", url("run-approve", pk=run_id), {}),
        ("post", url("run-mark-paid", pk=run_id), {}),
        ("post", url("run-cancel", pk=run_id), {}),
        ("post", url("run-reopen", pk=run_id), {"reason": "x"}),
        ("get", f"{url('run-export', pk=run_id)}?kind=detail", None),
    ]


@pytest.mark.parametrize("role", ["worker", "leadhand"])
def test_employees_and_crew_leaders_are_refused_everywhere(client_for, users, worked, role):
    run = runs.create_draft(PERIOD, users["manager"])
    api = client_for(users[role])
    for method, path, body in endpoints(run.pk):
        response = getattr(api, method)(path, body, format="json")
        assert response.status_code == 403, (method, path)
        assert code(response) == "permission_denied"
    run.refresh_from_db()
    assert run.status == "draft"
    assert PayrollRun.objects.count() == 1


def test_anonymous_requests_are_refused(worked):
    for method, path, body in endpoints(1):
        assert getattr(APIClient(), method)(path, body, format="json").status_code == 401


@pytest.mark.parametrize("role", ["manager", "admin"])
def test_managers_and_admins_use_every_endpoint(client_for, users, worked, role):
    api = client_for(users[role])

    assert api.get(url("periods")).status_code == 200
    assert api.get(url("preview"), {"period_start": PERIOD.start}).status_code == 200
    created = api.post(url("runs"), {"period_start": str(PERIOD.start)}, format="json")
    assert created.status_code == 201
    run_id = created.json()["id"]
    assert api.get(url("runs")).json()["count"] == 1
    assert api.get(url("run-detail", pk=run_id)).status_code == 200
    assert api.post(url("run-regenerate", pk=run_id)).status_code == 200
    assert api.post(url("run-approve", pk=run_id)).json()["status"] == "approved"
    assert api.post(url("run-mark-paid", pk=run_id)).json()["status"] == "paid"
    assert api.get(url("run-export", pk=run_id), {"kind": "detail"}).status_code == 200
    second = api.post(url("runs"), {"period_start": str(PERIOD.next().start)}, format="json")
    second_id = second.json()["id"]
    assert api.post(url("run-approve", pk=second_id)).status_code == 409  # not ended
    assert api.post(url("run-cancel", pk=second_id)).json()["status"] == "cancelled"


def test_auth_me_lists_payroll_manage_only_for_managers_and_admins(client_for, users):
    for role, expected in [
        ("worker", False),
        ("leadhand", False),
        ("manager", True),
        ("admin", True),
    ]:
        caps = client_for(users[role]).get(reverse("v1:accounts:me")).json()["capabilities"]
        assert ("payroll.manage" in caps) is expected, role


def test_options_requests_do_not_fail(manager_api):
    for path in (url("periods"), url("preview"), url("runs"), url("run-detail", pk=1)):
        assert manager_api.options(path).status_code == 200, path


# --- Periods ---


def test_periods_around_today_with_run_status(manager_api, users, worked, clock):
    run = runs.create_draft(PERIOD, users["manager"])
    cancelled = runs.create_draft(PERIOD.next(), users["manager"])
    runs.cancel(cancelled, users["manager"])

    body = manager_api.get(url("periods")).json()

    assert body["today"] == "2026-12-09"
    starts = [p["period_start"] for p in body["results"]]
    assert starts == [
        "2026-10-25",
        "2026-11-08",
        "2026-11-22",
        "2026-12-06",
        "2026-12-20",
        "2027-01-03",
    ]
    by_start = {p["period_start"]: p for p in body["results"]}
    assert by_start["2026-11-22"] == {
        "period_start": "2026-11-22",
        "period_end": "2026-12-05",
        "is_current": False,
        "has_ended": True,
        "available": True,
        "run": {"id": run.pk, "status": "draft"},
    }
    current = by_start["2026-12-06"]
    assert (current["is_current"], current["has_ended"], current["run"]) == (True, False, None)


def test_periods_around_a_given_date_and_bad_input(manager_api):
    body = manager_api.get(url("periods"), {"around": "2026-03-10"}).json()
    assert [p["period_start"] for p in body["results"]][3] == "2026-03-01"
    response = manager_api.get(url("periods"), {"around": "tomorrow"})
    assert (response.status_code, code(response)) == (400, "validation_error")


# --- Preview ---


def test_preview_returns_the_summary_and_stores_nothing(admin_api, worked):
    body = admin_api.get(url("preview"), {"period_start": "2026-11-22"}).json()

    assert not PayrollRun.objects.exists()
    assert not PayrollLine.objects.exists()
    (employee,) = body["employees"]
    assert employee["payable_seconds"] == 30600 - 1800 + 900
    assert employee["hours_paid"] == "8.2500"
    assert employee["final_amount"] == "206.25"
    assert employee["hourly_rates"] == ["25.0000"]
    assert employee["jobs"][0]["client_name"] == "Acme Construction"
    assert body["excluded"] == []
    assert body["warnings"] == []
    assert body["totals"]["final_amount"] == "206.25"


@pytest.mark.parametrize("value", ["2026-11-23", "2026-12-05", "2026-11-29"])
def test_a_period_start_off_the_schedule_is_a_400(manager_api, value):
    for response in (
        manager_api.get(url("preview"), {"period_start": value}),
        manager_api.post(url("runs"), {"period_start": value}, format="json"),
    ):
        assert response.status_code == 400
        assert code(response) == "validation_error"
        assert "period_start" in response.json()["error"]["details"]
    assert not PayrollRun.objects.exists()


@pytest.mark.parametrize("params", [{}, {"period_start": "bogus"}])
def test_a_missing_or_malformed_period_start_is_a_400(manager_api, params):
    assert manager_api.get(url("preview"), params).status_code == 400
    assert manager_api.post(url("runs"), params, format="json").status_code == 400


# --- Runs ---


def test_create_returns_the_detail(admin_api, users, worked):
    response = admin_api.post(url("runs"), {"period_start": "2026-11-22"}, format="json")

    assert response.status_code == 201
    body = response.json()
    assert (body["status"], body["period_start"], body["period_end"]) == (
        "draft",
        "2026-11-22",
        "2026-12-05",
    )
    assert body["created_by"]["id"] == users["admin"].pk
    assert body["approved_by"] is None
    assert body["approvable_from"] == "2026-12-06T00:00:00-05:00"
    assert body["employees"][0]["final_amount"] == "206.25"
    assert body["excluded"] == []
    assert "run_id" not in body


def test_a_second_run_for_the_period_is_a_409(manager_api, worked):
    first = manager_api.post(url("runs"), {"period_start": "2026-11-22"}, format="json").json()
    response = manager_api.post(url("runs"), {"period_start": "2026-11-22"}, format="json")

    assert (response.status_code, code(response)) == (409, "payroll_run_exists")
    assert response.json()["error"]["details"] == {"run_id": first["id"], "status": "draft"}


def test_list_has_totals_and_pagination(admin_api, users, worked):
    runs.create_draft(PERIOD, users["manager"])
    runs.create_draft(PERIOD.next(), users["manager"])

    body = admin_api.get(url("runs"), {"page_size": 1}).json()

    assert body["count"] == 2
    assert body["next"] is not None
    (newest,) = body["results"]
    assert (newest["period_start"], newest["line_count"], newest["final_amount"]) == (
        "2026-12-06",
        0,
        "0.00",
    )
    older = admin_api.get(url("runs"), {"page": 2, "page_size": 1}).json()["results"][0]
    assert (older["line_count"], older["payable_seconds"], older["final_amount"]) == (
        1,
        29700,
        "206.25",
    )


def test_unknown_runs_are_404(manager_api):
    for name in ("run-detail", "run-regenerate", "run-approve", "run-mark-paid", "run-cancel"):
        method = manager_api.get if name == "run-detail" else manager_api.post
        response = method(url(name, pk=999_999))
        assert (response.status_code, code(response)) == (404, "not_found"), name


def test_detail_leaves_exclusions_out_once_approved(manager_api, users, worked, hire, job):
    work(hire(), job, TUE, "08:00")  # open: held back
    run = runs.create_draft(PERIOD, users["manager"])
    assert len(manager_api.get(url("run-detail", pk=run.pk)).json()["excluded"]) == 1

    manager_api.post(url("run-approve", pk=run.pk))

    assert "excluded" not in manager_api.get(url("run-detail", pk=run.pk)).json()


@pytest.mark.parametrize(
    ("setup", "action", "expected"),
    [
        ("draft", "run-mark-paid", "payroll_run_not_approved"),
        ("approved", "run-approve", "payroll_run_not_draft"),
        ("approved", "run-regenerate", "payroll_run_not_draft"),
        ("approved", "run-cancel", "payroll_run_not_draft"),
        ("paid", "run-mark-paid", "payroll_run_not_approved"),
        ("cancelled", "run-approve", "payroll_run_not_draft"),
        ("current", "run-approve", "payroll_period_not_ended"),
        ("stale", "run-approve", "payroll_run_stale"),
    ],
)
def test_every_conflict_code(manager_api, users, worked, setup, action, expected):
    manager = users["manager"]
    period = period_for(date(2026, 12, 9)) if setup == "current" else PERIOD
    run = runs.create_draft(period, manager)
    if setup in ("approved", "paid"):
        runs.approve(run, manager)
    if setup == "paid":
        runs.mark_paid(run, manager)
    if setup == "cancelled":
        runs.cancel(run, manager)
    if setup == "stale":
        type(worked["employee"]).objects.filter(pk=worked["employee"].pk).update(
            hourly_rate=Decimal("30.00")
        )

    response = manager_api.post(url(action, pk=run.pk))

    assert (response.status_code, code(response)) == (409, expected)


def test_detail_query_count_does_not_grow_with_employees(manager_api, users, hire, job):
    def staff_and_run(count, day, period):
        for _ in range(count):
            work(hire(), job, day, "08:00", "16:00", lunch="unpaid", travel=10)
        return runs.create_draft(period, users["manager"])

    small = staff_and_run(2, TUE, PERIOD)
    large = staff_and_run(8, date(2026, 12, 8), PERIOD.next())

    with CaptureQueriesContext(connection) as few:
        manager_api.get(url("run-detail", pk=small.pk))
    with CaptureQueriesContext(connection) as many:
        manager_api.get(url("run-detail", pk=large.pk))

    assert len(many) == len(few)
    assert len(many) <= 12


# --- Review guard ---


@pytest.fixture
def reviewer(make_user):
    return make_user(role=Role.MANAGER)


@pytest.mark.parametrize("status", ["approved", "paid"])
def test_a_session_in_an_approved_or_paid_run_cannot_be_reviewed(
    client_for, users, reviewer, worked, status
):
    run = runs.create_draft(PERIOD, users["manager"])
    runs.approve(run, users["manager"])
    if status == "paid":
        runs.mark_paid(run, users["manager"])
    session = worked["session"]

    with pytest.raises(SessionInLockedPayrollError) as error:
        review_session(session_id=session.pk, reviewer=reviewer, decision="rejected", reason="x")
    assert error.value.details == {"payroll_run_id": run.pk, "payroll_run_status": status}

    response = client_for(reviewer).post(
        staff_url("review", pk=session.pk), {"decision": "rejected", "reason": "x"}, format="json"
    )
    assert (response.status_code, code(response)) == (409, "session_in_locked_payroll")
    session.refresh_from_db()
    assert session.review_status == "not_required"
    assert not session.reviews.exists()


def test_sessions_that_are_unpaid_or_in_a_draft_can_be_reviewed(
    client_for, users, reviewer, worked
):
    api = client_for(reviewer)
    path = staff_url("review", pk=worked["session"].pk)
    body = {"decision": "approved", "reason": "Checked."}

    assert api.post(path, body, format="json").status_code == 201  # unpaid
    runs.create_draft(PERIOD, users["manager"])
    assert api.post(path, body, format="json").status_code == 201  # in a draft


# --- payroll_status on staff sessions ---


def status_of(api, session):
    return api.get(staff_url("detail", pk=session.pk)).json()["payroll_status"]


def test_payroll_status_in_each_state(manager_api, users, worked):
    session, manager = worked["session"], users["manager"]
    assert status_of(manager_api, session) == "unpaid"

    run = runs.create_draft(PERIOD, manager)
    assert status_of(manager_api, session) == "draft"

    runs.cancel(run, manager)
    assert status_of(manager_api, session) == "unpaid"

    run = runs.create_draft(PERIOD, manager)
    runs.approve(run, manager)
    assert status_of(manager_api, session) == "approved"

    runs.mark_paid(run, manager)
    listed = manager_api.get(staff_url("list")).json()["results"][0]
    assert listed["payroll_status"] == "paid"
    assert not {"hours_paid", "gross_pay", "final_amount", "hourly_rate"} & set(listed)


def test_employees_own_sessions_do_not_carry_payroll_status(client_for, users, worked):
    own = client_for(worked["employee"].user).get(tk_url("session-list")).json()["results"][0]
    assert "payroll_status" not in own


# --- End to end ---


def test_end_to_end_through_the_api(client_for, users, reviewer, hire, job, clock):
    worker = hire("25.00", name="Wendy Worker")
    worker_api = client_for(worker.user)
    manager_api = client_for(users["admin"])  # money is checked here; see test_payroll_money_hidden
    reviewer_api = client_for(reviewer)
    day = date(2026, 12, 8)  # in the current period, 2026-12-06 to 12-19

    def punch(action, hhmm, **extra):
        body = {
            "event_id": str(uuid.uuid4()),
            "job_id": job.pk,
            "captured_at": at(day, hhmm).isoformat(),
            "location": None,
            **extra,
        }
        response = worker_api.post(tk_url(action), body, format="json")
        assert response.status_code == 201, response.json()
        return response.json()["results"][0]["session_id"]

    # Clock in and out through the timekeeping API: two sessions, travel, unpaid lunch.
    first = punch("clock-in", "07:00")
    punch("clock-out", "11:00", travel_minutes=15)
    second = punch("clock-in", "12:00")
    punch("clock-out", "16:30", travel_minutes=30, finish_workday={"lunch": "unpaid"})

    # Preview: (4 h + 15 min) + (4.5 h - 30 min lunch + 30 min) = 8.75 h x 25.00.
    preview = manager_api.get(url("preview"), {"period_start": "2026-12-06"}).json()
    assert preview["totals"]["payable_seconds"] == 14400 + 900 + 16200
    assert preview["totals"]["final_amount"] == "218.75"

    # Create the draft.
    created = manager_api.post(url("runs"), {"period_start": "2026-12-06"}, format="json")
    assert created.status_code == 201
    run_id = created.json()["id"]

    # Approving before the period is over is refused.
    clock(datetime(2026, 12, 15, 9, tzinfo=TORONTO))
    early = manager_api.post(url("run-approve", pk=run_id))
    assert (early.status_code, code(early)) == (409, "payroll_period_not_ended")
    assert early.json()["error"]["details"]["approvable_from"] == "2026-12-20T00:00:00-05:00"

    # Time passes the period's end; a reviewer rejects the first session (draft: allowed).
    clock(datetime(2026, 12, 20, 0, 0, tzinfo=TORONTO))
    rejected = reviewer_api.post(
        staff_url("review", pk=first),
        {"decision": "rejected", "reason": "Was at the yard."},
        format="json",
    )
    assert rejected.status_code == 201

    # The draft is now stale.
    stale = manager_api.post(url("run-approve", pk=run_id))
    assert (stale.status_code, code(stale)) == (409, "payroll_run_stale")
    assert stale.json()["error"]["details"]["removed_session_ids"] == [first]

    # Regenerate, approve, mark paid.
    regenerated = manager_api.post(url("run-regenerate", pk=run_id)).json()
    assert regenerated["totals"]["final_amount"] == "112.50"  # 4.5 h x 25.00
    approved = manager_api.post(url("run-approve", pk=run_id))
    assert (approved.status_code, approved.json()["status"]) == (200, "approved")
    assert approved.json()["approved_by"]["id"] == users["admin"].pk
    paid = manager_api.post(url("run-mark-paid", pk=run_id)).json()
    assert paid["status"] == "paid"
    assert "excluded" not in paid

    # A paid session can no longer be reviewed; the rejected one shows as unpaid.
    late = reviewer_api.post(
        staff_url("review", pk=second), {"decision": "rejected", "reason": "x"}, format="json"
    )
    assert (late.status_code, code(late)) == (409, "session_in_locked_payroll")
    assert status_of(manager_api, WorkSession.objects.get(pk=second)) == "paid"
    assert status_of(manager_api, WorkSession.objects.get(pk=first)) == "unpaid"
