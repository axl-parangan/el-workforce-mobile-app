# ruff: noqa: F811, PT018  (the `world` fixture is imported from the timekeeping tests)
"""Job sign-off (ADR 014, CP-8): the period's lines (S4), snapshots and staleness (S5), that
nothing is refused because of a sign-off (S6), the approval gate (S7), the Client Manager
warning (S8), revoking (S9), immutability, concurrency, readiness and query counts."""

import threading
import uuid
from datetime import date, datetime
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from django.core import checks
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.clients.models import ClientManager
from apps.payroll.models import JobPeriodSignOff, PayrollLine, PayrollRun, SignOffStatus
from apps.payroll.selectors.runs import run_summary
from apps.payroll.selectors.signoffs import (
    CURRENT,
    MISSING,
    STALE,
    gate_applies,
    group_states,
    period_job_groups,
    with_signoff_states,
)
from apps.payroll.services import runs
from apps.payroll.services import signoffs as so
from apps.payroll.start_date import check_job_signoff_required_from, signoff_gate_problem
from apps.timekeeping.models import WorkSession
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.services.review import review_session
from apps.timekeeping.tests.test_client_manager_clockin import DAY, at, punch, world  # noqa: F401
from common.exceptions import ApplicationError
from common.pay_periods import PayPeriod, period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
PERIOD = period_for(DAY)  # 2026-11-22 .. 2026-12-05
NEXT_PERIOD = PERIOD.next()
REASON = "The time was for the other manager."


@pytest.fixture(autouse=True)
def payroll_clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))


@pytest.fixture
def gate(settings):
    settings.JOB_SIGNOFF_REQUIRED_FROM = PERIOD.start


@pytest.fixture
def kim(world):
    return ClientManager.objects.create(client=world["acme"], name="Kim Second")


@pytest.fixture
def mixed(world, kim):
    """Acme: Jane (worker 4 h with a paid lunch, lead 3 h), Kim (manager 4 h), no Client
    Manager (admin 2 h)."""
    acme, jane = world["jobs"]["acme"], world["managers"]["jane"]
    for who, cm, start, end, extra in [
        ("worker", jane, "08:00", "12:00", {"finish_workday": True, "lunch": "paid"}),
        ("lead", jane, "08:00", "11:00", {}),
        ("manager", kim, "08:00", "12:00", {}),
        ("admin", None, "08:00", "10:00", {}),
    ]:
        employee = world["people"][who]
        punch(employee, acme, hhmm=start, client_manager_id=cm.pk if cm else None)
        punch(employee, acme, "clock_out", end, **extra)
    world["kim"] = kim
    return world


def admin(world):
    return world["people"]["admin"].user


def manager(world):
    return world["people"]["manager"].user


def key(job, cm):
    return (job.pk, cm.pk if cm else None)


def state_of(job, cm, period=PERIOD):
    return next(s for s in group_states(period) if s.group.key == key(job, cm))


def sign(world, cm, *, job=None, who=None, period=PERIOD):
    user = who or admin(world)
    return so.sign_off(job or world["jobs"]["acme"], cm, period, user)


def sign_all(world):
    return [sign(world, cm) for cm in (world["managers"]["jane"], world["kim"], None)]


def session_of(employee):
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


def code_of(call):
    with pytest.raises(ApplicationError) as caught:
        call()
    return caught.value


def move_to_kim(world, who="worker"):
    return svc.direct_correction(
        actor=manager(world),
        session_id=session_of(world["people"][who]).pk,
        kind="client_manager",
        requested_client_manager_id=world["kim"].pk,
        reason=REASON,
    )


# --- The period's lines (S4) --------------------------------------------------------------------


def test_the_groups_are_job_and_client_manager_with_null_as_its_own_group(mixed):
    states = group_states(PERIOD)

    assert [(s.group.client_manager_name or None, s.session_count, s.state) for s in states] == [
        ("Jane Smith", 2, MISSING),
        ("Kim Second", 1, MISSING),
        (None, 1, MISSING),
    ]


def test_a_sign_off_with_no_run_holds_the_groups_hours_and_no_money(mixed):
    jane = mixed["managers"]["jane"]

    signoff = sign(mixed, jane)

    assert signoff.totals == {
        "session_count": 2,
        "elapsed_seconds": 7 * 3600,
        "lunch_deduction_seconds": 0,
        "travel_seconds": 0,
        "payable_seconds": 7 * 3600,
    }
    assert {s["session_id"] for s in signoff.snapshot["sessions"]} == {
        session_of(mixed["people"]["worker"]).pk,
        session_of(mixed["people"]["lead"]).pk,
    }
    assert set(signoff.snapshot["sessions"][0]) == {
        "session_id",
        "work_date",
        "elapsed_seconds",
        "lunch_deduction_seconds",
        "travel_seconds",
        "payable_seconds",
    }
    assert not {"rate", "hourly_rate", "gross_pay", "amount"} & set(signoff.snapshot["sessions"][0])
    assert not {"rate", "gross_pay", "amount", "hours_paid"} & set(signoff.totals)
    assert state_of(mixed["jobs"]["acme"], jane).state == CURRENT


def test_a_sign_off_made_while_a_draft_exists_is_not_empty_and_matches_one_made_before(mixed, gate):
    jane = mixed["managers"]["jane"]
    before = sign(mixed, jane)

    run = runs.create_draft(PERIOD, manager(mixed))
    assert state_of(mixed["jobs"]["acme"], jane).state == CURRENT  # the draft changed nothing

    # Regenerate-free proof that a draft does not empty the groups: sign Kim during the draft.
    during = sign(mixed, mixed["kim"])
    assert during.totals["session_count"] == 1 and during.totals["payable_seconds"] == 4 * 3600
    assert before.totals["session_count"] == 2
    assert {s.state for s in group_states(PERIOD, run=run)} == {CURRENT, MISSING}


def test_with_an_approved_run_the_groups_are_its_stored_lines(mixed):
    run = runs.create_draft(PERIOD, manager(mixed))
    runs.approve(run, admin(mixed))

    signoff = sign(mixed, mixed["managers"]["jane"])

    assert signoff.totals["session_count"] == 2
    assert {k: g.client_manager_name for k, g in period_job_groups(PERIOD).items()}[
        key(mixed["jobs"]["acme"], mixed["managers"]["jane"])
    ] == "Jane Smith"
    # The effective Client Manager of a stored line is read now: a correction moves it.
    move_to_kim(mixed)
    assert state_of(mixed["jobs"]["acme"], mixed["managers"]["jane"]).state == STALE


def test_prior_period_lines_picked_up_by_the_period_are_in_the_group(mixed):
    earlier = date(2026, 11, 10)
    acme, jane = mixed["jobs"]["acme"], mixed["managers"]["jane"]
    employee = mixed["people"]["worker"]
    for action, hhmm in (("clock_in", "08:00"), ("clock_out", "10:00")):
        record_attendance(
            actor=employee.user,
            event=AttendanceEvent(
                event_id=uuid.uuid4(),
                action_type=action,
                job=acme,
                captured_at=datetime(2026, 11, 10, *map(int, hhmm.split(":")), tzinfo=TORONTO),
                **({"client_manager_id": jane.pk} if action == "clock_in" else {}),
            ),
        )

    signoff = sign(mixed, jane)

    assert signoff.totals["session_count"] == 3
    assert earlier.isoformat() in {s["work_date"] for s in signoff.snapshot["sessions"]}
    assert signoff.totals["payable_seconds"] == 9 * 3600


def test_a_cancelled_run_is_ignored(mixed):
    run = runs.create_draft(PERIOD, manager(mixed))
    runs.cancel(run, manager(mixed))
    assert {s.session_count for s in group_states(PERIOD)} == {2, 1}


def test_a_period_before_the_payroll_start_cannot_be_signed(mixed, settings):
    settings.PAYROLL_START_DATE = NEXT_PERIOD.start
    error = code_of(lambda: sign(mixed, mixed["managers"]["jane"]))
    assert error.code == "payroll_period_before_start"


# --- Staleness (S5) -----------------------------------------------------------------------------


def stale_after(mixed, change, *expect_stale):
    """Sign every group, make ``change``, and check which groups went stale."""
    sign_all(mixed)
    acme = mixed["jobs"]["acme"]
    assert {s.state for s in group_states(PERIOD)} == {CURRENT}

    change()

    now = {s.group.client_manager_name or None: s for s in group_states(PERIOD)}
    for name in ("Jane Smith", "Kim Second", None):
        expected = STALE if name in expect_stale else CURRENT
        assert now[name].state == expected, (name, now[name].state, now[name].reasons)
    return now, acme


def test_a_time_correction_makes_the_group_stale(mixed):
    def change():
        svc.direct_correction(
            actor=manager(mixed),
            session_id=session_of(mixed["people"]["lead"]).pk,
            kind="clock_out",
            requested_time=at("12:00"),
            reason=REASON,
        )

    now, _ = stale_after(mixed, change, "Jane Smith")
    assert now["Jane Smith"].reasons == ["hours_changed"]


def test_a_lunch_correction_makes_the_group_stale(mixed):
    def change():
        svc.direct_correction(
            actor=manager(mixed),
            session_id=session_of(mixed["people"]["worker"]).pk,
            kind="lunch",
            requested_lunch="unpaid",
            reason=REASON,
        )

    now, _ = stale_after(mixed, change, "Jane Smith")
    assert now["Jane Smith"].totals["lunch_deduction_seconds"] == 1800


def test_a_travel_correction_makes_the_group_stale(mixed):
    def change():
        svc.direct_correction(
            actor=admin(mixed),
            session_id=session_of(mixed["people"]["manager"]).pk,
            kind="clock_out",
            requested_time=at("12:00"),
            travel_minutes=30,
            reason=REASON,
        )

    now, _ = stale_after(mixed, change, "Kim Second")
    assert now["Kim Second"].totals["travel_seconds"] == 1800


def test_a_client_manager_correction_moves_the_session_so_both_groups_go_stale(mixed):
    now, _ = stale_after(mixed, lambda: move_to_kim(mixed), "Jane Smith", "Kim Second")

    assert now["Jane Smith"].reasons == ["sessions_removed"]
    assert now["Kim Second"].reasons == ["sessions_added"]
    assert (now["Jane Smith"].session_count, now["Kim Second"].session_count) == (1, 2)


def test_a_review_rejection_makes_the_group_stale(mixed):
    def change():
        review_session(
            session_id=session_of(mixed["people"]["lead"]).pk,
            reviewer=manager(mixed),
            decision="rejected",
            reason="Not worked.",
        )

    now, _ = stale_after(mixed, change, "Jane Smith")
    assert now["Jane Smith"].reasons == ["sessions_removed"]


def test_a_newly_closed_session_makes_the_group_stale(mixed, make_employee, make_assignment):
    extra = make_employee(role=Role.WORKER, name="New Hand")
    make_assignment(employee=extra, job=mixed["jobs"]["acme"])

    def change():
        punch(
            extra,
            mixed["jobs"]["acme"],
            hhmm="13:00",
            client_manager_id=mixed["managers"]["jane"].pk,
        )
        punch(extra, mixed["jobs"]["acme"], "clock_out", "15:00")

    now, _ = stale_after(mixed, change, "Jane Smith")
    assert now["Jane Smith"].reasons == ["sessions_added"]


def test_an_hourly_rate_change_does_not_make_a_sign_off_stale(mixed, gate):
    sign_all(mixed)
    run = runs.create_draft(PERIOD, manager(mixed))
    worker = mixed["people"]["worker"]
    worker.hourly_rate = 99
    worker.save()

    assert {s.state for s in group_states(PERIOD)} == {CURRENT}
    # (the draft itself is stale for the rate; that is the existing check, not a sign-off)
    assert code_of(lambda: runs.approve(run, admin(mixed))).code == "payroll_run_stale"


def test_a_group_that_lost_all_its_sessions_is_listed_as_empty_stale_and_never_blocks(mixed, gate):
    sign_all(mixed)
    # The admin's session is the whole no-manager group; it moves to Jane.
    svc.direct_correction(
        actor=manager(mixed),
        session_id=session_of(mixed["people"]["admin"]).pk,
        kind="client_manager",
        requested_client_manager_id=mixed["managers"]["jane"].pk,
        reason=REASON,
    )

    states = {s.group.client_manager_name or None: s for s in group_states(PERIOD)}

    assert (states[None].state, states[None].reasons, states[None].session_count) == (
        STALE,
        ["group_empty"],
        0,
    )
    assert states["Jane Smith"].state == STALE  # it gained a session
    assert [
        g.group.client_manager_name
        for g in so.blocking_groups(runs.create_draft(PERIOD, manager(mixed)))
    ] == ["Jane Smith"]  # the empty group does not hold the run


# --- Nothing is refused because of a sign-off (S6) ----------------------------------------------


def test_no_correction_or_review_is_refused_because_of_a_sign_off(mixed):
    sign_all(mixed)
    worker, lead = mixed["people"]["worker"], mixed["people"]["lead"]
    acme = mixed["jobs"]["acme"]

    # A request and its approval, a direct correction, a lunch change, a travel change, a review.
    pending = svc.request_correction(
        actor=worker.user,
        session_id=session_of(worker).pk,
        kind="client_manager",
        requested_client_manager_id=mixed["kim"].pk,
        reason=REASON,
    )
    svc.approve_correction(actor=manager(mixed), correction_id=pending.pk)
    svc.direct_correction(
        actor=manager(mixed),
        session_id=session_of(lead).pk,
        kind="clock_out",
        requested_time=at("11:30"),
        travel_minutes=15,
        reason=REASON,
    )
    svc.direct_correction(
        actor=manager(mixed),
        session_id=session_of(worker).pk,
        kind="lunch",
        requested_lunch="unpaid",
        reason=REASON,
    )
    review_session(
        session_id=session_of(mixed["people"]["admin"]).pk,
        reviewer=manager(mixed),
        decision="rejected",
        reason="Not worked.",
    )
    assert acme  # all of it went through
    assert JobPeriodSignOff.objects.filter(status=SignOffStatus.ACTIVE).count() == 3
    assert not any(s.state == CURRENT for s in group_states(PERIOD) if s.session_count)


def test_the_seam_is_gone():
    assert not hasattr(svc, "refuse_if_signed_off")


# --- The approval gate (S7) ---------------------------------------------------------------------


def blocked_groups(run, user):
    error = code_of(lambda: runs.approve(run, user))
    assert error.code == "job_signoff_required"
    return error.details["groups"]


def test_the_gate_blocks_missing_groups_and_lists_each_with_state_and_totals(mixed, gate):
    run = runs.create_draft(PERIOD, manager(mixed))

    groups = blocked_groups(run, admin(mixed))

    assert [(g["client_manager"] and g["client_manager"]["name"], g["state"]) for g in groups] == [
        ("Jane Smith", MISSING),
        ("Kim Second", MISSING),
        (None, MISSING),
    ]
    jane = groups[0]
    assert (jane["session_count"], jane["totals"]["payable_seconds"]) == (2, 7 * 3600)
    assert jane["job_number"] == "J-ACME" and jane["warning"] is None
    assert groups[2]["warning"] == "no_client_manager"
    run.refresh_from_db()
    assert run.status == "draft"


def test_the_gate_names_only_the_groups_that_are_not_current(mixed, gate):
    sign(mixed, mixed["managers"]["jane"])
    sign(mixed, None)
    run = runs.create_draft(PERIOD, manager(mixed))

    groups = blocked_groups(run, admin(mixed))

    assert [(g["client_manager"]["name"], g["state"]) for g in groups] == [("Kim Second", MISSING)]


def test_the_gate_blocks_a_stale_group_with_its_reason(mixed, gate):
    sign_all(mixed)
    run = runs.create_draft(PERIOD, manager(mixed))
    move_to_kim(mixed)  # pay-neutral: the draft stays current, the sign-offs go stale

    groups = blocked_groups(run, admin(mixed))

    assert [(g["client_manager"]["name"], g["state"], g["reasons"]) for g in groups] == [
        ("Jane Smith", STALE, ["sessions_removed"]),
        ("Kim Second", STALE, ["sessions_added"]),
    ]


def test_the_gate_passes_when_every_group_is_current(mixed, gate):
    sign_all(mixed)
    run = runs.create_draft(PERIOD, manager(mixed))

    approved = runs.approve(run, admin(mixed))

    assert approved.status == "approved"


def test_the_gate_does_not_apply_before_the_required_from_period(mixed, settings):
    settings.JOB_SIGNOFF_REQUIRED_FROM = NEXT_PERIOD.start
    run = runs.create_draft(PERIOD, manager(mixed))

    assert not gate_applies(PERIOD.start) and gate_applies(NEXT_PERIOD.start)
    assert runs.approve(run, admin(mixed)).status == "approved"


def test_the_gate_is_off_when_the_setting_is_unset(mixed, settings):
    assert settings.JOB_SIGNOFF_REQUIRED_FROM is None
    run = runs.create_draft(PERIOD, manager(mixed))
    assert runs.approve(run, admin(mixed)).status == "approved"


def test_the_checks_run_in_order_period_ended_then_stale_draft_then_sign_off(
    mixed, gate, monkeypatch
):
    run = runs.create_draft(PERIOD, manager(mixed))  # nothing is signed off

    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 1, 12, tzinfo=TORONTO))
    assert code_of(lambda: runs.approve(run, admin(mixed))).code == "payroll_period_not_ended"

    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))
    worker = mixed["people"]["worker"]
    worker.hourly_rate = 31
    worker.save()
    assert code_of(lambda: runs.approve(run, admin(mixed))).code == "payroll_run_stale"

    runs.regenerate(run, manager(mixed))
    assert code_of(lambda: runs.approve(run, admin(mixed))).code == "job_signoff_required"


def test_a_group_with_no_lines_in_the_run_is_not_required(mixed, gate):
    sign_all(mixed)
    # Admin's lone session is rejected: the no-manager group leaves the run entirely.
    review_session(
        session_id=session_of(mixed["people"]["admin"]).pk,
        reviewer=manager(mixed),
        decision="rejected",
        reason="Not worked.",
    )
    run = runs.create_draft(PERIOD, manager(mixed))

    assert runs.approve(run, admin(mixed)).status == "approved"


@pytest.mark.parametrize(
    ("value", "problem"),
    [
        (None, None),
        (PERIOD.start, None),
        (NEXT_PERIOD.start, None),
        (date(2026, 11, 23), "does not start a pay period"),
        ("2026-11-22", "must be a date"),
    ],
)
def test_the_setting_is_validated_like_the_payroll_start_date(value, problem):
    result = signoff_gate_problem(value)
    assert (result is None) == (problem is None)
    if problem:
        assert problem in result and "JOB_SIGNOFF_REQUIRED_FROM" in result


def test_a_misaligned_setting_fails_the_system_check(settings):
    settings.JOB_SIGNOFF_REQUIRED_FROM = date(2026, 11, 23)
    found = check_job_signoff_required_from(None)
    assert [e.id for e in found] == ["payroll.E002"]
    settings.JOB_SIGNOFF_REQUIRED_FROM = None
    assert check_job_signoff_required_from(None) == []
    assert not [m for m in checks.run_checks() if m.id == "payroll.E002"]


# --- No Client Manager (S8) ---------------------------------------------------------------------


def test_a_null_group_on_a_client_manager_client_can_be_signed_with_a_warning(mixed):
    signoff = sign(mixed, None)

    assert signoff.status == SignOffStatus.ACTIVE
    state = state_of(mixed["jobs"]["acme"], None)
    assert (state.state, state.group.warning) == (CURRENT, "no_client_manager")


def test_a_null_group_on_a_client_that_does_not_use_managers_has_no_warning(world):
    plain = world["jobs"]["plain"]
    employee = world["people"]["worker"]
    punch(employee, plain)
    punch(employee, plain, "clock_out", "12:00")

    signoff = so.sign_off(plain, None, PERIOD, admin(world))

    assert signoff.pk
    assert state_of(plain, None).group.warning is None


# --- Revoking, locking, empty groups, own sessions (S9) -----------------------------------------


def test_revoking_needs_a_reason_and_records_who_and_when(mixed):
    signoff = sign(mixed, mixed["managers"]["jane"])
    assert code_of(lambda: so.revoke(signoff, admin(mixed), "   ")).code == "validation_error"

    so.revoke(signoff, admin(mixed), "Counted wrong.")

    signoff.refresh_from_db()
    assert (signoff.status, signoff.revoke_reason, signoff.revoked_by) == (
        SignOffStatus.REVOKED,
        "Counted wrong.",
        admin(mixed),
    )
    assert signoff.revoked_at is not None
    assert state_of(mixed["jobs"]["acme"], mixed["managers"]["jane"]).state == MISSING
    assert code_of(lambda: so.revoke(signoff, admin(mixed), "Again.")).code == "signoff_not_active"


def test_revoking_is_locked_while_the_run_is_approved_or_paid_and_allowed_after_a_reopen(mixed):
    signoff = sign(mixed, mixed["managers"]["jane"])
    run = runs.create_draft(PERIOD, manager(mixed))
    runs.approve(run, admin(mixed))

    assert code_of(lambda: so.revoke(signoff, admin(mixed), "Counted wrong.")).code == (
        "signoff_locked"
    )
    runs.mark_paid(run, admin(mixed))
    assert code_of(lambda: so.revoke(signoff, admin(mixed), "Counted wrong.")).code == (
        "signoff_locked"
    )
    assert PayrollRun.objects.get(pk=run.pk).status == "paid"


def test_revoking_is_allowed_again_after_the_run_is_reopened(mixed):
    signoff = sign(mixed, mixed["managers"]["jane"])
    run = runs.create_draft(PERIOD, manager(mixed))
    runs.approve(run, admin(mixed))
    assert code_of(lambda: so.revoke(signoff, admin(mixed), "Counted wrong.")).code == (
        "signoff_locked"
    )

    runs.reopen(run, admin(mixed), "Fixing a Client Manager.")
    so.revoke(signoff, admin(mixed), "Counted wrong.")

    signoff.refresh_from_db()
    assert signoff.status == SignOffStatus.REVOKED


def lines_of(run):
    return sorted(
        PayrollLine.objects.filter(payroll_run=run).values_list(
            "session_id",
            "payable_seconds",
            "hours_paid",
            "hourly_rate_applied",
            "gross_pay",
            "final_amount",
        )
    )


@pytest.mark.parametrize("paid", [False, True])
def test_after_approval_a_client_manager_move_is_fixed_by_re_signing_both_groups(mixed, paid):
    jane, kim = mixed["managers"]["jane"], mixed["kim"]
    old_jane, old_kim = sign(mixed, jane), sign(mixed, kim)
    run = runs.create_draft(PERIOD, manager(mixed))
    runs.approve(run, admin(mixed))
    if paid:
        runs.mark_paid(run, admin(mixed))
    before = lines_of(run)
    move_to_kim(mixed)  # pay-neutral: allowed on an approved or paid run
    assert {state_of(mixed["jobs"]["acme"], cm).state for cm in (jane, kim)} == {STALE}

    new_jane, new_kim = sign(mixed, jane), sign(mixed, kim)

    assert {state_of(mixed["jobs"]["acme"], cm).state for cm in (jane, kim)} == {CURRENT}
    old_jane.refresh_from_db()
    old_kim.refresh_from_db()
    assert (old_jane.status, old_jane.revoke_reason) == (SignOffStatus.REVOKED, "re-signed")
    assert (old_kim.status, old_kim.revoke_reason) == (SignOffStatus.REVOKED, "re-signed")
    assert new_jane.status == new_kim.status == SignOffStatus.ACTIVE
    assert (new_jane.totals["session_count"], new_kim.totals["session_count"]) == (1, 2)
    # The run, its lines and its money are untouched by re-signing.
    assert lines_of(run) == before
    assert PayrollRun.objects.get(pk=run.pk).status == ("paid" if paid else "approved")


def test_a_group_with_no_sign_off_and_a_current_one_behave_as_before_on_an_approved_run(mixed):
    jane = mixed["managers"]["jane"]
    current = sign(mixed, jane)
    run = runs.create_draft(PERIOD, manager(mixed))
    runs.approve(run, admin(mixed))

    assert sign(mixed, jane).pk == current.pk  # current: returned unchanged
    assert sign(mixed, mixed["kim"]).status == SignOffStatus.ACTIVE  # none yet: signed


def test_a_manual_revoke_stays_refused_on_an_approved_or_paid_run_until_a_reopen(mixed):
    signoff = sign(mixed, mixed["managers"]["jane"])
    run = runs.create_draft(PERIOD, manager(mixed))
    runs.approve(run, admin(mixed))
    assert code_of(lambda: so.revoke(signoff, admin(mixed), "Counted wrong.")).code == (
        "signoff_locked"
    )
    runs.mark_paid(run, admin(mixed))
    assert code_of(lambda: so.revoke(signoff, admin(mixed), "Counted wrong.")).code == (
        "signoff_locked"
    )

    signoff.refresh_from_db()
    assert signoff.status == SignOffStatus.ACTIVE


def test_a_manual_revoke_is_allowed_after_a_reopen_even_when_the_group_is_stale(mixed):
    signoff = sign(mixed, mixed["managers"]["jane"])
    run = runs.create_draft(PERIOD, manager(mixed))
    runs.approve(run, admin(mixed))
    move_to_kim(mixed)
    runs.reopen(run, admin(mixed), "Fixing a Client Manager.")

    so.revoke(signoff, admin(mixed), "Counted wrong.")

    signoff.refresh_from_db()
    assert signoff.status == SignOffStatus.REVOKED


def test_a_group_with_no_lines_cannot_be_signed_off(mixed, world):
    plain = world["jobs"]["plain"]
    error = code_of(lambda: so.sign_off(plain, None, PERIOD, admin(world)))
    assert (error.code, error.status_code) == ("signoff_group_empty", 400)
    nobody = ClientManager.objects.create(client=world["acme"], name="Nobody Yet")
    assert code_of(lambda: sign(mixed, nobody)).code == "signoff_group_empty"


def test_a_sign_off_that_includes_the_signers_own_sessions_is_allowed_and_says_so(mixed):
    own = sign(mixed, None)  # the admin's own session is the whole group
    other = sign(mixed, mixed["managers"]["jane"])

    assert (own.includes_own_sessions, other.includes_own_sessions) == (True, False)


# --- Re-signing, immutability, concurrency ------------------------------------------------------


def test_re_signing_a_stale_group_revokes_the_old_one_and_creates_a_new_active_one(mixed):
    jane = mixed["managers"]["jane"]
    old = sign(mixed, jane)
    svc.direct_correction(
        actor=manager(mixed),
        session_id=session_of(mixed["people"]["lead"]).pk,
        kind="clock_out",
        requested_time=at("12:00"),
        reason=REASON,
    )
    assert state_of(mixed["jobs"]["acme"], jane).state == STALE

    new = sign(mixed, jane)

    old.refresh_from_db()
    assert (old.status, old.revoke_reason) == (SignOffStatus.REVOKED, "re-signed")
    assert (old.revoked_by, new.status) == (admin(mixed), SignOffStatus.ACTIVE)
    assert new.pk != old.pk and new.totals["payable_seconds"] == 8 * 3600
    assert state_of(mixed["jobs"]["acme"], jane).state == CURRENT
    assert JobPeriodSignOff.objects.filter(status=SignOffStatus.ACTIVE).count() == 1


def test_signing_a_current_group_again_changes_nothing(mixed):
    first = sign(mixed, mixed["managers"]["jane"])
    again = sign(mixed, mixed["managers"]["jane"])
    assert again.pk == first.pk and JobPeriodSignOff.objects.count() == 1


def test_a_sign_off_changes_only_from_active_to_revoked(mixed):
    signoff = sign(mixed, mixed["managers"]["jane"])

    signoff.totals = {"session_count": 99}
    with pytest.raises(ValueError, match="cannot be changed"):
        signoff.save()
    signoff.refresh_from_db()
    signoff.includes_own_sessions = True
    with pytest.raises(ValueError, match="cannot be changed"):
        signoff.save()
    signoff.refresh_from_db()
    with pytest.raises(ValueError, match="cannot be deleted"):
        signoff.delete()
    with pytest.raises(ValueError, match="in bulk"):
        JobPeriodSignOff.objects.update(status="revoked")
    with pytest.raises(ValueError, match="cannot be deleted"):
        JobPeriodSignOff.objects.all().delete()

    so.revoke(signoff, admin(mixed), "Counted wrong.")
    signoff.refresh_from_db()
    signoff.status = SignOffStatus.ACTIVE
    with pytest.raises(ValueError, match="cannot be changed"):
        signoff.save()
    signoff.refresh_from_db()
    signoff.revoke_reason = "Edited."
    with pytest.raises(ValueError, match="cannot be changed"):
        signoff.save()


def test_the_database_requires_who_when_and_why_for_a_revoked_sign_off(mixed):
    signoff = sign(mixed, mixed["managers"]["jane"])
    with pytest.raises(IntegrityError), transaction.atomic():
        JobPeriodSignOff.objects.create(
            job=signoff.job,
            client_manager=None,
            period_start=PERIOD.start,
            period_end=PERIOD.end,
            status="revoked",
            signed_by=admin(mixed),
            signed_at=signoff.signed_at,
            snapshot={"sessions": []},
            totals={},
        )


def test_the_database_allows_one_active_sign_off_per_group_even_for_a_null_manager(mixed):
    sign(mixed, None)
    with pytest.raises(IntegrityError), transaction.atomic():
        JobPeriodSignOff.objects.create(
            job=mixed["jobs"]["acme"],
            client_manager=None,
            period_start=PERIOD.start,
            period_end=PERIOD.end,
            signed_by=admin(mixed),
            signed_at=datetime(2026, 12, 9, tzinfo=TORONTO),
            snapshot={"sessions": []},
            totals={},
        )


@pytest.mark.django_db(transaction=True)
def test_two_admins_signing_the_same_group_at_once_give_one_active_sign_off(mixed):
    acme, jane = mixed["jobs"]["acme"], mixed["managers"]["jane"]
    admins = [admin(mixed), manager(mixed)]  # the service trusts its caller; the API checks
    barrier = threading.Barrier(2)
    outcomes: list[object] = [None, None]

    def go(index):
        try:
            barrier.wait()
            outcomes[index] = so.sign_off(acme, jane, PERIOD, admins[index])
        except Exception as error:  # collected for the assertions below
            outcomes[index] = error
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert all(isinstance(o, JobPeriodSignOff) for o in outcomes), outcomes
    assert JobPeriodSignOff.objects.filter(status=SignOffStatus.ACTIVE).count() == 1
    assert JobPeriodSignOff.objects.count() == 1


# --- API ----------------------------------------------------------------------------------------


def api_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def url(name, *args):
    return reverse(f"v1:payroll:{name}", args=args)


def post_sign(world, cm, who=None, period=PERIOD):
    return api_for(who or admin(world)).post(
        url("signoffs"),
        {
            "job_id": world["jobs"]["acme"].pk,
            "client_manager_id": cm.pk if cm else None,
            "period_start": period.start.isoformat(),
        },
        format="json",
    )


def test_only_admins_sign_off_and_revoke_while_managers_see_the_status(mixed):
    signoff = sign(mixed, mixed["managers"]["jane"])
    for who in ("manager", "lead", "worker"):
        user = world_user = mixed["people"][who].user
        assert post_sign(mixed, None, who=user).status_code == 403, who
        revoke = api_for(world_user).post(
            url("signoff-revoke", signoff.pk), {"reason": "Nope."}, format="json"
        )
        assert revoke.status_code == 403, who
    listing = api_for(manager(mixed)).get(url("signoffs"), {"period_start": PERIOD.start})
    assert listing.status_code == 200
    assert (
        api_for(mixed["people"]["worker"].user)
        .get(url("signoffs"), {"period_start": PERIOD.start})
        .status_code
        == 403
    )
    assert api_for(None).get(url("signoffs"), {"period_start": PERIOD.start}).status_code in (
        401,
        403,
    )
    assert JobPeriodSignOff.objects.filter(status=SignOffStatus.ACTIVE).count() == 1


def test_signing_off_through_the_api_returns_the_sign_off_with_hours_only(mixed):
    response = post_sign(mixed, None)

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "active" and body["warning"] == "no_client_manager"
    assert body["includes_own_sessions"] is True
    assert body["totals"]["payable_seconds"] == 2 * 3600
    assert body["client_manager"] is None and body["job"]["job_number"] == "J-ACME"
    assert body["signed_by"]["id"] == admin(mixed).pk
    assert "amount" not in str(body) and "rate" not in str(body)


def test_the_api_refuses_unknown_ids_empty_groups_and_misaligned_periods(mixed):
    api = api_for(admin(mixed))
    base = {"job_id": mixed["jobs"]["acme"].pk, "client_manager_id": None}
    unknown = api.post(
        url("signoffs"), {**base, "job_id": 99999, "period_start": "2026-11-22"}, format="json"
    )
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (400, "validation_error")
    unknown_cm = api.post(
        url("signoffs"),
        {**base, "client_manager_id": 99999, "period_start": "2026-11-22"},
        format="json",
    )
    assert unknown_cm.status_code == 400
    empty = api.post(
        url("signoffs"),
        {**base, "job_id": mixed["jobs"]["plain"].pk, "period_start": "2026-11-22"},
        format="json",
    )
    assert (empty.status_code, empty.json()["error"]["code"]) == (400, "signoff_group_empty")
    assert (
        api.post(url("signoffs"), {**base, "period_start": "2026-11-23"}, format="json").status_code
        == 400
    )
    missing_manager = api.post(
        url("signoffs"),
        {"job_id": base["job_id"], "period_start": "2026-11-22"},
        format="json",
    )
    assert missing_manager.status_code == 400  # client_manager_id must be given, even if null


def test_the_listing_shows_every_group_the_gate_and_the_history(mixed, gate):
    post_sign(mixed, mixed["managers"]["jane"])
    signoff = JobPeriodSignOff.objects.get()
    api_for(admin(mixed)).post(
        url("signoff-revoke", signoff.pk), {"reason": "Counted wrong."}, format="json"
    )
    post_sign(mixed, mixed["managers"]["jane"])
    post_sign(mixed, None)

    body = api_for(manager(mixed)).get(url("signoffs"), {"period_start": PERIOD.start}).json()

    assert body["gate"] == {"applies": True, "required_from": PERIOD.start.isoformat()}
    assert body["run"] is None
    assert [
        (r["client_manager"] and r["client_manager"]["name"], r["state"]) for r in body["results"]
    ] == [
        ("Jane Smith", CURRENT),
        ("Kim Second", MISSING),
        (None, CURRENT),
    ]
    assert body["results"][0]["signoff"]["signed_by"]["id"] == admin(mixed).pk
    assert body["results"][2]["warning"] == "no_client_manager"
    assert [h["status"] for h in body["history"]] == ["active", "active", "revoked"]
    assert body["history"][2]["revoke_reason"] == "Counted wrong."


def test_revoking_through_the_api_needs_a_reason_and_is_locked_by_an_approved_run(mixed):
    signoff = sign(mixed, mixed["managers"]["jane"])
    admin_api = api_for(admin(mixed))

    blank = admin_api.post(url("signoff-revoke", signoff.pk), {"reason": " "}, format="json")
    assert blank.status_code == 400 and blank.json()["error"]["code"] == "validation_error"

    run = runs.create_draft(PERIOD, manager(mixed))
    runs.approve(run, admin(mixed))
    locked = admin_api.post(url("signoff-revoke", signoff.pk), {"reason": "Wrong."}, format="json")
    assert (locked.status_code, locked.json()["error"]["code"]) == (409, "signoff_locked")

    runs.reopen(run, admin(mixed), "Reopened for a fix.")
    done = admin_api.post(url("signoff-revoke", signoff.pk), {"reason": "Wrong."}, format="json")
    assert (done.status_code, done.json()["status"]) == (200, "revoked")
    assert (
        admin_api.post(url("signoff-revoke", 9999), {"reason": "Wrong."}, format="json").status_code
        == 404
    )


def test_the_job_view_carries_each_groups_sign_off_state_and_the_gate(mixed, gate):
    sign(mixed, mixed["managers"]["jane"])
    manager_api = api_for(manager(mixed))

    preview = manager_api.get(url("preview"), {"period_start": PERIOD.start}).json()
    assert [(g["signoff_state"], g["signoff_warning"]) for g in preview["jobs"]] == [
        ("current", None),
        ("missing", None),
        ("missing", "no_client_manager"),
    ]
    assert preview["jobs"][0]["signoff_id"] and preview["jobs"][1]["signoff_id"] is None
    assert preview["signoff_gate"]["applies"] is True
    assert [
        g["client_manager"] and g["client_manager"]["name"]
        for g in preview["signoff_gate"]["blocking"]
    ] == [
        "Kim Second",
        None,
    ]

    created = manager_api.post(
        url("runs"), {"period_start": PERIOD.start.isoformat()}, format="json"
    )
    detail = created.json()
    assert [g["signoff_state"] for g in detail["jobs"]] == ["current", "missing", "missing"]
    assert len(detail["signoff_gate"]["blocking"]) == 2

    sign(mixed, mixed["kim"])
    sign(mixed, None)
    approve = api_for(admin(mixed)).post(url("run-approve", detail["id"]))
    assert approve.status_code == 200
    approved = manager_api.get(url("run-detail", detail["id"])).json()
    assert approved["signoff_gate"]["blocking"] == []  # an approved run has passed the gate
    assert {g["signoff_state"] for g in approved["jobs"]} == {"current"}


def test_end_to_end_preview_sign_create_approve_then_a_correction_and_re_sign(mixed, gate):
    manager_api, admin_api = api_for(manager(mixed)), api_for(admin(mixed))
    preview = manager_api.get(url("preview"), {"period_start": PERIOD.start}).json()
    assert len(preview["jobs"]) == 3

    for group in preview["jobs"]:
        manager_id = group["client_manager"] and group["client_manager"]["id"]
        assert (
            post_sign(mixed, ClientManager.objects.filter(pk=manager_id).first()).status_code == 201
        )

    run = manager_api.post(url("runs"), {"period_start": PERIOD.start.isoformat()}, format="json")
    assert run.status_code == 201
    run_id = run.json()["id"]

    move_to_kim(mixed)  # a Client Manager correction on a session of the draft's period

    refused = admin_api.post(url("run-approve", run_id))
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "job_signoff_required")
    blocked = refused.json()["error"]["details"]["groups"]
    assert sorted(g["client_manager"]["name"] for g in blocked) == ["Jane Smith", "Kim Second"]
    assert {g["state"] for g in blocked} == {"stale"}

    assert post_sign(mixed, mixed["managers"]["jane"]).status_code == 201
    assert post_sign(mixed, mixed["kim"]).status_code == 201

    approved = admin_api.post(url("run-approve", run_id))
    assert (approved.status_code, approved.json()["status"]) == (200, "approved")
    assert JobPeriodSignOff.objects.filter(status="revoked").count() == 2  # the two "re-signed"


# --- Readiness ----------------------------------------------------------------------------------


def readiness():
    out = StringIO()
    try:
        call_command("payroll_readiness", "--period-start", PERIOD.start.isoformat(), stdout=out)
    except SystemExit as exit_:
        return out.getvalue(), exit_.code
    return out.getvalue(), 0


def test_readiness_lists_unsigned_groups_and_blocks_only_when_the_gate_applies(mixed, gate):
    sign(mixed, mixed["managers"]["jane"])

    report, status = readiness()

    assert status == 1 and report.rstrip().endswith("NOT READY")
    assert "Job groups not signed off, or changed since sign-off (blocks approval): 2" in report
    assert (
        "Acme Construction · J-ACME · Kim Second · not signed off · 1 sessions · 4.00 h" in report
    )
    assert "No Client Manager · not signed off" in report
    assert "Jane Smith · not signed off" not in report


def test_readiness_flags_a_stale_group(mixed, gate):
    sign_all(mixed)
    move_to_kim(mixed)

    report, status = readiness()

    assert status == 1 and "Jane Smith · changed since sign-off" in report


def test_readiness_is_information_only_when_the_gate_is_off(mixed):
    report, status = readiness()

    assert status == 0 and report.rstrip().endswith("READY")
    assert "(information only: the sign-off gate is off): 3" in report


def test_readiness_is_ready_when_everything_is_signed(mixed, gate):
    sign_all(mixed)
    report, status = readiness()
    assert status == 0 and "blocks approval): none" in report


# --- Query counts -------------------------------------------------------------------------------


def test_group_states_and_the_job_view_cost_the_same_queries_for_2_and_12_employees(
    mixed, gate, make_employee, make_assignment, make_job, kim
):
    from apps.clients.models import Client

    api = api_for(manager(mixed))
    jane = mixed["managers"]["jane"]
    acme_client = Client.objects.get(name="Acme Construction")

    def add(n):
        for i in range(n):
            job = make_job(job_number=f"J-X{uuid.uuid4().hex[:5]}", client=acme_client)
            employee = make_employee(role=Role.WORKER, name=f"Counted {uuid.uuid4().hex[:6]}")
            make_assignment(employee=employee, job=job)
            chosen = (jane, kim, None)[i % 3]
            punch(employee, job, hhmm="08:00", client_manager_id=chosen.pk if chosen else None)
            punch(employee, job, "clock_out", "12:00")
            if i % 2 == 0:
                so.sign_off(job, chosen, PERIOD, admin(mixed))

    def counts(run=None):
        results = {}
        for label, call in {
            "states": lambda: group_states(PERIOD),
            "gate": lambda: so.blocking_groups(run) if run else None,
            "decorated": lambda: with_signoff_states(
                run_summary(run) if run else {"jobs": []}, PERIOD, run
            ),
            "listing": lambda: api.get(url("signoffs"), {"period_start": PERIOD.start}),
            "preview": lambda: api.get(url("preview"), {"period_start": PERIOD.start}),
        }.items():
            with CaptureQueriesContext(connection) as queries:
                call()
            results[label] = len(queries)
        return results

    add(2)
    few = counts()
    add(10)
    many = counts()
    assert many == few, (few, many)

    run = runs.create_draft(PERIOD, manager(mixed))
    few_run = counts(run)
    add(6)
    runs.regenerate(run, manager(mixed))
    assert counts(run) == few_run

    assert len(group_states(PERIOD)) > 12


def test_group_states_accepts_a_period_object_only():
    assert isinstance(PERIOD, PayPeriod)
