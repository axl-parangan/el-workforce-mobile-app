# ruff: noqa: PT018
"""Issuing an invoice and numbering it (ADR 015): every refusal, the claims, gapless numbers
(including rollback, the Toronto year and concurrent issues) and the API."""

import threading
import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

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
    InvoiceSource,
)
from apps.billing.selectors.invoices import invoice_csv
from apps.billing.services import drafts, numbering
from apps.billing.services import issue as issue_mod
from apps.billing.tests.helpers import (
    PERIOD,
    approve_run,
    move_session,
    sign,
    work,
)
from apps.payroll.services import runs
from apps.workforce.models import Employee
from common.exceptions import ApplicationError
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")


@pytest.fixture
def ready(shop, admin_user, manager_user):
    """Jane's two groups and Kim's one signed off, the run approved, both drafts built."""
    for job, cm in ((shop["a1"], "jane"), (shop["a2"], "jane"), (shop["a1"], "kim")):
        sign(job, shop[cm], admin_user)
    run = approve_run(admin_user, manager_user)
    return {
        **shop,
        "run": run,
        "jane_draft": drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user).invoice,
        "kim_draft": drafts.build_draft(shop["acme"], shop["kim"], PERIOD, admin_user).invoice,
    }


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


# --- The happy path -----------------------------------------------------------------------------


def test_issuing_numbers_claims_and_freezes_the_invoice(ready, admin_user):
    draft = ready["jane_draft"]
    lines = list(InvoiceLine.objects.filter(invoice=draft))

    issued = issue_mod.issue(draft, admin_user)

    issued.refresh_from_db()
    assert issued.status == "issued"
    assert issued.number == "INV-2026-0001"
    assert (issued.issued_by, issued.payroll_run_id) == (admin_user, ready["run"].pk)
    assert issued.issued_at is not None
    assert issued.totals["session_count"] == 4
    assert issued.totals["payable_seconds"] == (4 + 3 + 2 + 3) * 3600
    claims = InvoiceSessionClaim.objects.filter(invoice=issued)
    assert set(claims.values_list("session_id", flat=True)) == {x.session_id for x in lines}
    assert claims.count() == len(lines) == 4
    assert InvoiceLine.objects.filter(invoice=issued).count() == 4
    assert InvoiceSource.objects.filter(invoice=issued).count() == 2
    filename, text = invoice_csv(issued)
    assert filename == "INV-2026-0001_acme-construction_jane-smith_2026-11-22.csv"
    assert text.count("\n") == 5  # header and four lines
    assert DocumentSequence.objects.get(series="INV", year=2026).last_number == 1


def test_a_paid_run_issues_too(ready, admin_user):
    runs.mark_paid(ready["run"], admin_user)
    assert issue_mod.issue(ready["jane_draft"], admin_user).status == "issued"


# --- Refusals -----------------------------------------------------------------------------------


def nothing_changed(invoice):
    invoice.refresh_from_db()
    assert (invoice.status, invoice.number) == ("draft", None)
    assert not InvoiceSessionClaim.objects.exists()
    assert not DocumentSequence.objects.exists()  # no number was consumed


def test_only_a_draft_can_be_issued(ready, admin_user):
    issue_mod.issue(ready["jane_draft"], admin_user)

    error = code_of(lambda: issue_mod.issue(ready["jane_draft"], admin_user))

    assert (error.code, error.status_code) == ("invoice_not_draft", 409)
    assert Invoice.objects.filter(status="issued").count() == 1


def test_the_payroll_run_must_be_approved_or_paid(shop, admin_user, manager_user):
    for job, cm in ((shop["a1"], "jane"), (shop["a2"], "jane")):
        sign(job, shop[cm], admin_user)
    invoice = drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user).invoice

    none = code_of(lambda: issue_mod.issue(invoice, admin_user))
    assert (none.code, none.status_code, none.details) == (
        "invoice_payroll_not_approved",
        409,
        {"run_status": None},
    )
    runs.create_draft(PERIOD, manager_user)
    drafted = code_of(lambda: issue_mod.issue(invoice, admin_user))
    assert drafted.details == {"run_status": "draft"}
    nothing_changed(invoice)


def test_an_unsigned_group_blocks_issue(shop, admin_user, manager_user):
    sign(shop["a1"], shop["jane"], admin_user)  # a2 stays unsigned
    approve_run(admin_user, manager_user)
    invoice = drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user).invoice

    error = code_of(lambda: issue_mod.issue(invoice, admin_user))

    assert (error.code, error.status_code) == ("invoice_blocked", 409)
    assert [(b["code"], b["job_number"]) for b in error.details["blockers"]] == [
        ("group_unsigned", "J-ACME2")
    ]
    nothing_changed(invoice)


def test_a_stale_group_blocks_issue_and_a_replaced_sign_off_makes_the_draft_stale(
    ready, admin_user, manager_user
):
    move_session(ready["sessions"]["e2"], ready["kim"], manager_user)  # pay-neutral, after approval

    blocked = code_of(lambda: issue_mod.issue(ready["jane_draft"], admin_user))
    assert blocked.code == "invoice_blocked"
    assert [(b["code"], b["job_number"], b["reasons"]) for b in blocked.details["blockers"]] == [
        ("group_stale", "J-ACME", ["sessions_removed"])
    ]

    sign(ready["a1"], ready["jane"], admin_user)  # re-signed (allowed on an approved run)
    stale = code_of(lambda: issue_mod.issue(ready["jane_draft"], admin_user))
    assert (stale.code, stale.status_code) == ("invoice_draft_stale", 409)
    assert stale.details["reasons"] == ["signoff_replaced"]
    nothing_changed(ready["jane_draft"])

    drafts.refresh(ready["jane_draft"], admin_user)
    assert issue_mod.issue(ready["jane_draft"], admin_user).totals["session_count"] == 3


def test_a_draft_whose_lines_alone_differ_is_stale(ready, admin_user):
    # Sources and sign-offs are untouched; only a display field of a line would now differ.
    Employee.objects.filter(pk=ready["people"]["Ann One"].pk).update(name="Ann Renamed")

    error = code_of(lambda: issue_mod.issue(ready["jane_draft"], admin_user))

    assert error.code == "invoice_draft_stale"
    assert error.details["reasons"] == ["lines_changed"]
    nothing_changed(ready["jane_draft"])


def test_a_draft_line_changed_behind_the_services_back_is_caught_too(ready, admin_user):
    InvoiceLine.objects.filter(invoice=ready["jane_draft"], session=ready["sessions"]["e1"]).update(
        corrected=True
    )

    error = code_of(lambda: issue_mod.issue(ready["jane_draft"], admin_user))

    assert error.details["reasons"] == ["lines_changed"]
    nothing_changed(ready["jane_draft"])


def test_a_session_already_claimed_is_refused_and_names_the_sessions(ready, admin_user):
    # Force a second invoice that already holds e1's session.
    other = ready["kim_draft"]
    InvoiceSessionClaim.objects.create(session=ready["sessions"]["e1"], invoice=other)
    other.status, other.number = "issued", "INV-2026-0099"
    other.issued_at, other.issued_by, other.payroll_run = (
        admin_user.date_joined,
        admin_user,
        ready["run"],
    )
    other.save()

    error = code_of(lambda: issue_mod.issue(ready["jane_draft"], admin_user))

    assert (error.code, error.status_code) == ("invoice_session_already_billed", 409)
    assert error.details["session_ids"] == [ready["sessions"]["e1"].pk]
    assert error.details["invoice_numbers"] == ["INV-2026-0099"]
    ready["jane_draft"].refresh_from_db()
    assert ready["jane_draft"].status == "draft"
    assert InvoiceSessionClaim.objects.count() == 1  # the savepoint left no partial claims
    assert not DocumentSequence.objects.exists()


# --- Numbering ----------------------------------------------------------------------------------


def test_numbers_are_sequential_across_the_invoices_of_different_managers(ready, admin_user):
    jane = issue_mod.issue(ready["jane_draft"], admin_user)
    kim = issue_mod.issue(ready["kim_draft"], admin_user)

    assert (jane.number, kim.number) == ("INV-2026-0001", "INV-2026-0002")


def test_a_failure_after_the_number_is_taken_rolls_back_and_leaves_no_gap(
    ready, admin_user, monkeypatch
):
    def boom(rows):
        raise RuntimeError("forced failure after the number")

    monkeypatch.setattr(issue_mod, "seconds_totals", boom)
    with pytest.raises(RuntimeError):
        issue_mod.issue(ready["jane_draft"], admin_user)
    monkeypatch.undo()

    nothing_changed(ready["jane_draft"])
    assert issue_mod.issue(ready["jane_draft"], admin_user).number == "INV-2026-0001"
    assert issue_mod.issue(ready["kim_draft"], admin_user).number == "INV-2026-0002"


def test_the_year_is_the_issue_date_in_toronto_and_the_counter_restarts_each_january(
    ready, admin_user, monkeypatch
):
    # 23:30 on Dec 31 in Toronto is already Jan 1 in UTC: it still numbers in the old year.
    monkeypatch.setattr(issue_mod, "now", lambda: datetime(2026, 12, 31, 23, 30, tzinfo=TORONTO))
    assert issue_mod.issue(ready["jane_draft"], admin_user).number == "INV-2026-0001"
    monkeypatch.setattr(issue_mod, "now", lambda: datetime(2027, 1, 1, 0, 30, tzinfo=TORONTO))
    assert issue_mod.issue(ready["kim_draft"], admin_user).number == "INV-2027-0001"
    assert set(DocumentSequence.objects.values_list("series", "year", "last_number")) == {
        ("INV", 2026, 1),
        ("INV", 2027, 1),
    }


def test_the_year_helper_uses_company_time_not_utc():
    utc_new_year = datetime(2027, 1, 1, 4, 30, tzinfo=ZoneInfo("UTC"))  # 23:30 Dec 31 Toronto
    assert numbering.sequence_year(utc_new_year) == 2026
    assert numbering.format_number("INV", 2026, 12) == "INV-2026-0012"
    assert numbering.format_number("CRN", 2026, 10000) == "CRN-2026-10000"


def test_the_number_widens_past_9999(ready, admin_user):
    DocumentSequence.objects.create(series="INV", year=2026, last_number=9999)
    assert issue_mod.issue(ready["jane_draft"], admin_user).number == "INV-2026-10000"


@pytest.mark.django_db(transaction=True)
def test_two_concurrent_issues_get_two_consecutive_numbers(ready, admin_user, manager_user):
    barrier = threading.Barrier(2)
    outcomes: list[object] = [None, None]
    drafts_ = [ready["jane_draft"], ready["kim_draft"]]

    def go(index):
        try:
            barrier.wait()
            outcomes[index] = issue_mod.issue(
                Invoice.objects.get(pk=drafts_[index].pk), [admin_user, manager_user][index]
            )
        except Exception as error:  # collected for the assertions below
            outcomes[index] = error
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert all(isinstance(o, Invoice) for o in outcomes), outcomes
    assert sorted(o.number for o in outcomes) == ["INV-2026-0001", "INV-2026-0002"]
    assert InvoiceSessionClaim.objects.count() == 5


# --- Immutability of an issued invoice ----------------------------------------------------------


def test_an_issued_invoice_its_lines_sources_and_claims_never_change(ready, admin_user):
    issued = issue_mod.issue(ready["jane_draft"], admin_user)
    line = InvoiceLine.objects.filter(invoice=issued).first()
    source = InvoiceSource.objects.filter(invoice=issued).first()
    claim = InvoiceSessionClaim.objects.filter(invoice=issued).first()

    line.employee_name = "Renamed"
    for call in (
        line.save,
        line.delete,
        source.delete,
        claim.delete,
        lambda: InvoiceLine.objects.filter(invoice=issued).update(job_number="J-X"),
        lambda: InvoiceLine.objects.filter(invoice=issued).delete(),
        lambda: InvoiceSource.objects.filter(invoice=issued).delete(),
        lambda: InvoiceSessionClaim.objects.filter(invoice=issued).update(invoice=issued),
        lambda: InvoiceSessionClaim.objects.filter(invoice=issued).delete(),
        lambda: Invoice.objects.filter(pk=issued.pk).update(client_name="x"),
        lambda: Invoice.objects.filter(pk=issued.pk).delete(),
        issued.delete,
    ):
        with pytest.raises(InvoiceLockedError):
            call()
    claim.invoice = ready["kim_draft"]
    with pytest.raises(InvoiceLockedError, match="cannot be changed"):
        claim.save()
    other = ready["sessions"]["e5"]
    with pytest.raises(InvoiceLockedError, match="being issued"):
        InvoiceSessionClaim.objects.create(session=other, invoice=issued)  # no late claims
    with pytest.raises(InvoiceLockedError, match="being issued"):
        InvoiceSessionClaim.objects.bulk_create(
            [InvoiceSessionClaim(session=other, invoice=issued)]
        )


# --- API ----------------------------------------------------------------------------------------


def test_issuing_through_the_api_is_admin_only_and_returns_the_number(
    ready, admin_user, manager_user
):
    invoice = ready["jane_draft"]
    assert api(manager_user).post(url("invoice-issue", invoice.pk)).status_code == 403
    for who in ("worker", "lead"):
        employee = ready["world"]["people"][who].user
        assert api(employee).post(url("invoice-issue", invoice.pk)).status_code == 403
    nothing_changed(invoice)

    response = api(admin_user).post(url("invoice-issue", invoice.pk))

    assert response.status_code == 200
    data = response.json()
    assert (data["status"], data["number"]) == ("issued", "INV-2026-0001")
    assert data["issued_by"]["id"] == admin_user.pk and data["issued_at"]
    assert (data["state"], data["blockers"], data["can_issue"]) == (None, [], False)
    assert data["payroll_run"] == {"id": ready["run"].pk, "status": "approved"}
    detail = api(manager_user).get(url("invoice-detail", invoice.pk)).json()
    assert detail["number"] == "INV-2026-0001"
    export = api(manager_user).get(url("invoice-export", invoice.pk))
    assert (
        "INV-2026-0001_acme-construction_jane-smith_2026-11-22.csv" in export["Content-Disposition"]
    )
    assert "DRAFT" not in export["Content-Disposition"]
    again = api(admin_user).post(url("invoice-issue", invoice.pk))
    assert (again.status_code, again.json()["error"]["code"]) == (409, "invoice_not_draft")
    assert api(admin_user).post(url("invoice-issue", 99999)).status_code == 404


def test_the_api_reports_a_blocked_issue_with_its_blockers(shop, admin_user):
    sign(shop["a1"], shop["jane"], admin_user)
    invoice = drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user).invoice

    response = api(admin_user).post(url("invoice-issue", invoice.pk))

    assert (response.status_code, response.json()["error"]["code"]) == (
        409,
        "invoice_payroll_not_approved",
    )
    assert response.json()["error"]["details"] == {"run_status": None}


# --- Query count --------------------------------------------------------------------------------


def test_issue_costs_the_same_queries_from_2_to_12_employees_and_1_to_6_jobs(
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
        approve_run(admin_user, manager_user, period=period)
        return drafts.build_draft(acme, jane, period, admin_user).invoice

    small = scenario(previous, earlier, 2, 1)
    with CaptureQueriesContext(connection) as few:
        issue_mod.issue(small, admin_user)
    large = scenario(PERIOD, date(2026, 11, 24), 12, 6)
    with CaptureQueriesContext(connection) as many:
        issue_mod.issue(large, admin_user)

    assert len(many) == len(few), (len(few), len(many))
    assert Invoice.objects.filter(status="issued").count() == 2
