"""Invitations, password-set links and password resets (ADR 016).

- A token is 32 random bytes (``secrets.token_urlsafe``). Only its SHA-256 hash is stored. The raw
  token exists in the link and, for invitations and resends, in the response to the Admin who
  issued it. It is never logged and can't be read back: to get a new link, resend.
- At most one usable token per (user, purpose); issuing a new one revokes the old.
- Emails are sent on commit. A mail failure is logged (without the link) and reported as
  ``invite_email_failed``; the account and its token stay, so the invite can be resent or its
  link shared.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core import mail
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone
from rest_framework import status

from apps.accounts.authorization import Capability, has_capability
from apps.accounts.models import AccountToken, AccountTokenPurpose, User
from apps.accounts.services.accounts import (
    AccountManagementForbiddenError,
    AccountValidationError,
    blacklist_refresh_tokens,
    create_account,
    require_can_manage,
)
from apps.workforce.models import Employee
from common.exceptions import ApplicationError
from common.timezones import to_company_time

logger = logging.getLogger(__name__)

SET_PASSWORD_PATH = "/account/set-password/{token}/"


class InviteNotResendableError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "invite_not_resendable"


class PasswordResetNotAllowedError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "password_reset_not_allowed"


class InviteEmailFailedError(ApplicationError):
    """The account and link exist, but the email could not be sent. ``details`` carry the link."""

    status_code = status.HTTP_502_BAD_GATEWAY
    default_code = "invite_email_failed"


class InvalidTokenError(Exception):
    """The token is unknown, expired, used or revoked. Deliberately says nothing more."""


class PasswordRejectedError(Exception):
    def __init__(self, messages: list[str]) -> None:
        super().__init__("; ".join(messages))
        self.messages = messages


@dataclass
class Issued:
    """The outcome of issuing a link. ``url`` is shown only to the Admin who asked."""

    user: User
    url: str
    expires_at: datetime
    purpose: str
    email_sent: bool = False
    email_error: str | None = field(default=None, repr=False)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def link_for(raw_token: str) -> str:
    return settings.PUBLIC_BASE_URL.rstrip("/") + SET_PASSWORD_PATH.format(token=raw_token)


def _lifetime(purpose: str):
    return (
        settings.INVITE_TOKEN_LIFETIME
        if purpose == AccountTokenPurpose.INVITE
        else settings.RESET_TOKEN_LIFETIME
    )


def _require_admin(actor: User) -> None:
    if not has_capability(actor, Capability.ACCOUNTS_MANAGE_STAFF):
        raise AccountManagementForbiddenError(
            "Only Admins can invite and manage users.", code="account_management_forbidden"
        )


def revoke_usable_tokens(user: User, purpose: str | None = None, *, except_pk=None) -> int:
    queryset = AccountToken.objects.filter(user=user, used_at__isnull=True, revoked_at__isnull=True)
    if purpose is not None:
        queryset = queryset.filter(purpose=purpose)
    if except_pk is not None:
        queryset = queryset.exclude(pk=except_pk)
    return queryset.update(revoked_at=timezone.now())


def _issue(user: User, purpose: str, created_by: User) -> tuple[AccountToken, str]:
    """A new token; the old usable one of this purpose is revoked. Returns (row, raw token)."""
    User.objects.select_for_update().get(pk=user.pk)
    revoke_usable_tokens(user, purpose)
    raw = secrets.token_urlsafe(32)
    token = AccountToken.objects.create(
        user=user,
        purpose=purpose,
        token_hash=hash_token(raw),
        created_by=created_by,
        expires_at=timezone.now() + _lifetime(purpose),
    )
    return token, raw


def _display_name(user: User) -> str:
    employee = getattr(user, "employee", None)
    return user.get_full_name() or (employee.name if employee else user.email)


def _send_email(user: User, token: AccountToken, raw: str, issuer: User) -> None:
    """Render and send the invite or reset email. Raises on any failure (the caller handles it)."""
    context = {
        "name": _display_name(user),
        "issuer": _display_name(issuer),
        "link": link_for(raw),
        "expires": to_company_time(token.expires_at).strftime("%A %B %-d, %Y at %-I:%M %p %Z"),
        "email": user.email,
    }
    prefix = "invite" if token.purpose == AccountTokenPurpose.INVITE else "reset"
    subject = (
        "You're invited to EL WorkForce"
        if prefix == "invite"
        else "Set a new EL WorkForce password"
    )
    message = mail.EmailMultiAlternatives(
        subject=subject,
        body=render_to_string(f"accounts/email/{prefix}.txt", context),
        to=[user.email],
    )
    message.attach_alternative(
        render_to_string(f"accounts/email/{prefix}.html", context), "text/html"
    )
    message.send(fail_silently=False)


def _deliver_on_commit(issued: Issued, token: AccountToken, raw: str, issuer: User) -> None:
    """Send the email after the transaction commits; record the result on ``issued`` and the row."""

    def send() -> None:
        try:
            _send_email(issued.user, token, raw, issuer)
        except Exception as exc:  # any mail failure: the account stays, the link can be shared
            issued.email_error = type(exc).__name__
            # Never log the message or link: only who it was for and what went wrong.
            logger.error(
                "invitation email not sent",
                extra={
                    "user_id": issued.user.pk,
                    "purpose": issued.purpose,
                    "error": type(exc).__name__,
                },
            )
            return
        issued.email_sent = True
        AccountToken.objects.filter(pk=token.pk).update(email_sent_at=timezone.now())

    transaction.on_commit(send)


def invite_user(
    *,
    actor: User,
    email: str,
    role: str,
    first_name: str = "",
    last_name: str = "",
    employee: Employee | None = None,
    employee_name: str | None = None,
    hourly_rate: Decimal | None = None,
    employee_number: str | None = None,
) -> Issued:
    """Create the account (``create_account``'s rules), issue an invite token and email it.

    The account, employee and token are created in one transaction; the email goes out on commit.
    Check ``email_sent`` / ``email_error`` on the result after the call returns."""
    _require_admin(actor)
    with transaction.atomic():
        user = create_account(
            actor=actor,
            email=email,
            role=role,
            first_name=first_name,
            last_name=last_name,
            employee=employee,
            employee_name=employee_name,
            hourly_rate=hourly_rate,
            employee_number=employee_number,
        )
        token, raw = _issue(user, AccountTokenPurpose.INVITE, actor)
        issued = Issued(user, link_for(raw), token.expires_at, token.purpose)
        _deliver_on_commit(issued, token, raw, actor)
    return issued


def _has_never_set_password(user: User) -> bool:
    return not user.has_usable_password()


def resend_invite(*, actor: User, user: User) -> Issued:
    """A new invite link, only while the user has never set a password. Revokes the old one."""
    _require_admin(actor)
    require_can_manage(actor, user)
    if not user.is_active or not _has_never_set_password(user):
        raise InviteNotResendableError(
            "This user has already set a password, or is deactivated. Use a password reset instead."
        )
    with transaction.atomic():
        token, raw = _issue(user, AccountTokenPurpose.INVITE, actor)
        issued = Issued(user, link_for(raw), token.expires_at, token.purpose)
        _deliver_on_commit(issued, token, raw, actor)
    return issued


def send_password_reset(*, actor: User, user: User) -> Issued:
    """An Admin-triggered reset link (1 hour) for an active user who already has a password."""
    _require_admin(actor)
    require_can_manage(actor, user)
    if not user.is_active or _has_never_set_password(user):
        raise PasswordResetNotAllowedError(
            "A password reset needs an active user who has already set a password. "
            "Resend the invitation instead."
        )
    with transaction.atomic():
        token, raw = _issue(user, AccountTokenPurpose.PASSWORD_RESET, actor)
        issued = Issued(user, link_for(raw), token.expires_at, token.purpose)
        _deliver_on_commit(issued, token, raw, actor)
    return issued


def raise_if_email_failed(issued: Issued) -> None:
    """Turn a failed send into ``invite_email_failed``, carrying the link for the Admin."""
    if issued.email_error is not None:
        raise InviteEmailFailedError(
            "The account was created, but the email could not be sent. "
            "Share the invite link yourself, or resend.",
            details={"invite_url": issued.url, "expires_at": issued.expires_at.isoformat()},
        )


# --- Using a link ------------------------------------------------------------------


def find_usable_token(raw: str, *, lock: bool = False) -> AccountToken:
    """The token for ``raw`` if it can still be used; otherwise ``InvalidTokenError``."""
    queryset = AccountToken.objects.select_related("user")
    if lock:
        queryset = queryset.select_for_update(of=("self",))
    token = queryset.filter(token_hash=hash_token(raw or "")).first()
    if (
        token is None
        or token.used_at is not None
        or token.revoked_at is not None
        or token.expires_at <= timezone.now()
        or not token.user.is_active
    ):
        raise InvalidTokenError
    return token


def set_password_from_token(raw: str, password: str) -> User:
    """Set the password with Django's validators; the token is used up and the user's other
    tokens of that purpose are revoked. Does not log the user in."""
    with transaction.atomic():
        token = find_usable_token(raw, lock=True)
        user = token.user
        try:
            validate_password(password, user)
        except DjangoValidationError as exc:
            raise PasswordRejectedError(list(exc.messages)) from exc
        user.set_password(password)
        user.save(update_fields=["password"])
        now = timezone.now()
        AccountToken.objects.filter(pk=token.pk).update(used_at=now)
        revoke_usable_tokens(user, token.purpose, except_pk=token.pk)
        if token.purpose == AccountTokenPurpose.PASSWORD_RESET:
            blacklist_refresh_tokens(user)  # a reset ends the sessions that used the old password
    return user


__all__ = [
    "AccountValidationError",
    "InvalidTokenError",
    "InviteEmailFailedError",
    "InviteNotResendableError",
    "Issued",
    "PasswordRejectedError",
    "PasswordResetNotAllowedError",
    "blacklist_refresh_tokens",
    "find_usable_token",
    "hash_token",
    "invite_user",
    "link_for",
    "raise_if_email_failed",
    "resend_invite",
    "revoke_usable_tokens",
    "send_password_reset",
    "set_password_from_token",
]
