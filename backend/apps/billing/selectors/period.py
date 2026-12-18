"""The period billing view (ADR 015): one row per (client, Client Manager) present in the period's
lines, sorted Client then Manager, with the invoice state and what blocks it; and the groups that
can't be invoiced, each with its fix. Blocks never hold back other rows.

Works with no payroll run, a draft run and an approved or paid run (payroll's ``group_states``
reads the right lines for each). Reads only; hours are never recalculated.
"""

from __future__ import annotations

from apps.billing.models import Invoice, InvoiceKind, InvoiceSource, InvoiceStatus
from apps.billing.selectors.differs import differs_reasons
from apps.billing.selectors.drafts import (
    CURRENT_STATE,
    blockers_for,
    manager_states,
    status_of,
    sum_totals,
)
from apps.jobs.models import Job, JobKind
from apps.payroll.models import PayrollRun
from apps.payroll.selectors.signoffs import (
    GroupState,
    active_signoffs,
    brief,
    group_states,
    period_run,
)
from apps.payroll.start_date import require_payable_period
from common.pay_periods import PayPeriod

NO_CLIENT_MANAGER = "no_client_manager"
NO_CLIENT = "no_client"
INTERNAL = "internal"

FIXES = {
    NO_CLIENT_MANAGER: ("Correct the sessions' Client Manager, then sign the groups off again."),
    NO_CLIENT: "Assign the job's client.",
    INTERNAL: "Internal jobs are never invoiced.",
}


def unbillable_reason(state: GroupState, job_kind: str) -> str | None:
    g = state.group
    if job_kind == JobKind.INTERNAL:
        return INTERNAL
    if g.client_id is None:
        return NO_CLIENT
    if g.client_uses_managers and g.client_manager_id is None:
        return NO_CLIENT_MANAGER
    return None


def _invoice_summary(invoice: Invoice, status, differs: list[str]) -> dict:
    return {
        "differs": bool(differs),
        "differs_reasons": differs,
        "id": invoice.pk,
        "status": invoice.status,
        "number": invoice.number,
        "totals": invoice.totals,
        "state": status.state if status else None,
        "state_reasons": status.reasons if status else [],
    }


def period_billing(period: PayPeriod) -> dict:
    require_payable_period(period)
    run: PayrollRun | None = period_run(period)
    states = group_states(period, run=run)
    active = active_signoffs(period)
    with_sessions = [s for s in states if s.session_count > 0]
    kinds = dict(
        Job.objects.filter(pk__in={s.group.job_id for s in with_sessions}).values_list("pk", "kind")
    )
    invoices = list(
        Invoice.objects.filter(period_start=period.start, kind=InvoiceKind.INVOICE)
        .exclude(status=InvoiceStatus.CREDITED)
        .select_related("client", "client_manager", "payroll_run")
    )
    sources: dict[int, list] = {}
    for source in InvoiceSource.objects.filter(invoice__in=invoices).select_related("signoff"):
        sources.setdefault(source.invoice_id, []).append(source.signoff)

    unbillable, keys = [], {}
    for state in with_sessions:
        reason = unbillable_reason(state, kinds.get(state.group.job_id, JobKind.CLIENT))
        g = state.group
        if reason:
            unbillable.append(
                {
                    **brief(state),
                    "reason": reason,
                    "fix": FIXES[reason],
                }
            )
            continue
        keys.setdefault(
            (g.client_id, g.client_manager_id),
            {
                "client": {
                    "id": g.client_id,
                    "name": g.client_name,
                    "uses_client_managers": g.client_uses_managers,
                },
                "client_manager": (
                    None
                    if g.client_manager_id is None
                    else {"id": g.client_manager_id, "name": g.client_manager_name}
                ),
            },
        )
    by_key = {(i.client_id, i.client_manager_id): i for i in invoices}
    for invoice in invoices:  # an invoice whose groups have all gone is still listed
        keys.setdefault(
            (invoice.client_id, invoice.client_manager_id),
            {
                "client": {
                    "id": invoice.client_id,
                    "name": invoice.client.name,
                    "uses_client_managers": invoice.client.uses_client_managers,
                },
                "client_manager": (
                    None
                    if invoice.client_manager_id is None
                    else {"id": invoice.client_manager_id, "name": invoice.client_manager.name}
                ),
            },
        )

    rows = []
    for (client_id, manager_id), head in keys.items():
        mine = manager_states(states, client_id, manager_id)
        invoice = by_key.get((client_id, manager_id))
        status = (
            status_of(invoice, sources.get(invoice.pk, []), states, active, run)
            if invoice
            else None
        )
        blockers = (
            blockers_for(mine, run) if invoice is None else (status.blockers if status else [])
        )
        issued = invoice is not None and invoice.status == InvoiceStatus.ISSUED
        differs = (
            differs_reasons(invoice, sources.get(invoice.pk, []), states, active) if issued else []
        )
        rows.append(
            {
                **head,
                "invoice_state": ("none" if invoice is None else "issued" if issued else "draft"),
                "invoice": _invoice_summary(invoice, status, differs) if invoice else None,
                "groups": [brief(s) for s in mine],
                "hours_in_period": sum_totals([s.totals for s in mine]),
                "blockers": blockers,
                "can_issue": bool(status and status.can_issue),
                "payroll_run_status": run.status if run else None,
            }
        )
    rows.sort(
        key=lambda r: (
            r["client"]["name"].casefold(),
            r["client"]["id"],
            r["client_manager"] is None,
            (r["client_manager"] or {}).get("name", "").casefold(),
        )
    )
    unbillable.sort(key=lambda u: (u["client_name"].casefold(), u["job_number"], u["job_id"]))
    return {
        "period_start": period.start,
        "period_end": period.end,
        "run": None if run is None else {"id": run.pk, "status": run.status},
        "rows": rows,
        "unbillable": unbillable,
    }


__all__ = ["CURRENT_STATE", "period_billing", "unbillable_reason"]
