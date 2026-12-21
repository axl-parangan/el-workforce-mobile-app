"""Who sees money in payroll (ADR 005, ADR 011).

Managers run payroll but never see pay: ``payroll.view_pay`` (Admins only) is needed for rates,
gross, adjustments, final amounts and every money total. Redaction happens on the server, in
this one place, and is used by every payroll serializer and export, so a payload and a CSV can't
disagree and a new money field has one rule to follow.

A money key is **removed**, not nulled or zeroed. Hours are never money: ``hours_paid`` and the
``*_seconds`` keys stay.
"""

from __future__ import annotations

from typing import Any

from apps.accounts.authorization import Capability, has_capability

#: Payload keys that carry money. Any key ending in one of ``MONEY_SUFFIXES`` counts too, so a
#: new ``*_amount`` or ``*_pay`` field is redacted without anyone remembering to list it.
MONEY_KEYS = frozenset(
    {
        "hourly_rate",
        "hourly_rates",
        "gross",
        "gross_pay",
        "adjustment",
        "adjustment_amount",
        "final",
        "final_amount",
    }
)
MONEY_SUFFIXES = ("_amount", "_pay", "_rate", "_rates")

#: CSV columns (Summary and Detail) that carry money.
MONEY_COLUMNS = frozenset({"hourly_rate", "gross", "adjustment", "final"})


def can_view_pay(user) -> bool:
    return has_capability(user, Capability.PAYROLL_VIEW_PAY)


def is_money_key(key: str) -> bool:
    return key in MONEY_KEYS or key.endswith(MONEY_SUFFIXES)


def strip_money(value: Any, *, show_pay: bool) -> Any:
    """``value`` with every money key removed, at any depth, unless ``show_pay``."""
    if show_pay:
        return value
    if isinstance(value, dict):
        return {k: strip_money(v, show_pay=False) for k, v in value.items() if not is_money_key(k)}
    if isinstance(value, list | tuple):
        return [strip_money(v, show_pay=False) for v in value]
    return value


def strip_money_columns(rows: list[list], header: list[str], *, show_pay: bool) -> list[list]:
    """CSV ``rows`` without the money columns named in ``header`` (removed, not blanked), in the
    same order. Pass the header row first: it is filtered too."""
    if show_pay:
        return rows
    keep = [i for i, name in enumerate(header) if name not in MONEY_COLUMNS]
    return [[row[i] for i in keep] for row in rows]
