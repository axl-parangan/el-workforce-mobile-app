"""Payroll API input validation and output shaping (no business rules here).

Decimals are sent as strings: hours and rates with 4 decimals, money with 2.
Dates and datetimes are ISO 8601. People are ``{id, name}`` only.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from rest_framework import serializers

from apps.payroll.models import JobPeriodSignOff, PayrollRun, PayrollRunEvent
from apps.payroll.redaction import strip_money
from apps.payroll.selectors.signoffs import WARNING_NO_CLIENT_MANAGER, GroupState, brief
from apps.payroll.services.runs import approvable_from
from common.pay_periods import PayPeriod, period_for

HOURS = Decimal("0.0001")
MONEY = Decimal("0.01")
_FOUR_DECIMALS = {"hours_paid", "hourly_rate", "hourly_rates"}


class PeriodStartSerializer(serializers.Serializer):
    """``period_start``: the first day (a Sunday) of a pay period on the schedule."""

    period_start = serializers.DateField()

    def validate_period_start(self, value: date) -> PayPeriod:
        period = period_for(value)
        if period.start != value:
            raise serializers.ValidationError(
                f"{value} does not start a pay period. Periods are 14 days from Sunday "
                f"2026-11-22; the period containing {value} starts on {period.start}."
            )
        return period


class ReopenSerializer(serializers.Serializer):
    # Blank is checked by the service (400 with details on ``reason``).
    reason = serializers.CharField(allow_blank=True, trim_whitespace=True, max_length=2000)


class ExportSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=("summary", "detail", "timelog"), default="summary")


class AroundSerializer(serializers.Serializer):
    around = serializers.DateField(required=False)


def _encode(value, key: str | None = None):
    if isinstance(value, dict):
        return {k: _encode(v, k) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_encode(v, key) for v in value]
    if isinstance(value, Decimal):
        return str(value.quantize(HOURS if key in _FOUR_DECIMALS else MONEY))
    if isinstance(value, datetime):
        return serializers.DateTimeField().to_representation(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def person(user) -> dict | None:
    if user is None:
        return None
    employee = getattr(user, "employee", None)
    return {"id": user.pk, "name": user.get_full_name() or (employee.name if employee else "")}


def run_data(run: PayrollRun) -> dict:
    """The run itself: identity, period, status and who did what (no lines)."""
    return {
        "id": run.pk,
        "period_start": run.period_start.isoformat(),
        "period_end": run.period_end.isoformat(),
        "status": run.status,
        "created_by": person(run.created_by),
        "created_at": _encode(run.created_at),
        "approved_by": person(run.approved_by),
        "approved_at": _encode(run.approved_at),
        "paid_at": _encode(run.paid_at),
        "approvable_from": _encode(approvable_from(run.period_end)),
    }


def run_list_data(run: PayrollRun, *, show_pay: bool = True) -> dict:
    """A list row: the run plus totals annotated by the list query."""
    return strip_money(
        {
            **run_data(run),
            "line_count": run.line_count,
            "payable_seconds": run.total_payable_seconds or 0,
            "final_amount": _encode(run.total_final_amount or Decimal(0)),
        },
        show_pay=show_pay,
    )


def summary_data(summary: dict, *, show_pay: bool = True) -> dict:
    """A preview or run summary, encoded. ``excluded`` is passed through only if present.
    Without ``show_pay`` (``payroll.view_pay``) every money key is removed."""
    data = {key: value for key, value in summary.items() if key not in ("run_id", "status")}
    return strip_money(_encode(data), show_pay=show_pay)


def event_data(event: PayrollRunEvent, *, show_pay: bool = True) -> dict:
    return strip_money(
        {
            "id": event.pk,
            "action": event.action,
            "user": person(event.user),
            "at": _encode(event.at),
            "reason": event.reason,
            "summary_totals": event.summary_totals,
        },
        show_pay=show_pay,
    )


class SignOffSerializer(serializers.Serializer):
    """Sign off a job group: ``client_manager_id`` is required and may be null (no manager)."""

    job_id = serializers.IntegerField()
    client_manager_id = serializers.IntegerField(allow_null=True)
    period_start = serializers.DateField()

    def validate_period_start(self, value: date) -> PayPeriod:
        return PeriodStartSerializer().validate_period_start(value)


class RevokeSerializer(serializers.Serializer):
    # Blank is checked by the service (400 with details on ``reason``).
    reason = serializers.CharField(allow_blank=True, trim_whitespace=True, max_length=2000)


def signoff_data(signoff: JobPeriodSignOff) -> dict:
    """A sign-off: who, when, its hours (never money) and, if revoked, who and why."""
    job = signoff.job
    manager = signoff.client_manager
    return _encode(
        {
            "id": signoff.pk,
            "status": signoff.status,
            "job": {"id": job.pk, "job_number": job.job_number},
            "client_manager": None if manager is None else {"id": manager.pk, "name": manager.name},
            "period_start": signoff.period_start,
            "period_end": signoff.period_end,
            "signed_by": person(signoff.signed_by),
            "signed_at": signoff.signed_at,
            "totals": signoff.totals,
            "includes_own_sessions": signoff.includes_own_sessions,
            "warning": (
                WARNING_NO_CLIENT_MANAGER
                if manager is None and job.client_id and job.client.uses_client_managers
                else None
            ),
            "revoked_by": person(signoff.revoked_by),
            "revoked_at": signoff.revoked_at,
            "revoke_reason": signoff.revoke_reason,
        }
    )


def group_state_data(state: GroupState) -> dict:
    return {
        **brief(state),
        "signoff": None if state.signoff is None else signoff_data(state.signoff),
    }
