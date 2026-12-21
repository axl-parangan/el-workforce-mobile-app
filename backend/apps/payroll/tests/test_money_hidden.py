"""Managers see payroll hours, never money (ADR 005, ADR 011: ``payroll.view_pay``, Admins only).

Redaction is on the server: a money key is absent (not null, not "0.00") from every payroll payload
and from the Summary and Detail CSVs. Calculations, stored data and approval checks are unchanged.
"""

import csv
import io
import uuid
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.authorization import Capability, has_capability
from apps.accounts.models import Role
from apps.clients.models import Client
from apps.payroll.models import PayrollLine
from apps.payroll.redaction import strip_money, strip_money_columns
from apps.payroll.selectors.export import DETAIL_COLUMNS, SUMMARY_COLUMNS, TIMELOG_COLUMNS
from apps.payroll.services import runs
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
PERIOD = period_for(date(2026, 11, 24))  # 2026-11-22 to 2026-12-05
TUE = date(2026, 11, 24)
BOM = "\ufeff"

#: Every key that carries money in a payroll payload (listed here by hand, on purpose).
MONEY = {"hourly_rate", "hourly_rates", "gross_pay", "adjustment_amount", "final_amount"}
MONEY_CSV = {"hourly_rate", "gross", "adjustment", "final"}

#: Independent of the code under test: any key or column whose name contains one of these is
#: suspected of carrying money, so a new "total_gross" cannot slip past the helper and this test.
SUSPECT_WORDS = ("rate", "gross", "amount", "final", "adjust", "pay")
#: The hour keys that legitimately contain a suspect word. Each one is listed on purpose.
HOUR_ALLOWLIST = frozenset(
    {
        "hours_paid",  # payable hours as stored (4 decimals)
        "payable_seconds",
        "payable_hours",  # CSV column and event summary_totals
    }
)


def suspect_names(names) -> set[str]:
    return {
        name
        for name in names
        if name not in HOUR_ALLOWLIST and any(word in name.lower() for word in SUSPECT_WORDS)
    }


def url(name, **kwargs):
    return reverse(f"v1:payroll:{name}", kwargs=kwargs or None)


def at(day, hhmm):
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


def keys_in(value, found=None):
    """Every dict key at any depth."""
    found = set() if found is None else found
    if isinstance(value, dict):
        for key, item in value.items():
            found.add(key)
            keys_in(item, found)
    elif isinstance(value, list):
        for item in value:
            keys_in(item, found)
    return found


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))


@pytest.fixture
def manager(make_user):
    return make_user(role=Role.MANAGER)


@pytest.fixture
def admin(make_user):
    return make_user(role=Role.ADMIN)


def api_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def job(make_job):
    return make_job(job_number="J-A", client=Client.objects.create(name="Acme Construction"))


def work(employee, job, day, start, end, **finish):
    for action, hhmm, extra in (("clock_in", start, {}), ("clock_out", end, finish)):
        record_attendance(
            actor=employee.user,
            event=AttendanceEvent(
                event_id=uuid.uuid4(),
                action_type=action,
                job=job,
                captured_at=at(day, hhmm),
                **extra,
            ),
        )


@pytest.fixture
def crew(make_employee, make_assignment, job):
    employee = make_employee(role=Role.WORKER, hourly_rate=Decimal("25.00"), name="Wendy")
    make_assignment(employee=employee, job=job)
    work(
        employee, job, TUE, "08:00", "16:30", finish_workday=True, lunch="unpaid", travel_minutes=15
    )
    return employee


@pytest.fixture
def run(crew, manager):
    return runs.create_draft(PERIOD, manager)


def every_response(api, run):
    """Each payroll endpoint that returns JSON, for the draft ``run``."""
    start = {"period_start": "2026-11-22"}
    return {
        "periods": api.get(url("periods"), {"around": "2026-11-24"}).json(),
        "preview": api.get(url("preview"), start).json(),
        "runs": api.get(url("runs")).json(),
        "run-detail": api.get(url("run-detail", pk=run.pk)).json(),
        "signoffs": api.get(url("signoffs"), start).json(),
    }


# --- The capability ---


def test_only_admins_hold_payroll_view_pay(manager, admin, make_user):
    assert has_capability(admin, Capability.PAYROLL_VIEW_PAY)
    assert not has_capability(manager, Capability.PAYROLL_VIEW_PAY)
    assert not has_capability(make_user(role=Role.LEADHAND), Capability.PAYROLL_VIEW_PAY)
    assert Capability.PAYROLL_VIEW_PAY.value == "payroll.view_pay"


# --- JSON ---


def test_a_manager_sees_no_money_key_anywhere(manager, run):
    api = api_for(manager)
    run_id = run.pk
    responses = every_response(api, run)
    # A lifecycle's worth of payloads: approve, reopen (events), mark paid.
    for step, body in (("run-approve", None), ("run-reopen", {"reason": "Check"})):
        response = api.post(url(step, pk=run_id), body, format="json")
        assert response.status_code == 200, response.content
        responses[step] = response.json()
    api.post(url("run-approve", pk=run_id))
    responses["mark-paid"] = api.post(url("run-mark-paid", pk=run_id)).json()
    responses["runs-after"] = api.get(url("runs")).json()

    for name, body in responses.items():
        assert not suspect_names(keys_in(body)), name
    events = responses["mark-paid"]["events"]
    assert events[0]["action"] == "paid"
    assert events[0]["summary_totals"].keys() == {"line_count", "payable_hours"}


def test_a_manager_still_sees_every_hour_figure(manager, run):
    body = every_response(api_for(manager), run)
    employee = body["run-detail"]["employees"][0]
    assert employee["payable_seconds"] == 30600 - 1800 + 900
    assert employee["hours_paid"] == "8.2500"
    for key in ("elapsed_seconds", "lunch_deduction_seconds", "travel_seconds"):
        assert key in employee
    day = employee["days"][0]
    assert {"elapsed_seconds", "payable_seconds", "hours_paid", "warnings", "sessions"} <= set(day)
    assert "payable_seconds" in day["sessions"][0]
    group = body["run-detail"]["jobs"][0]
    assert group["hours_paid"] == "8.2500"
    assert group["employees"][0]["days"]
    assert body["run-detail"]["totals"]["hours_paid"] == "8.2500"
    listed = body["runs"]["results"][0]
    assert (listed["line_count"], listed["payable_seconds"]) == (1, 30600 - 1800 + 900)
    assert "excluded" in body["preview"]


def test_an_admin_sees_the_money_in_a_preview_and_a_manager_does_not(admin, manager, crew):
    params = {"period_start": "2026-11-22"}
    employee = api_for(admin).get(url("preview"), params).json()["employees"][0]
    assert (employee["final_amount"], employee["hourly_rates"]) == ("206.25", ["25.0000"])
    seen = api_for(manager).get(url("preview"), params).json()
    assert not suspect_names(keys_in(seen))
    assert seen["employees"][0]["hours_paid"] == "8.2500"


def test_an_admin_sees_all_the_money_unchanged(admin, run):
    body = every_response(api_for(admin), run)
    for name in ("run-detail",):
        employee = body[name]["employees"][0]
        assert employee["hourly_rates"] == ["25.0000"]
        assert employee["final_amount"] == "206.25"
        assert employee["gross_pay"] == "206.25"
        assert employee["adjustment_amount"] == "0.00"
        session = employee["days"][0]["sessions"][0]
        assert session["final_amount"] == "206.25"
        assert body[name]["totals"]["final_amount"] == "206.25"
        assert body[name]["jobs"][0]["final_amount"] == "206.25"
    assert MONEY - {"hourly_rate"} <= keys_in(body["run-detail"])
    assert body["runs"]["results"][0]["final_amount"] == "206.25"
    api = api_for(admin)
    api.post(url("run-approve", pk=run.pk))
    event = api.get(url("run-detail", pk=run.pk)).json()["events"][0]
    assert event["summary_totals"]["final_amount"] == "206.25"


def test_the_redaction_helper_removes_new_money_fields_by_name():
    payload = {"hours_paid": "1", "payable_seconds": 3, "x": [{"tax_amount": "1", "piece_pay": 2}]}
    assert strip_money(payload, show_pay=False) == {
        "hours_paid": "1",
        "payable_seconds": 3,
        "x": [{}],
    }
    assert strip_money(payload, show_pay=True) is payload


# --- The stale-draft refusal ---


def refuse_approval(api, run):
    response = api.post(url("run-approve", pk=run.pk))
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "payroll_run_stale"
    return error["details"]


def test_a_rate_change_alone_is_stale_for_everyone_but_names_no_session_to_a_manager(
    manager, admin, run, crew
):
    type(crew).objects.filter(pk=crew.pk).update(hourly_rate=Decimal("26.00"))
    session_id = run.lines.get().session_id

    as_admin = refuse_approval(api_for(admin), run)
    as_manager = refuse_approval(api_for(manager), run)

    assert as_admin["changed_session_ids"] == [session_id]
    assert as_manager == {
        "added_session_ids": [],
        "removed_session_ids": [],
        "changed_session_ids": [],
    }
    assert not suspect_names(keys_in(as_manager))
    run.refresh_from_db()
    assert run.status == "draft"  # F1 still compared the money and refused


def test_hour_differences_are_kept_for_a_manager(manager, run, crew, job):
    work(crew, job, date(2026, 11, 26), "08:00", "10:00")
    details = refuse_approval(api_for(manager), run)
    assert len(details["added_session_ids"]) == 1

    # An hours change on the stored line is named, whatever else changed with it.
    PayrollLine.objects.filter(payroll_run=run).update(hours_paid=Decimal("8.0000"))
    details = refuse_approval(api_for(manager), run)
    assert details["changed_session_ids"] == [run.lines.get().session_id]


# --- A Manager keeps every action ---


def test_a_manager_can_create_approve_reopen_and_mark_paid(manager, crew):
    api = api_for(manager)
    created = api.post(url("runs"), {"period_start": "2026-11-22"}, format="json")
    assert created.status_code == 201
    run_id = created.json()["id"]
    assert api.post(url("run-regenerate", pk=run_id)).status_code == 200
    assert api.post(url("run-approve", pk=run_id)).json()["status"] == "approved"
    assert (
        api.post(url("run-reopen", pk=run_id), {"reason": "Fix"}, format="json").status_code == 200
    )
    assert api.post(url("run-approve", pk=run_id)).status_code == 200
    assert api.post(url("run-mark-paid", pk=run_id)).json()["status"] == "paid"
    stored = PayrollLine.objects.get(payroll_run_id=run_id)
    assert stored.final_amount == Decimal("206.25")  # stored data is unchanged


# --- CSV ---


def parse(response):
    text = response.content.decode("utf-8")
    assert text.startswith(BOM)
    return list(csv.reader(io.StringIO(text[1:])))


def download(user, run, kind):
    return api_for(user).get(url("run-export", pk=run.pk), {"kind": kind})


def test_summary_and_detail_headers_drop_the_money_columns_for_a_manager(manager, admin, run):
    for kind, columns in (("summary", SUMMARY_COLUMNS), ("detail", DETAIL_COLUMNS)):
        as_admin = parse(download(admin, run, kind))
        as_manager = parse(download(manager, run, kind))

        assert as_admin[1] == list(columns)
        assert as_manager[1] == [c for c in columns if c not in MONEY_CSV]
        assert not suspect_names(as_manager[1])
        keep = [i for i, c in enumerate(columns) if c not in MONEY_CSV]
        assert as_manager[0] == as_admin[0]  # the "DRAFT" row
        assert as_manager[1:] == [[row[i] for i in keep] for row in as_admin[1:]]
        assert len(as_manager[2]) == len(columns) - 4


def test_a_manager_summary_keeps_the_hours(manager, run):
    rows = parse(download(manager, run, "summary"))
    row = dict(zip(rows[1], rows[2], strict=True))
    assert (row["payable_hours"], row["travel_hours"]) == ("8.2500", "0.2500")
    assert rows[-1][rows[1].index("employee_name")] == "ALL EMPLOYEES"


def test_the_time_log_is_the_same_for_everyone(manager, admin, run):
    as_manager = download(manager, run, "timelog")
    as_admin = download(admin, run, "timelog")
    assert as_manager.content == as_admin.content
    assert parse(as_manager)[0] == list(TIMELOG_COLUMNS)


def test_the_redacting_helper_removes_columns_not_blanks():
    rows = [["a", "gross", "b"], [1, 2, 3]]
    assert strip_money_columns(rows, rows[0], show_pay=False) == [["a", "b"], [1, 3]]
    assert strip_money_columns(rows, rows[0], show_pay=True) is rows


# --- Query counts ---


@pytest.mark.parametrize("name", ["run-detail", "runs", "preview"])
def test_a_manager_costs_the_same_queries_as_an_admin(manager, admin, run, name):
    def count(user):
        api = api_for(user)
        kwargs = {"pk": run.pk} if name == "run-detail" else {}
        params = {"period_start": "2026-11-22"} if name == "preview" else {}
        with CaptureQueriesContext(connection) as queries:
            assert api.get(url(name, **kwargs), params).status_code == 200
        return len(queries)

    assert count(manager) == count(admin)
