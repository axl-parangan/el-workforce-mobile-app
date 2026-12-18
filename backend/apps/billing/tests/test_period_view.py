# ruff: noqa: PT018
"""The period billing view (ADR 015): rows per (client, Client Manager) sorted Client, Manager,
invoice state and blockers, and the groups that can't be invoiced with their fix."""

import pytest

from apps.accounts.models import Role
from apps.billing.selectors.period import FIXES, period_billing
from apps.billing.services import drafts
from apps.billing.tests.helpers import (
    PERIOD,
    approve_run,
    issued_invoice,
    move_session,
    sign,
    work,
)
from apps.clients.models import Client, ClientManager
from apps.payroll.services import runs

pytestmark = pytest.mark.django_db


@pytest.fixture
def city(shop, world, make_employee, make_assignment, make_job):
    """The shop (Acme: Jane, Kim) plus Beta (Bob), a lower-case client without managers, and one
    group of each unbillable kind."""
    beta = Client.objects.get(name="Beta Builders")
    bob = world["managers"]["bob"]
    apex = Client.objects.create(name="apex Ltd")  # lower case: sorts by casefold
    beta_job = make_job(job_number="J-BETA", client=beta)
    apex_job = make_job(job_number="J-APEX", client=apex)
    pending_job = make_job(job_number="J-PENDING")  # a client job with no client yet
    people = {
        n: make_employee(role=Role.WORKER, name=n) for n in ("Fay Six", "Gus Seven", "Hal Eight")
    }
    for employee in people.values():
        for job in (beta_job, apex_job, pending_job, world["jobs"]["internal"], shop["a1"]):
            make_assignment(employee=employee, job=job)
    fay, gus, hal = people.values()
    work(fay, beta_job, "08:00", "12:00", cm=bob)
    work(gus, apex_job, "08:00", "12:00")
    work(hal, pending_job, "08:00", "10:00")
    work(world["people"]["lead"], world["jobs"]["internal"], "08:00", "09:00")
    work(world["people"]["admin"], shop["a1"], "13:00", "14:00")  # Acme, no Client Manager
    return {**shop, "beta_job": beta_job, "apex_job": apex_job, "bob": bob, "apex": apex}


def names(view):
    return [(r["client"]["name"], (r["client_manager"] or {}).get("name")) for r in view["rows"]]


def test_rows_are_one_per_client_and_manager_sorted_client_then_manager(city):
    view = period_billing(PERIOD)

    assert names(view) == [
        ("Acme Construction", "Jane Smith"),
        ("Acme Construction", "Kim Second"),
        ("apex Ltd", None),
        ("Beta Builders", "Bob Other"),
    ]
    jane = view["rows"][0]
    assert [g["job_number"] for g in jane["groups"]] == ["J-ACME", "J-ACME2"]
    assert jane["hours_in_period"]["session_count"] == 4
    assert jane["hours_in_period"]["payable_seconds"] == (4 + 3 + 2 + 3) * 3600
    assert jane["invoice_state"] == "none" and jane["invoice"] is None


def test_the_unbillable_groups_are_listed_with_a_reason_and_a_fix_and_hold_nothing_back(city):
    view = period_billing(PERIOD)

    reasons = {u["job_number"]: u for u in view["unbillable"]}
    assert set(reasons) == {"J-ACME", "J-PENDING", "J-INT"}
    assert reasons["J-ACME"]["reason"] == "no_client_manager"
    assert reasons["J-ACME"]["client_manager"] is None
    assert reasons["J-ACME"]["fix"] == FIXES["no_client_manager"]
    assert "sign" in reasons["J-ACME"]["fix"]
    assert reasons["J-PENDING"]["reason"] == "no_client"
    assert reasons["J-PENDING"]["fix"] == "Assign the job's client."
    assert reasons["J-INT"]["reason"] == "internal"
    assert reasons["J-INT"]["fix"] == "Internal jobs are never invoiced."
    assert reasons["J-ACME"]["session_count"] == 1
    # None of them is a row, and they don't stop Jane's invoice from being ready.
    assert ("Acme Construction", None) not in names(view)


def test_a_billable_row_is_unaffected_by_the_unbillable_groups(city, admin_user, manager_user):
    sign(city["a1"], city["jane"], admin_user)
    sign(city["a2"], city["jane"], admin_user)
    drafts.build_draft(city["acme"], city["jane"], PERIOD, admin_user)
    approve_run(admin_user, manager_user)

    jane = period_billing(PERIOD)["rows"][0]

    assert jane["blockers"] == [] and jane["can_issue"]
    assert period_billing(PERIOD)["unbillable"]  # still there, and nothing else waits on them


def test_with_no_run_the_row_is_blocked_by_payroll_and_by_each_unsigned_group(city):
    view = period_billing(PERIOD)

    assert view["run"] is None
    jane = view["rows"][0]
    assert [b["code"] for b in jane["blockers"]] == [
        "payroll_not_approved",
        "group_unsigned",
        "group_unsigned",
    ]
    assert jane["blockers"][0]["run_status"] is None
    assert jane["payroll_run_status"] is None and not jane["can_issue"]


def test_with_a_draft_run_and_with_an_approved_run(city, admin_user, manager_user):
    sign(city["a1"], city["jane"], admin_user)
    sign(city["a2"], city["jane"], admin_user)
    run = runs.create_draft(PERIOD, manager_user)

    drafted = period_billing(PERIOD)
    assert drafted["run"] == {"id": run.pk, "status": "draft"}
    assert drafted["rows"][0]["blockers"][0] == {
        "code": "payroll_not_approved",
        "run_status": "draft",
    }

    runs.approve(run, admin_user)
    approved = period_billing(PERIOD)
    assert approved["run"]["status"] == "approved"
    jane = approved["rows"][0]
    assert [b["code"] for b in jane["blockers"]] == []

    runs.mark_paid(run, admin_user)
    assert period_billing(PERIOD)["run"]["status"] == "paid"
    assert period_billing(PERIOD)["rows"][0]["payroll_run_status"] == "paid"


def test_the_invoice_state_of_a_row_is_none_draft_current_or_stale_or_issued(
    city, admin_user, manager_user
):
    sign(city["a1"], city["jane"], admin_user)
    sign(city["a1"], city["kim"], admin_user)
    drafts.build_draft(city["acme"], city["jane"], PERIOD, admin_user)
    kim = drafts.build_draft(city["acme"], city["kim"], PERIOD, admin_user).invoice
    move_session(city["sessions"]["e5"], city["jane"], manager_user)  # stales both drafts
    run = approve_run(admin_user, manager_user)
    issued_invoice(city["beta_job"].client, city["bob"], run, admin_user)

    rows = {
        (r["client"]["name"], (r["client_manager"] or {}).get("name")): r
        for r in period_billing(PERIOD)["rows"]
    }

    jane = rows[("Acme Construction", "Jane Smith")]
    assert (jane["invoice_state"], jane["invoice"]["state"]) == ("draft", "stale")
    assert jane["invoice"]["state_reasons"] == ["group_changed"]
    kim_row = rows[("Acme Construction", "Kim Second")]
    assert kim_row["invoice"]["id"] == kim.pk
    assert kim_row["invoice"]["state_reasons"] == ["group_removed"]
    assert kim_row["groups"] == []  # its only session moved away; the row stays for the draft
    assert rows[("apex Ltd", None)]["invoice_state"] == "none"
    beta = rows[("Beta Builders", "Bob Other")]
    assert (beta["invoice_state"], beta["invoice"]["status"], beta["invoice"]["state"]) == (
        "issued",
        "issued",
        None,
    )
    assert beta["blockers"] == [] and not beta["can_issue"]


def test_a_credited_invoice_is_not_a_current_invoice(city, admin_user, manager_user):
    run = approve_run(admin_user, manager_user)
    original = issued_invoice(city["acme"], city["jane"], run, admin_user)
    original.status = "credited"
    from apps.billing.models import Invoice

    note = Invoice.objects.create(
        kind="credit_note",
        credits=original,
        client=city["acme"],
        client_manager=city["jane"],
        period_start=PERIOD.start,
        period_end=PERIOD.end,
        created_by=admin_user,
    )
    note.status, note.number, note.issued_at = "issued", "CRN-2026-0001", original.issued_at
    note.issued_by, note.payroll_run = admin_user, run
    note.save()
    original.save()

    jane = period_billing(PERIOD)["rows"][0]

    assert jane["invoice_state"] == "none"


def test_a_client_that_uses_managers_but_whose_manager_is_inactive_is_still_a_row(city, admin_user):
    ClientManager.objects.filter(pk=city["kim"].pk).update(is_active=False)

    assert ("Acme Construction", "Kim Second") in names(period_billing(PERIOD))
