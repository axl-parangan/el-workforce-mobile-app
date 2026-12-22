"""Invitations, resends, resets and the Admin user API (ADR 016).

Most tests use real commits (``transaction=True``) because the email goes out on commit.
"""

import logging
import re
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core import mail
from django.core.cache import cache
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AccountToken, AccountTokenPurpose, Role, User
from apps.accounts.services import invitations
from apps.accounts.services.accounts import AccountManagementForbiddenError
from apps.workforce.models import Employee

pytestmark = pytest.mark.django_db(transaction=True)

NEW_PERSON = {
    "email": "Nova@Example.com",
    "first_name": "Nova",
    "last_name": "Crew",
    "role": "worker",
    "hourly_rate": "24.50",
}
GOOD_PASSWORD = "Tr1cky-Horse-Battery-9"


def url(name, **kwargs):
    return reverse(f"v1:account_admin:{name}", kwargs=kwargs or None)


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()


@pytest.fixture
def admin(make_employee):
    employee = make_employee(role=Role.ADMIN, name="Alice Admin")
    employee.user.first_name, employee.user.last_name = "Alice", "Admin"
    employee.user.save()
    return employee.user


@pytest.fixture
def api_for():
    def _api_for(user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    return _api_for


@pytest.fixture
def admin_api(admin, api_for):
    return api_for(admin)


def token_of(invite_url: str) -> str:
    return invite_url.rstrip("/").rsplit("/", 1)[-1]


def invite(api, **overrides):
    return api.post(url("users"), {**NEW_PERSON, **overrides}, format="json")


# --- Who may ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", [Role.WORKER, Role.LEADHAND, Role.MANAGER])
def test_an_admin_invites_each_role(admin_api, role):
    response = invite(admin_api, role=role.value, email=f"{role.value}@example.com")

    assert response.status_code == 201, response.content
    body = response.json()
    assert body["email_sent"] is True
    assert (body["role"], body["status"], body["email"]) == (
        role.value,
        "invited",
        f"{role.value}@example.com",
    )
    user = User.objects.get(pk=body["id"])
    assert user.employee.name == "Nova Crew"
    assert user.employee.hourly_rate == Decimal("24.5000")
    assert not user.has_usable_password()
    assert (user.is_staff, user.is_superuser) == (False, False)


def test_an_admin_cannot_invite_an_admin(admin_api):
    response = invite(admin_api, role="admin")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "role_not_assignable"
    assert not User.objects.filter(email="nova@example.com").exists()


@pytest.mark.parametrize("role", [Role.MANAGER, Role.LEADHAND, Role.WORKER])
def test_everyone_but_an_admin_gets_403_on_every_endpoint(make_employee, api_for, admin, role):
    api = api_for(make_employee(role=role).user)
    target = make_employee(role=Role.WORKER).user
    calls = [
        ("get", url("users"), None),
        ("post", url("users"), NEW_PERSON),
        ("post", url("resend-invite", pk=target.pk), None),
        ("post", url("password-reset", pk=target.pk), None),
        ("post", url("deactivate", pk=target.pk), None),
        ("post", url("reactivate", pk=target.pk), None),
        ("get", url("employees-without-login"), None),
    ]
    for method, path, body in calls:
        response = getattr(api, method)(path, *([body] if body else []), format="json")
        assert response.status_code == 403, (method, path)
        assert response.json()["error"]["code"] == "permission_denied"
    assert len(mail.outbox) == 0


def test_anonymous_callers_get_401(api_client):
    assert api_client.get(url("users")).status_code == 401
    assert api_client.post(url("users"), NEW_PERSON, format="json").status_code == 401


def test_the_service_refuses_a_manager(make_employee):
    manager = make_employee(role=Role.MANAGER).user
    with pytest.raises(AccountManagementForbiddenError):
        invitations.invite_user(
            actor=manager,
            email="x@example.com",
            role=Role.WORKER,
            employee_name="X",
            hourly_rate=Decimal("20"),
        )
    assert not User.objects.filter(email="x@example.com").exists()


# --- The invite -----------------------------------------------------------------------


def test_an_existing_employee_without_a_login_can_be_invited(admin_api, make_employee):
    employee = make_employee(role=None, name="Field Hand", employee_number="E-9")
    listed = admin_api.get(url("employees-without-login")).json()
    assert [row["name"] for row in listed["results"]] == ["Field Hand"]

    response = admin_api.post(
        url("users"),
        {"email": "field@example.com", "role": "worker", "employee_id": employee.pk},
        format="json",
    )

    assert response.status_code == 201
    employee.refresh_from_db()
    assert employee.user.email == "field@example.com"
    assert response.json()["employee_number"] == "E-9"
    assert admin_api.get(url("employees-without-login")).json()["results"] == []


def test_the_invite_email_has_the_link_and_nothing_else_secret(admin_api):
    body = invite(admin_api).json()

    (message,) = mail.outbox
    assert message.to == ["nova@example.com"]
    html = message.alternatives[0][0]
    for text in (message.body, html):
        assert body["invite_url"] in text
        assert "Nova Crew" in text
        assert "Alice Admin" in text
        assert "expires on" in text
        assert "If you weren't expecting this, ignore it." in text
    assert body["invite_url"].startswith("https://workforce.example.test/account/set-password/")
    # The only secret in the email is the link's token: no password, hash or rate.
    token = token_of(body["invite_url"])
    stored = AccountToken.objects.get()
    assert stored.token_hash not in message.body
    assert "24.50" not in message.body
    assert message.body.count(token) == 1
    assert re.findall(r"https?://\S+", message.body) == [body["invite_url"]]


def test_the_email_goes_out_on_commit_only(admin):
    with transaction.atomic():
        issued = invitations.invite_user(
            actor=admin,
            email="late@example.com",
            role=Role.WORKER,
            employee_name="Late",
            hourly_rate=Decimal("20"),
        )
        assert len(mail.outbox) == 0  # the surrounding transaction has not committed yet
        assert issued.email_sent is False
        assert AccountToken.objects.get().email_sent_at is None
    assert len(mail.outbox) == 1
    assert issued.email_sent is True
    assert AccountToken.objects.get().email_sent_at is not None


def test_a_rolled_back_invite_sends_nothing(admin):

    def invite_then_fail():
        with transaction.atomic():
            invitations.invite_user(
                actor=admin,
                email="never@example.com",
                role=Role.WORKER,
                employee_name="Never",
                hourly_rate=Decimal("20"),
            )
            raise RuntimeError

    with pytest.raises(RuntimeError):
        invite_then_fail()
    assert len(mail.outbox) == 0
    assert not User.objects.filter(email="never@example.com").exists()
    assert not AccountToken.objects.exists()


def test_the_response_is_the_only_place_the_link_appears(admin_api, caplog):
    caplog.set_level(logging.DEBUG)
    created = invite(admin_api).json()
    user_id = created["id"]
    token = token_of(created["invite_url"])

    listed = admin_api.get(url("users")).json()
    assert token not in str(listed)
    assert "invite_url" not in str(listed)
    assert token not in caplog.text
    # Not stored: only the hash is, and it is not the token.
    stored = AccountToken.objects.get(user_id=user_id)
    assert stored.token_hash != token
    assert len(stored.token_hash) == 64
    assert token not in str(
        list(AccountToken.objects.values())
    )  # nothing in the table equals or contains it
    assert created["expires_at"]


def test_invite_url_is_in_the_invite_and_resend_responses_only(admin_api, admin):
    created = invite(admin_api).json()
    user_id = created["id"]
    assert "invite_url" in created

    resent = admin_api.post(url("resend-invite", pk=user_id)).json()
    assert "invite_url" in resent

    User.objects.filter(pk=user_id).update(password="!")  # still never set
    other = admin_api.post(url("deactivate", pk=user_id)).json()
    assert "invite_url" not in other
    assert "invite_url" not in admin_api.post(url("reactivate", pk=user_id)).json()
    assert "invite_url" not in admin_api.get(url("users")).json()["results"][0]


def test_the_token_is_hashed_and_expires_in_seven_days(admin_api):
    created = invite(admin_api).json()
    token = AccountToken.objects.get()
    assert token.purpose == AccountTokenPurpose.INVITE
    assert token.token_hash == invitations.hash_token(token_of(created["invite_url"]))
    assert token.created_by.email == User.objects.filter(role=Role.ADMIN).first().email
    assert (
        timedelta(days=6, hours=23)
        < token.expires_at - token.created_at
        < timedelta(days=7, hours=1)
    )
    assert token.email_sent_at is not None


def test_the_invite_link_works_once(admin_api):
    link = invite(admin_api).json()["invite_url"]
    token = token_of(link)

    user = invitations.set_password_from_token(token, GOOD_PASSWORD)

    assert user.check_password(GOOD_PASSWORD)
    with pytest.raises(invitations.InvalidTokenError):
        invitations.set_password_from_token(token, "An0ther-Strong-Pass-77")
    assert AccountToken.objects.get().used_at is not None


def test_an_expired_token_is_refused(admin_api):
    token = token_of(invite(admin_api).json()["invite_url"])
    AccountToken.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(invitations.InvalidTokenError):
        invitations.set_password_from_token(token, GOOD_PASSWORD)


def test_validators_reject_a_weak_password_and_keep_the_token(admin_api):
    token = token_of(invite(admin_api).json()["invite_url"])
    for weak in ("short", "password", "12345678901", "nova@example.com1"):
        with pytest.raises(invitations.PasswordRejectedError) as exc:
            invitations.set_password_from_token(token, weak)
        assert exc.value.messages
    assert AccountToken.objects.get().used_at is None
    invitations.set_password_from_token(token, GOOD_PASSWORD)


# --- Resend -----------------------------------------------------------------------------


def test_resend_revokes_the_old_link_and_sends_a_new_one(admin_api):
    first = invite(admin_api).json()
    second = admin_api.post(url("resend-invite", pk=first["id"])).json()

    assert second["invite_url"] != first["invite_url"]
    assert len(mail.outbox) == 2
    old, new = token_of(first["invite_url"]), token_of(second["invite_url"])
    with pytest.raises(invitations.InvalidTokenError):
        invitations.find_usable_token(old)
    assert invitations.find_usable_token(new).user_id == first["id"]
    rows = AccountToken.objects.order_by("pk")
    assert [bool(r.revoked_at) for r in rows] == [True, False]
    assert AccountToken.objects.filter(revoked_at__isnull=True, used_at__isnull=True).count() == 1


def test_an_expired_invite_shows_as_expired_and_resend_revives_it(admin_api):
    created = invite(admin_api).json()
    AccountToken.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
    row = admin_api.get(url("users")).json()["results"]
    assert [r["status"] for r in row if r["email"] == "nova@example.com"] == ["invite_expired"]

    admin_api.post(url("resend-invite", pk=created["id"]))
    row = admin_api.get(url("users")).json()["results"]
    assert [r["status"] for r in row if r["email"] == "nova@example.com"] == ["invited"]


def test_resend_is_refused_once_a_password_exists(admin_api):
    created = invite(admin_api).json()
    invitations.set_password_from_token(token_of(created["invite_url"]), GOOD_PASSWORD)

    response = admin_api.post(url("resend-invite", pk=created["id"]))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "invite_not_resendable"


# --- Password reset -----------------------------------------------------------------------


def test_a_reset_for_an_active_user_lasts_an_hour_and_ends_old_sessions(admin_api, api_client):
    created = invite(admin_api).json()
    invitations.set_password_from_token(token_of(created["invite_url"]), GOOD_PASSWORD)
    login = api_client.post(
        reverse("v1:accounts:token-obtain"),
        {"email": "nova@example.com", "password": GOOD_PASSWORD},
        format="json",
    ).json()

    reset = admin_api.post(url("password-reset", pk=created["id"]))

    assert reset.status_code == 200
    token = AccountToken.objects.get(purpose=AccountTokenPurpose.PASSWORD_RESET)
    assert timedelta(minutes=59) < token.expires_at - token.created_at <= timedelta(minutes=61)
    assert mail.outbox[-1].subject == "Set a new EL WorkForce password"
    invitations.set_password_from_token(token_of(reset.json()["invite_url"]), "N3w-Strong-Pass-55")
    refused = api_client.post(
        reverse("v1:accounts:token-refresh"), {"refresh": login["refresh"]}, format="json"
    )
    assert refused.status_code == 401


def test_a_reset_needs_a_user_with_a_password(admin_api):
    created = invite(admin_api).json()
    response = admin_api.post(url("password-reset", pk=created["id"]))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "password_reset_not_allowed"


# --- Email failure --------------------------------------------------------------------------


@pytest.fixture
def broken_mail(settings):
    settings.EMAIL_BACKEND = "apps.accounts.tests.test_invitations.BrokenBackend"


class BrokenBackend:
    def __init__(self, *args, **kwargs):
        pass

    def send_messages(self, messages):
        raise OSError("SMTP down")

    def open(self):
        return False

    def close(self):
        pass


def test_an_email_failure_still_returns_201_with_the_link_and_resend_works(
    admin_api, broken_mail, settings, caplog
):
    caplog.set_level(logging.DEBUG)
    response = invite(admin_api)

    assert response.status_code == 201  # a failed email is not an HTTP error
    body = response.json()
    assert "error" not in body
    assert body["email_sent"] is False
    link = body["invite_url"]
    assert body["expires_at"]
    user = User.objects.get(email="nova@example.com")
    assert Employee.objects.filter(user=user).exists()  # the account stays
    assert AccountToken.objects.get().email_sent_at is None
    assert token_of(link) not in caplog.text
    assert "SMTP down" not in caplog.text
    listed = admin_api.get(url("users")).json()["results"]
    assert [(r["status"], r["last_invite_sent"]) for r in listed if r["id"] == user.pk] == [
        ("invited", None)
    ]
    # The shared link works.
    assert invitations.find_usable_token(token_of(link)).user_id == user.pk

    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    resent = admin_api.post(url("resend-invite", pk=user.pk))
    assert resent.status_code == 200
    assert resent.json()["email_sent"] is True
    assert len(mail.outbox) == 1
    with pytest.raises(invitations.InvalidTokenError):
        invitations.find_usable_token(token_of(link))  # the resend revoked it


# --- Sign-in ----------------------------------------------------------------------------------


def test_sign_in_fails_before_the_password_is_set_and_works_after(admin_api, api_client):
    created = invite(admin_api).json()
    credentials = {"email": "nova@example.com", "password": GOOD_PASSWORD}
    login = reverse("v1:accounts:token-obtain")

    assert api_client.post(login, credentials, format="json").status_code == 401
    invitations.set_password_from_token(token_of(created["invite_url"]), GOOD_PASSWORD)
    response = api_client.post(login, credentials, format="json")

    assert response.status_code == 200
    assert "access" in response.json()
    rows = admin_api.get(url("users")).json()["results"]
    assert [r["status"] for r in rows if r["email"] == "nova@example.com"] == ["active"]
    assert [r["last_login"] is not None for r in rows if r["email"] == "nova@example.com"] == [True]


# --- Validation and the list --------------------------------------------------------------------


def test_validation_errors_and_plain_codes(admin_api, make_employee, make_user):
    make_user(email="taken@example.com")
    assert invite(admin_api, email="TAKEN@example.com").json()["error"]["code"] == "email_taken"
    has_login = make_employee(role=Role.WORKER)
    response = admin_api.post(
        url("users"),
        {"email": "e@example.com", "role": "worker", "employee_id": has_login.pk},
        format="json",
    )
    assert response.json()["error"]["code"] == "employee_has_account"
    assert invite(admin_api, role="owner").json()["error"]["code"] == "validation_error"
    bad = admin_api.post(url("users"), {"email": "not-an-email", "role": "worker"}, format="json")
    assert bad.status_code == 400
    assert set(bad.json()["error"]["details"]) >= {"email"}
    both = admin_api.post(
        url("users"),
        {**NEW_PERSON, "employee_id": has_login.pk},
        format="json",
    )
    assert both.status_code == 400
    missing = admin_api.post(
        url("users"), {"email": "m@example.com", "role": "worker"}, format="json"
    )
    assert set(missing.json()["error"]["details"]) >= {"first_name", "last_name", "hourly_rate"}
    ghost = admin_api.post(
        url("users"),
        {"email": "g@example.com", "role": "worker", "employee_id": 999999},
        format="json",
    )
    assert ghost.status_code == 400
    assert len(mail.outbox) == 0


def test_the_list_has_every_status_and_searches(admin_api, make_employee, admin):
    invited = invite(admin_api, email="invited@example.com", first_name="Ivy").json()
    expired = invite(admin_api, email="old@example.com", first_name="Olga").json()
    AccountToken.objects.filter(user_id=expired["id"]).update(
        expires_at=timezone.now() - timedelta(days=1)
    )
    active = make_employee(role=Role.WORKER, name="Abe Active").user
    gone = make_employee(role=Role.WORKER, name="Dee Gone").user
    admin_api.post(url("deactivate", pk=gone.pk))

    rows = {r["email"]: r for r in admin_api.get(url("users")).json()["results"]}

    assert rows["invited@example.com"]["status"] == "invited"
    assert rows["invited@example.com"]["last_invite_sent"] is not None
    assert rows["old@example.com"]["status"] == "invite_expired"
    assert rows[active.email]["status"] == "active"
    assert rows[gone.email]["status"] == "deactivated"
    assert set(rows["invited@example.com"]) == {
        "id",
        "name",
        "email",
        "role",
        "employee_id",
        "employee_number",
        "status",
        "last_invite_sent",
        "last_login",
    }
    found = admin_api.get(url("users"), {"search": "olga"}).json()["results"]
    assert [r["email"] for r in found] == ["old@example.com"]
    assert invited["id"] != expired["id"]


def test_the_list_costs_a_fixed_number_of_queries(admin_api, django_assert_max_num_queries):
    for i in range(6):
        invite(admin_api, email=f"u{i}@example.com")
    with django_assert_max_num_queries(8):
        assert admin_api.get(url("users")).status_code == 200


# --- Deactivation -------------------------------------------------------------------------------


def test_deactivation_refuses_tokens_and_revokes_links(admin_api, api_client):
    created = invite(admin_api).json()
    link_token = token_of(created["invite_url"])
    invitations.set_password_from_token(link_token, GOOD_PASSWORD)
    reset = admin_api.post(url("password-reset", pk=created["id"])).json()
    tokens = api_client.post(
        reverse("v1:accounts:token-obtain"),
        {"email": "nova@example.com", "password": GOOD_PASSWORD},
        format="json",
    ).json()

    deactivated = admin_api.post(url("deactivate", pk=created["id"]))

    assert (deactivated.status_code, deactivated.json()["status"]) == (200, "deactivated")
    me = reverse("v1:accounts:me")
    assert (
        api_client.get(me, headers={"Authorization": f"Bearer {tokens['access']}"}).status_code
        == 401
    )
    refreshed = api_client.post(
        reverse("v1:accounts:token-refresh"), {"refresh": tokens["refresh"]}, format="json"
    )
    assert refreshed.status_code == 401
    assert (
        api_client.post(
            reverse("v1:accounts:token-obtain"),
            {"email": "nova@example.com", "password": GOOD_PASSWORD},
            format="json",
        ).status_code
        == 401
    )
    with pytest.raises(invitations.InvalidTokenError):
        invitations.find_usable_token(token_of(reset["invite_url"]))

    again = admin_api.post(url("reactivate", pk=created["id"]))
    assert again.json()["status"] == "active"
    with pytest.raises(invitations.InvalidTokenError):  # reactivating doesn't revive the link
        invitations.find_usable_token(token_of(reset["invite_url"]))


def test_an_admin_cannot_deactivate_themselves_or_another_admin(admin, admin_api, make_employee):
    assert admin_api.post(url("deactivate", pk=admin.pk)).status_code == 403
    other = make_employee(role=Role.ADMIN).user
    assert admin_api.post(url("deactivate", pk=other.pk)).status_code == 403
    assert admin_api.post(url("deactivate", pk=999999)).status_code == 404
