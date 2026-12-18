"""Billing's checker for ``common.session_locks`` (ADR 015, I8): refuse a Client Manager change
that an issued invoice locks. It reads the claims, never recalculates anything.

Refused with ``correction_invoice_locked`` (409, naming the invoice numbers and the sessions) when:

a. a session has a claim: it is on an issued invoice that isn't credited; or
b. moving it to ``target_manager_id`` would land it on an issued, uncredited invoice: the session
   has a payroll line in an approved or paid run, and the target manager has an issued invoice for
   the session's client and that run's period. A session not yet in a locked run is never refused
   by (b): it can't be on any issued invoice until its run is approved, and issue re-checks then.

A null target never matches (b).
"""

from __future__ import annotations

from collections.abc import Sequence

from apps.billing.errors import CorrectionInvoiceLockedError
from apps.billing.models import Invoice, InvoiceKind, InvoiceSessionClaim, InvoiceStatus
from apps.payroll.models import LOCKED_STATUSES, PayrollLine


def check_sessions_not_invoiced(session_ids: Sequence[int], target_manager_id: int | None) -> None:
    ids = list(session_ids)
    claims = list(
        InvoiceSessionClaim.objects.filter(session_id__in=ids).values_list(
            "session_id", "invoice__number"
        )
    )
    if claims:
        raise CorrectionInvoiceLockedError(
            "This session is on an issued invoice, so its Client Manager can't be changed. "
            "An Admin must credit the invoice first.",
            details={
                "reason": "session_on_invoice",
                "session_ids": sorted(s for s, _ in claims),
                "invoice_numbers": sorted({n for _, n in claims}),
            },
        )
    if target_manager_id is None:
        return
    in_run = PayrollLine.objects.filter(
        session_id__in=ids, payroll_run__status__in=LOCKED_STATUSES
    ).values_list("session_id", "payroll_run__period_start", "session__assignment__job__client_id")
    for session_id, period_start, client_id in in_run:
        invoice = (
            Invoice.objects.filter(
                kind=InvoiceKind.INVOICE,
                status=InvoiceStatus.ISSUED,
                client_id=client_id,
                client_manager_id=target_manager_id,
                period_start=period_start,
            )
            .values_list("number", flat=True)
            .first()
        )
        if invoice is not None:
            raise CorrectionInvoiceLockedError(
                f"That Client Manager's invoice {invoice} for this period is already issued, so "
                "this session can't be moved onto it. An Admin must credit the invoice first.",
                details={
                    "reason": "target_manager_invoiced",
                    "session_ids": [session_id],
                    "invoice_numbers": [invoice],
                },
            )
