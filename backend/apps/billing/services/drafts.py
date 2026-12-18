"""Invoice drafts (ADR 015): build or refresh the one open draft of (client, Client Manager, pay
period), and discard it. No issuing, numbering or credit here (CP-11d, CP-11e).

Hours are never recalculated: the lines are copies of the **current, active sign-offs'** snapshots
(ADR 014) of the manager's job groups in the period's lines, plus display fields. A group that is
unsigned or stale is a blocker, not a line.

Locks (ADR 015): the shared payroll lock, then Client, Client Manager, Invoice. Two Admins building
the same key therefore take turns, and the second refreshes the first's draft.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction

from apps.accounts.models import User
from apps.billing.errors import (
    InvoiceExistsError,
    InvoiceManagerInvalidError,
    InvoiceNoClientManagerError,
    InvoiceNotDraftError,
    InvoiceNothingToBillError,
)
from apps.billing.models import (
    Invoice,
    InvoiceKind,
    InvoiceLine,
    InvoiceSource,
    InvoiceStatus,
)
from apps.billing.selectors.drafts import manager_states, seconds_totals
from apps.clients.models import Client, ClientManager
from apps.payroll.locks import lock_payroll_shared
from apps.payroll.selectors.signoffs import CURRENT, group_states, period_run
from apps.payroll.start_date import require_payable_period
from apps.timekeeping.models import WorkSession
from apps.timekeeping.selectors.attendance import with_session_times
from common.pay_periods import PayPeriod

_LINE_FIELDS = (
    "session_id",
    "job_id",
    "signoff_id",
    "work_date",
    "job_number",
    "employee_name",
    "start",
    "finish",
    "elapsed_seconds",
    "lunch_deduction_seconds",
    "travel_seconds",
    "payable_seconds",
    "corrected",
)


@dataclass(frozen=True)
class Built:
    invoice: Invoice
    created: bool


def _validate(client: Client, client_manager: ClientManager | None) -> None:
    if client_manager is None:
        if client.uses_client_managers:
            raise InvoiceNoClientManagerError(
                "This client uses Client Managers, so an invoice needs one. Hours with no Client "
                "Manager can't be invoiced: correct the sessions' Client Manager, then sign off "
                "again.",
                details={"client_id": client.pk},
            )
    elif client_manager.client_id != client.pk or not client.uses_client_managers:
        raise InvoiceManagerInvalidError(
            "That Client Manager does not belong to this client.",
            details={"client_id": client.pk, "client_manager_id": client_manager.pk},
        )


def _lines_for(period_states, invoice: Invoice) -> tuple[list[InvoiceLine], list[InvoiceSource]]:
    """Lines and sources from the current sign-offs; display fields come from one read."""
    current = [s for s in period_states if s.state == CURRENT]
    session_ids = [row["session_id"] for s in current for row in s.signoff.snapshot["sessions"]]
    display = {
        row["pk"]: row
        for row in with_session_times(WorkSession.objects.filter(pk__in=session_ids)).values(
            "pk", "assignment__employee__name", "clock_in_at", "clock_out_at", "is_corrected"
        )
    }
    lines, sources = [], []
    for state in current:
        group, signoff = state.group, state.signoff
        sources.append(InvoiceSource(invoice=invoice, signoff=signoff, job_id=group.job_id))
        for row in signoff.snapshot["sessions"]:
            shown = display[row["session_id"]]
            lines.append(
                InvoiceLine(
                    invoice=invoice,
                    session_id=row["session_id"],
                    job_id=group.job_id,
                    signoff=signoff,
                    work_date=_date(row["work_date"]),
                    job_number=group.job_number,
                    employee_name=shown["assignment__employee__name"],
                    start=shown["clock_in_at"],
                    finish=shown["clock_out_at"],
                    elapsed_seconds=row["elapsed_seconds"],
                    lunch_deduction_seconds=row["lunch_deduction_seconds"],
                    travel_seconds=row["travel_seconds"],
                    payable_seconds=row["payable_seconds"],
                    # The TIME LOG's "Corrected": the same ``is_corrected`` annotation payroll uses.
                    corrected=bool(shown["is_corrected"]),
                )
            )
    return lines, sources


def _date(text: str):
    from datetime import date

    return date.fromisoformat(text)


def _same(existing: list[InvoiceLine], wanted: list[InvoiceLine]) -> bool:
    def key(line):
        return tuple(getattr(line, f) for f in _LINE_FIELDS)

    return sorted(map(key, existing)) == sorted(map(key, wanted))


def build_draft(
    client: Client, client_manager: ClientManager | None, period: PayPeriod, user: User
) -> Built:
    """Create the draft for (client, client_manager, period), or refresh the existing one in place.

    Idempotent: with nothing changed the lines and sources keep their rows. Refusals:
    ``invoice_no_client_manager``, ``invoice_manager_invalid``, ``invoice_nothing_to_bill`` (400),
    ``payroll_period_before_start`` (400) and ``invoice_exists`` (409, an issued invoice that isn't
    credited exists)."""
    _validate(client, client_manager)
    require_payable_period(period)
    manager_id = client_manager.pk if client_manager else None
    with transaction.atomic():
        lock_payroll_shared()
        Client.objects.select_for_update(no_key=True).get(pk=client.pk)
        if client_manager is not None:
            ClientManager.objects.select_for_update(no_key=True).get(pk=client_manager.pk)
        open_ones = list(
            Invoice.objects.select_for_update().filter(
                kind=InvoiceKind.INVOICE,
                client=client,
                client_manager_id=manager_id,
                period_start=period.start,
                status__in=(InvoiceStatus.DRAFT, InvoiceStatus.ISSUED),
            )
        )
        existing = open_ones[0] if open_ones else None
        if existing is not None and existing.status == InvoiceStatus.ISSUED:
            raise InvoiceExistsError(
                f"An issued invoice already exists for this client, Client Manager and period "
                f"({existing.number}). Credit it before building a new one.",
                details={"invoice_id": existing.pk, "number": existing.number},
            )
        mine = manager_states(group_states(period, run=period_run(period)), client.pk, manager_id)
        if not mine:
            raise InvoiceNothingToBillError(
                "This Client Manager has no hours in this pay period.",
                details={"client_id": client.pk, "client_manager_id": manager_id},
            )
        created = existing is None
        invoice = existing or Invoice(
            kind=InvoiceKind.INVOICE,
            status=InvoiceStatus.DRAFT,
            client=client,
            client_manager=client_manager,
            period_start=period.start,
            period_end=period.end,
            created_by=user,
        )
        invoice.client_name = client.name
        invoice.client_manager_name = client_manager.name if client_manager else ""
        invoice.save()
        wanted_lines, wanted_sources = _lines_for(mine, invoice)
        invoice.totals = seconds_totals(wanted_lines)
        invoice.save()
        have_lines = list(InvoiceLine.objects.filter(invoice=invoice))
        have_sources = set(
            InvoiceSource.objects.filter(invoice=invoice).values_list("signoff_id", flat=True)
        )
        if not (
            _same(have_lines, wanted_lines)
            and have_sources == {s.signoff_id for s in wanted_sources}
        ):
            InvoiceLine.objects.filter(invoice=invoice).delete()
            InvoiceSource.objects.filter(invoice=invoice).delete()
            InvoiceSource.objects.bulk_create(wanted_sources)
            InvoiceLine.objects.bulk_create(wanted_lines)
        return Built(invoice, created)


def refresh(invoice: Invoice, user: User) -> Built:
    """Rebuild a draft from the manager's current sign-offs (``build_draft`` for its key)."""
    if invoice.kind != InvoiceKind.INVOICE or invoice.status != InvoiceStatus.DRAFT:
        raise InvoiceNotDraftError(
            "Only a draft invoice can be refreshed.", details={"status": invoice.status}
        )
    return build_draft(
        invoice.client,
        invoice.client_manager,
        PayPeriod(invoice.period_start, invoice.period_end),
        user,
    )


def discard_draft(invoice: Invoice) -> None:
    """Delete a draft with its lines and sources."""
    with transaction.atomic():
        locked = Invoice.objects.select_for_update().filter(pk=invoice.pk).first()
        if (
            locked is None
            or locked.kind != InvoiceKind.INVOICE
            or locked.status != InvoiceStatus.DRAFT
        ):
            raise InvoiceNotDraftError(
                "Only a draft invoice can be discarded.",
                details={"status": locked.status if locked else None},
            )
        InvoiceLine.objects.filter(invoice=locked).delete()
        InvoiceSource.objects.filter(invoice=locked).delete()
        locked.delete()
