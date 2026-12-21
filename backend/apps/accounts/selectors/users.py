"""Reads for the Admin user list (ADR 016)."""

from __future__ import annotations

from django.db.models import Exists, Max, OuterRef, Q, QuerySet
from django.utils import timezone

from apps.accounts.models import AccountToken, AccountTokenPurpose, User

INVITED = "invited"
INVITE_EXPIRED = "invite_expired"
ACTIVE = "active"
DEACTIVATED = "deactivated"
STATUSES = (INVITED, INVITE_EXPIRED, ACTIVE, DEACTIVATED)


def users_with_status(search: str = "") -> QuerySet[User]:
    """Every user, annotated with ``has_valid_invite`` and ``last_invite_sent`` (no N+1)."""
    now = timezone.now()
    valid_invite = AccountToken.objects.filter(
        user=OuterRef("pk"),
        purpose=AccountTokenPurpose.INVITE,
        used_at__isnull=True,
        revoked_at__isnull=True,
        expires_at__gt=now,
    )
    queryset = (
        User.objects.select_related("employee")
        .annotate(
            has_valid_invite=Exists(valid_invite),
            last_invite_sent=Max(
                "account_tokens__email_sent_at",
                filter=Q(account_tokens__purpose=AccountTokenPurpose.INVITE),
            ),
        )
        .order_by("employee__name", "email", "pk")
    )
    search = search.strip()
    if search:
        queryset = queryset.filter(
            Q(email__icontains=search)
            | Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(employee__name__icontains=search)
        )
    return queryset


def status_of(user: User) -> str:
    """invited, invite_expired, active or deactivated (needs ``users_with_status`` annotations)."""
    if not user.is_active:
        return DEACTIVATED
    if user.has_usable_password():
        return ACTIVE
    return INVITED if user.has_valid_invite else INVITE_EXPIRED
