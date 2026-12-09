"""Every reader of session times uses effective times (ADR 013, reader table #1-#10).

Each test applies an approved correction, then checks one reader. The last
test guards the design: only ``selectors.attendance`` turns punches into
session times.
"""

import csv
import io
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.payroll.selectors.export import DETAIL_COLUMNS, run_csv
from apps.payroll.selectors.workdays import workday
from apps.payroll.services import runs
from apps.timekeeping.models import WorkSession
from apps.timekeeping.selectors.attendance import crew_status, staff_session_list
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
DAY = date(2026, 11, 24)
REASON = "Corrected after checking the site log."


def at(hhmm, day=DAY):
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


def punch(employee, job, action, when, **extra):
    return record_attendance(
        actor=employee.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(), action_type=action, job=job, captured_at=when, **extra
        ),
    ).batch.items.get()


def work(employee, job, start, end=None, **finish):
    punch(employee, job, "clock_in", at(start))
    if end is not None:
        punch(employee, job, "clock_out", at(end), **finish)
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


@pytest.fixture(autouse=True)
def payroll_clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))


@pytest.fixture
def worker(make_employee):
    return make_employee(role=Role.WORKER, name="Wendy Worker")


@pytest.fixture
def manager(make_employee):
    return make_employee(role=Role.MANAGER, name="Max Manager")


@pytest.fixture
def lead(make_employee):
    return make_employee(role=Role.LEADHAND, name="Lee Lead")


@pytest.fixture
def job(make_job, make_assignment, worker, manager, lead):
    job = make_job(job_number="J-1", lead_hand=lead)
    for employee in (worker, manager, lead):
        make_assignment(employee=employee, job=job)
    return job


def correct(manager, session, kind, hhmm, day=DAY):
    return svc.direct_correction(
        actor=manager.user,
        session_id=session.pk,
        kind=kind,
        requested_time=at(hhmm, day),
        reason=REASON,
    )


def client_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


# 1. Session payloads, own and staff; duration; ordering --------------------------------


def test_1_session_payloads_show_effective_and_original_times(worker, manager, job):
    session = work(worker, job, "08:00", "12:00")
    correct(manager, session, "clock_in", "07:00")
    correct(manager, session, "clock_out", "12:30")

    own = client_for(worker.user).get(reverse("v1:timekeeping:session-detail", args=[session.pk]))
    staff = client_for(manager.user).get(reverse("v1:staff_attendance:detail", args=[session.pk]))

    for body in (own.json(), staff.json()):
        assert body["effective_clock_in_at"] == "2026-11-24T07:00:00-05:00"
        assert body["effective_clock_out_at"] == "2026-11-24T12:30:00-05:00"
        assert body["duration_seconds"] == 5.5 * 3600
        assert body["corrected"] is True
        assert [c["kind"] for c in body["corrections"]] == ["clock_out", "clock_in"]


def test_1_staff_lists_order_by_effective_clock_in(worker, manager, job):
    early = work(worker, job, "08:00", "09:00")
    late = work(worker, job, "10:00", "11:00")
    correct(manager, late, "clock_in", "09:30")
    correct(manager, early, "clock_in", "07:00")
    ordered = [s.pk for s in staff_session_list(manager.user, employee_id=worker.pk)]
    assert ordered == [late.pk, early.pk]  # newest effective clock-in first


# 2. Crew status ---------------------------------------------------------------------


def test_2_crew_status_shows_the_effective_clock_in(worker, manager, job):
    session = work(worker, job, "08:00")
    correct(manager, session, "clock_in", "07:15")
    (member,) = [m for m in crew_status(job) if m["employee"] == worker]
    assert member["open_session"].clock_in_at == at("07:15")
    body = client_for(manager.user).get(reverse("v1:timekeeping:crew-status", args=[job.pk]))
    (row,) = [m for m in body.json()["crew"] if m["employee"]["id"] == worker.pk]
    assert row["open_session"]["clock_in_at"] == "2026-11-24T07:15:00-05:00"


# 3. Open-session checks ---------------------------------------------------------------


def test_3_clock_out_is_checked_against_the_effective_clock_in(worker, manager, job):
    session = work(worker, job, "08:00")
    correct(manager, session, "clock_in", "10:00")

    refused = punch(worker, job, "clock_out", at("09:00"))

    assert refused.result_code == "clock_out_before_clock_in"
    assert "10:00" in refused.result_message


def test_3_already_clocked_in_names_the_effective_time(worker, manager, job):
    session = work(worker, job, "08:00")
    correct(manager, session, "clock_in", "07:45")
    refused = punch(worker, job, "clock_in", at("09:00"))
    assert refused.result_code == "already_clocked_in"
    assert "07:45" in refused.result_message


# 4. Overlap checks on new punches -------------------------------------------------------


def test_4_new_punches_overlap_effective_times(worker, manager, job):
    session = work(worker, job, "08:00", "12:00")
    correct(manager, session, "clock_out", "14:00")

    inside = punch(worker, job, "clock_in", at("13:00"))
    assert inside.result_code == "overlaps_existing_session"
    after = punch(worker, job, "clock_in", at("14:00"))  # touching the end is fine
    assert after.result_code == "clocked_in"


# 5. Workday selector and evaluate_workday ---------------------------------------------------


def test_5_workday_hours_use_effective_times(worker, manager, job):
    session = work(worker, job, "08:00", "16:30", finish_workday=True, lunch="unpaid")
    correct(manager, session, "clock_out", "17:30")
    hours = workday(worker, DAY).hours
    assert (hours.elapsed_seconds, hours.payable_seconds) == (9.5 * 3600, 9 * 3600)


# 6. Payroll line calculation -----------------------------------------------------------


def test_6_payroll_lines_use_effective_times(worker, manager, job):
    first = work(worker, job, "07:00", "11:00")
    work(worker, job, "11:00", "11:20", finish_workday=True, lunch="unpaid")
    correct(manager, first, "clock_in", "06:00")

    lines = {
        line.session_id: line
        for line in runs.create_draft(period_for(DAY), manager.user).lines.all()
    }
    assert lines[first.pk].elapsed_seconds == 5 * 3600
    assert lines[first.pk].lunch_deduction_seconds == 600  # the spill, from effective times


# 7. CSV export -------------------------------------------------------------------------------


def test_7_csv_detail_has_effective_times_and_the_corrected_column(worker, manager, job):
    session = work(worker, job, "08:00", "12:00")
    other = work(worker, job, "13:00", "14:00")
    correct(manager, session, "clock_out", "12:45")
    run = runs.create_draft(period_for(DAY), manager.user)

    _name, text = run_csv(run, "detail")

    rows = list(csv.reader(io.StringIO(text)))[2:]
    by_out = {dict(zip(DETAIL_COLUMNS, r, strict=True))["clock_out"]: r for r in rows}
    corrected = dict(zip(DETAIL_COLUMNS, by_out["2026-11-24T12:45:00-05:00"], strict=True))
    plain = dict(zip(DETAIL_COLUMNS, by_out["2026-11-24T14:00:00-05:00"], strict=True))
    assert (corrected["corrected"], corrected["elapsed_hours"]) == ("true", "4.7500")
    assert plain["corrected"] == "false"
    assert other.pk


# 8. Workday finish time -------------------------------------------------------------------


def test_8_the_workday_finish_follows_the_corrected_final_clock_out(worker, manager, job):
    session = work(worker, job, "08:00", "17:00", finish_workday=True, lunch="paid")
    correct(manager, session, "clock_out", "15:00")

    blocked = punch(worker, job, "clock_in", at("15:30"))
    staff = client_for(manager.user).get(reverse("v1:staff_attendance:detail", args=[session.pk]))

    assert blocked.result_code == "workday_finished"
    assert "15:00" in blocked.result_message
    assert staff.json()["workday"]["finished_at"] == "2026-11-24T15:00:00-05:00"


def test_8_the_status_payload_reports_the_effective_finish(worker, manager, job, monkeypatch):
    from apps.timekeeping.api import views

    session = work(worker, job, "08:00", "17:00", finish_workday=True, lunch="unpaid")
    correct(manager, session, "clock_out", "16:00")
    monkeypatch.setattr(views.timezone, "now", lambda: at("18:00"))

    body = client_for(worker.user).get(reverse("v1:timekeeping:status")).json()

    assert body["finished_workday"]["finished_at"] == "2026-11-24T16:00:00-05:00"


# 9. Work date ----------------------------------------------------------------------------------


def test_9_work_dates_never_change(worker, manager, job):
    session = work(worker, job, "00:30", "08:00")
    correct(manager, session, "clock_in", "00:05")
    session.refresh_from_db()
    assert session.work_date == DAY
    with pytest.raises(svc.CorrectionError) as error:
        correct(manager, session, "clock_in", "23:55", day=DAY - timedelta(days=1))
    assert error.value.code == "correction_changes_work_date"


# 10. The punch objects stay the original record ------------------------------------------------


def test_10_punch_objects_keep_the_original_times(worker, manager, job):
    session = work(worker, job, "08:00", "12:00")
    correct(manager, session, "clock_out", "12:30")
    body = (
        client_for(worker.user)
        .get(reverse("v1:timekeeping:session-detail", args=[session.pk]))
        .json()
    )
    assert body["clock_out"]["at"] == "2026-11-24T12:00:00-05:00"  # as recorded
    assert body["effective_clock_out_at"] == "2026-11-24T12:30:00-05:00"


# Guard ------------------------------------------------------------------------------------------

PUNCH_AS_SESSION_TIME = re.compile(
    r"_punch_time\(|batch_item__batch__captured_at|final_item__batch__captured_at"
    r"|final_item\.batch\.captured_at"
)


def test_only_the_annotation_module_turns_punches_into_session_times():
    backend = Path(settings.BASE_DIR)
    allowed = {"apps/timekeeping/selectors/attendance.py"}
    offenders = []
    for path in sorted((backend / "apps").rglob("*.py")):
        relative = path.relative_to(backend).as_posix()
        if "/tests/" in relative or "/migrations/" in relative or relative in allowed:
            continue
        if PUNCH_AS_SESSION_TIME.search(path.read_text()):
            offenders.append(relative)
    assert offenders == []
    assert PUNCH_AS_SESSION_TIME.search((backend / next(iter(allowed))).read_text())
