"""Issuing an invoice (ADR 015, I5 to I9). The draft is never trusted: everything is re-checked
under the locks, in the ADR's lock order:

    exclusive payroll lock -> Job rows (id order) -> Client -> Client Manager -> Invoice
    -> session claims -> DocumentSequence

The exclusive payroll lock keeps approvals, reviews and corrections out while the invoice is
issued; the Job locks make a concurrent client change either commit first (issue then sees it) or
wait. Nothing is written until every check passed; any failure rolls back, including the number.
"""

from __future__ import annotations

from datetime import datetime

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.billing.errors import (
    InvoiceBlockedError,
    InvoiceDraftStaleError,
    InvoiceNotDraftError,
    InvoiceNothingToBillError,
    InvoicePayrollNotApprovedError,
    InvoiceSessionAlreadyBilledError,
)
from apps.billing.models import (
    Invoice,
    InvoiceKind,
    InvoiceLine,
    InvoiceSessionClaim,
    InvoiceSource,
    InvoiceStatus,
)
from apps.billing.selectors.drafts import (
    CURRENT_STATE,
    draft_state,
    group_blocker,
    manager_states,
    seconds_totals,
)
from apps.billing.services import numbering
from apps.billing.services.drafts import _lines_for, _same
from apps.clients.models import Client, ClientManager
from apps.jobs.models import Job
from apps.payroll.locks import lock_payroll
from apps.payroll.models import LOCKED_STATUSES
from apps.payroll.selectors.signoffs import CURRENT, active_signoffs, group_states, period_run
from common.pay_periods import PayPeriod


def now() -> datetime:
    """The issue instant (a seam for tests)."""
    return timezone.now()


def issue(invoice: Invoice, user: User) -> Invoice:
    """Issue a draft: number it, claim its sessions and freeze it. Refusals (all 409): see below."""
    period = PayPeriod(invoice.period_start, invoice.period_end)
    with transaction.atomic():
        lock_payroll()
        # Which jobs to lock: those the draft holds and those the manager's groups have now.
        run = period_run(period)
        first_look = manager_states(
            group_states(period, run=run), invoice.client_id, invoice.client_manager_id
        )
        job_ids = {s.group.job_id for s in first_look} | set(
            InvoiceSource.objects.filter(invoice=invoice).values_list("job_id", flat=True)
        )
        list(Job.objects.select_for_update().filter(pk__in=job_ids).order_by("pk"))
        Client.objects.select_for_update(no_key=True).get(pk=invoice.client_id)
        if invoice.client_manager_id is not None:
            ClientManager.objects.select_for_update(no_key=True).get(pk=invoice.client_manager_id)
        locked = Invoice.objects.select_for_update().get(pk=invoice.pk)

        # 1. A draft invoice.
        if locked.kind != InvoiceKind.INVOICE or locked.status != InvoiceStatus.DRAFT:
            raise InvoiceNotDraftError(
                "Only a draft invoice can be issued.", details={"status": locked.status}
            )
        # 2. The period's run is approved or paid: the hours are final.
        run = period_run(period)
        if run is None or run.status not in LOCKED_STATUSES:
            raise InvoicePayrollNotApprovedError(
                "The payroll run for this period must be approved before an invoice is issued.",
                details={"run_status": run.status if run else None},
            )
        # 3. Every group of this manager has a current sign-off (recomputed now).
        states = group_states(period, run=run)
        mine = manager_states(states, locked.client_id, locked.client_manager_id)
        blockers = [group_blocker(s) for s in mine if s.state != CURRENT]
        if blockers:
            raise InvoiceBlockedError(
                "Some job groups are not signed off, or changed since sign-off.",
                details={"blockers": blockers},
            )
        # 4. The draft is current: its sources AND its lines equal what a build would give now.
        sources = [
            s.signoff
            for s in InvoiceSource.objects.filter(invoice=locked).select_related("signoff")
        ]
        state, reasons = draft_state(sources, mine, active_signoffs(period))
        wanted_lines, _ = _lines_for(mine, locked)
        if state != CURRENT_STATE:
            raise InvoiceDraftStaleError(
                "This draft no longer matches the signed-off hours. Refresh it first.",
                details={"reasons": reasons},
            )
        if not _same(list(InvoiceLine.objects.filter(invoice=locked)), wanted_lines):
            raise InvoiceDraftStaleError(
                "This draft's lines no longer match the signed-off hours. Refresh it first.",
                details={"reasons": ["lines_changed"]},
            )
        lines = list(InvoiceLine.objects.filter(invoice=locked))
        if not lines:
            raise InvoiceNothingToBillError(
                "There are no hours to invoice.", details={"invoice_id": locked.pk}
            )
        # 5. Claim every session, once (a constraint). The savepoint keeps the outer transaction
        # usable long enough to say which sessions were already billed.
        try:
            with transaction.atomic():
                InvoiceSessionClaim.objects.bulk_create(
                    [InvoiceSessionClaim(session_id=x.session_id, invoice=locked) for x in lines]
                )
        except IntegrityError:
            taken = InvoiceSessionClaim.objects.filter(
                session_id__in=[x.session_id for x in lines]
            ).select_related("invoice")
            raise InvoiceSessionAlreadyBilledError(
                "Some sessions are already on an issued invoice.",
                details={
                    "session_ids": sorted(c.session_id for c in taken),
                    "invoice_numbers": sorted({c.invoice.number for c in taken}),
                },
            ) from None
        # 6. The number (the last lock), then freeze.
        issued_at = now()
        number = numbering.take_number(numbering.INVOICE_SERIES, issued_at)
        locked.totals = seconds_totals(lines)
        locked.number = number
        locked.status = InvoiceStatus.ISSUED
        locked.issued_by = user
        locked.issued_at = issued_at
        locked.payroll_run = run
        locked.save()
        return locked
