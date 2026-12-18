"""Credit notes and reissue (ADR 015, I7). An issued invoice is never edited: a mistake is fixed by
a credit note for the whole invoice, then a new invoice for the same (client, manager, period).

``credit`` runs in one transaction, in the ADR's lock order:

    exclusive payroll lock -> the invoice's Job rows (id order) -> Client -> Client Manager
    -> Invoice -> its claims -> DocumentSequence (series CRN)

It is allowed whatever the payroll run's status. The credit note mirrors the original's lines with
negative seconds, is numbered ``CRN-YYYY-NNNN`` and issued in the same transaction (created as a
draft only so its lines can be added; never visible as one). The original becomes ``credited`` and
its claims are released, which unlocks its sessions and its jobs.

``reissue`` is ``credit`` followed by ``build_draft`` for the same key in a savepoint: if the build
is refused, the credit stands and the refusal is reported.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction

from apps.accounts.models import User
from apps.billing.errors import (
    InvoiceAlreadyCreditedError,
    InvoiceNotIssuedError,
)
from apps.billing.models import (
    Invoice,
    InvoiceKind,
    InvoiceLine,
    InvoiceSessionClaim,
    InvoiceStatus,
)
from apps.billing.selectors.drafts import seconds_totals
from apps.billing.services import drafts, numbering
from apps.billing.services.issue import now
from apps.clients.models import Client, ClientManager
from apps.jobs.models import Job
from apps.payroll.locks import lock_payroll
from common.exceptions import ApplicationError
from common.pay_periods import PayPeriod

_NEGATED = (
    "elapsed_seconds",
    "lunch_deduction_seconds",
    "travel_seconds",
    "payable_seconds",
)


def _negated(totals: dict) -> dict:
    return {
        "session_count": totals["session_count"],
        **{name: -totals[name] for name in _NEGATED},
    }


def credit(invoice: Invoice, reason: str, user: User) -> Invoice:
    """Credit an issued invoice in full; returns the issued credit note.

    Refusals: ``validation_error`` (400, blank reason), ``invoice_not_issued`` (409: a draft or a
    credit note), ``invoice_already_credited`` (409)."""
    reason = (reason or "").strip()
    if not reason:
        raise ApplicationError(
            "A reason is required to credit an invoice.",
            code="validation_error",
            details={"reason": ["A reason is required."]},
        )
    with transaction.atomic():
        lock_payroll()
        job_ids = set(InvoiceLine.objects.filter(invoice=invoice).values_list("job_id", flat=True))
        list(Job.objects.select_for_update().filter(pk__in=job_ids).order_by("pk"))
        Client.objects.select_for_update(no_key=True).get(pk=invoice.client_id)
        if invoice.client_manager_id is not None:
            ClientManager.objects.select_for_update(no_key=True).get(pk=invoice.client_manager_id)
        original = Invoice.objects.select_for_update().get(pk=invoice.pk)
        if original.kind != InvoiceKind.INVOICE or original.status == InvoiceStatus.DRAFT:
            raise InvoiceNotIssuedError(
                "Only an issued invoice can be credited.",
                details={"kind": original.kind, "status": original.status},
            )
        if original.status == InvoiceStatus.CREDITED:
            raise InvoiceAlreadyCreditedError(
                "This invoice has already been credited.", details={"invoice_id": original.pk}
            )
        list(InvoiceSessionClaim.objects.select_for_update().filter(invoice=original))

        issued_at = now()
        number = numbering.take_number(numbering.CREDIT_NOTE_SERIES, issued_at)
        note = Invoice.objects.create(
            kind=InvoiceKind.CREDIT_NOTE,
            status=InvoiceStatus.DRAFT,
            credits=original,
            client_id=original.client_id,
            client_manager_id=original.client_manager_id,
            client_name=original.client_name,
            client_manager_name=original.client_manager_name,
            period_start=original.period_start,
            period_end=original.period_end,
            credit_reason=reason,
            created_by=user,
        )
        mirrored = list(InvoiceLine.objects.filter(invoice=original))
        InvoiceLine.objects.bulk_create(
            [
                InvoiceLine(
                    invoice=note,
                    session_id=x.session_id,
                    job_id=x.job_id,
                    signoff_id=x.signoff_id,
                    work_date=x.work_date,
                    job_number=x.job_number,
                    employee_name=x.employee_name,
                    start=x.start,
                    finish=x.finish,
                    corrected=x.corrected,
                    **{name: -getattr(x, name) for name in _NEGATED},
                )
                for x in mirrored
            ]
        )
        note.totals = _negated(seconds_totals(mirrored))
        note.number = number
        note.status = InvoiceStatus.ISSUED
        note.issued_by = user
        note.issued_at = issued_at
        note.payroll_run_id = original.payroll_run_id
        note.save()

        original.status = InvoiceStatus.CREDITED
        original.save()
        InvoiceSessionClaim.objects.release_credited(original)
        return note


@dataclass(frozen=True)
class Reissued:
    credit_note: Invoice
    #: The new draft, or None when the build was refused (the credit still stands).
    draft: Invoice | None
    refusal: ApplicationError | None


def reissue(invoice: Invoice, reason: str, user: User) -> Reissued:
    """Credit the invoice, then build a new draft for the same key (in a savepoint)."""
    original_client, original_manager = invoice.client, invoice.client_manager
    period = PayPeriod(invoice.period_start, invoice.period_end)
    note = credit(invoice, reason, user)
    try:
        with transaction.atomic():
            built = drafts.build_draft(original_client, original_manager, period, user)
    except ApplicationError as refusal:
        return Reissued(note, None, refusal)
    return Reissued(note, built.invoice, None)
