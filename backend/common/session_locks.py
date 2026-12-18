"""Session locks: how attendance corrections ask "is this session locked by an invoice?" without
importing the ``billing`` app (ADR 015, I4 and I8).

``billing`` registers one checker when it starts (``BillingConfig.ready``). The timekeeping
correction services call ``refuse_if_locked`` inside their own transaction; the checker raises an
``ApplicationError`` to refuse. It is synchronous and explicit: not a signal.

**It fails closed (ADR 015, A2).** When the billing app is installed and no checker is registered,
``refuse_if_locked`` raises ``ImproperlyConfigured`` instead of passing, and startup fails (system
check ``billing.E001``). Without the billing app there is nothing to lock, so it does nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from django.apps import apps
from django.core.exceptions import ImproperlyConfigured

#: ``checker(session_ids, target_manager_id)``: raise to refuse.
Checker = Callable[[Sequence[int], "int | None"], None]

BILLING_APP = "apps.billing"

_checker: Checker | None = None


def register(checker: Checker) -> None:
    """Register the (single) checker. Registering the same one again is harmless."""
    global _checker
    if _checker is not None and _checker is not checker:
        raise ImproperlyConfigured("A session-lock checker is already registered.")
    _checker = checker


def is_registered() -> bool:
    return _checker is not None


def reset() -> None:
    """Forget the checker (tests only)."""
    global _checker
    _checker = None


def refuse_if_locked(session_ids: Sequence[int], target_manager_id: int | None) -> None:
    """Refuse a Client Manager change of ``session_ids`` to ``target_manager_id`` when an invoice
    locks it. Raises ``ImproperlyConfigured`` (never passes) if billing is installed but no checker
    is registered."""
    if _checker is None:
        if apps.is_installed(BILLING_APP):
            raise ImproperlyConfigured(
                "The billing app is installed but no session-lock checker is registered, so "
                "Client Manager corrections cannot be checked against invoices."
            )
        return
    _checker(session_ids, target_manager_id)
