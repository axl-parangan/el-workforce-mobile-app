"""What a draft invoice is made of, whether it is current, and what blocks issuing (ADR 015).

Everything here is read from payroll's ``group_states`` (ADR 014): billing never recalculates
hours and never reads payroll lines itself. State and blockers are computed live and never stored.

A **draft is current** when its recorded sign-offs equal the manager's *current* sign-offs (a
sign-off whose group's lines still equal its snapshot). Otherwise it is **stale**, with reasons:

- ``signoff_replaced``: a source was revoked and the group has a newer active sign-off;
- ``signoff_revoked``: a source was revoked and nothing replaced it;
- ``group_changed``: a source is active but its group's hours changed since (the sign-off is stale);
- ``group_removed``: a source's group has no lines for this manager any more;
- ``group_added``: a current sign-off exists that the draft doesn't hold.

**Blockers** (nothing can be issued while any exists): ``payroll_not_approved`` (with the run's
status, or none), ``group_unsigned`` and ``group_stale`` (a group of this manager with no current
sign-off), and ``draft_stale``. ``can_issue`` is true only with none.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from apps.billing.models import Invoice, InvoiceKind, InvoiceStatus
from apps.payroll.models import LOCKED_STATUSES, JobPeriodSignOff, PayrollRun, SignOffStatus
from apps.payroll.selectors.signoffs import CURRENT, MISSING, GroupKey, GroupState

CURRENT_STATE = "current"
STALE_STATE = "stale"

TOTAL_FIELDS = (
    "elapsed_seconds",
    "lunch_deduction_seconds",
    "travel_seconds",
    "payable_seconds",
)


def seconds_totals(rows) -> dict:
    """Summed seconds of rows (lines or snapshot sessions): the unit of record (ADR 015, A3)."""
    rows = list(rows)
    return {
        "session_count": len(rows),
        **{name: sum(_get(r, name) for r in rows) for name in TOTAL_FIELDS},
    }


def sum_totals(totals: list[dict]) -> dict:
    """Add up already-summed totals (the session counts are added, not counted)."""
    return {
        "session_count": sum(t["session_count"] for t in totals),
        **{name: sum(t[name] for t in totals) for name in TOTAL_FIELDS},
    }


def _get(row, name):
    return row[name] if isinstance(row, dict) else getattr(row, name)


def manager_states(
    states: list[GroupState], client_id: int, client_manager_id: int | None
) -> list[GroupState]:
    """The groups of one (client, Client Manager) in the period's lines, with sessions."""
    return [
        s
        for s in states
        if s.session_count > 0
        and s.group.client_id == client_id
        and s.group.client_manager_id == client_manager_id
    ]


@dataclass
class DraftStatus:
    state: str
    reasons: list[str] = field(default_factory=list)
    blockers: list[dict] = field(default_factory=list)

    @property
    def can_issue(self) -> bool:
        return not self.blockers


def draft_state(
    sources: list[JobPeriodSignOff],
    mine: list[GroupState],
    active: dict[GroupKey, JobPeriodSignOff],
) -> tuple[str, list[str]]:
    current_ids = {s.signoff.pk for s in mine if s.state == CURRENT}
    source_ids = {sg.pk for sg in sources}
    keys = {s.group.key for s in mine}
    reasons: list[str] = []
    for sg in sources:
        if sg.pk in current_ids:
            continue
        key = (sg.job_id, sg.client_manager_id)
        if sg.status == SignOffStatus.REVOKED:
            reasons.append("signoff_replaced" if key in active else "signoff_revoked")
        else:
            reasons.append("group_changed" if key in keys else "group_removed")
    source_keys = {(sg.job_id, sg.client_manager_id) for sg in sources}
    # A new current sign-off for a group the draft already held is a replacement, not an addition.
    if any(
        s.signoff.pk not in source_ids and s.group.key not in source_keys
        for s in mine
        if s.state == CURRENT
    ):
        reasons.append("group_added")
    reasons = list(dict.fromkeys(reasons))
    return (STALE_STATE if reasons else CURRENT_STATE), reasons


def group_blocker(state: GroupState) -> dict:
    g = state.group
    return {
        "code": "group_unsigned" if state.state == MISSING else "group_stale",
        "job_id": g.job_id,
        "job_number": g.job_number,
        "client_manager": (
            None
            if g.client_manager_id is None
            else {"id": g.client_manager_id, "name": g.client_manager_name}
        ),
        "reasons": state.reasons,
        "session_count": state.session_count,
        "totals": state.totals,
    }


def blockers_for(
    mine: list[GroupState], run: PayrollRun | None, stale_reasons: list[str] | None = None
) -> list[dict]:
    blockers = []
    if run is None or run.status not in LOCKED_STATUSES:
        blockers.append({"code": "payroll_not_approved", "run_status": run.status if run else None})
    blockers += [group_blocker(s) for s in mine if s.state != CURRENT]
    if stale_reasons:
        blockers.append({"code": "draft_stale", "reasons": stale_reasons})
    return blockers


def status_of(
    invoice: Invoice,
    sources: list[JobPeriodSignOff],
    states: list[GroupState],
    active: dict[GroupKey, JobPeriodSignOff],
    run: PayrollRun | None,
) -> DraftStatus | None:
    """A draft's live status, or None for anything else (issued documents are judged in CP-11e)."""
    if invoice.kind != InvoiceKind.INVOICE or invoice.status != InvoiceStatus.DRAFT:
        return None
    mine = manager_states(states, invoice.client_id, invoice.client_manager_id)
    state, reasons = draft_state(sources, mine, active)
    return DraftStatus(state, reasons, blockers_for(mine, run, reasons))
