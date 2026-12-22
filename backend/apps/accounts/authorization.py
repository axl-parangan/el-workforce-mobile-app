"""Role-based authorization: the only place that maps roles to abilities (ADR 011).

Everything else asks ``has_capability(user, Capability.X)`` (or uses the DRF
class ``common.permissions.requires``) instead of comparing role names, so
adding or changing a role is a change to this file alone. A test enforces
that role comparisons do not reappear elsewhere.

Capabilities answer "may this user do this kind of thing at all?". *Which*
records a LeadHand or Employee may touch is decided by scope selectors
(``apps/jobs/selectors/scope.py``) and the owning services.

The mapping is fixed in code. It is shaped so it could later be backed by
Django's Group/Permission tables for runtime editing without touching callers.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

from apps.accounts.models import Role

if TYPE_CHECKING:
    from apps.accounts.models import User


class Capability(StrEnum):
    # --- Own records (every role) ----------------------------------------------------
    ATTENDANCE_RECORD_SELF = "attendance.record_self"
    ATTENDANCE_VIEW_OWN = "attendance.view_own"
    # Future correction workflow: an employee asks a Manager/Admin to fix a punch.
    ATTENDANCE_REQUEST_CORRECTION = "attendance.request_correction"
    # Choose the Client Manager a clock-in is for (ADR 012, Phase 4 revised): whoever
    # performs the clock-in chooses, self or group. Pay never depends on it.
    ATTENDANCE_CHOOSE_CLIENT_MANAGER = "attendance.choose_client_manager"
    JOBS_VIEW_ASSIGNED = "jobs.view_assigned"
    # Create a job. An Employee creator is neither designated nor assigned; a
    # LeadHand creator leads it (Q1). Fields are limited by apps/jobs/services/jobs.py.
    JOBS_CREATE = "jobs.create"

    # --- Crew: limited to jobs the user manages as LeadHand -------------------------
    ATTENDANCE_RECORD_CREW = "attendance.record_crew"
    ATTENDANCE_VIEW_CREW = "attendance.view_crew"
    # May be set as Job.lead_hand.
    JOBS_LEAD = "jobs.lead"
    # Edit the jobs they manage (limited fields: name, address, dates).
    JOBS_EDIT_MANAGED = "jobs.edit_managed"
    # See assignments (crew and history) on the jobs they manage.
    ASSIGNMENTS_VIEW_CREW = "assignments.view_crew"
    # Join any assignable job as an ordinary crew member (themselves only).
    # Grants no management of that job: see apps/jobs/selectors/scope.py.
    ASSIGNMENTS_SELF_ASSIGN = "assignments.self_assign"

    # --- Company-wide operations --------------------------------------------------------
    ATTENDANCE_RECORD_ANY = "attendance.record_any"
    ATTENDANCE_VIEW_ANY = "attendance.view_any"
    ATTENDANCE_REVIEW = "attendance.review"
    # Edit any job, all fields.
    JOBS_EDIT_ANY = "jobs.edit_any"
    # See every job (also granted to LeadHands, so they can find jobs to join).
    JOBS_VIEW_ANY = "jobs.view_any"
    ASSIGNMENTS_MANAGE = "assignments.manage"
    # List employees (no pay data), e.g. to assign them or designate LeadHands.
    EMPLOYEES_VIEW_ANY = "employees.view_any"
    # Invite and manage LeadHand and Employee accounts (Admins only since 2026-12-22, ADR 016).
    ACCOUNTS_MANAGE_STAFF = "accounts.manage_staff"
    # Create and manage Manager accounts.
    ACCOUNTS_MANAGE_MANAGERS = "accounts.manage_managers"

    # --- Job clients (ADR 012) -----------------------------------------------------------
    # Choose a job's client when creating it, and change it (Crew Leaders: only on
    # the jobs they manage, never clearing it; apps/jobs/services). ``kind``
    # (internal jobs) additionally needs jobs.edit_any.
    JOBS_SET_CLIENT = "jobs.set_client"

    # --- Clients (ADR 012) ---------------------------------------------------------------
    # Browse clients and Client Manager names (no contact details).
    CLIENTS_VIEW = "clients.view"
    # Create and edit clients and Client Managers; see Client Manager email and phone.
    CLIENTS_MANAGE = "clients.manage"

    # --- Payroll (ADR 005) -----------------------------------------------------------------
    # Preview, create, regenerate, approve, mark paid and cancel payroll runs; read
    # their lines and hours (money needs payroll.view_pay).
    PAYROLL_MANAGE = "payroll.manage"
    # See money in payroll: rates, gross, adjustments, final amounts and money totals (Admins
    # only). Without it every payroll payload and CSV omits them; hours stay.
    PAYROLL_VIEW_PAY = "payroll.view_pay"
    # Sign off and revoke a job group's hours for a pay period (ADR 014). Admins only;
    # Managers see the sign-off status through payroll.manage.
    PAYROLL_SIGN_OFF_JOBS = "payroll.sign_off_jobs"

    # --- Invoicing (ADR 015) -------------------------------------------------------------------
    # See invoices and their billing view (hours only, no money).
    INVOICING_VIEW = "invoicing.view"
    # Build, refresh, issue and credit invoices (Admins only).
    INVOICING_MANAGE = "invoicing.manage"


_EMPLOYEE = frozenset(
    {
        Capability.ATTENDANCE_RECORD_SELF,
        Capability.ATTENDANCE_VIEW_OWN,
        Capability.ATTENDANCE_REQUEST_CORRECTION,
        Capability.ATTENDANCE_CHOOSE_CLIENT_MANAGER,
        Capability.JOBS_VIEW_ASSIGNED,
        Capability.JOBS_CREATE,
    }
)

# LeadHand: an ordinary employee plus crew responsibilities. Not a junior Manager.
_LEADHAND = _EMPLOYEE | {
    Capability.ATTENDANCE_RECORD_CREW,
    Capability.ATTENDANCE_VIEW_CREW,
    Capability.JOBS_LEAD,
    Capability.JOBS_EDIT_MANAGED,
    Capability.JOBS_VIEW_ANY,
    Capability.ASSIGNMENTS_VIEW_CREW,
    Capability.ASSIGNMENTS_SELF_ASSIGN,
    Capability.CLIENTS_VIEW,
    Capability.JOBS_SET_CLIENT,
}

# Manager: company-wide operations. Still an employee who clocks in themselves.
_MANAGER = _EMPLOYEE | {
    Capability.ATTENDANCE_RECORD_ANY,
    Capability.ATTENDANCE_VIEW_ANY,
    Capability.ATTENDANCE_REVIEW,
    Capability.JOBS_EDIT_ANY,
    Capability.JOBS_VIEW_ANY,
    Capability.ASSIGNMENTS_MANAGE,
    Capability.EMPLOYEES_VIEW_ANY,
    Capability.CLIENTS_VIEW,
    Capability.CLIENTS_MANAGE,
    Capability.JOBS_SET_CLIENT,
    Capability.PAYROLL_MANAGE,
    Capability.INVOICING_VIEW,
}

# Admin: everything a Manager can do, plus every account except other Admins (ADR 016).
_ADMIN = _MANAGER | {
    Capability.ACCOUNTS_MANAGE_STAFF,
    Capability.ACCOUNTS_MANAGE_MANAGERS,
    Capability.PAYROLL_SIGN_OFF_JOBS,
    Capability.PAYROLL_VIEW_PAY,
    Capability.INVOICING_MANAGE,
}

ROLE_CAPABILITIES: dict[str, frozenset[Capability]] = {
    Role.WORKER: _EMPLOYEE,
    Role.LEADHAND: frozenset(_LEADHAND),
    Role.MANAGER: frozenset(_MANAGER),
    Role.ADMIN: frozenset(_ADMIN),
}


def capabilities_for(user: User | None) -> frozenset[Capability]:
    """All capabilities of an active, authenticated user; empty otherwise or for unknown roles."""
    if user is None or not user.is_authenticated or not user.is_active:
        return frozenset()
    return ROLE_CAPABILITIES.get(getattr(user, "role", None), frozenset())


def has_capability(user: User | None, capability: Capability) -> bool:
    return capability in capabilities_for(user)


def has_any_capability(user: User | None, *capabilities: Capability) -> bool:
    granted = capabilities_for(user)
    return any(capability in granted for capability in capabilities)


def manageable_roles(actor: User | None) -> frozenset[str]:
    """Roles whose accounts ``actor`` may create and manage.

    - Superusers: every role, including Admin.
    - Admins: Employee, LeadHand and Manager accounts. Managers manage no accounts (ADR 016).
    Admin accounts are superuser-only, so no API user can create or grant Admin.
    """
    if actor is None or not actor.is_authenticated or not actor.is_active:
        return frozenset()
    if actor.is_superuser:
        return frozenset(Role.values)
    roles: set[str] = set()
    if has_capability(actor, Capability.ACCOUNTS_MANAGE_STAFF):
        roles |= {Role.LEADHAND, Role.WORKER}
    if has_capability(actor, Capability.ACCOUNTS_MANAGE_MANAGERS):
        roles.add(Role.MANAGER)
    return frozenset(roles)


def can_manage_role(actor: User | None, role: str) -> bool:
    """May ``actor`` create or manage accounts that hold ``role``?"""
    return role in manageable_roles(actor)
