"""Read side of job sign-off (ADR 014): the period's job groups and their sign-off states.

**The period's lines (S4)** are what the period's run holds, or would hold, in one function
(``period_job_groups``):

- a **draft** run exists: ``calculate_period(period, replacing=draft)``, what regenerating the
  draft would store now;
- an **approved or paid** run exists: its stored lines, each session grouped by its effective
  Client Manager now;
- no non-cancelled run: ``calculate_period(period)``.

Prior-period lines picked up by the period are included. Snapshots, staleness and the payroll
gate all read this one function, so they can never disagree.

A **job group** is ``(job, effective Client Manager)``; a null Client Manager is its own group.
A group's hours are exactly its payroll lines' elapsed, lunch, travel and payable seconds per
session: hours only, never a rate or an amount, so a rate change never makes a sign-off stale.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from django.conf import settings

from apps.payroll.models import (
    LOCKED_STATUSES,
    JobPeriodSignOff,
    PayrollLine,
    PayrollRun,
    PayrollRunStatus,
    SignOffStatus,
)
from apps.payroll.selectors.runs import (
    PeriodCalculation,
    _manager_names,
    _session_times,
    calculate_period,
)
from common.pay_periods import PayPeriod

MISSING = "missing"
CURRENT = "current"
STALE = "stale"

WARNING_NO_CLIENT_MANAGER = "no_client_manager"

GroupKey = tuple[int, "int | None"]


@dataclass(frozen=True)
class GroupSession:
    """One session of a group: its work date and the four seconds figures."""

    session_id: int
    employee_id: int
    work_date: date
    elapsed_seconds: int
    lunch_deduction_seconds: int
    travel_seconds: int
    payable_seconds: int

    def as_snapshot(self) -> dict:
        return {
            "session_id": self.session_id,
            "work_date": self.work_date.isoformat(),
            "elapsed_seconds": self.elapsed_seconds,
            "lunch_deduction_seconds": self.lunch_deduction_seconds,
            "travel_seconds": self.travel_seconds,
            "payable_seconds": self.payable_seconds,
        }


@dataclass
class JobGroup:
    job_id: int
    job_number: str
    client_id: int | None
    client_name: str
    client_uses_managers: bool
    client_manager_id: int | None
    client_manager_name: str = ""
    sessions: list[GroupSession] = field(default_factory=list)

    @property
    def key(self) -> GroupKey:
        return (self.job_id, self.client_manager_id)

    @property
    def warning(self) -> str | None:
        """A null Client Manager on a client that uses them (S8): signed off, but flagged."""
        if self.client_manager_id is None and self.client_uses_managers:
            return WARNING_NO_CLIENT_MANAGER
        return None

    def snapshot(self) -> dict:
        return {
            "sessions": [s.as_snapshot() for s in sorted(self.sessions, key=lambda s: s.session_id)]
        }

    def totals(self) -> dict:
        return totals_of(self.snapshot())


def totals_of(snapshot: dict) -> dict:
    sessions = snapshot["sessions"]
    return {
        "session_count": len(sessions),
        "elapsed_seconds": sum(s["elapsed_seconds"] for s in sessions),
        "lunch_deduction_seconds": sum(s["lunch_deduction_seconds"] for s in sessions),
        "travel_seconds": sum(s["travel_seconds"] for s in sessions),
        "payable_seconds": sum(s["payable_seconds"] for s in sessions),
    }


def period_run(period: PayPeriod) -> PayrollRun | None:
    """The period's non-cancelled run, if any."""
    return (
        PayrollRun.objects.filter(period_start=period.start)
        .exclude(status=PayrollRunStatus.CANCELLED)
        .first()
    )


def _from_plan(plan: PeriodCalculation) -> dict[GroupKey, JobGroup]:
    groups: dict[GroupKey, JobGroup] = {}
    names = _manager_names(line.client_manager_id for line in plan.lines)
    for line in plan.lines:
        group = groups.setdefault(
            line.job_group,
            JobGroup(
                job_id=line.job_id,
                job_number=line.job_number,
                client_id=line.client_id,
                client_name=line.client_name,
                client_uses_managers=line.client_uses_managers,
                client_manager_id=line.client_manager_id,
                client_manager_name=names.get(line.client_manager_id, ""),
            ),
        )
        h = line.hours
        group.sessions.append(
            GroupSession(
                line.session_id,
                line.employee_id,
                line.work_date,
                h.elapsed_seconds,
                h.lunch_deduction_seconds,
                h.travel_seconds,
                h.payable_seconds,
            )
        )
    return groups


def _from_stored(run: PayrollRun) -> dict[GroupKey, JobGroup]:
    lines = list(
        PayrollLine.objects.filter(payroll_run=run).select_related(
            "session__assignment__job__client", "session__assignment__employee"
        )
    )
    times = _session_times(line.session_id for line in lines)
    names = _manager_names(times[line.session_id][3] for line in lines)
    groups: dict[GroupKey, JobGroup] = {}
    for line in lines:
        job = line.session.assignment.job
        manager_id = times[line.session_id][3]
        group = groups.setdefault(
            (job.pk, manager_id),
            JobGroup(
                job_id=job.pk,
                job_number=job.job_number,
                client_id=job.client_id,
                client_name=job.client.name if job.client_id else "",
                client_uses_managers=bool(job.client_id and job.client.uses_client_managers),
                client_manager_id=manager_id,
                client_manager_name=names.get(manager_id, ""),
            ),
        )
        group.sessions.append(
            GroupSession(
                line.session_id,
                line.session.assignment.employee_id,
                line.work_date,
                line.elapsed_seconds,
                line.lunch_deduction_seconds,
                line.travel_seconds,
                line.payable_seconds,
            )
        )
    return groups


def period_job_groups(
    period: PayPeriod,
    *,
    run: PayrollRun | None = None,
    plan: PeriodCalculation | None = None,
) -> dict[GroupKey, JobGroup]:
    """The period's job groups (S4). ``run`` and ``plan`` only save work a caller has already
    done: ``run`` is the period's run, ``plan`` is ``calculate_period(period, replacing=run)``."""
    run = run if run is not None else period_run(period)
    if run is not None and run.status in LOCKED_STATUSES:
        return _from_stored(run)
    return _from_plan(plan if plan is not None else calculate_period(period, replacing=run))


# --- States ----------------------------------------------------------------------------------


@dataclass
class GroupState:
    group: JobGroup
    state: str
    signoff: JobPeriodSignOff | None = None
    #: Why a stale sign-off no longer matches: sessions_added, sessions_removed, hours_changed,
    #: group_empty.
    reasons: list[str] = field(default_factory=list)

    @property
    def totals(self) -> dict:
        return self.group.totals()

    @property
    def session_count(self) -> int:
        return len(self.group.sessions)


def _differences(before: dict, group: JobGroup) -> list[str]:
    then = {s["session_id"]: s for s in before["sessions"]}
    now = {s.session_id: s.as_snapshot() for s in group.sessions}
    reasons = []
    if now.keys() - then.keys():
        reasons.append("sessions_added")
    if then.keys() - now.keys():
        reasons.append("sessions_removed")
    if any(then[pk] != now[pk] for pk in then.keys() & now.keys()):
        reasons.append("hours_changed")
    return reasons


def _order(item: GroupState):
    g = item.group
    return (
        g.client_name.casefold(),
        g.job_number,
        g.job_id,
        g.client_manager_id is None,
        g.client_manager_name.casefold(),
        g.client_manager_id or 0,
    )


def active_signoffs(period: PayPeriod) -> dict[GroupKey, JobPeriodSignOff]:
    return {
        (so.job_id, so.client_manager_id): so
        for so in JobPeriodSignOff.objects.filter(
            period_start=period.start, status=SignOffStatus.ACTIVE
        ).select_related("job__client", "client_manager", "signed_by__employee")
    }


def group_states(
    period: PayPeriod,
    *,
    run: PayrollRun | None = None,
    plan: PeriodCalculation | None = None,
) -> list[GroupState]:
    """Every job group of the period's lines, missing, current or stale.

    An active sign-off whose group has no lines any more (every session moved elsewhere) is
    listed too, as stale with ``group_empty`` and no sessions, so an Admin can see and revoke it.
    It never blocks payroll (there is nothing in the run to bill)."""
    groups = period_job_groups(period, run=run, plan=plan)
    active = active_signoffs(period)
    states = []
    for key, group in groups.items():
        signoff = active.get(key)
        if signoff is None:
            states.append(GroupState(group, MISSING))
        elif signoff.snapshot == group.snapshot():
            states.append(GroupState(group, CURRENT, signoff))
        else:
            states.append(GroupState(group, STALE, signoff, _differences(signoff.snapshot, group)))
    for key, signoff in active.items():
        if key in groups:
            continue
        job = signoff.job
        empty = JobGroup(
            job_id=job.pk,
            job_number=job.job_number,
            client_id=job.client_id,
            client_name=job.client.name if job.client_id else "",
            client_uses_managers=bool(job.client_id and job.client.uses_client_managers),
            client_manager_id=signoff.client_manager_id,
            client_manager_name=signoff.client_manager.name if signoff.client_manager_id else "",
        )
        states.append(GroupState(empty, STALE, signoff, ["group_empty"]))
    return sorted(states, key=_order)


# --- The gate ------------------------------------------------------------------------------------


def gate_start() -> date | None:
    """``JOB_SIGNOFF_REQUIRED_FROM``: the first pay period whose approval needs sign-offs."""
    return getattr(settings, "JOB_SIGNOFF_REQUIRED_FROM", None)


def gate_applies(period_start: date) -> bool:
    start = gate_start()
    return start is not None and period_start >= start


def blocking(states: list[GroupState]) -> list[GroupState]:
    """Groups that hold the gate: with sessions in the run and not current."""
    return [s for s in states if s.session_count > 0 and s.state != CURRENT]


def by_key(states: list[GroupState]) -> dict[Any, GroupState]:
    return {s.group.key: s for s in states}


def brief(state: GroupState) -> dict:
    """A group's state as plain data (hours only; no person data beyond names)."""
    g = state.group
    return {
        "job_id": g.job_id,
        "job_number": g.job_number,
        "client_id": g.client_id,
        "client_name": g.client_name,
        "client_uses_client_managers": g.client_uses_managers,
        "client_manager": (
            None
            if g.client_manager_id is None
            else {"id": g.client_manager_id, "name": g.client_manager_name}
        ),
        "state": state.state,
        "reasons": state.reasons,
        "warning": g.warning,
        "session_count": state.session_count,
        "totals": state.totals,
        "signoff_id": state.signoff.pk if state.signoff else None,
    }


def with_signoff_states(summary: dict, period: PayPeriod, run: PayrollRun | None) -> dict:
    """Add ``signoff_state``, ``signoff_id`` and ``signoff_warning`` to each job group of a
    preview or run summary (the job view), and ``signoff_gate`` (whether the gate applies to the
    period, and the groups blocking it). Two extra reads, whatever the number of employees."""
    states = by_key(group_states(period, run=run))
    for group in summary["jobs"]:
        state = states.get((group["job_id"], (group["client_manager"] or {}).get("id")))
        group["signoff_state"] = state.state if state else MISSING
        group["signoff_id"] = state.signoff.pk if state and state.signoff else None
        group["signoff_warning"] = (
            WARNING_NO_CLIENT_MANAGER
            if group["client_manager"] is None and group["client_uses_client_managers"]
            else None
        )
    applies = gate_applies(period.start)
    # An approved or paid run has passed the gate; a draft (or a preview) is judged now.
    judged = applies and (run is None or run.status == PayrollRunStatus.DRAFT)
    summary["signoff_gate"] = {
        "applies": applies,
        "required_from": gate_start(),
        "blocking": [brief(s) for s in blocking(list(states.values()))] if judged else [],
    }
    return summary
