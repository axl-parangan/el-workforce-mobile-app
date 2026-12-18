"""Billing's checker for ``common.session_locks`` (ADR 015, I8).

Until CP-11d there are no issued invoices, hence no claims and nothing to refuse, so it allows
everything. CP-11d replaces the body: a session on an issued, uncredited invoice, or a target
manager with an issued invoice for the session's period, raises ``correction_invoice_locked``.
"""

from __future__ import annotations

from collections.abc import Sequence


def check_sessions_not_invoiced(session_ids: Sequence[int], target_manager_id: int | None) -> None:
    return None
