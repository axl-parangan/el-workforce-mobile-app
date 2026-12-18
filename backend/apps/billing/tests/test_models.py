# ruff: noqa: F811  (the `world` fixture is imported from the timekeeping tests)
"""Invoicing models (ADR 015): every named constraint, nulls treated as equal, the credit-note
shape, the seconds identity (also for negative lines), immutability and the read-only admin."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from django.contrib import admin
from django.db import IntegrityError, transaction

from apps.billing.models import (
    DocumentSequence,
    Invoice,
    InvoiceKind,
    InvoiceLine,
    InvoiceLockedError,
    InvoiceSource,
    InvoiceStatus,
)
from apps.payroll.services import runs
from apps.payroll.services import signoffs as so
from apps.timekeeping.models import WorkSession
from apps.timekeeping.tests.test_client_manager_clockin import DAY, punch, world  # noqa: F401
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
PERIOD = period_for(DAY)
NOW = datetime(2026, 12, 9, 12, tzinfo=TORONTO)


@pytest.fixture(autouse=True)
def payroll_clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: NOW)


@pytest.fixture
def base(world):
    """An approved payroll run with one signed-off session (Jane's), and the objects to bill it."""
    acme, jane = world["jobs"]["acme"], world["managers"]["jane"]
    worker = world["people"]["worker"]
    admin_user = world["people"]["admin"].user
    punch(worker, acme, hhmm="08:00", client_manager_id=jane.pk)
    punch(worker, acme, "clock_out", "12:00")
    session = WorkSession.objects.get(assignment__employee=worker)
    signoff = so.sign_off(acme, jane, PERIOD, admin_user)
    run = runs.create_draft(PERIOD, world["people"]["manager"].user)
    runs.approve(run, admin_user)
    return {
        "world": world,
        "client": world["acme"],
        "jane": jane,
        "other": world["managers"]["joe"],
        "job": acme,
        "session": session,
        "signoff": signoff,
        "run": run,
        "user": admin_user,
        "plain": world["jobs"]["plain"].client,
    }


def make(base, **fields):
    defaults = {
        "client": base["client"],
        "client_manager": base["jane"],
        "period_start": PERIOD.start,
        "period_end": PERIOD.end,
        "created_by": base["user"],
    }
    return Invoice.objects.create(**{**defaults, **fields})


def issue(invoice, base, number="INV-2026-0001"):
    invoice.status = InvoiceStatus.ISSUED
    invoice.number = number
    invoice.issued_at = NOW
    invoice.issued_by = base["user"]
    invoice.payroll_run = base["run"]
    invoice.save()
    return invoice


def line(invoice, base, **fields):
    defaults = {
        "invoice": invoice,
        "session": base["session"],
        "job": base["job"],
        "signoff": base["signoff"],
        "work_date": DAY,
        "job_number": "J-ACME",
        "employee_name": "Wendy Worker",
        "elapsed_seconds": 14400,
        "lunch_deduction_seconds": 0,
        "travel_seconds": 900,
        "payable_seconds": 15300,
    }
    return InvoiceLine.objects.create(**{**defaults, **fields})


def attempt(call):
    with pytest.raises(IntegrityError), transaction.atomic():
        call()


# --- One open invoice per (client, Client Manager, period) (I1) ---------------------------------


def test_one_draft_or_issued_original_per_client_manager_and_period(base):
    make(base)
    attempt(lambda: make(base))  # a second draft
    other_manager = make(base, client_manager=base["other"])  # another manager: fine
    assert other_manager.pk
    later = make(base, period_start=PERIOD.next().start, period_end=PERIOD.next().end)
    assert later.pk


def test_nulls_are_equal_so_a_client_without_managers_has_one_invoice_per_period(base):
    make(base, client=base["plain"], client_manager=None)
    attempt(lambda: make(base, client=base["plain"], client_manager=None))


def test_an_issued_invoice_blocks_a_draft_until_it_is_credited(base):
    original = issue(make(base), base)
    attempt(lambda: make(base))

    note = make(
        base,
        kind=InvoiceKind.CREDIT_NOTE,
        credits=original,
        client_manager=base["jane"],
    )  # credit notes are outside the index
    issue(note, base, "CRN-2026-0001")
    original.status = InvoiceStatus.CREDITED
    original.save()

    assert make(base).status == InvoiceStatus.DRAFT  # a new one can follow


# --- The credit-note shape ----------------------------------------------------------------------


def test_a_credit_note_needs_the_invoice_it_credits_and_an_invoice_credits_nothing(base):
    original = issue(make(base), base)
    attempt(lambda: make(base, kind=InvoiceKind.CREDIT_NOTE))
    attempt(lambda: make(base, client_manager=base["other"], credits=original))


def test_a_credit_note_is_never_credited_and_each_invoice_has_one_note(base):
    original = issue(make(base), base)
    note = make(base, kind=InvoiceKind.CREDIT_NOTE, credits=original)
    attempt(lambda: make(base, kind=InvoiceKind.CREDIT_NOTE, credits=original))  # a second note
    attempt(
        lambda: Invoice.objects.filter(pk=note.pk).update(status=InvoiceStatus.CREDITED)
    )  # also refused by the QuerySet guard, which raises first
    note.status = InvoiceStatus.CREDITED
    with pytest.raises(IntegrityError), transaction.atomic():
        note.save()


# --- Number, issue time and issuer exactly when not a draft -------------------------------------


def test_number_issued_at_and_issued_by_are_set_exactly_when_the_status_is_not_draft(base):
    attempt(lambda: make(base, number="INV-2026-0001"))  # a draft with a number
    attempt(lambda: make(base, issued_at=NOW))  # a draft with an issue time
    attempt(  # issued with no number
        lambda: make(
            base,
            status=InvoiceStatus.ISSUED,
            issued_at=NOW,
            issued_by=base["user"],
            payroll_run=base["run"],
        )
    )
    attempt(  # issued with a blank number
        lambda: make(
            base,
            status=InvoiceStatus.ISSUED,
            number="",
            issued_at=NOW,
            issued_by=base["user"],
            payroll_run=base["run"],
        )
    )
    attempt(  # issued with no issuer
        lambda: make(
            base,
            status=InvoiceStatus.ISSUED,
            number="INV-2026-0001",
            issued_at=NOW,
            payroll_run=base["run"],
        )
    )
    assert issue(make(base), base).number == "INV-2026-0001"


def test_an_issued_invoice_names_its_payroll_run_and_a_draft_does_not(base):
    attempt(lambda: make(base, payroll_run=base["run"]))
    attempt(
        lambda: make(
            base,
            status=InvoiceStatus.ISSUED,
            number="INV-2026-0009",
            issued_at=NOW,
            issued_by=base["user"],
        )
    )


def test_numbers_are_unique(base):
    issue(make(base), base)
    other = make(base, client_manager=base["other"])
    attempt(lambda: issue(other, base))


def test_status_kind_and_period_are_validated(base):
    attempt(lambda: make(base, status="weird"))
    attempt(lambda: make(base, kind="weird"))
    attempt(lambda: make(base, period_end=PERIOD.start.replace(day=1)))


# --- Lines: the seconds identity, also negative -------------------------------------------------


def test_a_line_keeps_payable_equal_to_elapsed_minus_lunch_plus_travel(base):
    invoice = make(base)
    attempt(lambda: line(invoice, base, payable_seconds=15000))
    assert line(invoice, base).payable_seconds == 15300


def test_a_credit_note_line_may_be_negative_and_the_identity_still_holds(base):
    original = issue(make(base), base)
    note = make(base, kind=InvoiceKind.CREDIT_NOTE, credits=original)
    negative = line(
        note,
        base,
        elapsed_seconds=-14400,
        lunch_deduction_seconds=-1800,
        travel_seconds=-900,
        payable_seconds=-13500,
    )
    assert negative.payable_seconds == -13500
    other = make(base, kind=InvoiceKind.CREDIT_NOTE, credits=make(base, client_manager=None))
    attempt(
        lambda: line(
            other,
            base,
            elapsed_seconds=-14400,
            lunch_deduction_seconds=-1800,
            travel_seconds=-900,
            payable_seconds=-13000,  # the identity fails for negative seconds too
        )
    )


def test_a_line_is_all_positive_or_all_negative_with_lunch_within_elapsed(base):
    for values in (
        (14400, 0, -900, 13500),  # a mix of signs
        (-14400, 0, 900, -13500),
        (3600, 7200, 0, -3600),  # lunch beyond elapsed
        (-3600, -7200, 0, 3600),
    ):
        elapsed, lunch, travel, payable = values
        invoice = make(base, client_manager=None, client=base["plain"], period_start=DAY)
        attempt(
            lambda elapsed=elapsed, lunch=lunch, travel=travel, payable=payable, i=invoice: line(
                i,
                base,
                elapsed_seconds=elapsed,
                lunch_deduction_seconds=lunch,
                travel_seconds=travel,
                payable_seconds=payable,
            )
        )
        invoice.delete()


def test_one_line_per_session_and_one_source_per_sign_off_on_an_invoice(base):
    invoice = make(base)
    line(invoice, base)
    attempt(lambda: line(invoice, base))
    InvoiceSource.objects.create(invoice=invoice, signoff=base["signoff"], job=base["job"])
    attempt(
        lambda: InvoiceSource.objects.create(
            invoice=invoice, signoff=base["signoff"], job=base["job"]
        )
    )


# --- Immutability -------------------------------------------------------------------------------


def test_a_draft_can_be_changed_refreshed_and_discarded(base):
    invoice = make(base)
    row = line(invoice, base)
    source = InvoiceSource.objects.create(invoice=invoice, signoff=base["signoff"], job=base["job"])

    row.employee_name = "Renamed"
    row.save()
    InvoiceLine.objects.filter(invoice=invoice).update(job_number="J-X")
    invoice.totals = {"session_count": 1}
    invoice.save()
    InvoiceLine.objects.filter(invoice=invoice).delete()
    InvoiceSource.objects.filter(pk=source.pk).delete()
    invoice.delete()

    assert not Invoice.objects.exists()


def test_an_issued_invoice_changes_only_by_being_credited(base):
    invoice = issue(make(base), base)
    row_total = invoice.totals

    invoice.client_name = "Changed"
    with pytest.raises(InvoiceLockedError, match="only by being credited"):
        invoice.save()
    invoice.refresh_from_db()
    invoice.totals = {"session_count": 9}
    invoice.status = InvoiceStatus.CREDITED
    with pytest.raises(InvoiceLockedError):  # credited and edited at once
        invoice.save()
    invoice.refresh_from_db()
    assert invoice.totals == row_total
    with pytest.raises(InvoiceLockedError, match="Only a draft"):
        invoice.delete()
    with pytest.raises(InvoiceLockedError, match="Only draft"):
        Invoice.objects.filter(pk=invoice.pk).update(client_name="x")
    with pytest.raises(InvoiceLockedError, match="Only draft"):
        Invoice.objects.filter(pk=invoice.pk).delete()
    invoice.status = InvoiceStatus.DRAFT
    with pytest.raises(InvoiceLockedError):
        invoice.save()


def test_crediting_is_the_one_allowed_change_and_a_credited_invoice_is_then_frozen(base):
    invoice = issue(make(base), base)
    note = issue(make(base, kind=InvoiceKind.CREDIT_NOTE, credits=invoice), base, "CRN-2026-0001")

    invoice.refresh_from_db()
    invoice.status = InvoiceStatus.CREDITED
    invoice.save()

    invoice.refresh_from_db()
    assert invoice.status == InvoiceStatus.CREDITED
    invoice.client_name = "Changed"
    with pytest.raises(InvoiceLockedError):
        invoice.save()
    with pytest.raises(InvoiceLockedError):
        invoice.delete()
    note.client_name = "Changed"
    with pytest.raises(InvoiceLockedError):  # an issued credit note never changes
        note.save()
    with pytest.raises(InvoiceLockedError):
        note.delete()


def test_the_lines_and_sources_of_an_issued_invoice_never_change(base):
    invoice = make(base)
    row = line(invoice, base)
    source = InvoiceSource.objects.create(invoice=invoice, signoff=base["signoff"], job=base["job"])
    issue(invoice, base)

    row.employee_name = "Renamed"
    with pytest.raises(InvoiceLockedError):
        row.save()
    with pytest.raises(InvoiceLockedError):
        row.delete()
    with pytest.raises(InvoiceLockedError):
        source.delete()
    with pytest.raises(InvoiceLockedError):
        InvoiceLine.objects.filter(pk=row.pk).update(job_number="J-X")
    with pytest.raises(InvoiceLockedError):
        InvoiceLine.objects.filter(pk=row.pk).delete()
    with pytest.raises(InvoiceLockedError):
        InvoiceSource.objects.filter(pk=source.pk).delete()
    with pytest.raises(InvoiceLockedError):
        line(invoice, base)  # no new lines
    with pytest.raises(InvoiceLockedError):
        InvoiceLine.objects.bulk_create([InvoiceLine(invoice=invoice)])
    assert InvoiceLine.objects.get(pk=row.pk).employee_name == "Wendy Worker"


# --- Document sequence --------------------------------------------------------------------------


def test_a_document_sequence_is_unique_never_goes_down_and_is_never_deleted():
    sequence = DocumentSequence.objects.create(series="INV", year=2026, last_number=4)
    attempt(lambda: DocumentSequence.objects.create(series="INV", year=2026))
    attempt(lambda: DocumentSequence.objects.create(series="XXX", year=2026))
    attempt(lambda: DocumentSequence.objects.create(series="CRN", year=1999))
    assert DocumentSequence.objects.create(series="CRN", year=2026).last_number == 0

    sequence.last_number = 5
    sequence.save()
    sequence.last_number = 2
    with pytest.raises(InvoiceLockedError, match="never goes down"):
        sequence.save()
    with pytest.raises(InvoiceLockedError):
        sequence.delete()


def test_the_admin_shows_invoices_read_only():
    for model in (Invoice, DocumentSequence):
        model_admin = admin.site._registry[model]
        assert not model_admin.has_add_permission(None)
        assert not model_admin.has_change_permission(None)
        assert not model_admin.has_delete_permission(None)
