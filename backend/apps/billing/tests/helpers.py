"""Shared builders for the invoicing tests: attendance, sign-offs, payroll runs, issued invoices."""

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from apps.billing.models import Invoice, InvoiceStatus
from apps.payroll.services import runs
from apps.payroll.services import signoffs as so
from apps.timekeeping.models import WorkSession
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.tests.test_client_manager_clockin import DAY
from common.pay_periods import period_for

TORONTO = ZoneInfo("America/Toronto")
PERIOD = period_for(DAY)  # 2026-11-22 .. 2026-12-05
NOW = datetime(2026, 12, 9, 12, tzinfo=TORONTO)
REASON = "The time was for the other manager."


def at(day, hhmm):
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


def work(employee, job, start, end, *, cm=None, day=DAY):
    """A closed session on ``day`` from ``start`` to ``end``; ``cm`` is the manager chosen."""
    for action, hhmm in (("clock_in", start), ("clock_out", end)):
        extra = {"client_manager_id": cm.pk} if (cm is not None and action == "clock_in") else {}
        record_attendance(
            actor=employee.user,
            event=AttendanceEvent(
                event_id=uuid.uuid4(),
                action_type=action,
                job=job,
                captured_at=at(day, hhmm),
                **extra,
            ),
        )
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


def sign(job, cm, user, period=PERIOD):
    return so.sign_off(job, cm, period, user)


def approve_run(admin_user, manager_user, period=PERIOD):
    run = runs.create_draft(period, manager_user)
    runs.approve(run, admin_user)
    return run


def move_session(session, cm, actor):
    """A Client Manager correction (pay-neutral)."""
    return svc.direct_correction(
        actor=actor,
        session_id=session.pk,
        kind="client_manager",
        requested_client_manager_id=cm.pk,
        reason=REASON,
    )


def issued_invoice(client, manager, run, user, number="INV-2026-0001", period=PERIOD):
    """An issued invoice made directly (issuing itself is CP-11d)."""
    return Invoice.objects.create(
        client=client,
        client_manager=manager,
        period_start=period.start,
        period_end=period.end,
        status=InvoiceStatus.ISSUED,
        number=number,
        issued_at=NOW,
        issued_by=user,
        payroll_run=run,
        created_by=user,
    )
