# ruff: noqa: PT018
"""Does an issued invoice still match the current hours? One test per reason (ADR 015), computed
live and shown in the detail, the list and the period view; never on a credited invoice."""

import uuid
from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.billing.selectors.differs import differs_for
from apps.billing.selectors.period import period_billing
from apps.billing.services import credit as credit_mod
from apps.billing.services import drafts
from apps.billing.services import issue as issue_mod
from apps.billing.tests.helpers import PERIOD, REASON, approve_run, at, sign, work
from apps.jobs.models import Job
from apps.payroll.models import JobPeriodSignOff
from apps.payroll.services import runs
from apps.payroll.services import signoffs as so
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.services.review import review_session
from apps.workflows.job_client import change_job_client
from common.exceptions import ApplicationError
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db


def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def url(name, *args):
    return reverse(f"v1:invoicing:{name}", args=args)


@pytest.fixture
def invoiced(shop, admin_user, manager_user, make_employee, make_assignment, make_job):
    """Jane's invoice (a1, a2, a3) issued on an approved run; plus a4, a job with no client yet."""
    acme, jane = shop["acme"], shop["jane"]
    a3 = make_job(job_number="J-ACME3", client=acme)
    a4 = make_job(job_number="J-PENDING")  # no client yet
    fi = make_employee(role=Role.WORKER, name="Fi Six")
    gus = make_employee(role=Role.WORKER, name="Gus Seven")
    make_assignment(employee=fi, job=a3)
    make_assignment(employee=gus, job=a4)
    sessions = {
        **shop["sessions"],
        "fi": work(fi, a3, "13:00", "14:00", cm=jane),
        "gus": work(gus, a4, "13:00", "15:00"),
    }
    for job in (shop["a1"], shop["a2"], a3):
        sign(job, jane, admin_user)
    run = approve_run(admin_user, manager_user)
    draft = drafts.build_draft(acme, jane, PERIOD, admin_user).invoice
    invoice = issue_mod.issue(draft, admin_user)
    return {**shop, "a3": a3, "a4": a4, "sessions": sessions, "run": run, "invoice": invoice}


def reasons_of(invoice):
    return differs_for([type(invoice).objects.get(pk=invoice.pk)])[invoice.pk]


def reopen(invoiced, admin_user):
    runs.reopen(invoiced["run"], admin_user, "Fixing something.")


def test_a_fresh_invoice_matches_the_current_hours(invoiced):
    assert reasons_of(invoiced["invoice"]) == []


def test_payroll_reopened(invoiced, admin_user):
    reopen(invoiced, admin_user)

    assert reasons_of(invoiced["invoice"]) == ["payroll_reopened"]


def test_hours_changed_after_a_reopen_and_a_time_correction(invoiced, admin_user, manager_user):
    reopen(invoiced, admin_user)
    svc.direct_correction(
        actor=manager_user,
        session_id=invoiced["sessions"]["e2"].pk,
        kind="clock_out",
        requested_time=at(date(2026, 11, 24), "12:00"),
        reason=REASON,
    )

    assert set(reasons_of(invoiced["invoice"])) == {"payroll_reopened", "hours_changed"}


def test_signoff_replaced_after_a_re_sign(invoiced, admin_user, manager_user):
    reopen(invoiced, admin_user)
    svc.direct_correction(
        actor=manager_user,
        session_id=invoiced["sessions"]["e2"].pk,
        kind="clock_out",
        requested_time=at(date(2026, 11, 24), "12:00"),
        reason=REASON,
    )
    sign(invoiced["a1"], invoiced["jane"], admin_user)

    assert set(reasons_of(invoiced["invoice"])) == {"payroll_reopened", "signoff_replaced"}


def test_signoff_revoked_after_a_manual_revoke(invoiced, admin_user):
    reopen(invoiced, admin_user)
    so.revoke(
        JobPeriodSignOff.objects.get(job=invoiced["a2"], status="active"), admin_user, "Wrong."
    )

    assert set(reasons_of(invoiced["invoice"])) == {"payroll_reopened", "signoff_revoked"}


def test_group_removed_when_a_jobs_only_session_is_rejected_after_a_reopen(
    invoiced, admin_user, manager_user
):
    reopen(invoiced, admin_user)
    review_session(
        session_id=invoiced["sessions"]["fi"].pk,
        reviewer=manager_user,
        decision="rejected",
        reason="Not worked.",
    )

    assert set(reasons_of(invoiced["invoice"])) == {"payroll_reopened", "group_removed"}


def test_group_added_when_a_job_moves_into_the_client_after_issue(
    invoiced, admin_user, manager_user
):
    reopen(invoiced, admin_user)
    change_job_client(
        actor=admin_user,
        job_id=invoiced["a4"].pk,
        kind="client",
        client_id=invoiced["acme"].pk,
        reason="It belongs to Acme.",
    )
    svc.direct_correction(
        actor=manager_user,
        session_id=invoiced["sessions"]["gus"].pk,
        kind="client_manager",
        requested_client_manager_id=invoiced["jane"].pk,
        reason=REASON,
    )

    assert Job.objects.get(pk=invoiced["a4"].pk).client_id == invoiced["acme"].pk
    assert set(reasons_of(invoiced["invoice"])) == {"payroll_reopened", "group_added"}


def test_a_job_moving_into_the_client_while_the_run_is_approved_cannot_add_a_group(
    invoiced, admin_user, manager_user
):
    """``group_added`` without a payroll reopen is unreachable, and this shows why.

    The job client workflow *allows* the move on an approved run (the job has no lines on the
    invoice). But the moved job's sessions have no Client Manager, so they sit in the client's
    "no Client Manager" group, which is not Jane's. Putting a session into Jane's group would take a
    Client Manager correction, and the invoice lock (target manager already invoiced for this
    period) refuses it. So the invoice keeps matching the current hours until the run is reopened.
    """
    result = change_job_client(
        actor=admin_user,
        job_id=invoiced["a4"].pk,
        kind="client",
        client_id=invoiced["acme"].pk,
        reason="It belongs to Acme.",
    )
    assert result.change is not None  # the workflow allows it: the run is still approved
    assert Job.objects.get(pk=invoiced["a4"].pk).client_id == invoiced["acme"].pk
    assert reasons_of(invoiced["invoice"]) == []  # it joined the null-manager group, not Jane's

    with pytest.raises(ApplicationError) as refused:
        svc.direct_correction(
            actor=manager_user,
            session_id=invoiced["sessions"]["gus"].pk,
            kind="client_manager",
            requested_client_manager_id=invoiced["jane"].pk,
            reason=REASON,
        )

    assert refused.value.code == "correction_invoice_locked"
    assert refused.value.details["reason"] == "target_manager_invoiced"
    assert reasons_of(invoiced["invoice"]) == []
    assert runs.PayrollRun.objects.get(pk=invoiced["run"].pk).status == "approved"


def test_none_of_it_shows_on_a_credited_invoice(invoiced, admin_user):
    reopen(invoiced, admin_user)
    assert reasons_of(invoiced["invoice"]) == ["payroll_reopened"]

    credit_mod.credit(invoiced["invoice"], REASON, admin_user)

    assert reasons_of(invoiced["invoice"]) == []
    data = api(admin_user).get(url("invoice-detail", invoiced["invoice"].pk)).json()
    assert (data["status"], data["differs"], data["differs_reasons"]) == ("credited", False, [])


def test_drafts_and_credit_notes_never_differ(invoiced, admin_user):
    note = credit_mod.credit(invoiced["invoice"], REASON, admin_user)
    draft = drafts.build_draft(invoiced["acme"], invoiced["jane"], PERIOD, admin_user).invoice
    reopen(invoiced, admin_user)

    assert reasons_of(note) == [] and reasons_of(draft) == []


def test_the_detail_the_list_and_the_period_view_all_show_it(invoiced, admin_user, manager_user):
    client = api(manager_user)
    before = client.get(url("invoice-detail", invoiced["invoice"].pk)).json()
    assert (before["differs"], before["differs_reasons"]) == (False, [])
    reopen(invoiced, admin_user)

    detail = client.get(url("invoice-detail", invoiced["invoice"].pk)).json()
    listed = client.get(url("invoices"), {"status": "issued"}).json()["results"][0]
    row = client.get(url("period", PERIOD.start)).json()["rows"][0]

    for shown in (detail, listed, row["invoice"]):
        assert shown["differs"] is True
        assert shown["differs_reasons"] == ["payroll_reopened"]
    assert row["invoice_state"] == "issued"
    assert period_billing(PERIOD)["rows"][0]["invoice"]["differs_reasons"] == ["payroll_reopened"]


# --- Query counts -------------------------------------------------------------------------------


def test_the_flag_costs_the_same_queries_in_the_list_and_the_period_view_from_2_to_12_employees(
    shop, admin_user, manager_user, make_employee, make_assignment, make_job
):
    jane, acme = shop["jane"], shop["acme"]
    earlier = date(2026, 11, 10)
    previous = period_for(earlier)

    def scenario(period, day, employee_count, job_count):
        jobs = [shop["a1"]] + [
            make_job(job_number=f"J-{day:%m%d}-{i}", client=acme) for i in range(job_count - 1)
        ]
        for n in range(employee_count):
            employee = make_employee(role=Role.WORKER, name=f"Counted {uuid.uuid4().hex[:6]}")
            for job in jobs:
                make_assignment(employee=employee, job=job)
            work(employee, jobs[n % job_count], "13:00", "15:00", cm=jane, day=day)
        for job in jobs + ([shop["a2"]] if period == PERIOD else []):
            sign(job, jane, admin_user, period=period)
        run = approve_run(admin_user, manager_user, period=period)
        built = drafts.build_draft(acme, jane, period, admin_user).invoice
        issue_mod.issue(built, admin_user)
        runs.reopen(run, admin_user, "Counting.")  # so the flag has something to report

    scenario(previous, earlier, 2, 1)
    scenario(PERIOD, date(2026, 11, 24), 12, 6)
    client = api(admin_user)

    def counts(period):
        out = {}
        for label, call in {
            "list": lambda: client.get(url("invoices"), {"period_start": period.start}),
            "period": lambda: client.get(url("period", period.start)),
        }.items():
            with CaptureQueriesContext(connection) as queries:
                response = call()
            assert response.status_code == 200
            out[label] = len(queries)
        return out

    assert counts(PERIOD) == counts(previous)
    flagged = client.get(url("invoices"), {"period_start": PERIOD.start}).json()["results"]
    assert flagged[0]["differs_reasons"] == ["payroll_reopened"]
