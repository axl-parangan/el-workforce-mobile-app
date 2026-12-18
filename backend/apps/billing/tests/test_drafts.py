# ruff: noqa: PT018
"""Building, refreshing and discarding invoice drafts (ADR 015): lines are copies of the sign-off
snapshots, unsigned and stale groups are blockers, state and blockers are live."""

import threading
from datetime import date

import pytest
from django.db import connection

from apps.billing.errors import (
    InvoiceExistsError,
    InvoiceManagerInvalidError,
    InvoiceNoClientManagerError,
    InvoiceNotDraftError,
    InvoiceNothingToBillError,
)
from apps.billing.models import Invoice, InvoiceLine, InvoiceSource
from apps.billing.selectors.drafts import seconds_totals
from apps.billing.selectors.invoices import invoice_detail
from apps.billing.services import drafts
from apps.billing.tests.helpers import (
    PERIOD,
    approve_run,
    issued_invoice,
    move_session,
    sign,
    work,
)
from apps.clients.models import Client, ClientManager
from apps.payroll.models import JobPeriodSignOff
from apps.payroll.services import runs
from apps.payroll.services import signoffs as so
from common.exceptions import ApplicationError
from common.timezones import to_company_time

pytestmark = pytest.mark.django_db


def local(instant):
    return to_company_time(instant).strftime("%H:%M")


def build(shop, manager, user, client=None, period=PERIOD):
    return drafts.build_draft(client or shop["acme"], manager, period, user)


def status_of(invoice):
    return invoice_detail(Invoice.objects.get(pk=invoice.pk))["status"]


def code_of(call):
    with pytest.raises(ApplicationError) as caught:
        call()
    return caught.value


def sign_jane(shop, admin_user):
    return [sign(shop["a1"], shop["jane"], admin_user), sign(shop["a2"], shop["jane"], admin_user)]


# --- Lines are copies of the sign-offs ----------------------------------------------------------


def test_every_group_signed_gives_lines_equal_to_the_snapshots_including_prior_period(
    shop, admin_user
):
    earlier = date(2026, 11, 10)
    work(shop["people"]["Ann One"], shop["a1"], "08:00", "10:00", cm=shop["jane"], day=earlier)
    signoffs = sign_jane(shop, admin_user)

    built = build(shop, shop["jane"], admin_user)

    assert built.created
    invoice = built.invoice
    wanted = {
        (
            row["session_id"],
            row["work_date"],
            row["elapsed_seconds"],
            row["lunch_deduction_seconds"],
            row["travel_seconds"],
            row["payable_seconds"],
        )
        for signoff in signoffs
        for row in signoff.snapshot["sessions"]
    }
    lines = list(InvoiceLine.objects.filter(invoice=invoice))
    assert {
        (
            x.session_id,
            x.work_date.isoformat(),
            x.elapsed_seconds,
            x.lunch_deduction_seconds,
            x.travel_seconds,
            x.payable_seconds,
        )
        for x in lines
    } == wanted
    assert len(lines) == 5
    assert earlier in {x.work_date for x in lines}
    assert {s.signoff_id for s in InvoiceSource.objects.filter(invoice=invoice)} == {
        s.pk for s in signoffs
    }
    first = next(x for x in lines if x.session_id == shop["sessions"]["e1"].pk)
    assert (first.employee_name, first.job_number, local(first.start), local(first.finish)) == (
        "Ann One",
        "J-ACME",
        "08:00",
        "12:00",
    )
    assert (invoice.client_name, invoice.client_manager_name) == ("Acme Construction", "Jane Smith")
    assert invoice.totals == seconds_totals(lines)
    assert invoice.status == "draft" and invoice.number is None


def test_an_unsigned_group_and_a_stale_group_are_blockers_not_lines(shop, admin_user, manager_user):
    sign(shop["a1"], shop["jane"], admin_user)  # signed and current
    sign(shop["a2"], shop["jane"], admin_user)  # signed, then made stale below
    svc_time = shop["sessions"]["e4"]
    from apps.billing.tests.helpers import REASON, at
    from apps.timekeeping.services import corrections as svc

    svc.direct_correction(
        actor=manager_user,
        session_id=svc_time.pk,
        kind="clock_out",
        requested_time=at(date(2026, 11, 24), "13:00"),
        reason=REASON,
    )

    invoice = build(shop, shop["jane"], admin_user).invoice

    assert {x.job_number for x in InvoiceLine.objects.filter(invoice=invoice)} == {"J-ACME"}
    blockers = status_of(invoice).blockers
    stale = [b for b in blockers if b["code"] == "group_stale"]
    assert [(b["job_number"], b["reasons"]) for b in stale] == [("J-ACME2", ["hours_changed"])]
    assert stale[0]["totals"]["session_count"] == 2
    assert stale[0]["client_manager"]["name"] == "Jane Smith"


def test_an_unsigned_group_is_listed_and_a_draft_may_have_no_lines_at_all(shop, admin_user):
    invoice = build(shop, shop["jane"], admin_user).invoice

    assert not InvoiceLine.objects.filter(invoice=invoice).exists()
    assert not InvoiceSource.objects.filter(invoice=invoice).exists()
    blockers = status_of(invoice).blockers
    assert [
        (b["code"], b["job_number"]) for b in blockers if b["code"] != "payroll_not_approved"
    ] == [
        ("group_unsigned", "J-ACME"),
        ("group_unsigned", "J-ACME2"),
    ]
    assert invoice.totals["session_count"] == 0


def test_two_managers_of_a_client_get_separate_drafts_and_a_job_splits_across_them(
    shop, admin_user
):
    sign(shop["a1"], shop["jane"], admin_user)
    sign(shop["a1"], shop["kim"], admin_user)

    jane = build(shop, shop["jane"], admin_user).invoice
    kim = build(shop, shop["kim"], admin_user).invoice

    assert jane.pk != kim.pk
    on_a1 = {
        "jane": set(
            InvoiceLine.objects.filter(invoice=jane, job=shop["a1"]).values_list(
                "session_id", flat=True
            )
        ),
        "kim": set(
            InvoiceLine.objects.filter(invoice=kim, job=shop["a1"]).values_list(
                "session_id", flat=True
            )
        ),
    }
    assert on_a1["jane"] == {shop["sessions"][k].pk for k in ("e1", "e2")}
    assert on_a1["kim"] == {shop["sessions"]["e5"].pk}
    assert not InvoiceLine.objects.filter(invoice=kim).exclude(job=shop["a1"]).exists()


def test_a_client_that_does_not_use_managers_is_invoiced_with_a_null_manager(world, admin_user):
    plain_job = world["jobs"]["plain"]
    work(world["people"]["worker"], plain_job, "08:00", "12:00")
    sign(plain_job, None, admin_user)

    built = drafts.build_draft(plain_job.client, None, PERIOD, admin_user)

    assert built.invoice.client_manager_id is None and built.invoice.client_manager_name == ""
    assert InvoiceLine.objects.filter(invoice=built.invoice).count() == 1


# --- Refusals -----------------------------------------------------------------------------------


def test_a_null_manager_on_a_client_that_uses_managers_is_refused(shop, admin_user):
    error = code_of(lambda: build(shop, None, admin_user))
    assert (error.code, error.status_code) == ("invoice_no_client_manager", 400)
    assert isinstance(error, InvoiceNoClientManagerError)


def test_a_manager_of_another_client_or_a_client_without_managers_is_invalid(
    shop, world, admin_user
):
    other = world["managers"]["bob"]  # Beta's
    assert code_of(lambda: build(shop, other, admin_user)).code == "invoice_manager_invalid"
    pat = world["managers"]["pat"]  # Plain Co does not use Client Managers
    plain = pat.client
    error = code_of(lambda: drafts.build_draft(plain, pat, PERIOD, admin_user))
    assert (error.code, error.status_code) == ("invoice_manager_invalid", 400)
    assert isinstance(error, InvoiceManagerInvalidError)


def test_a_manager_with_no_hours_in_the_period_has_nothing_to_bill(world, admin_user):
    bob = world["managers"]["bob"]
    error = code_of(lambda: drafts.build_draft(bob.client, bob, PERIOD, admin_user))
    assert (error.code, error.status_code) == ("invoice_nothing_to_bill", 400)
    assert isinstance(error, InvoiceNothingToBillError)
    assert not Invoice.objects.exists()


def test_a_period_before_the_payroll_start_is_refused(shop, admin_user, settings):
    settings.PAYROLL_START_DATE = PERIOD.next().start
    error = code_of(lambda: build(shop, shop["jane"], admin_user))
    assert (error.code, error.status_code) == ("payroll_period_before_start", 400)


def test_an_issued_invoice_that_is_not_credited_refuses_a_new_draft(shop, admin_user, manager_user):
    sign_jane(shop, admin_user)
    run = approve_run(admin_user, manager_user)
    issued = issued_invoice(shop["acme"], shop["jane"], run, admin_user)

    error = code_of(lambda: build(shop, shop["jane"], admin_user))

    assert (error.code, error.status_code) == ("invoice_exists", 409)
    assert error.details == {"invoice_id": issued.pk, "number": "INV-2026-0001"}
    assert isinstance(error, InvoiceExistsError)
    assert Invoice.objects.count() == 1


def test_a_credited_invoice_no_longer_blocks_a_new_draft(shop, admin_user, manager_user):
    sign_jane(shop, admin_user)
    run = approve_run(admin_user, manager_user)
    original = issued_invoice(shop["acme"], shop["jane"], run, admin_user)
    note = Invoice.objects.create(
        kind="credit_note",
        credits=original,
        client=shop["acme"],
        client_manager=shop["jane"],
        period_start=PERIOD.start,
        period_end=PERIOD.end,
        created_by=admin_user,
    )
    note.status, note.number = "issued", "CRN-2026-0001"
    note.issued_at, note.issued_by, note.payroll_run = original.issued_at, admin_user, run
    note.save()
    original.status = "credited"
    original.save()

    assert build(shop, shop["jane"], admin_user).created


# --- Idempotence, refresh, discard --------------------------------------------------------------


def test_building_twice_with_nothing_changed_keeps_the_same_lines_and_sources(shop, admin_user):
    sign_jane(shop, admin_user)
    first = build(shop, shop["jane"], admin_user)
    lines = set(InvoiceLine.objects.filter(invoice=first.invoice).values_list("pk", flat=True))
    sources = set(InvoiceSource.objects.filter(invoice=first.invoice).values_list("pk", flat=True))

    second = build(shop, shop["jane"], admin_user)

    assert (first.created, second.created) == (True, False)
    assert second.invoice.pk == first.invoice.pk
    assert (
        set(InvoiceLine.objects.filter(invoice=first.invoice).values_list("pk", flat=True)) == lines
    )
    assert (
        set(InvoiceSource.objects.filter(invoice=first.invoice).values_list("pk", flat=True))
        == sources
    )
    assert Invoice.objects.count() == 1


def test_refresh_rebuilds_in_place_and_discard_deletes_a_draft(shop, admin_user):
    sign(shop["a1"], shop["jane"], admin_user)
    invoice = build(shop, shop["jane"], admin_user).invoice
    assert InvoiceLine.objects.filter(invoice=invoice).count() == 2
    sign(shop["a2"], shop["jane"], admin_user)

    refreshed = drafts.refresh(invoice, admin_user)

    assert (refreshed.invoice.pk, refreshed.created) == (invoice.pk, False)
    assert InvoiceLine.objects.filter(invoice=invoice).count() == 4
    drafts.discard_draft(invoice)
    assert not Invoice.objects.exists()
    assert not InvoiceLine.objects.exists() and not InvoiceSource.objects.exists()


def test_only_a_draft_can_be_refreshed_or_discarded(shop, admin_user, manager_user):
    sign_jane(shop, admin_user)
    run = approve_run(admin_user, manager_user)
    issued = issued_invoice(shop["acme"], shop["jane"], run, admin_user)

    for call in (lambda: drafts.refresh(issued, admin_user), lambda: drafts.discard_draft(issued)):
        error = code_of(call)
        assert (error.code, error.status_code) == ("invoice_not_draft", 409)
        assert isinstance(error, InvoiceNotDraftError)
    assert Invoice.objects.filter(pk=issued.pk).exists()


# --- Draft state (live) -------------------------------------------------------------------------


def current(shop, admin_user):
    sign_jane(shop, admin_user)
    invoice = build(shop, shop["jane"], admin_user).invoice
    assert (status_of(invoice).state, status_of(invoice).reasons) == ("current", [])
    return invoice


def test_re_signing_makes_the_draft_stale_until_it_is_refreshed(shop, admin_user, manager_user):
    from apps.billing.tests.helpers import REASON, at
    from apps.timekeeping.services import corrections as svc

    invoice = current(shop, admin_user)
    svc.direct_correction(
        actor=manager_user,
        session_id=shop["sessions"]["e2"].pk,
        kind="clock_out",
        requested_time=at(date(2026, 11, 24), "12:00"),
        reason=REASON,
    )
    sign(shop["a1"], shop["jane"], admin_user)  # re-signed: the old sign-off is revoked

    assert (status_of(invoice).state, status_of(invoice).reasons) == ("stale", ["signoff_replaced"])
    assert status_of(invoice).blockers[-1] == {
        "code": "draft_stale",
        "reasons": ["signoff_replaced"],
    }

    drafts.refresh(invoice, admin_user)
    assert status_of(invoice).state == "current"


def test_a_revoked_sign_off_makes_the_draft_stale(shop, admin_user):
    invoice = current(shop, admin_user)
    signoff = JobPeriodSignOff.objects.get(job=shop["a2"], client_manager=shop["jane"])
    so.revoke(signoff, admin_user, "Counted wrong.")

    status = status_of(invoice)

    assert (status.state, status.reasons) == ("stale", ["signoff_revoked"])
    assert "group_unsigned" in {b["code"] for b in status.blockers}
    drafts.refresh(invoice, admin_user)
    assert status_of(invoice).state == "current"  # the revoked group is simply a blocker now
    assert InvoiceLine.objects.filter(invoice=invoice).count() == 2


def test_a_group_signed_after_the_draft_was_built_makes_it_stale(shop, admin_user):
    sign(shop["a1"], shop["jane"], admin_user)
    invoice = build(shop, shop["jane"], admin_user).invoice
    sign(shop["a2"], shop["jane"], admin_user)

    status = status_of(invoice)

    assert (status.state, status.reasons) == ("stale", ["group_added"])
    drafts.refresh(invoice, admin_user)
    assert status_of(invoice).state == "current"


def test_a_session_moved_between_managers_stales_both_drafts_and_a_refresh_fixes_them(
    shop, admin_user, manager_user
):
    sign(shop["a1"], shop["jane"], admin_user)
    sign(shop["a1"], shop["kim"], admin_user)
    jane = build(shop, shop["jane"], admin_user).invoice
    kim = build(shop, shop["kim"], admin_user).invoice

    move_session(shop["sessions"]["e5"], shop["jane"], manager_user)  # Kim's only session

    assert (status_of(kim).state, status_of(kim).reasons) == ("stale", ["group_removed"])
    assert (status_of(jane).state, status_of(jane).reasons) == ("stale", ["group_changed"])
    assert code_of(lambda: drafts.refresh(kim, admin_user)).code == "invoice_nothing_to_bill"

    sign(shop["a1"], shop["jane"], admin_user)
    drafts.refresh(jane, admin_user)
    assert status_of(jane).state == "current"
    assert InvoiceLine.objects.filter(invoice=jane).count() == 3
    drafts.discard_draft(kim)


# --- Blockers by payroll state ------------------------------------------------------------------


def payroll_blocker(status):
    return next((b for b in status.blockers if b["code"] == "payroll_not_approved"), None)


def test_blockers_follow_the_payroll_run_and_can_issue_needs_an_approved_or_paid_run(
    shop, admin_user, manager_user
):
    sign_jane(shop, admin_user)
    invoice = build(shop, shop["jane"], admin_user).invoice

    none = status_of(invoice)
    assert payroll_blocker(none) == {"code": "payroll_not_approved", "run_status": None}
    assert not none.can_issue

    run = runs.create_draft(PERIOD, manager_user)
    draft = status_of(invoice)
    assert payroll_blocker(draft) == {"code": "payroll_not_approved", "run_status": "draft"}
    assert not draft.can_issue

    runs.approve(run, admin_user)
    approved = status_of(invoice)
    assert payroll_blocker(approved) is None and approved.blockers == []
    assert approved.can_issue

    runs.mark_paid(run, admin_user)
    assert status_of(invoice).can_issue


def test_an_approved_run_with_an_unsigned_group_still_cannot_issue(shop, admin_user, manager_user):
    sign(shop["a1"], shop["jane"], admin_user)
    invoice = build(shop, shop["jane"], admin_user).invoice
    approve_run(admin_user, manager_user)

    status = status_of(invoice)

    assert [b["code"] for b in status.blockers] == ["group_unsigned"]
    assert not status.can_issue


def test_a_group_after_an_approved_run_stays_billable_from_stored_lines(
    shop, admin_user, manager_user
):
    sign_jane(shop, admin_user)
    approve_run(admin_user, manager_user)
    invoice = build(shop, shop["jane"], admin_user).invoice

    assert InvoiceLine.objects.filter(invoice=invoice).count() == 4
    assert status_of(invoice).can_issue


# --- Rounding (A3) ------------------------------------------------------------------------------


def test_a_total_comes_from_summed_seconds_and_can_differ_from_the_sum_of_rounded_lines(
    world, admin_user
):
    from apps.billing.api.serializers import figures, hours

    acme, jane = world["jobs"]["acme"], world["managers"]["jane"]
    for who in ("worker", "lead", "manager"):  # three sessions of 16 minutes = 960 s = 0.2667 h
        work(world["people"][who], acme, "08:00", "08:16", cm=jane)
    sign(acme, jane, admin_user)
    invoice = drafts.build_draft(world["acme"], jane, PERIOD, admin_user).invoice

    detail = invoice_detail(invoice)

    lines = [row["line"] for job in detail["jobs"] for row in job["lines"]]
    assert [hours(x.payable_seconds) for x in lines] == ["0.27", "0.27", "0.27"]
    assert detail["totals"]["payable_seconds"] == 2880
    assert figures(detail["totals"])["total_hours"] == "0.80"  # 0.81 if the lines were added up
    assert figures(detail["jobs"][0]["totals"])["total_hours"] == "0.80"  # rounded once


# --- Concurrency (D6) ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_two_admins_building_the_same_key_at_once_end_with_one_draft_and_no_duplicate_lines(
    shop, admin_user, manager_user
):
    sign_jane(shop, admin_user)
    barrier = threading.Barrier(2)
    outcomes: list[object] = [None, None]
    users = [admin_user, manager_user]  # the service trusts its caller; the API checks

    def go(index):
        try:
            barrier.wait()
            outcomes[index] = build(shop, shop["jane"], users[index])
        except Exception as error:  # collected for the assertions below
            outcomes[index] = error
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert all(isinstance(o, drafts.Built) for o in outcomes), outcomes
    assert sorted(o.created for o in outcomes) == [False, True]
    assert Invoice.objects.count() == 1
    assert InvoiceLine.objects.count() == 4
    assert InvoiceSource.objects.count() == 2
    assert Client.objects.filter(pk=shop["acme"].pk).exists() and ClientManager.objects.exists()
