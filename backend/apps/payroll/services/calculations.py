"""Pay calculations (ADR 005). Pure: nothing here reads or writes the database.

- ``calculate_hourly_pay``: hours x rate, rounded once to cents.
- ``calculate_workday_hours``: one employee-day's elapsed, lunch, travel and
  payable time, in whole seconds.
- ``evaluate_workday``: which sessions of a day count (closed and not
  rejected) and whether the day is complete (ADR 005, CB9).
- ``calculate_workday_lines``: one employee-day turned into per-session
  payroll line values (R7), with hours rounded to 4 decimals so that the day's
  lines add up exactly.

TODO: daily and fixed/task calculations. Pending business rules: what makes
a qualifying day, how fixed tasks are approved, breaks and overtime
(see docs/development/open-questions.md).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from apps.timekeeping.models import ReviewStatus, SessionExceptionFlag, SessionStatus

from .money import round_money

SECONDS_PER_HOUR = Decimal(3600)
#: Deducted once per employee per workday finished with an unpaid lunch (approved 2026-12-09).
UNPAID_LUNCH_DEDUCTION_SECONDS = 30 * 60
LUNCH_PAID = "paid"
LUNCH_UNPAID = "unpaid"
#: ``hours_paid`` is stored with 4 decimals: one unit is 0.0001 h, i.e. 0.36 s.
HOURS_QUANTUM = Decimal("0.0001")

INCOMPLETE_OPEN_SESSION = "open_session"
INCOMPLETE_CLOCK_OUT_REJECTED = "clock_out_rejected"
INCOMPLETE_CORRECTION_PENDING = "correction_pending"


def seconds_to_hours(seconds: int) -> Decimal:
    """Hours for a whole number of seconds, at full Decimal precision (not rounded)."""
    return Decimal(seconds) / SECONDS_PER_HOUR


def calculate_hourly_pay(*, approved_hours: Decimal, hourly_rate: Decimal) -> Decimal:
    """Approved payable hours x hourly rate, rounded once at the end."""
    for name, value in (("approved_hours", approved_hours), ("hourly_rate", hourly_rate)):
        if not isinstance(value, Decimal):
            raise TypeError(f"{name} must be a Decimal, got {type(value).__name__}")
        if value < 0:
            raise ValueError(f"{name} must not be negative")
    return round_money(approved_hours * hourly_rate)


# --- One workday's time -------------------------------------------------------------------


@dataclass(frozen=True)
class WorkdayHours:
    """One employee's time for one workday, with every component kept separate.

    Kept in whole seconds, so the components always add up exactly; the
    ``*_hours`` properties give Decimal hours at full precision.

    - ``elapsed_seconds``: actual attendance, summed over the day's sessions
      (every job). Punch and session times are never altered.
    - ``lunch_deduction_seconds``: 30 minutes on a workday finished with an
      **unpaid** lunch, capped at the elapsed time. Zero for a paid lunch and
      for a day without a closure.
    - ``travel_seconds``: travel to the sites, answered at each clock-out
      (approved 2026-12-09). Added after the lunch deduction.
    - ``payable_seconds`` = elapsed - lunch deduction + travel.
    """

    elapsed_seconds: int
    lunch_deduction_seconds: int
    travel_seconds: int
    payable_seconds: int

    @property
    def elapsed_hours(self) -> Decimal:
        return seconds_to_hours(self.elapsed_seconds)

    @property
    def lunch_deduction_hours(self) -> Decimal:
        return seconds_to_hours(self.lunch_deduction_seconds)

    @property
    def travel_hours(self) -> Decimal:
        return seconds_to_hours(self.travel_seconds)

    @property
    def payable_hours(self) -> Decimal:
        return seconds_to_hours(self.payable_seconds)


def calculate_workday_hours(
    *, session_durations: Iterable[timedelta], lunch: str | None, travel_seconds: int = 0
) -> WorkdayHours:
    """Payable time for one workday (lunch rule approved 2026-12-09, replacing 2026-11-21).

    ``lunch`` is the day's **effective** lunch (an approved lunch correction, else the
    choice recorded when the day was finished), or None when the day was never
    explicitly finished (or no eligible session remains). The deduction
    applies once per workday, however many sessions or jobs it had:

        unpaid lunch:   payable = elapsed - min(30 min, elapsed) + travel
        paid lunch:     payable = elapsed + travel   (no deduction, no credit)
        no closure:     payable = elapsed + travel

    Each session's duration counts in whole seconds (fractions are dropped).
    """
    if lunch not in (None, LUNCH_PAID, LUNCH_UNPAID):
        raise ValueError(f"Unknown lunch choice: {lunch!r}")
    if not isinstance(travel_seconds, int) or travel_seconds < 0:
        raise ValueError("travel_seconds must be a non-negative integer")
    elapsed = 0
    for duration in session_durations:
        elapsed += _whole_seconds(duration)
    deduction = min(UNPAID_LUNCH_DEDUCTION_SECONDS, elapsed) if lunch == LUNCH_UNPAID else 0
    return WorkdayHours(
        elapsed_seconds=elapsed,
        lunch_deduction_seconds=deduction,
        travel_seconds=travel_seconds,
        payable_seconds=elapsed - deduction + travel_seconds,
    )


def _whole_seconds(duration: timedelta) -> int:
    if not isinstance(duration, timedelta):
        raise TypeError(f"session durations must be timedelta, got {type(duration).__name__}")
    if duration < timedelta(0):
        raise ValueError("session durations must not be negative")
    return int(duration.total_seconds())


# --- Which sessions of a day count ------------------------------------------------------------

_DECIDED = (ReviewStatus.APPROVED, ReviewStatus.REJECTED)


@dataclass(frozen=True)
class SessionFacts:
    """What the payroll rules read from one work session."""

    id: int
    session_status: str
    review_status: str
    exception_flags: tuple[str, ...]
    clock_in_at: datetime | None
    clock_out_at: datetime | None
    #: Travel answered at the accepted clock-out that closed the session (None = 0).
    travel_minutes: int | None = None
    #: A correction of this session is waiting for a decision (ADR 013).
    has_pending_correction: bool = False
    #: An approved clock_out or close_open_session correction exists (ADR 013, Q1).
    has_clock_out_correction: bool = False

    @property
    def is_rejected(self) -> bool:
        return self.review_status == ReviewStatus.REJECTED

    @property
    def elapsed_seconds(self) -> int:
        return _whole_seconds(self.clock_out_at - self.clock_in_at)

    @property
    def travel_seconds(self) -> int:
        return (self.travel_minutes or 0) * 60

    def incomplete_reasons(self) -> list[str]:
        """Why this session holds its day back (empty when it does not).

        - ``open_session``: not closed yet.
        - ``clock_out_rejected``: a refused clock-out not yet resolved, either by
          a review decision (R4) or by an approved clock_out / close_open_session
          correction (ADR 013, Q1). A clock_in correction does not resolve it.
        - ``correction_pending``: a correction is waiting for a decision.
        """
        reasons = []
        if self.session_status != SessionStatus.CLOSED:
            reasons.append(INCOMPLETE_OPEN_SESSION)
        elif (
            SessionExceptionFlag.CLOCK_OUT_REJECTED in self.exception_flags
            and self.review_status not in _DECIDED
            and not self.has_clock_out_correction
        ):
            reasons.append(INCOMPLETE_CLOCK_OUT_REJECTED)
        if self.has_pending_correction:
            reasons.append(INCOMPLETE_CORRECTION_PENDING)
        return reasons


@dataclass(frozen=True)
class Workday:
    """An employee-day. ``hours`` is None when the day is incomplete (held back)."""

    employee_id: int
    work_date: date
    #: The day's effective lunch (a correction, else the recorded choice), or None.
    lunch: str | None
    eligible_session_ids: tuple[int, ...]
    rejected_session_ids: tuple[int, ...]
    incomplete_reasons: tuple[str, ...]
    hours: WorkdayHours | None

    @property
    def is_complete(self) -> bool:
        return not self.incomplete_reasons


def evaluate_workday(
    *, employee_id: int, work_date: date, sessions: Iterable[SessionFacts], lunch: str | None
) -> Workday:
    """Apply the eligibility and completeness rules to one employee-day.

    A session counts when it is closed and not rejected. The day is
    incomplete (held back) when a session is open, carries an unresolved
    ``clock_out_rejected``, or has a pending correction. With no eligible
    session left, no lunch applies.
    Travel counts only on eligible sessions.
    """
    sessions = sorted(sessions, key=lambda s: s.id)
    reasons = sorted({r for s in sessions for r in s.incomplete_reasons()})
    eligible = [s for s in sessions if not s.is_rejected]
    rejected = [s for s in sessions if s.is_rejected]
    hours = None
    if not reasons:
        hours = calculate_workday_hours(
            session_durations=[s.clock_out_at - s.clock_in_at for s in eligible],
            lunch=lunch if eligible else None,
            travel_seconds=sum(s.travel_seconds for s in eligible),
        )
    return Workday(
        employee_id=employee_id,
        work_date=work_date,
        lunch=lunch,
        eligible_session_ids=tuple(s.id for s in eligible),
        rejected_session_ids=tuple(s.id for s in rejected),
        incomplete_reasons=tuple(reasons),
        hours=hours,
    )


# --- One workday's payroll lines (R7) ---------------------------------------------------


@dataclass(frozen=True)
class PaidShare:
    """A session of the day already on a payroll line, and the lunch it carried."""

    session_id: int
    lunch_deduction_seconds: int


@dataclass(frozen=True)
class LineHours:
    """The values of one payroll line (one session), before the rate is applied."""

    session_id: int
    elapsed_seconds: int
    lunch_deduction_seconds: int
    travel_seconds: int
    payable_seconds: int
    #: payable_seconds / 3600 rounded to 4 decimals, adjusted within the day (see below).
    hours_paid: Decimal


@dataclass(frozen=True)
class WorkdayLines:
    workday: Workday
    #: Lines for the day's eligible sessions not yet paid; empty when the day is incomplete.
    lines: tuple[LineHours, ...]
    #: Unpaid-lunch seconds the day should lose but that could not be deducted, because
    #: part of the day was already paid (without enough lunch) and the unpaid sessions
    #: were too short to carry the rest, or there was no unpaid session to carry it.
    #: Zero for a day generated in one go. Display only: the day pays as computed.
    lunch_shortfall_seconds: int = 0


def calculate_workday_lines(
    *,
    employee_id: int,
    work_date: date,
    sessions: Sequence[SessionFacts],
    lunch: str | None,
    final_session_id: int | None,
    paid: Sequence[PaidShare] = (),
) -> WorkdayLines:
    """Turn one employee-day into per-session line values (R7). Pure.

    ``sessions`` are **all** of the day's sessions (paid ones too, so the day
    is judged as a whole); ``paid`` lists those already on a payroll line, which
    get no new line. ``final_session_id`` is the session closed by the day's
    finishing clock-out, or else the session a lunch correction is attached to.

    Lunch: the day's deduction (minus what paid lines already carry) comes off
    the finishing session, up to its elapsed time; the rest comes off the day's
    other eligible, unpaid sessions, latest clock-in first (then highest id).
    Travel stays on its own session. So, for a day generated in one go, the
    lines' ``payable_seconds`` add up to the day's payable seconds exactly.

    Hours: each line's exact hours are rounded down to 4 decimals, then the
    0.0001 h units still missing to reach the group's total rounded half-up go
    to the lines with the largest remainders (ties: earliest clock-in, then
    lowest id). That equals per-line half-up rounding whenever per-line
    rounding does not drift, and otherwise corrects the drift, so the day's
    ``hours_paid`` add up to its payable hours rounded half-up to 4 decimals.
    """
    workday = evaluate_workday(
        employee_id=employee_id, work_date=work_date, sessions=sessions, lunch=lunch
    )
    if not workday.is_complete:
        return WorkdayLines(workday, ())

    paid_ids = {p.session_id for p in paid}
    eligible_ids = set(workday.eligible_session_ids)
    eligible = sorted(
        (s for s in sessions if s.id in eligible_ids),
        key=lambda s: (s.clock_in_at, s.id),
    )
    unpaid = [s for s in eligible if s.id not in paid_ids]
    remaining = max(
        0, workday.hours.lunch_deduction_seconds - sum(p.lunch_deduction_seconds for p in paid)
    )
    if not unpaid:
        return WorkdayLines(workday, (), lunch_shortfall_seconds=remaining)
    lunch_by_session: dict[int, int] = {}
    order = sorted(unpaid, key=lambda s: (s.clock_in_at, s.id), reverse=True)
    order.sort(key=lambda s: s.id != final_session_id)  # stable: the finishing session first
    for session in order:
        share = min(remaining, session.elapsed_seconds)
        lunch_by_session[session.id] = share
        remaining -= share

    payable = [s.elapsed_seconds - lunch_by_session[s.id] + s.travel_seconds for s in unpaid]
    hours = round_hours_within_day(payable)
    lines = tuple(
        LineHours(
            session_id=s.id,
            elapsed_seconds=s.elapsed_seconds,
            lunch_deduction_seconds=lunch_by_session[s.id],
            travel_seconds=s.travel_seconds,
            payable_seconds=p,
            hours_paid=h,
        )
        for s, p, h in zip(unpaid, payable, hours, strict=True)
    )
    return WorkdayLines(workday, lines, lunch_shortfall_seconds=remaining)


def round_hours_within_day(payable_seconds: Sequence[int]) -> list[Decimal]:
    """4-decimal hours for each value, adding up to the total rounded half-up.

    Works in whole units of 0.0001 h (0.36 s): seconds x 25 / 9 units. Each
    value is rounded down, then the missing units go to the largest remainders,
    earliest position first on ties (callers pass sessions in clock-in order).
    """
    if any(s < 0 for s in payable_seconds):
        raise ValueError("payable seconds must not be negative")
    floors = [s * 25 // 9 for s in payable_seconds]
    remainders = [s * 25 % 9 for s in payable_seconds]
    total = sum(payable_seconds)
    target = (total * 50 + 9) // 18  # half-up of total x 25 / 9
    missing = target - sum(floors)
    ranked = sorted(range(len(floors)), key=lambda i: (-remainders[i], i))
    for i in ranked[:missing]:
        floors[i] += 1
    return [Decimal(units) * HOURS_QUANTUM for units in floors]


def day_hours_paid(payable_seconds: int) -> Decimal:
    """A day's payable hours rounded half-up to 4 decimals (what its lines add up to)."""
    return Decimal((payable_seconds * 50 + 9) // 18) * HOURS_QUANTUM


# --- Review warnings (display only) ---------------------------------------------------------
#
# Approved 2026-12-09. They never block or change pay; they point a reviewer at
# employee-days worth a second look. Each fires when the value is strictly over
# its threshold.

WARNING_TRAVEL_OVER_3H = "travel_over_3h"
WARNING_PAYABLE_OVER_14H = "payable_over_14h"
WARNING_SESSION_OVER_16H = "session_over_16h"
#: The day's unpaid lunch could not be fully deducted (part of the day was paid before).
WARNING_LUNCH_NOT_FULLY_DEDUCTED = "lunch_not_fully_deducted"

#: The day's total travel, in seconds (180 minutes).
TRAVEL_WARNING_SECONDS = 180 * 60
#: The day's payable time, in seconds (14 hours).
PAYABLE_WARNING_SECONDS = 14 * 3600
#: One session's elapsed time, in seconds (16 hours).
SESSION_WARNING_SECONDS = 16 * 3600


def workday_warnings(
    *,
    travel_seconds: int,
    payable_seconds: int,
    session_elapsed_seconds: Iterable[int],
    lunch_not_fully_deducted: bool = False,
) -> list[str]:
    """Review warnings for one employee-day, in a fixed order."""
    warnings = []
    if travel_seconds > TRAVEL_WARNING_SECONDS:
        warnings.append(WARNING_TRAVEL_OVER_3H)
    if payable_seconds > PAYABLE_WARNING_SECONDS:
        warnings.append(WARNING_PAYABLE_OVER_14H)
    if any(seconds > SESSION_WARNING_SECONDS for seconds in session_elapsed_seconds):
        warnings.append(WARNING_SESSION_OVER_16H)
    if lunch_not_fully_deducted:
        warnings.append(WARNING_LUNCH_NOT_FULLY_DEDUCTED)
    return warnings
