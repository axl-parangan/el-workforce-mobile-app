"""Job locks that issued invoices impose (ADR 015, I8; CB-j)."""

from __future__ import annotations

from apps.billing.errors import JobHasIssuedInvoiceError
from apps.billing.models import Invoice, InvoiceKind, InvoiceStatus


def refuse_if_job_invoiced(job_id: int) -> None:
    """Refuse a client or kind change of a job while an issued, uncredited invoice has lines of it.
    Runs inside the workflow's transaction, after the Job lock (the first lock of the order)."""
    numbers = sorted(
        Invoice.objects.filter(
            kind=InvoiceKind.INVOICE, status=InvoiceStatus.ISSUED, lines__job_id=job_id
        )
        .distinct()
        .values_list("number", flat=True)
    )
    if numbers:
        raise JobHasIssuedInvoiceError(
            "This job is on an issued invoice, so its client can't be changed. "
            f"Invoices: {', '.join(numbers)}.",
            details={"invoice_numbers": numbers},
        )
