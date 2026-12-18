# ruff: noqa: F811  (the `world` fixture is imported from the timekeeping tests)
"""Every reader of the effective Client Manager (ADR 012, Phase 4 revised), one test per row of
the readers table, the guard that keeps it in one place, and the K7 leak sweep."""

import ast
import csv
import io
import json
from datetime import datetime
from io import StringIO
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command
from django.urls import reverse
from rest_framework.test import APIClient

from apps.clients.models import Client, ClientManager
from apps.payroll.selectors.export import TIMELOG_COLUMNS, preview_csv, run_csv
from apps.payroll.selectors.runs import calculate_period, preview_period, run_summary
from apps.payroll.services import runs
from apps.timekeeping.models import WorkSession
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.tests.test_client_manager_clockin import (  # noqa: F401
    DAY,
    effective,
    punch,
    session_of,
    world,
)
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
PERIOD = period_for(DAY)
REASON = "The time was for the other manager."


@pytest.fixture(autouse=True)
def payroll_clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))


@pytest.fixture
def kim(world):
    return ClientManager.objects.create(client=world["acme"], name="Kim Second")


@pytest.fixture
def mixed(world, kim, make_employee, make_job, make_assignment):
    """Acme: Jane (worker, lead), Kim (manager), nobody (admin); Beta: Bob (a second client)."""
    beta = Client.objects.get(name="Beta Builders")
    beta_job = make_job(job_number="J-BETA", client=beta, lead_hand=world["people"]["lead"])
    for employee in world["people"].values():
        make_assignment(employee=employee, job=beta_job)
    acme = world["jobs"]["acme"]
    jane, bob = world["managers"]["jane"], world["managers"]["bob"]
    for who, job, cm, start, end in [
        ("worker", acme, jane, "08:00", "12:00"),
        ("lead", acme, jane, "08:00", "11:00"),
        ("manager", acme, kim, "08:00", "12:00"),
        ("admin", acme, None, "08:00", "10:00"),
        ("worker", beta_job, bob, "13:00", "15:00"),
    ]:
        employee = world["people"][who]
        punch(employee, job, hhmm=start, client_manager_id=cm.pk if cm else None)
        punch(employee, job, "clock_out", end)
    world["beta_job"] = beta_job
    return world


def groups(summary):
    return [
        (g["client_name"], g["job_number"], g["client_manager"] and g["client_manager"]["name"])
        for g in summary["jobs"]
    ]


EXPECTED_GROUPS = [
    ("Acme Construction", "J-ACME", "Jane Smith"),
    ("Acme Construction", "J-ACME", "Kim Second"),
    ("Acme Construction", "J-ACME", None),
    ("Beta Builders", "J-BETA", "Bob Other"),
]


# --- Row: calculate_period -> PlannedLine -> job_group --------------------------------------------


def test_calculate_period_gives_each_line_its_effective_manager_and_job_group(mixed):
    lines = calculate_period(PERIOD).lines

    by_employee = {(line.employee_name, line.job_number): line for line in lines}
    jane = mixed["managers"]["jane"].pk
    assert by_employee[("Wendy Worker", "J-ACME")].client_manager_id == jane
    assert by_employee[("Ada Admin", "J-ACME")].client_manager_id is None
    wendy = by_employee[("Wendy Worker", "J-ACME")]
    assert wendy.job_group == (wendy.job_id, jane)


# --- Rows: the job view (preview and stored run) and the run summary ------------------------------


def test_the_preview_job_view_groups_by_job_and_client_manager(mixed):
    summary = preview_period(PERIOD)

    assert groups(summary) == EXPECTED_GROUPS  # named first, then "No Client Manager"
    assert [g["client_uses_client_managers"] for g in summary["jobs"]] == [True, True, True, True]
    acme_jane = summary["jobs"][0]
    assert acme_jane["client_manager"] == {"id": mixed["managers"]["jane"].pk, "name": "Jane Smith"}
    assert [e["employee_name"] for e in acme_jane["employees"]] == ["Lee Lead", "Wendy Worker"]


def test_the_stored_run_job_view_and_totals_agree_with_the_preview(mixed):
    manager = mixed["people"]["manager"]
    before = preview_period(PERIOD)
    run = runs.create_draft(PERIOD, manager.user)

    summary = run_summary(run)

    assert groups(summary) == EXPECTED_GROUPS
    assert summary["jobs"] == before["jobs"]
    for key in ("elapsed_seconds", "payable_seconds", "hours_paid", "gross_pay"):
        assert sum(g[key] for g in summary["jobs"]) == summary["totals"][key]


def test_the_job_view_follows_a_correction_but_the_lines_do_not_change(mixed, kim):
    manager = mixed["people"]["manager"]
    run = runs.create_draft(PERIOD, manager.user)
    lines = list(run.lines.values_list("pk", "payable_seconds", "gross_pay"))
    admin_session = session_of(mixed["people"]["admin"])  # had none

    svc.direct_correction(
        actor=manager.user,
        session_id=admin_session.pk,
        kind="client_manager",
        requested_client_manager_id=kim.pk,
        reason=REASON,
    )

    assert ("Acme Construction", "J-ACME", None) not in groups(run_summary(run))
    assert list(run.lines.values_list("pk", "payable_seconds", "gross_pay")) == lines


# --- Row: the TIME LOG "Manager" column and the D3 sort -------------------------------------------


def timelog(run):
    return list(csv.reader(io.StringIO(run_csv(run, "timelog")[1])))


def test_the_time_log_manager_column_and_sort_order(mixed):
    manager = mixed["people"]["manager"]
    run = runs.create_draft(PERIOD, manager.user)

    rows = timelog(run)
    records = [dict(zip(TIMELOG_COLUMNS, r, strict=True)) for r in rows[1:]]

    assert [(r["Client"], r["Manager"], r["Job#"], r["Employee"]) for r in records] == [
        ("Acme Construction", "Jane Smith", "J-ACME", "Lee Lead"),
        ("Acme Construction", "Jane Smith", "J-ACME", "Wendy Worker"),
        ("Acme Construction", "Kim Second", "J-ACME", "Max Manager"),
        ("Acme Construction", "", "J-ACME", "Ada Admin"),  # no Manager: after the named ones
        ("Beta Builders", "Bob Other", "J-BETA", "Wendy Worker"),
    ]
    assert tuple(rows[0]) == TIMELOG_COLUMNS


def test_the_time_log_preview_has_the_same_manager_column(mixed):
    run = runs.create_draft(PERIOD, mixed["people"]["manager"].user)
    stored = [r[5] for r in timelog(run)[1:]]
    runs.cancel(run, mixed["people"]["manager"].user)  # frees the sessions for a preview

    previewed = [r[5] for r in csv.reader(io.StringIO(preview_csv(PERIOD, "timelog")))][1:]

    assert previewed == stored


def test_the_summary_and_detail_csvs_are_unchanged_by_the_manager(mixed):
    run = runs.create_draft(PERIOD, mixed["people"]["manager"].user)
    assert "Jane Smith" not in run_csv(run, "summary")[1]
    assert "Jane Smith" not in run_csv(run, "detail")[1]


# --- Row: readiness (information only) ------------------------------------------------------------


def readiness():
    out = StringIO()
    status = 0
    try:
        call_command("payroll_readiness", "--period-start", "2026-11-22", stdout=out)
    except SystemExit as exit_:
        status = exit_.code
    return out.getvalue(), status


def test_readiness_lists_sessions_with_no_client_manager_but_never_blocks(mixed):
    text, status = readiness()

    heading = "Sessions on Client Manager clients with no Client Manager (information only): 1"
    assert heading in text
    assert "  Acme Construction · J-ACME · Ada Admin · 2026-11-24" in text
    section = text.split(heading)[1].split("\nJob groups not signed off")[0]
    assert "Jane Smith" not in section
    assert text.rstrip().endswith("\nREADY")  # information only
    assert status == 0


def test_readiness_does_not_list_other_clients_or_rejected_sessions_and_a_fix_clears_it(
    mixed, kim, world
):
    plain = world["jobs"]["plain"]
    punch(world["people"]["worker"], plain, hhmm="16:00")  # a client that uses no managers
    punch(world["people"]["worker"], plain, "clock_out", "17:00")
    admin_session = session_of(world["people"]["admin"])
    svc.direct_correction(
        actor=world["people"]["manager"].user,
        session_id=admin_session.pk,
        kind="client_manager",
        requested_client_manager_id=kim.pk,
        reason=REASON,
    )

    text, _status = readiness()

    assert "with no Client Manager (information only): none" in text


# --- The guard: one place works it out ------------------------------------------------------------


APPS = Path(__file__).resolve().parents[2]  # backend/apps


def modules_using(names: set[str]) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in sorted(APPS.rglob("*.py")):
        relative = path.relative_to(APPS).as_posix()
        if "/tests/" in f"/{relative}" or "/migrations/" in f"/{relative}":
            continue
        used = set()
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                used.update(n for n in names if n in node.value)
            elif isinstance(node, ast.Attribute) and node.attr in names:
                used.add(node.attr)
            elif isinstance(node, ast.Name) and node.id in names:
                used.add(node.id)
            elif isinstance(node, ast.keyword) and node.arg in names:
                used.add(node.arg)
        if used:
            found[relative] = used
    return found


def test_only_the_selector_reads_a_clock_in_batchs_client_manager():
    """The effective Client Manager is worked out in ``selectors/attendance.py`` alone; the punch
    service writes the choice, and nobody else reads it off the batch."""
    assert modules_using({"batch_item__batch__client_manager_id"}) == {
        "timekeeping/selectors/attendance.py": {"batch_item__batch__client_manager_id"}
    }
    readers = modules_using({"client_manager_requested_id", "requested_client_manager_id"})
    assert set(readers) == {
        "timekeeping/api/serializers.py",  # the input field name
        "timekeeping/api/views.py",  # passes it on
        "timekeeping/models/attendance.py",  # the field itself
        "timekeeping/selectors/attendance.py",  # the expression
        "timekeeping/services/attendance.py",  # the raw id: write and replay (K1)
        "timekeeping/services/corrections.py",  # the correction's own request
    }


def test_payroll_and_the_jobs_app_never_read_the_batch_or_the_correction_choice():
    for relative in modules_using({"AttendanceBatch", "requested_client_manager"}):
        assert not relative.startswith(("payroll/", "jobs/", "clients/")), relative
    assert {"effective_client_manager_id"} <= modules_using({"effective_client_manager_id"})[
        "payroll/selectors/runs.py"
    ]


# --- K7: no email or phone outside the client endpoints -------------------------------------------


@pytest.mark.parametrize("who", ["worker", "lead", "manager", "admin"])
def test_no_contact_details_in_any_non_client_payload(mixed, kim, who):
    people = mixed["people"]
    manager, worker = people["manager"], people["worker"]
    ClientManager.objects.filter(pk=kim.pk).update(email="kim@secret.test", phone="555-0199")
    run = runs.create_draft(PERIOD, manager.user)
    session = WorkSession.objects.filter(
        assignment__employee=worker, assignment__job=mixed["jobs"]["acme"]
    ).get()
    correction = svc.request_correction(
        actor=worker.user,
        session_id=session.pk,
        kind="client_manager",
        requested_client_manager_id=kim.pk,
        reason=REASON,
    )
    client = APIClient()
    client.force_authenticate(people[who].user)
    urls = [
        reverse("v1:assignments:mine"),
        reverse("v1:jobs:list"),
        reverse("v1:jobs:detail", args=[mixed["jobs"]["acme"].pk]),
        reverse("v1:timekeeping:session-list"),
        reverse("v1:timekeeping:status"),
        reverse("v1:timekeeping:corrections"),
    ]
    if who in ("manager", "admin"):
        urls += [
            reverse("v1:staff_attendance:list"),
            reverse("v1:staff_attendance:detail", args=[session.pk]),
            reverse("v1:staff_attendance:corrections"),
            reverse("v1:staff_attendance:correction", args=[correction.pk]),
            reverse("v1:payroll:periods"),
            reverse("v1:payroll:run-detail", args=[run.pk]),
            f"{reverse('v1:payroll:preview')}?period_start={PERIOD.start}",
            *[
                f"{reverse('v1:payroll:run-export', args=[run.pk])}?kind={kind}"
                for kind in ("summary", "detail", "timelog")
            ],
        ]
    for target in urls:
        response = client.get(target)
        assert response.status_code == 200, (who, target, response.status_code)
        text = response.content.decode("utf-8-sig")
        for secret in (
            "jane@acme.test",
            "joe@acme.test",
            "bob@beta.test",
            "kim@secret.test",
            "555-0100",
            "555-0199",
        ):
            assert secret not in text, (who, target, secret)
        assert '"phone"' not in text, (who, target)


def test_the_client_endpoint_is_where_contact_details_live(mixed):
    client = APIClient()
    client.force_authenticate(mixed["people"]["manager"].user)
    text = client.get(reverse("v1:clients:detail", args=[mixed["acme"].pk])).content.decode()
    assert "jane@acme.test" in text  # clients.manage only: the control for the sweep above
    assert json.loads(text)["id"] == mixed["acme"].pk


# --- Query counts stay flat as employees grow (T2) ----------------------------------------------


def test_the_job_view_and_the_time_log_cost_the_same_queries_for_2_and_12_employees(
    world, kim, make_employee, make_assignment
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    manager = world["people"]["manager"]
    acme = world["jobs"]["acme"]
    jane = world["managers"]["jane"]

    def add(n):
        for i in range(n):
            employee = make_employee(role="worker", name=f"Counted {uuid_hex()}")
            make_assignment(employee=employee, job=acme)
            chosen = (jane, kim, None)[i % 3]
            punch(employee, acme, hhmm="08:00", client_manager_id=chosen.pk if chosen else None)
            punch(employee, acme, "clock_out", "12:00")
            if i % 4 == 0:  # some corrected ones
                svc.direct_correction(
                    actor=manager.user,
                    session_id=session_of(employee).pk,
                    kind="client_manager",
                    requested_client_manager_id=kim.pk if chosen != kim else jane.pk,
                    reason=REASON,
                )

    def counts():
        run = runs.create_draft(PERIOD, manager.user)
        results = {}
        for label, call in {
            "run_summary": lambda: run_summary(run),
            "timelog": lambda: run_csv(run, "timelog"),
            "detail": lambda: run_csv(run, "detail"),
        }.items():
            with CaptureQueriesContext(connection) as queries:
                call()
            results[label] = len(queries)
        runs.cancel(run, manager.user)
        for label, call in {
            "preview": lambda: preview_period(PERIOD),
            "preview_timelog": lambda: preview_csv(PERIOD, "timelog"),
        }.items():
            with CaptureQueriesContext(connection) as queries:
                call()
            results[label] = len(queries)
        return results

    add(2)
    few = counts()
    add(10)
    many = counts()

    assert many == few, (few, many)
    assert len(run_summary(runs.create_draft(PERIOD, manager.user))["employees"]) == 12


def uuid_hex() -> str:
    import uuid

    return uuid.uuid4().hex[:6]
