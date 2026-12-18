"""Invoicing API input validation and output shaping (no business rules here).

Hours only: every figure is **seconds** plus hours to 2 decimals (strings), from the same
``hours_2dp`` as the TIME LOG export, applied once per figure. No rates, amounts or tax appear.
Dates and datetimes are ISO 8601 (company time); people are ``{id, name}``.
"""

from __future__ import annotations

from datetime import date

from rest_framework import serializers

from apps.billing.models import Invoice, InvoiceKind, InvoiceStatus
from apps.billing.selectors.drafts import DraftStatus
from apps.payroll.selectors.export import hours_2dp
from common.pay_periods import PayPeriod, period_for
from common.timezones import to_company_time


def hours(seconds: int) -> str:
    return format(hours_2dp(seconds), "f")


def figures(totals: dict) -> dict:
    """Seconds as stored, plus the displayed hours. Work Hours = payable - travel (= elapsed -
    lunch), Total Hours = payable."""
    elapsed, lunch, travel = (
        totals["elapsed_seconds"],
        totals["lunch_deduction_seconds"],
        totals["travel_seconds"],
    )
    payable = totals["payable_seconds"]
    return {
        "session_count": totals.get("session_count"),
        "elapsed_seconds": elapsed,
        "lunch_deduction_seconds": lunch,
        "travel_seconds": travel,
        "payable_seconds": payable,
        "work_hours": hours(elapsed - lunch),
        "travel_hours": hours(travel),
        "total_hours": hours(payable),
        "lunch_deducted_hours": hours(lunch),
    }


def _instant(value) -> str | None:
    return to_company_time(value).isoformat() if value else None


def person(user) -> dict | None:
    if user is None:
        return None
    employee = getattr(user, "employee", None)
    return {"id": user.pk, "name": user.get_full_name() or (employee.name if employee else "")}


def _encode(value):
    """Totals dicts inside blockers and rows become figures; dates become ISO strings."""
    if isinstance(value, dict):
        if {
            "elapsed_seconds",
            "lunch_deduction_seconds",
            "travel_seconds",
            "payable_seconds",
        } <= set(value):
            return figures(value)
        return {k: _encode(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_encode(v) for v in value]
    if isinstance(value, date):
        return value.isoformat()
    return value


class PeriodStartSerializer(serializers.Serializer):
    """``period_start``: the first day (a Sunday) of a pay period on the schedule."""

    period_start = serializers.DateField()

    def validate_period_start(self, value: date) -> PayPeriod:
        return aligned_period(value)


def aligned_period(value: date) -> PayPeriod:
    period = period_for(value)
    if period.start != value:
        raise serializers.ValidationError(
            f"{value} does not start a pay period. Periods are 14 days from Sunday 2026-11-22; "
            f"the period containing {value} starts on {period.start}."
        )
    return period


def aligned_period_or_400(value: date) -> PayPeriod:
    try:
        return aligned_period(value)
    except serializers.ValidationError as error:
        raise serializers.ValidationError({"period_start": error.detail}) from None


class DraftSerializer(serializers.Serializer):
    """Build a draft: ``client_manager_id`` is required and may be null (no Client Manager)."""

    client_id = serializers.IntegerField()
    client_manager_id = serializers.IntegerField(allow_null=True)
    period_start = serializers.DateField()

    def validate_period_start(self, value: date) -> PayPeriod:
        return aligned_period(value)


class CreditSerializer(serializers.Serializer):
    # Blank is checked by the service (400 with details on ``reason``).
    reason = serializers.CharField(allow_blank=True, trim_whitespace=True, max_length=2000)
    reissue = serializers.BooleanField(required=False, default=False)


class InvoiceFilterSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=InvoiceKind.values, required=False)
    period_start = serializers.DateField(required=False)
    client_id = serializers.IntegerField(required=False)
    status = serializers.ChoiceField(choices=InvoiceStatus.values, required=False)

    def validate_period_start(self, value: date) -> date:
        return aligned_period(value).start


def _credit_links(invoice: Invoice) -> dict:
    """ "Credited by CRN-..." on an original, "credits INV-..." on a credit note."""
    note = getattr(invoice, "credit_note", None)
    original = invoice.credits if invoice.credits_id else None
    return {
        "credited_by": (
            None
            if note is None
            else {"id": note.pk, "number": note.number, "reason": note.credit_reason}
        ),
        "credits": (None if original is None else {"id": original.pk, "number": original.number}),
        "credit_reason": invoice.credit_reason,
    }


def invoice_data(invoice: Invoice, differs: list[str] | None = None) -> dict:
    """An invoice without lines (list rows and the head of the detail). ``differs`` lists why an
    issued, uncredited invoice no longer matches the current hours (computed live)."""
    manager = invoice.client_manager
    return {
        **_credit_links(invoice),
        "differs": bool(differs),
        "differs_reasons": differs or [],
        "id": invoice.pk,
        "kind": invoice.kind,
        "status": invoice.status,
        "number": invoice.number,
        "client": {"id": invoice.client_id, "name": invoice.client_name or invoice.client.name},
        "client_manager": (
            None
            if invoice.client_manager_id is None
            else {
                "id": invoice.client_manager_id,
                "name": invoice.client_manager_name or manager.name,
            }
        ),
        "period_start": invoice.period_start.isoformat(),
        "period_end": invoice.period_end.isoformat(),
        "totals": figures(_totals(invoice.totals)),
        "created_by": person(invoice.created_by),
        "created_at": _instant(invoice.created_at),
        "issued_by": person(invoice.issued_by),
        "issued_at": _instant(invoice.issued_at),
    }


def _totals(raw: dict) -> dict:
    zero = {
        "session_count": 0,
        "elapsed_seconds": 0,
        "lunch_deduction_seconds": 0,
        "travel_seconds": 0,
        "payable_seconds": 0,
    }
    return {**zero, **raw}


def status_data(status: DraftStatus | None) -> dict:
    if status is None:
        return {"state": None, "state_reasons": [], "blockers": [], "can_issue": False}
    return {
        "state": status.state,
        "state_reasons": status.reasons,
        "blockers": _encode(status.blockers),
        "can_issue": status.can_issue,
    }


def detail_data(detail: dict) -> dict:
    invoice: Invoice = detail["invoice"]
    run = detail["run"]
    return {
        **invoice_data(invoice, detail["differs"]),
        "payroll_run": None if run is None else {"id": run.pk, "status": run.status},
        "sources": [
            {
                "signoff_id": s.signoff_id,
                "job_id": s.job_id,
                "job_number": s.job.job_number,
            }
            for s in detail["sources"]
        ],
        "jobs": [
            {
                "job_id": job["job_id"],
                "job_number": job["job_number"],
                "totals": figures(job["totals"]),
                "lines": [
                    {
                        "session_id": row["line"].session_id,
                        "work_date": row["line"].work_date.isoformat(),
                        "employee_name": row["line"].employee_name,
                        "start": _instant(row["line"].start),
                        "finish": _instant(row["line"].finish),
                        "prior_period": row["prior_period"],
                        "corrected": row["line"].corrected,
                        **figures({**_totals({}), **_line_totals(row["line"])}),
                    }
                    for row in job["lines"]
                ],
            }
            for job in detail["jobs"]
        ],
        "total": figures(detail["totals"]),
        **status_data(detail["status"]),
    }


def _line_totals(line) -> dict:
    return {
        "session_count": 1,
        "elapsed_seconds": line.elapsed_seconds,
        "lunch_deduction_seconds": line.lunch_deduction_seconds,
        "travel_seconds": line.travel_seconds,
        "payable_seconds": line.payable_seconds,
    }


def period_data(view: dict) -> dict:
    rows = []
    for row in view["rows"]:
        rows.append(
            {
                **{
                    k: v
                    for k, v in row.items()
                    if k not in ("invoice", "groups", "hours_in_period")
                },
                "invoice": (
                    None
                    if row["invoice"] is None
                    else {**row["invoice"], "totals": figures(_totals(row["invoice"]["totals"]))}
                ),
                "groups": _encode(row["groups"]),
                "hours_in_period": figures(row["hours_in_period"]),
                "blockers": _encode(row["blockers"]),
            }
        )
    return {
        "period_start": view["period_start"].isoformat(),
        "period_end": view["period_end"].isoformat(),
        "run": view["run"],
        "rows": rows,
        "unbillable": _encode(view["unbillable"]),
    }
