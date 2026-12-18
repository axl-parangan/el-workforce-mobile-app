"""Does an issued invoice still match the current hours? (ADR 015, "Differs from current hours")

Computed live, never stored, by comparing the invoice's sources with the manager's current group
states (payroll's ``group_states``): an issued invoice keeps its own copy, so this only *reports*.
The fix is always to credit the invoice and reissue. Reasons:

- ``signoff_revoked``: a source sign-off was revoked and nothing replaced it;
- ``signoff_replaced``: a source sign-off was re-signed;
- ``hours_changed``: a source group is now stale (its hours differ from the sign-off);
- ``group_added``: a group of this client, manager and period exists that isn't on the invoice
  (including a job that moved into the client after issue);
- ``group_removed``: a source group is no longer in the period's lines;
- ``payroll_reopened``: the run the invoice was issued against is no longer approved or paid.

Never reported for a draft, a credit note or a credited invoice.
"""

from __future__ import annotations

from collections import defaultdict

from apps.billing.models import Invoice, InvoiceKind, InvoiceSource, InvoiceStatus
from apps.billing.selectors.drafts import manager_states
from apps.payroll.models import LOCKED_STATUSES, JobPeriodSignOff, SignOffStatus
from apps.payroll.selectors.signoffs import (
    CURRENT,
    GroupKey,
    GroupState,
    active_signoffs,
    group_states,
    period_run,
)
from common.pay_periods import PayPeriod


def is_candidate(invoice: Invoice) -> bool:
    return invoice.kind == InvoiceKind.INVOICE and invoice.status == InvoiceStatus.ISSUED


def differs_reasons(
    invoice: Invoice,
    sources: list[JobPeriodSignOff],
    states: list[GroupState],
    active: dict[GroupKey, JobPeriodSignOff],
) -> list[str]:
    """Why an issued, uncredited invoice differs from the current hours (empty: it matches)."""
    if not is_candidate(invoice):
        return []
    mine = {
        s.group.key: s for s in manager_states(states, invoice.client_id, invoice.client_manager_id)
    }
    reasons: list[str] = []
    if invoice.payroll_run is None or invoice.payroll_run.status not in LOCKED_STATUSES:
        reasons.append("payroll_reopened")
    source_keys = set()
    for sg in sources:
        key = (sg.job_id, sg.client_manager_id)
        source_keys.add(key)
        if sg.status == SignOffStatus.REVOKED:
            reasons.append("signoff_replaced" if key in active else "signoff_revoked")
        elif key not in mine:
            reasons.append("group_removed")
        elif mine[key].state != CURRENT:
            reasons.append("hours_changed")
    if set(mine) - source_keys:
        reasons.append("group_added")
    return list(dict.fromkeys(reasons))


def differs_for(invoices: list[Invoice]) -> dict[int, list[str]]:
    """Reasons per invoice id for the issued, uncredited invoices among ``invoices`` (others: none).

    One payroll read per distinct period, whatever the number of employees or jobs."""
    candidates = [i for i in invoices if is_candidate(i)]
    result: dict[int, list[str]] = {i.pk: [] for i in invoices}
    if not candidates:
        return result
    sources: dict[int, list[JobPeriodSignOff]] = defaultdict(list)
    for source in InvoiceSource.objects.filter(invoice__in=candidates).select_related("signoff"):
        sources[source.invoice_id].append(source.signoff)
    by_period: dict = defaultdict(list)
    for invoice in candidates:
        by_period[(invoice.period_start, invoice.period_end)].append(invoice)
    for (start, end), group in by_period.items():
        period = PayPeriod(start, end)
        run = period_run(period)
        states = group_states(period, run=run)
        active = active_signoffs(period)
        for invoice in group:
            result[invoice.pk] = differs_reasons(invoice, sources[invoice.pk], states, active)
    return result
