# ruff: noqa: PT018
"""Credit notes and reissue (ADR 015, I7): the mirror, every refusal, numbering, what crediting
releases, the API and query counts."""

import uuid
from datetime import date

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.billing.models import (
    DocumentSequence,
    Invoice,
    InvoiceLine,
    InvoiceLockedError,
    InvoiceSessionClaim,
)
from apps.billing.selectors.invoices import invoice_csv
from apps.billing.services import credit as credit_mod
from apps.billing.services import drafts
from apps.billing.services import issue as issue_mod
from apps.billing.tests.helpers import (
    PERIOD,
    REASON,
    approve_run,
    sign,
    work,
)
from apps.clients.models import Client
from apps.jobs.models import Job
from apps.payroll.services import runs
from apps.timekeeping.services import corrections as svc
from apps.workflows.job_client import change_job_client
from common.exceptions import ApplicationError
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db


def code_of(call):
    with pytest.raises(ApplicationError) as caught:
        call()
    return caught.value


def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def url(name, *args):
    return reverse(f"v1:invoicing:{name}", args=args)


@pytest.fixture
def issued(ready, admin_user):
    return issue_mod.issue(ready["jane_draft"], admin_user)


# --- The credit note ----------------------------------------------------------------------------


def test_crediting_creates_a_numbered_negative_mirror_and_releases_the_claims(
    ready, issued, admin_user
):
    original_lines = list(InvoiceLine.objects.filter(invoice=issued).order_by("session_id"))

    note = credit_mod.credit(issued, "  Wrong Client Manager.  ", admin_user)

    assert (note.kind, note.status, note.number) == ("credit_note", "issued", "CRN-2026-0001")
    assert (note.credits_id, note.credit_reason) == (issued.pk, "Wrong Client Manager.")
    assert (note.client_id, note.client_manager_id, note.period_start) == (
        issued.client_id,
        issued.client_manager_id,
        issued.period_start,
    )
    assert (note.client_name, note.client_manager_name) == ("Acme Construction", "Jane Smith")
    assert (note.issued_by, note.payroll_run_id) == (admin_user, issued.payroll_run_id)
    mirror = list(InvoiceLine.objects.filter(invoice=note).order_by("session_id"))
    assert len(mirror) == len(original_lines) == 4
    for original, line in zip(original_lines, mirror, strict=True):
        assert (line.session_id, line.job_id, line.signoff_id, line.corrected) == (
            original.session_id,
            original.job_id,
            original.signoff_id,
            original.corrected,
        )
        assert (line.work_date, line.job_number, line.employee_name, line.start, line.finish) == (
            original.work_date,
            original.job_number,
            original.employee_name,
            original.start,
            original.finish,
        )
        assert (
            line.elapsed_seconds,
            line.lunch_deduction_seconds,
            line.travel_seconds,
            line.payable_seconds,
        ) == (
            -original.elapsed_seconds,
            -original.lunch_deduction_seconds,
            -original.travel_seconds,
            -original.payable_seconds,
        )
    assert note.totals["payable_seconds"] == -issued.totals["payable_seconds"]
    assert note.totals["session_count"] == 4
    issued.refresh_from_db()
    assert issued.status == "credited"
    assert not InvoiceSessionClaim.objects.exists()
    assert Invoice.objects.filter(credits=issued).count() == 1


def test_a_credit_note_csv_has_negative_hours_and_its_own_number(ready, issued, admin_user):
    note = credit_mod.credit(issued, "Wrong Client Manager.", admin_user)

    filename, text = invoice_csv(note)

    assert filename == "CRN-2026-0001_acme-construction_jane-smith_2026-11-22.csv"
    header, *rows = [line.split(",") for line in text.strip().splitlines()]
    col = {name: i for i, name in enumerate(header)}
    assert len(rows) == 4
    ann = next(r for r in rows if r[col["Employee"]] == "Ann One")
    assert (ann[col["Work Hours"]], ann[col["Total Hours"]], ann[col["Travel"]]) == (
        "-4.00",
        "-4.00",
        "0.00",
    )


# --- Refusals -----------------------------------------------------------------------------------


def test_a_blank_reason_is_refused_before_anything_is_locked_or_written(ready, issued, admin_user):
    error = code_of(lambda: credit_mod.credit(issued, "   ", admin_user))

    assert (error.code, error.status_code) == ("validation_error", 400)
    assert error.details == {"reason": ["A reason is required."]}
    issued.refresh_from_db()
    assert issued.status == "issued" and InvoiceSessionClaim.objects.count() == 4
    assert not DocumentSequence.objects.filter(series="CRN").exists()


def test_only_an_issued_invoice_can_be_credited(ready, issued, admin_user):
    for target in (ready["kim_draft"],):  # a draft
        error = code_of(lambda t=target: credit_mod.credit(t, REASON, admin_user))
        assert (error.code, error.status_code) == ("invoice_not_issued", 409)
    note = credit_mod.credit(issued, REASON, admin_user)
    again = code_of(lambda: credit_mod.credit(note, REASON, admin_user))  # a credit note
    assert (again.code, again.status_code) == ("invoice_not_issued", 409)


def test_a_second_credit_is_refused(ready, issued, admin_user):
    credit_mod.credit(issued, REASON, admin_user)

    error = code_of(lambda: credit_mod.credit(issued, REASON, admin_user))

    assert (error.code, error.status_code) == ("invoice_already_credited", 409)
    assert Invoice.objects.filter(kind="credit_note").count() == 1
    assert DocumentSequence.objects.get(series="CRN", year=2026).last_number == 1


@pytest.mark.parametrize("run_state", ["approved", "paid", "reopened"])
def test_a_credit_is_allowed_whatever_the_payroll_runs_status(ready, issued, admin_user, run_state):
    if run_state == "paid":
        runs.mark_paid(ready["run"], admin_user)
    elif run_state == "reopened":
        runs.reopen(ready["run"], admin_user, "Fixing a Client Manager.")

    note = credit_mod.credit(issued, REASON, admin_user)

    assert note.status == "issued"


def test_a_credit_note_is_immutable_and_can_never_be_credited(ready, issued, admin_user):
    note = credit_mod.credit(issued, REASON, admin_user)

    note.status = "credited"
    with pytest.raises(InvoiceLockedError):
        note.save()
    note.refresh_from_db()
    note.credit_reason = "Edited."
    with pytest.raises(InvoiceLockedError):
        note.save()
    with pytest.raises(InvoiceLockedError):
        note.delete()
    line = InvoiceLine.objects.filter(invoice=note).first()
    with pytest.raises(InvoiceLockedError):
        line.delete()
    with pytest.raises(InvoiceLockedError):
        InvoiceLine.objects.filter(invoice=note).update(job_number="J-X")


# --- Numbering ----------------------------------------------------------------------------------


def test_inv_and_crn_numbers_are_independent_and_gapless(ready, issued, admin_user):
    first_credit = credit_mod.credit(issued, REASON, admin_user)
    kim = issue_mod.issue(ready["kim_draft"], admin_user)
    second_credit = credit_mod.credit(kim, REASON, admin_user)

    assert (issued.number, kim.number) == ("INV-2026-0001", "INV-2026-0002")
    assert (first_credit.number, second_credit.number) == ("CRN-2026-0001", "CRN-2026-0002")


def test_a_failure_after_the_credit_number_is_taken_rolls_back_with_no_gap(
    ready, issued, admin_user, monkeypatch
):
    def boom(rows):
        raise RuntimeError("forced failure after the number")

    monkeypatch.setattr(credit_mod, "seconds_totals", boom)
    with pytest.raises(RuntimeError):
        credit_mod.credit(issued, REASON, admin_user)
    monkeypatch.undo()

    issued.refresh_from_db()
    assert issued.status == "issued"
    assert InvoiceSessionClaim.objects.count() == 4
    assert not Invoice.objects.filter(kind="credit_note").exists()
    assert not DocumentSequence.objects.filter(series="CRN").exists()
    assert credit_mod.credit(issued, REASON, admin_user).number == "CRN-2026-0001"


# --- Crediting releases the locks ---------------------------------------------------------------


def test_after_a_credit_a_client_manager_correction_and_a_job_client_change_are_allowed(
    ready, issued, admin_user, manager_user
):
    refused = code_of(
        lambda: svc.direct_correction(
            actor=manager_user,
            session_id=ready["e1"].pk,
            kind="client_manager",
            requested_client_manager_id=ready["kim"].pk,
            reason=REASON,
        )
    )
    assert refused.code == "correction_invoice_locked"
    beta = Client.objects.get(name="Beta Builders")
    blocked = code_of(
        lambda: change_job_client(
            actor=admin_user,
            job_id=ready["a2"].pk,
            kind="client",
            client_id=beta.pk,
            reason="Wrong client.",
        )
    )
    assert blocked.code == "job_has_issued_invoice"

    credit_mod.credit(issued, REASON, admin_user)

    moved = svc.direct_correction(
        actor=manager_user,
        session_id=ready["e1"].pk,
        kind="client_manager",
        requested_client_manager_id=ready["kim"].pk,
        reason=REASON,
    )
    assert moved.status == "approved"
    result = change_job_client(
        actor=admin_user,
        job_id=ready["a2"].pk,
        kind="client",
        client_id=beta.pk,
        reason="Wrong client.",
    )
    assert result.change is not None
    assert Job.objects.get(pk=ready["a2"].pk).client_id == beta.pk


# --- Reissue ------------------------------------------------------------------------------------


def test_reissue_credits_then_builds_a_new_draft_for_the_same_key(ready, issued, admin_user):
    result = credit_mod.reissue(issued, REASON, admin_user)

    assert result.refusal is None
    assert result.credit_note.number == "CRN-2026-0001"
    draft = result.draft
    assert (draft.status, draft.number, draft.kind) == ("draft", None, "invoice")
    assert (draft.client_id, draft.client_manager_id, draft.period_start) == (
        issued.client_id,
        issued.client_manager_id,
        issued.period_start,
    )
    assert draft.pk != issued.pk
    assert InvoiceLine.objects.filter(invoice=draft).count() == 4
    issued.refresh_from_db()
    assert issued.status == "credited"


def test_when_the_new_draft_is_refused_the_credit_still_stands_and_says_why(
    shop, admin_user, manager_user
):
    from apps.timekeeping.services.review import review_session

    sign(shop["a1"], shop["kim"], admin_user)
    approve_run(admin_user, manager_user)
    kim = issue_mod.issue(
        drafts.build_draft(shop["acme"], shop["kim"], PERIOD, admin_user).invoice, admin_user
    )
    # Kim's only session is rejected after the run is reopened: nothing is left to bill.
    run = runs.PayrollRun.objects.get(period_start=PERIOD.start)
    runs.reopen(run, admin_user, "Fixing a session.")
    review_session(
        session_id=shop["sessions"]["e5"].pk,
        reviewer=manager_user,
        decision="rejected",
        reason="Not worked.",
    )

    result = credit_mod.reissue(kim, REASON, admin_user)

    assert result.draft is None
    assert result.refusal.code == "invoice_nothing_to_bill"
    assert result.credit_note.number == "CRN-2026-0001"
    kim.refresh_from_db()
    assert kim.status == "credited"
    assert not Invoice.objects.filter(kind="invoice", status="draft").exists()


# --- API ----------------------------------------------------------------------------------------


def test_crediting_through_the_api_is_admin_only_and_shows_the_links(
    ready, issued, admin_user, manager_user
):
    assert (
        api(manager_user).post(url("invoice-credit", issued.pk), {"reason": REASON}).status_code
        == 403
    )
    for who in ("worker", "lead"):
        employee = ready["world"]["people"][who].user
        assert (
            api(employee).post(url("invoice-credit", issued.pk), {"reason": REASON}).status_code
            == 403
        )
    blank = api(admin_user).post(url("invoice-credit", issued.pk), {"reason": " "}, format="json")
    assert (blank.status_code, blank.json()["error"]["code"]) == (400, "validation_error")
    draft_credit = api(admin_user).post(
        url("invoice-credit", ready["kim_draft"].pk), {"reason": REASON}, format="json"
    )
    assert (draft_credit.status_code, draft_credit.json()["error"]["code"]) == (
        409,
        "invoice_not_issued",
    )

    response = api(admin_user).post(
        url("invoice-credit", issued.pk), {"reason": REASON}, format="json"
    )

    assert response.status_code == 201
    data = response.json()
    note, original = data["credit_note"], data["credited"]
    assert (note["kind"], note["number"], note["credits"]["number"]) == (
        "credit_note",
        "CRN-2026-0001",
        "INV-2026-0001",
    )
    assert note["credit_reason"] == REASON and note["total"]["total_hours"] == "-12.00"
    assert (original["status"], original["credited_by"]["number"]) == ("credited", "CRN-2026-0001")
    assert original["credited_by"]["reason"] == REASON
    assert data["draft"] is None and data["refusal"] is None
    again = api(admin_user).post(
        url("invoice-credit", issued.pk), {"reason": REASON}, format="json"
    )
    assert (again.status_code, again.json()["error"]["code"]) == (409, "invoice_already_credited")


def test_the_list_filters_by_kind_and_status_and_shows_the_credit_links(ready, issued, admin_user):
    credit_mod.credit(issued, REASON, admin_user)
    client = api(admin_user)

    notes = client.get(url("invoices"), {"kind": "credit_note"}).json()["results"]
    credited = client.get(url("invoices"), {"status": "credited"}).json()["results"]

    assert [(n["number"], n["credits"]["number"]) for n in notes] == [
        ("CRN-2026-0001", "INV-2026-0001")
    ]
    assert [(c["number"], c["credited_by"]["number"]) for c in credited] == [
        ("INV-2026-0001", "CRN-2026-0001")
    ]
    assert client.get(url("invoices"), {"kind": "weird"}).status_code == 400


def test_the_period_view_shows_the_new_draft_or_none_for_a_credited_manager(
    ready, issued, admin_user
):
    from apps.billing.selectors.period import period_billing

    credit_mod.credit(issued, REASON, admin_user)
    row = period_billing(PERIOD)["rows"][0]
    assert (row["client_manager"]["name"], row["invoice_state"], row["invoice"]) == (
        "Jane Smith",
        "none",
        None,
    )
    draft = drafts.build_draft(ready["acme"], ready["jane"], PERIOD, admin_user).invoice
    row = period_billing(PERIOD)["rows"][0]
    assert (row["invoice_state"], row["invoice"]["id"]) == ("draft", draft.pk)


# --- Query count --------------------------------------------------------------------------------


def test_credit_costs_the_same_queries_from_2_to_12_employees_and_1_to_6_jobs(
    shop, admin_user, manager_user, make_employee, make_assignment, make_job
):
    jane, acme = shop["jane"], shop["acme"]
    earlier = date(2026, 11, 10)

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
        approve_run(admin_user, manager_user, period=period)
        built = drafts.build_draft(acme, jane, period, admin_user).invoice
        return issue_mod.issue(built, admin_user)

    small = scenario(period_for(earlier), earlier, 2, 1)
    large = scenario(PERIOD, date(2026, 11, 24), 12, 6)
    with CaptureQueriesContext(connection) as few:
        credit_mod.credit(small, REASON, admin_user)
    with CaptureQueriesContext(connection) as many:
        credit_mod.credit(large, REASON, admin_user)

    assert len(many) == len(few), (len(few), len(many))
    assert Invoice.objects.filter(status="credited").count() == 2
