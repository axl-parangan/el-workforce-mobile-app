"""seed_demo: refusals, a full run, a second run, --reset, and the readiness it leaves."""

import uuid
from datetime import datetime
from io import StringIO
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.billing.models import Invoice, InvoiceKind, InvoiceStatus
from apps.clients.models import Client
from apps.jobs.models import Job, JobNote, JobNoteRevision
from apps.payroll.models import PayrollRun, PayrollRunStatus
from apps.payroll.selectors.runs import preview_period
from apps.payroll.selectors.signoffs import group_states
from apps.timekeeping.models import AttendanceCorrection, CorrectionStatus, WorkSession
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.workforce.models import Employee
from common.pay_periods import period_for
from common.timezones import work_date_for
from devtools import demo_seed

pytestmark = pytest.mark.django_db(transaction=True)

TORONTO = ZoneInfo("America/Toronto")


@pytest.fixture
def dev(settings):
    settings.DEBUG = True


def seed(*args):
    out = StringIO()
    call_command("seed_demo", "--yes-local", *args, stdout=out)
    return out.getvalue()


def periods():
    current = period_for(work_date_for(timezone.now()))
    return current.previous(), current


def readiness(period):
    out = StringIO()
    with pytest.raises(SystemExit) as exit_:  # NOT READY ends with status 1
        call_command("payroll_readiness", "--period-start", str(period.start), stdout=out)
    assert exit_.value.code == 1
    return out.getvalue()


def demo_counts():
    return (
        User.objects.filter(email__startswith="demo-").count(),
        Job.objects.filter(job_number__startswith="DEMO-").count(),
        Client.objects.filter(name__startswith="DEMO-").count(),
    )


@pytest.fixture
def real_data(make_employee, make_job, make_assignment):
    """Data that is not demo data, to prove --reset leaves it alone."""
    employee = make_employee(role=Role.WORKER, name="Real Person")
    job = make_job(job_number="R-100", client=Client.objects.create(name="Real Client"))
    make_assignment(employee=employee, job=job)
    record_attendance(
        actor=employee.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(),
            action_type="clock_in",
            job=job,
            captured_at=datetime(2026, 11, 24, 8, tzinfo=TORONTO),
        ),
    )
    return employee, job


# --- Refusals ---------------------------------------------------------------------------------


def test_it_refuses_outside_debug(settings):
    settings.DEBUG = False
    with pytest.raises(CommandError, match="DEBUG is off"):
        seed()
    assert demo_counts() == (0, 0, 0)


def test_it_refuses_without_yes_local(dev):
    with pytest.raises(CommandError, match="--yes-local was not passed"):
        call_command("seed_demo", stdout=StringIO())
    assert demo_counts() == (0, 0, 0)


def test_it_refuses_a_database_that_is_not_local(dev, monkeypatch):
    # Only the host the command reads is replaced; the test's own connection is untouched.
    monkeypatch.setattr(
        demo_seed, "connection", SimpleNamespace(settings_dict={"HOST": "prod-db.example.com"})
    )
    with pytest.raises(CommandError, match="not a local one"):
        seed()
    with pytest.raises(CommandError, match="not a local one"):
        seed("--reset")
    assert demo_counts() == (0, 0, 0)


def test_reset_is_refused_too_when_not_confirmed(dev):
    seed()
    with pytest.raises(CommandError, match="--yes-local"):
        call_command("seed_demo", "--reset", stdout=StringIO())
    assert demo_counts()[0] > 0


def test_it_refuses_to_sweep_up_real_attendance(dev, make_employee, make_job, make_assignment):
    ended, _ = periods()
    employee = make_employee(role=Role.WORKER, name="Real Person")
    job = make_job(job_number="R-1")
    make_assignment(employee=employee, job=job)
    record_attendance(
        actor=employee.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(),
            action_type="clock_in",
            job=job,
            captured_at=datetime.combine(ended.start, datetime.min.time(), tzinfo=TORONTO).replace(
                hour=8
            ),
        ),
    )
    with pytest.raises(CommandError, match="real attendance"):
        seed()
    assert demo_counts() == (0, 0, 0)


# --- A full run -------------------------------------------------------------------------------


def test_the_guide_lists_logins_and_every_scenario(dev):
    text = seed()
    for email in ("admin", "manager", "lead", "worker"):
        assert f"demo-{email}@example.com" in text
    assert "Demo-manager-2026" in text
    for scenario in (
        "unpaid lunch",
        "Two sessions on one day",
        "lunch is capped",
        "open session",
        "refused clock-out",
        "pending time correction",
        "pending lunch correction",
        "pending travel correction",
        "pending Client Manager correction",
        "approved correction",
        "prior-period",
        "travel over 3 h",
        "no hourly rate",
        "No Client Manager",
        "credited",
        "deactivated user",
        "client-pending job",
        "Job notes",
    ):
        assert scenario in text, scenario
    assert "SKIPPED" not in text


def test_the_data_is_demo_prefixed_and_built_through_the_services(dev):
    seed()
    assert set(User.objects.values_list("email", flat=True)) <= {
        e for e in User.objects.values_list("email", flat=True) if e.startswith("demo-")
    }
    assert set(Job.objects.values_list("job_number", flat=True)) == {
        f"DEMO-{n}" for n in ("X1", "X2", "Y1", "Y2", "Y3", "PENDING", "INTERNAL")
    }
    assert all(c.name.startswith("DEMO-") for c in Client.objects.all())
    uses = dict(Client.objects.values_list("name", "uses_client_managers"))
    assert uses == {"DEMO-Acme Construction": True, "DEMO-Beta Builders": False}
    assert Client.objects.get(uses_client_managers=True).client_managers.count() == 2
    assert Job.objects.get(job_number="DEMO-PENDING").client_id is None
    assert Job.objects.get(job_number="DEMO-PENDING").kind == "client"
    assert Job.objects.get(job_number="DEMO-INTERNAL").kind == "internal"


def test_every_role_can_sign_in_with_the_printed_password(dev, api_client):
    seed()
    from django.urls import reverse

    for slug, role in (
        ("admin", "admin"),
        ("manager", "manager"),
        ("lead", "leadhand"),
        ("worker", "worker"),
    ):
        password = f"Demo-{'lead' if slug == 'lead' else slug}-2026"
        response = api_client.post(
            reverse("v1:accounts:token-obtain"),
            {"email": f"demo-{slug}@example.com", "password": password},
            format="json",
        )
        assert response.status_code == 200, slug
        assert User.objects.get(email=f"demo-{slug}@example.com").role == role
    gone = api_client.post(
        reverse("v1:accounts:token-obtain"),
        {"email": "demo-gone@example.com", "password": "Demo-crew-2026"},
        format="json",
    )
    assert gone.status_code == 401  # deactivated
    assert not User.objects.get(email="demo-invited@example.com").has_usable_password()


def test_the_payroll_and_billing_scenarios_exist(dev):
    seed()
    ended, current = periods()
    run = PayrollRun.objects.get()
    assert (run.period_start, run.status) == (ended.start, PayrollRunStatus.APPROVED)
    # An approved run with a draft, an issued and a credited invoice with its credit note.
    kinds = sorted(Invoice.objects.values_list("kind", "status"))
    assert kinds == sorted(
        [
            (InvoiceKind.INVOICE, InvoiceStatus.DRAFT),
            (InvoiceKind.INVOICE, InvoiceStatus.ISSUED),
            (InvoiceKind.INVOICE, InvoiceStatus.CREDITED),
            (InvoiceKind.CREDIT_NOTE, InvoiceStatus.ISSUED),
        ]
    )
    # Sign-off: signed off (current), stale and missing, plus "No Client Manager" on a client that
    # uses them.
    states = {
        (g.group.job_number, g.group.client_manager_name): g.state
        for g in group_states(ended, run=run)
    }
    assert states[("DEMO-X1", "Jane Smith")] == "current"
    assert states[("DEMO-Y1", "")] == "current"
    assert states[("DEMO-Y2", "")] == "stale"
    assert states[("DEMO-Y3", "")] == "missing"
    assert states[("DEMO-X2", "")] == "missing"
    # Prior-period lines and the capped-lunch warning show in the next period's preview.
    preview = preview_period(current)
    prior = {
        e["employee_name"] for e in preview["employees"] for d in e["days"] if d["is_prior_period"]
    }
    assert prior == {"Gus Crew", "Hana Crew"}
    assert [w["warnings"] for w in preview["warnings"]] == [["lunch_not_fully_deducted"]]
    # The approved correction ("Corrected"), and one pending correction of each kind.
    approved = AttendanceCorrection.objects.filter(status=CorrectionStatus.APPROVED)
    assert sorted(approved.values_list("kind", flat=True)) == ["clock_out", "close_open_session"]
    pending = AttendanceCorrection.objects.filter(status=CorrectionStatus.PENDING)
    assert sorted(pending.values_list("kind", flat=True)) == [
        "client_manager",
        "clock_out",
        "clock_out",
        "lunch",
    ]


def test_the_demo_job_has_notes_including_an_edited_one_and_one_by_an_ex_assignee(dev):
    from apps.jobs.models import AssignmentStatus, JobAssignment, JobNote, JobNoteRevision

    seed()
    notes = list(JobNote.objects.filter(job__job_number="DEMO-X1").order_by("created_at", "id"))
    assert len(notes) == 3
    assert [bool(n.last_edited_at) for n in notes] == [False, True, False]
    assert notes[1].version == 2
    ex = notes[2].author
    assert not JobAssignment.objects.filter(
        employee__user=ex, job=notes[2].job, status=AssignmentStatus.ACTIVE
    ).exists()
    assert JobNoteRevision.objects.count() == 4  # three creations and one edit


def test_readiness_says_not_ready_for_the_expected_reasons(dev):
    seed()
    ended, current = periods()

    text = readiness(ended)
    assert "Employees with sessions but no hourly rate: 1" in text
    assert "  Eli NoRate" in text
    assert "Open sessions: none" in text  # the open session was closed after the run
    assert "unpaid lunch not fully deducted" in text
    assert "travel over 3 hours" in text
    assert "payable time over 14 hours" in text
    assert "a session over 16 hours" in text
    assert "changed since sign-off" in text
    assert "No Client Manager" in text
    assert text.rstrip().endswith("NOT READY")

    text = readiness(current)
    assert "Employees with sessions but no hourly rate: 1" in text
    assert "Open sessions: 1" in text
    assert "Mo Crew" in text
    assert "Pending corrections and days held back by a refused clock-out: 5" in text
    assert "refused clock-out not reviewed: Ned Crew" in text
    for kind in ("clock_out", "lunch", "client_manager"):
        assert f" · {kind}" in text
    assert text.rstrip().endswith("NOT READY")


# --- Twice, and --reset ------------------------------------------------------------------------


def test_running_it_twice_changes_nothing_and_does_not_fail(dev):
    seed()
    counts = (demo_counts(), WorkSession.objects.count(), Invoice.objects.count())
    text = seed()
    assert "already exists" in text
    assert (demo_counts(), WorkSession.objects.count(), Invoice.objects.count()) == counts


def test_reset_deletes_only_demo_data(dev, real_data):
    employee, job = real_data
    real_users = set(User.objects.exclude(email__startswith="demo-").values_list("pk", flat=True))
    seed()
    assert demo_counts()[0] > 5

    text = seed("--reset", "--no-seed")

    assert "Deleted demo data" in text
    assert demo_counts() == (0, 0, 0)
    assert PayrollRun.objects.count() == 0
    assert not JobNote.objects.exists()
    assert not JobNoteRevision.objects.exists()
    assert Invoice.objects.count() == 0
    assert not WorkSession.objects.exclude(assignment__employee=employee).exists()
    assert Employee.objects.filter(pk=employee.pk).exists()
    assert Job.objects.filter(pk=job.pk).exists()
    assert Client.objects.filter(name="Real Client").exists()
    assert WorkSession.objects.filter(assignment__employee=employee).count() == 1
    assert set(User.objects.values_list("pk", flat=True)) == real_users
    assert Employee.objects.count() == 1


def test_reset_then_seed_again_works_and_is_repeatable(dev):
    seed()
    first = demo_counts()
    seed("--reset")
    assert demo_counts() == first
    seed("--reset", "--no-seed")
    seed("--reset", "--no-seed")  # nothing to delete: still fine
    assert demo_counts() == (0, 0, 0)
    seed()
    assert demo_counts() == first
