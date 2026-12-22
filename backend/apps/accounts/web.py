"""The set-password web page (ADR 016): a small server-rendered form reached from an emailed link.

No JavaScript, CSRF on, never indexed or cached. The token is in the URL, so nothing here logs it:
Django's request logger records 4xx responses with their path, so invalid, throttled and refused
pages are marked as already logged.
"""

from __future__ import annotations

from django import forms
from django.conf import settings
from django.contrib.auth.password_validation import password_validators_help_texts
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views import View

from apps.accounts.services import invitations

INVALID_MESSAGE = "This link is no longer valid. Ask your Admin for a new one."


class SetPasswordForm(forms.Form):
    password1 = forms.CharField(
        label="New password",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="New password again",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean(self):
        cleaned = super().clean()
        if (
            cleaned.get("password1")
            and cleaned.get("password2")
            and cleaned["password1"] != cleaned["password2"]
        ):
            self.add_error("password2", "The two passwords don't match.")
        return cleaned


def client_ip(request: HttpRequest) -> str:
    if settings.TRUST_X_FORWARDED_FOR:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[-1].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def throttled(request: HttpRequest) -> bool:
    """Count this POST against the caller's IP. True once over the limit."""
    key = f"set-password-attempts:{client_ip(request)}"
    cache.add(key, 0, timeout=settings.SET_PASSWORD_THROTTLE_SECONDS)
    try:
        attempts = cache.incr(key)
    except ValueError:  # expired between add and incr
        cache.set(key, 1, timeout=settings.SET_PASSWORD_THROTTLE_SECONDS)
        attempts = 1
    return attempts > settings.SET_PASSWORD_THROTTLE_ATTEMPTS


def _page(request, template, context=None, *, status=200) -> HttpResponse:
    response = render(request, template, context or {}, status=status)
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    response["X-Robots-Tag"] = "noindex"
    # The URL carries the token: keep django.request from logging it for 4xx answers.
    response._has_been_logged = True
    return response


def _invalid(request) -> HttpResponse:
    # 200 on purpose: every invalid state looks the same, and nothing is logged with the path.
    return _page(request, "accounts/web/invalid.html", {"message": INVALID_MESSAGE})


class SetPasswordView(View):
    def get(self, request: HttpRequest, token: str) -> HttpResponse:
        try:
            invitations.find_usable_token(token)
        except invitations.InvalidTokenError:
            return _invalid(request)
        return _page(request, "accounts/web/set_password.html", self._context(SetPasswordForm()))

    def post(self, request: HttpRequest, token: str) -> HttpResponse:
        if throttled(request):
            return _page(
                request,
                "accounts/web/invalid.html",
                {"message": "Too many attempts. Wait a few minutes and try again."},
                status=429,
            )
        form = SetPasswordForm(request.POST)
        try:
            user = invitations.find_usable_token(token).user
        except invitations.InvalidTokenError:
            return _invalid(request)
        if not form.is_valid():
            return _page(request, "accounts/web/set_password.html", self._context(form), status=400)
        try:
            invitations.set_password_from_token(token, form.cleaned_data["password1"])
        except invitations.InvalidTokenError:
            return _invalid(request)
        except invitations.PasswordRejectedError as exc:
            for message in exc.messages:
                form.add_error("password1", message)
            return _page(request, "accounts/web/set_password.html", self._context(form), status=400)
        return _page(request, "accounts/web/done.html", {"email": user.email})

    @staticmethod
    def _context(form: SetPasswordForm) -> dict:
        return {"form": form, "help_texts": password_validators_help_texts()}
