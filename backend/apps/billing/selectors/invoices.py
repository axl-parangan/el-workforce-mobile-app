"""One invoice for display and export (ADR 015): lines grouped by job, subtotals, the draft's live
state and blockers, and the CSV in the TIME LOG layout.

Seconds are the unit of record. Job subtotals and the invoice total are sums of seconds, rounded to
hours once (A3), so a displayed total can differ from the sum of its displayed lines by up to 0.01 h
per line, as the TIME LOG already notes. Lines from before the period start are flagged
``prior_period`` (A4).
"""

from __future__ import annotations

from collections import defaultdict

from django.utils.text import slugify

from apps.billing.models import Invoice, InvoiceKind, InvoiceLine, InvoiceSource, InvoiceStatus
from apps.billing.selectors.differs import differs_reasons, is_candidate
from apps.billing.selectors.drafts import seconds_totals, status_of
from apps.payroll.selectors.export import TIMELOG_COLUMNS, corrected_text, timelog_row
from apps.payroll.selectors.signoffs import active_signoffs, group_states, period_run
from common.csv_safety import csv_text
from common.pay_periods import PayPeriod

PRIOR_PERIOD_NOTE = "Prior period"


def sorted_lines(lines) -> list[InvoiceLine]:
    """Job#, then Date, Employee, Start (the detail order, I13)."""
    return sorted(
        lines,
        key=lambda x: (
            x.job_number,
            x.work_date,
            x.employee_name.casefold(),
            x.start.timestamp() if x.start else 0.0,
            x.session_id,
        ),
    )


def is_prior_period(line: InvoiceLine, invoice: Invoice) -> bool:
    return line.work_date < invoice.period_start


def invoice_detail(invoice: Invoice) -> dict:
    """The invoice with its lines grouped by job, totals and (for a draft) state and blockers."""
    period = PayPeriod(invoice.period_start, invoice.period_end)
    run = period_run(period)
    lines = sorted_lines(InvoiceLine.objects.filter(invoice=invoice))
    sources = list(InvoiceSource.objects.filter(invoice=invoice).select_related("signoff", "job"))
    by_job: dict[int, list[InvoiceLine]] = defaultdict(list)
    for line in lines:
        by_job[line.job_id].append(line)
    jobs = [
        {
            "job_id": job_id,
            "job_number": rows[0].job_number,
            "totals": seconds_totals(rows),
            "lines": [
                {"line": line, "prior_period": is_prior_period(line, invoice)} for line in rows
            ],
        }
        for job_id, rows in sorted(by_job.items(), key=lambda kv: (kv[1][0].job_number, kv[0]))
    ]
    status = None
    differs: list[str] = []
    if is_candidate(invoice) or (
        invoice.kind == InvoiceKind.INVOICE and invoice.status == InvoiceStatus.DRAFT
    ):
        states, active = group_states(period, run=run), active_signoffs(period)
        signoffs = [s.signoff for s in sources]
        if invoice.status == InvoiceStatus.DRAFT:
            status = status_of(invoice, signoffs, states, active, run)
        else:
            differs = differs_reasons(invoice, signoffs, states, active)
    return {
        "invoice": invoice,
        "run": run,
        "sources": sources,
        "jobs": jobs,
        "totals": seconds_totals(lines),
        "status": status,
        "differs": differs,
    }


def export_filename(invoice: Invoice) -> str:
    """``{number or DRAFT}_{client}_{manager or no-manager}_{period start}.csv``, ASCII."""
    prefix = invoice.number or "DRAFT"
    client = slugify(invoice.client_name) or "client"
    manager = slugify(invoice.client_manager_name) or "no-manager"
    return f"{prefix}_{client}_{manager}_{invoice.period_start.isoformat()}.csv"


def invoice_csv(invoice: Invoice) -> tuple[str, str]:
    """(file name, CSV text without the BOM): the TIME LOG columns, header in row 1, one row per
    line sorted Job#, Employee, Date, Start. The number, client, manager and period are in the file
    name, not in extra rows, and there are no totals (they live in the app)."""
    lines = sorted(
        InvoiceLine.objects.filter(invoice=invoice),
        key=lambda x: (
            x.job_number,
            x.employee_name.casefold(),
            x.work_date,
            x.start.timestamp() if x.start else 0.0,
            x.session_id,
        ),
    )
    rows = [list(TIMELOG_COLUMNS)] + [
        timelog_row(
            work_date=line.work_date,
            client_name=invoice.client_name,
            manager_name=invoice.client_manager_name,
            job_number=line.job_number,
            employee_name=line.employee_name,
            start=line.start,
            finish=line.finish,
            elapsed_seconds=line.elapsed_seconds,
            lunch_deduction_seconds=line.lunch_deduction_seconds,
            travel_seconds=line.travel_seconds,
            notes=PRIOR_PERIOD_NOTE if is_prior_period(line, invoice) else "",
            corrected=corrected_text(line.corrected),
            session_id=line.session_id,
        )
        for line in lines
    ]
    return export_filename(invoice), csv_text(rows)
