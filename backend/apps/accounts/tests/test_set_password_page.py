"""The set-password page (ADR 016): every state, CSRF, validators, throttle, no token in logs."""

import logging
import re
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountToken, Role
from apps.accounts.services import invitations
from apps.accounts.web import INVALID_MESSAGE

pytestmark = pytest.mark.django_db(transaction=True)

GOOD = "Tr1cky-Horse-Battery-9"


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()


@pytest.fixture
def admin(make_employee):
    return make_employee(role=Role.ADMIN, name="Alice Admin").user


@pytest.fixture
def issued(admin):
    return invitations.invite_user(
        actor=admin,
        email="nova@example.com",
        role=Role.WORKER,
        first_name="Nova",
        last_name="Crew",
        hourly_rate=Decimal("20"),
    )


@pytest.fixture
def token(issued):
    return issued.url.rstrip("/").rsplit("/", 1)[-1]


def page(token):
    return reverse("account_web:set-password", kwargs={"token": token})


def post(token, p1=GOOD, p2=None, client=None):
    return (client or Client()).post(
        page(token), {"password1": p1, "password2": GOOD if p2 is None else p2}
    )


def test_the_url_is_what_the_email_links_to(issued, token):
    assert issued.url == f"https://workforce.example.test/account/set-password/{token}/"
    assert page(token) == f"/account/set-password/{token}/"


def test_a_valid_link_shows_the_form(token):
    response = Client().get(page(token))
    assert response.status_code == 200
    html = response.content.decode()
    assert "Set your password" in html
    assert html.count('type="password"') == 2
    assert "csrfmiddlewaretoken" in html
    assert "<script" not in html
    assert 'name="viewport"' in html
    assert response["Cache-Control"] == "no-store"
    assert response["Referrer-Policy"] == "no-referrer"


@pytest.mark.parametrize("state", ["unknown", "expired", "used", "revoked", "deactivated"])
def test_every_invalid_state_shows_the_same_generic_message(issued, token, state):
    if state == "expired":
        AccountToken.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    elif state == "used":
        AccountToken.objects.update(used_at=timezone.now())
    elif state == "revoked":
        AccountToken.objects.update(revoked_at=timezone.now())
    elif state == "deactivated":
        issued.user.is_active = False
        issued.user.save()
    used = "x" * 43 if state == "unknown" else token

    get = Client().get(page(used))
    posted = post(used)

    for response in (get, posted):
        assert response.status_code == 200
        html = response.content.decode()
        assert INVALID_MESSAGE in html
        assert 'type="password"' not in html
        assert used not in html
    assert get.content == Client().get(page("y" * 43)).content  # identical for every state
    issued.user.refresh_from_db()
    assert not issued.user.has_usable_password()


def test_posting_sets_the_password_and_shows_the_success_page(issued, token):
    response = post(token)

    assert response.status_code == 200
    html = response.content.decode()
    assert "Your password is set. Open the EL WorkForce app and sign in with" in html
    assert "nova@example.com" in html
    issued.user.refresh_from_db()
    assert issued.user.check_password(GOOD)
    assert "_auth_user_id" not in response.wsgi_request.session  # not logged in
    assert Client().get(page(token)).content.decode().count(INVALID_MESSAGE) == 1  # single use


def test_mismatched_passwords_are_refused_and_the_link_survives(issued, token):
    response = post(token, GOOD, "Different-Pass-1234")
    assert response.status_code == 400
    assert "don&#x27;t match" in response.content.decode()
    issued.user.refresh_from_db()
    assert not issued.user.has_usable_password()
    assert post(token).status_code == 200


@pytest.mark.parametrize("weak", ["short", "password", "12345678901", "nova@example.com1"])
def test_django_validators_apply(issued, token, weak):
    response = post(token, weak, weak)
    assert response.status_code == 400
    html = response.content.decode()
    assert "errorlist" in html or 'role="alert"' in html
    assert token not in html
    issued.user.refresh_from_db()
    assert not issued.user.has_usable_password()


def test_csrf_is_enforced(token):
    client = Client(enforce_csrf_checks=True)
    assert client.post(page(token), {"password1": GOOD, "password2": GOOD}).status_code == 403
    client.get(page(token))  # sets the cookie
    csrf = client.cookies["csrftoken"].value
    ok = client.post(
        page(token), {"password1": GOOD, "password2": GOOD, "csrfmiddlewaretoken": csrf}
    )
    assert ok.status_code == 200
    assert "Your password is set" in ok.content.decode()


def test_posts_are_throttled_per_ip(token, settings):
    settings.SET_PASSWORD_THROTTLE_ATTEMPTS = 3
    for _ in range(3):
        assert post(token, "short", "short").status_code == 400
    blocked = post(token)  # even the right password is refused once throttled
    assert blocked.status_code == 429
    assert "Too many attempts" in blocked.content.decode()
    assert token not in blocked.content.decode()
    other = Client(REMOTE_ADDR="10.9.8.7")
    assert other.post(page(token), {"password1": GOOD, "password2": GOOD}).status_code == 200


def test_forwarded_for_is_used_only_when_trusted(token, settings):
    settings.SET_PASSWORD_THROTTLE_ATTEMPTS = 1
    settings.TRUST_X_FORWARDED_FOR = True
    for ip, expected in (("1.1.1.1", 400), ("2.2.2.2", 400), ("1.1.1.1", 429)):
        response = Client().post(
            page(token),
            {"password1": "x", "password2": "x"},
            headers={"X-Forwarded-For": f"9.9.9.9, {ip}"},
        )
        assert response.status_code == expected


def test_the_token_never_reaches_a_log(token, caplog):
    caplog.set_level(logging.DEBUG)
    Client().get(page(token))
    post(token, "short", "short")
    post("z" * 43)
    post(token)
    Client().get(page(token))  # used now
    assert token not in caplog.text
    assert "z" * 43 not in caplog.text
    assert not re.search(r"set-password/", caplog.text)


def test_a_password_reset_link_works_the_same_way(admin, issued, token):
    post(token)
    issued.user.refresh_from_db()
    reset = invitations.send_password_reset(actor=admin, user=issued.user)
    reset_token = reset.url.rstrip("/").rsplit("/", 1)[-1]

    assert Client().get(page(reset_token)).status_code == 200
    assert post(reset_token, "N3w-Strong-Pass-55", "N3w-Strong-Pass-55").status_code == 200
    issued.user.refresh_from_db()
    assert issued.user.check_password("N3w-Strong-Pass-55")
