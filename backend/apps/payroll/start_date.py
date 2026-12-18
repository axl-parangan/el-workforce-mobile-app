"""The payroll start date (ADR 005): the first pay period paid through this system.

Attendance on earlier work dates was paid outside it. Payroll never picks it up,
judges it or lists it, and refuses a period that ends before the start date.
Reviews and corrections of those sessions stay allowed; they do not affect payroll.
"""

from __future__ import annotations

from datetime import date

from django.conf import settings
from django.core.checks import Error, register
from rest_framework import status

from common.exceptions import ApplicationError
from common.pay_periods import PayPeriod, period_for


class PayrollPeriodBeforeStartError(ApplicationError):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "payroll_period_before_start"


def payroll_start_date() -> date:
    return settings.PAYROLL_START_DATE


def is_before_start(period: PayPeriod) -> bool:
    """True when the whole period is before the start date (nothing in it is payable)."""
    return period.end < payroll_start_date()


def require_payable_period(period: PayPeriod) -> None:
    if is_before_start(period):
        start = payroll_start_date()
        raise PayrollPeriodBeforeStartError(
            f"Payroll starts with the period beginning {start}. "
            f"{period.start} to {period.end} was paid outside this system.",
            details={
                "period_start": period.start.isoformat(),
                "payroll_start_date": start.isoformat(),
            },
        )


def start_date_problem(start, setting: str = "PAYROLL_START_DATE") -> str | None:
    """Why ``start`` is not a valid pay-period start date for ``setting``, or None."""
    if not isinstance(start, date):
        return f"{setting} must be a date."
    first = period_for(start).start
    if first != start:
        return (
            f"{setting} {start} does not start a pay period. Periods are 14 days "
            f"from Sunday 2026-11-22; the period containing it starts on {first}."
        )
    return None


def signoff_gate_problem(start) -> str | None:
    """Why ``start`` is not a valid JOB_SIGNOFF_REQUIRED_FROM (None is valid: the gate is off)."""
    if start is None:
        return None
    return start_date_problem(start, "JOB_SIGNOFF_REQUIRED_FROM")


@register()
def check_payroll_start_date(app_configs, **kwargs):
    problem = start_date_problem(getattr(settings, "PAYROLL_START_DATE", None))
    if problem is None:
        return []
    return [
        Error(
            problem,
            hint="Set PAYROLL_START_DATE to the first day of a pay period, YYYY-MM-DD.",
            id="payroll.E001",
        )
    ]


@register()
def check_job_signoff_required_from(app_configs, **kwargs):
    problem = signoff_gate_problem(getattr(settings, "JOB_SIGNOFF_REQUIRED_FROM", None))
    if problem is None:
        return []
    return [
        Error(
            problem,
            hint="Set JOB_SIGNOFF_REQUIRED_FROM to the first day of a pay period, YYYY-MM-DD, "
            "or leave it empty to turn the job sign-off gate off.",
            id="payroll.E002",
        )
    ]
