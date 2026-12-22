"""The central role -> capability map and the DRF classes built on it."""

import pytest
from django.contrib.auth.models import AnonymousUser
from rest_framework.test import APIRequestFactory

from apps.accounts.authorization import (
    ROLE_CAPABILITIES,
    Capability,
    capabilities_for,
    has_capability,
    manageable_roles,
)
from apps.accounts.models import Role, User
from common.permissions import requires

C = Capability

# The approved matrix (ADR 011), written out explicitly so any change is deliberate.
EXPECTED = {
    Role.WORKER: {
        C.ATTENDANCE_RECORD_SELF,
        C.ATTENDANCE_VIEW_OWN,
        C.ATTENDANCE_REQUEST_CORRECTION,
        C.ATTENDANCE_CHOOSE_CLIENT_MANAGER,  # 2026-12-17 (ADR 012, Phase 4 revised): all four roles
        C.JOBS_VIEW_ASSIGNED,
        C.JOBS_CREATE,  # 2026-11-21: Employees create jobs (not designated, not assigned)
    },
    Role.LEADHAND: {
        C.ATTENDANCE_RECORD_SELF,
        C.ATTENDANCE_VIEW_OWN,
        C.ATTENDANCE_REQUEST_CORRECTION,
        C.ATTENDANCE_CHOOSE_CLIENT_MANAGER,  # 2026-12-17 (ADR 012, Phase 4 revised): all four roles
        C.JOBS_VIEW_ASSIGNED,
        C.ATTENDANCE_RECORD_CREW,
        C.ATTENDANCE_VIEW_CREW,
        C.JOBS_LEAD,
        C.JOBS_CREATE,
        C.JOBS_EDIT_MANAGED,
        C.ASSIGNMENTS_VIEW_CREW,
        # 2026-11-21: see every job and join one as an ordinary crew member.
        C.JOBS_VIEW_ANY,
        C.ASSIGNMENTS_SELF_ASSIGN,
        # 2026-12-02 (ADR 012): browse clients; no contact details, no editing.
        C.CLIENTS_VIEW,
        # ADR 012 Phase 2: choose a client at creation; change it on managed jobs.
        C.JOBS_SET_CLIENT,
    },
    Role.MANAGER: {
        C.ATTENDANCE_RECORD_SELF,
        C.ATTENDANCE_VIEW_OWN,
        C.ATTENDANCE_REQUEST_CORRECTION,
        C.ATTENDANCE_CHOOSE_CLIENT_MANAGER,  # 2026-12-17 (ADR 012, Phase 4 revised): all four roles
        C.JOBS_VIEW_ASSIGNED,
        C.ATTENDANCE_RECORD_ANY,
        C.ATTENDANCE_VIEW_ANY,
        C.ATTENDANCE_REVIEW,
        C.JOBS_CREATE,
        C.JOBS_EDIT_ANY,
        C.JOBS_VIEW_ANY,
        C.ASSIGNMENTS_MANAGE,
        C.EMPLOYEES_VIEW_ANY,
        # 2026-12-02 (ADR 012): clients and Client Managers, with contact details.
        C.CLIENTS_VIEW,
        C.CLIENTS_MANAGE,
        C.JOBS_SET_CLIENT,
        # 2026-12-09 (payroll MVP): payroll runs, lines and hours (money: Admins, 2026-12-22).
        C.PAYROLL_MANAGE,
        # 2026-12-20 (ADR 015): see invoices (hours only).
        C.INVOICING_VIEW,
    },
}
# 2026-12-19 (ADR 014): only Admins sign off jobs for payroll.
EXPECTED[Role.ADMIN] = EXPECTED[Role.MANAGER] | {
    C.ACCOUNTS_MANAGE_STAFF,  # 2026-12-22 (ADR 016): only Admins invite and manage users
    C.ACCOUNTS_MANAGE_MANAGERS,
    C.PAYROLL_SIGN_OFF_JOBS,
    C.PAYROLL_VIEW_PAY,  # 2026-12-22 (ADR 005): only Admins see payroll money
    C.INVOICING_MANAGE,  # 2026-12-20 (ADR 015): build, issue and credit invoices
}


@pytest.mark.parametrize("role", Role.values)
def test_role_capabilities_match_the_approved_matrix(role):
    assert set(ROLE_CAPABILITIES[role]) == EXPECTED[role]


def test_every_role_has_a_mapping():
    assert set(ROLE_CAPABILITIES) == set(Role.values)


def test_leadhand_is_not_a_junior_manager():
    leadhand = ROLE_CAPABILITIES[Role.LEADHAND]
    for company_wide in (
        C.ATTENDANCE_RECORD_ANY,
        C.ATTENDANCE_VIEW_ANY,
        C.ATTENDANCE_REVIEW,
        C.ASSIGNMENTS_MANAGE,
        C.ACCOUNTS_MANAGE_STAFF,
        C.JOBS_EDIT_ANY,
        C.EMPLOYEES_VIEW_ANY,
        C.CLIENTS_MANAGE,
        C.PAYROLL_MANAGE,
        C.PAYROLL_SIGN_OFF_JOBS,
        C.INVOICING_VIEW,
        C.INVOICING_MANAGE,
    ):
        assert company_wide not in leadhand
    # jobs.view_any is shared with LeadHands (2026-11-21); it only widens what they see.


def test_employees_get_job_creation_and_nothing_else_new():
    worker = ROLE_CAPABILITIES[Role.WORKER]
    for forbidden in (
        C.JOBS_EDIT_MANAGED,
        C.JOBS_EDIT_ANY,
        C.JOBS_VIEW_ANY,
        C.JOBS_LEAD,
        C.ASSIGNMENTS_MANAGE,
        C.ASSIGNMENTS_VIEW_CREW,
        C.ASSIGNMENTS_SELF_ASSIGN,
        C.ATTENDANCE_RECORD_CREW,
        C.ATTENDANCE_VIEW_CREW,
        C.ATTENDANCE_VIEW_ANY,
        C.EMPLOYEES_VIEW_ANY,
        # No client browsing; Client Manager names reach Employees only through
        # their assigned jobs (ADR 012, K7, from Phase 2).
        C.CLIENTS_VIEW,
        C.CLIENTS_MANAGE,
        # Employees create client-pending jobs only (ADR 012).
        C.JOBS_SET_CLIENT,
        C.PAYROLL_MANAGE,
        C.PAYROLL_SIGN_OFF_JOBS,
        C.INVOICING_VIEW,
        C.INVOICING_MANAGE,
    ):
        assert forbidden not in worker


def test_self_assignment_is_leadhand_only():
    holders = {
        role for role, caps in ROLE_CAPABILITIES.items() if C.ASSIGNMENTS_SELF_ASSIGN in caps
    }
    assert holders == {Role.LEADHAND}


def test_managers_cannot_lead_jobs_or_manage_managers():
    assert C.JOBS_LEAD not in ROLE_CAPABILITIES[Role.MANAGER]
    assert C.ACCOUNTS_MANAGE_MANAGERS not in ROLE_CAPABILITIES[Role.MANAGER]


@pytest.mark.django_db
def test_inactive_unknown_and_anonymous_users_have_no_capabilities(make_user):
    inactive = make_user(role=Role.ADMIN)
    inactive.is_active = False
    unknown = User(email="x@example.com", role="contractor")

    assert capabilities_for(inactive) == frozenset()
    assert capabilities_for(unknown) == frozenset()
    assert capabilities_for(AnonymousUser()) == frozenset()
    assert capabilities_for(None) == frozenset()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("role", "superuser", "expected"),
    [
        (Role.WORKER, False, set()),
        (Role.LEADHAND, False, set()),
        (Role.MANAGER, False, set()),  # ADR 016: Managers manage no accounts
        (Role.ADMIN, False, {Role.MANAGER, Role.LEADHAND, Role.WORKER}),
        (Role.ADMIN, True, set(Role.values)),
    ],
)
def test_manageable_roles(make_user, role, superuser, expected):
    user = make_user(role=role)
    user.is_superuser = superuser

    assert set(manageable_roles(user)) == expected


def request_for(user):
    request = APIRequestFactory().get("/")
    request.user = user
    return request


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("role", "expected"),
    [(Role.ADMIN, True), (Role.MANAGER, True), (Role.LEADHAND, True), (Role.WORKER, False)],
)
def test_requires_grants_with_any_listed_capability(make_user, role, expected):
    permission = requires(C.ATTENDANCE_RECORD_ANY, C.ATTENDANCE_RECORD_CREW)()

    assert permission.has_permission(request_for(make_user(role=role)), view=None) is expected


def test_requires_rejects_anonymous_users():
    permission = requires(C.ATTENDANCE_VIEW_OWN)()

    assert permission.has_permission(request_for(AnonymousUser()), view=None) is False


def test_requires_needs_a_capability():
    with pytest.raises(ValueError, match="at least one"):
        requires()


@pytest.mark.django_db
def test_has_capability(make_user):
    assert has_capability(make_user(role=Role.MANAGER), C.ATTENDANCE_REVIEW)
    assert not has_capability(make_user(role=Role.LEADHAND), C.ATTENDANCE_REVIEW)


def test_invoicing_is_viewed_by_managers_and_run_by_admins_only():
    assert {r for r, caps in ROLE_CAPABILITIES.items() if C.INVOICING_VIEW in caps} == {
        Role.MANAGER,
        Role.ADMIN,
    }
    assert {r for r, caps in ROLE_CAPABILITIES.items() if C.INVOICING_MANAGE in caps} == {
        Role.ADMIN
    }
