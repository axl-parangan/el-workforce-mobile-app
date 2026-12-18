# ruff: noqa: F811  (the `world` fixture is imported from test_client_manager_clockin)
"""Client Manager corrections (ADR 012, Phase 4 revised; ADR 013): the pay-neutral kind, its
rules, and the crew-wide direct correction (A1)."""

import threading
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.clients.models import ClientManager
from apps.payroll.selectors.runs import preview_period, run_summary
from apps.payroll.selectors.workdays import workday
from apps.payroll.services import runs
from apps.timekeeping.models import AttendanceCorrection, CorrectionStatus
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.tests.test_client_manager_clockin import (  # noqa: F401
    DAY,
    at,
    effective,
    punch,
    session_of,
    world,
)
from common.exceptions import ApplicationError
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
PERIOD = period_for(DAY)
REASON = "The time was for the other manager."


@pytest.fixture(autouse=True)
def payroll_clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))


@pytest.fixture
def kim(world):
    return ClientManager.objects.create(client=world["acme"], name="Kim Second")


def work(world, who="worker", cm="jane", end="12:00"):
    employee = world["people"][who]
    chosen = world["managers"][cm].pk if cm else None
    punch(employee, world["jobs"]["acme"], hhmm="08:00", client_manager_id=chosen)
    if end:
        punch(employee, world["jobs"]["acme"], "clock_out", end)
    return session_of(employee)


def ask(world, session, manager, who="worker", reason=REASON):
    return svc.request_correction(
        actor=world["people"][who].user,
        session_id=session.pk,
        kind="client_manager",
        requested_client_manager_id=manager.pk,
        reason=reason,
    )


def approve(world, correction, who="manager"):
    return svc.approve_correction(actor=world["people"][who].user, correction_id=correction.pk)


def code_of(callable_):
    with pytest.raises(ApplicationError) as error:
        callable_()
    return error.value


def api_for(employee):
    client = APIClient()
    client.force_authenticate(employee.user)
    return client


# --- End to end -----------------------------------------------------------------------------------


def test_a_request_is_pending_until_approved_and_then_changes_the_effective_manager(world, kim):
    session = work(world)
    jane = world["managers"]["jane"]

    correction = ask(world, session, kim)

    assert (correction.kind, correction.status) == ("client_manager", "pending")
    assert correction.requested_client_manager_id == kim.pk
    assert correction.original_client_manager_id == jane.pk
    assert correction.requested_time is None
    assert effective(session)[0] == jane.pk  # pending changes nothing

    approve(world, correction)

    assert effective(session) == (kim.pk, "Kim Second")


def test_the_payloads_show_names_only_and_the_pay_neutral_flags(world, kim):
    session = work(world)
    correction = ask(world, session, kim)
    approve(world, correction)
    client = api_for(world["people"]["worker"])

    body = client.get(reverse("v1:timekeeping:session-detail", args=[session.pk])).json()

    assert body["client_manager"] == {"id": kim.pk, "name": "Kim Second"}
    assert (body["client_manager_corrected"], body["client_manager_correction_pending"]) == (
        True,
        False,
    )
    # Pay-neutral: "corrected" stays about times and lunch.
    assert (body["corrected"], body["times_corrected"], body["lunch_corrected"]) == (
        False,
        False,
        False,
    )
    (payload,) = body["corrections"]
    assert payload["kind"] == "client_manager"
    assert payload["requested_client_manager"] == {"id": kim.pk, "name": "Kim Second"}
    assert payload["original_client_manager"] == {
        "id": world["managers"]["jane"].pk,
        "name": "Jane Smith",
    }
    assert (payload["requested_time"], payload["requested_lunch"]) == (None, None)
    assert isinstance(payload["requested_after_seconds"], int)


def test_a_session_with_no_original_manager_has_a_null_original(world, kim):
    session = work(world, cm=None)
    correction = ask(world, session, kim)
    assert correction.original_client_manager_id is None
    approve(world, correction)
    assert effective(session)[0] == kim.pk


def test_the_latest_approved_correction_wins_and_the_others_change_nothing(world, kim):
    session = work(world)
    jane = world["managers"]["jane"]
    approve(world, ask(world, session, kim))
    back = ask(world, session, jane)
    assert effective(session)[0] == kim.pk  # pending
    approve(world, back)
    assert effective(session)[0] == jane.pk  # the latest approved

    rejected = ask(world, session, kim)
    svc.reject_correction(
        actor=world["people"]["manager"].user, correction_id=rejected.pk, decision_note="No."
    )
    withdrawn = ask(world, session, kim)
    svc.withdraw_correction(actor=world["people"]["worker"].user, correction_id=withdrawn.pk)
    assert effective(session)[0] == jane.pk


def test_a_correction_beats_the_punch_but_a_later_punch_choice_does_not_exist(world, kim):
    session = work(world, cm="jane")
    approve(world, ask(world, session, kim))
    assert effective(session)[0] == kim.pk  # the correction, not the batch's Jane


# --- Rules ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["manager", "admin"])
def test_nobody_decides_or_applies_a_client_manager_correction_to_their_own_session(
    world, kim, who
):
    session = work(world, who=who)
    correction = ask(world, session, kim, who=who)

    assert code_of(lambda: approve(world, correction, who=who)).code == "cannot_correct_own_session"
    svc.withdraw_correction(actor=world["people"][who].user, correction_id=correction.pk)
    error = code_of(
        lambda: svc.direct_correction(
            actor=world["people"][who].user,
            session_id=session.pk,
            kind="client_manager",
            requested_client_manager_id=kim.pk,
            reason=REASON,
        )
    )
    assert error.code == "cannot_correct_own_session"


def test_the_rules(world, kim):
    session = work(world)
    jane, bob, joe = (world["managers"][k] for k in ("jane", "bob", "joe"))

    assert code_of(lambda: ask(world, session, jane)).code == "correction_no_change"
    for bad in (bob, joe):  # another client's, and an inactive one
        error = code_of(lambda bad=bad: ask(world, session, bad))
        assert (error.code, error.status_code) == ("correction_client_manager_invalid", 400)
    unknown = ClientManager(pk=999_999)
    assert code_of(lambda: ask(world, session, unknown)).code == "correction_client_manager_invalid"

    punch(world["people"]["manager"], world["jobs"]["plain"], hhmm="08:00")
    punch(world["people"]["manager"], world["jobs"]["plain"], "clock_out", "09:00")
    on_plain = session_of(world["people"]["manager"])
    error = code_of(
        lambda: svc.request_correction(
            actor=world["people"]["manager"].user,
            session_id=on_plain.pk,
            kind="client_manager",
            requested_client_manager_id=world["managers"]["pat"].pk,
            reason=REASON,
        )
    )
    assert error.code == "correction_kind_invalid"  # the client does not use Client Managers


def test_a_correction_picks_a_manager_it_cannot_clear_one(world, kim):
    session = work(world)
    worker = world["people"]["worker"]
    for bad in (
        {"requested_client_manager_id": None},
        {"requested_client_manager_id": kim.pk, "requested_time": at("09:00")},
        {"requested_client_manager_id": kim.pk, "requested_lunch": "paid"},
        {"requested_client_manager_id": kim.pk, "travel_minutes": 15},
    ):
        error = code_of(
            lambda bad=bad: svc.request_correction(
                actor=worker.user,
                session_id=session.pk,
                kind="client_manager",
                reason=REASON,
                **bad,
            )
        )
        assert error.code in ("validation_error", "correction_travel_not_allowed")
    other = code_of(
        lambda: svc.request_correction(
            actor=worker.user,
            session_id=session.pk,
            kind="clock_out",
            requested_time=at("13:00"),
            requested_client_manager_id=kim.pk,
            reason=REASON,
        )
    )
    assert other.code == "validation_error"


def test_approval_re_checks_the_manager_and_the_request_stays_pending(world, kim):
    session = work(world)
    correction = ask(world, session, kim)
    ClientManager.objects.filter(pk=kim.pk).update(is_active=False)  # deactivated meanwhile

    error = code_of(lambda: approve(world, correction))

    assert error.code == "correction_client_manager_invalid"
    correction.refresh_from_db()
    assert correction.status == CorrectionStatus.PENDING
    assert effective(session)[0] == world["managers"]["jane"].pk


def test_approval_re_checks_no_change(world, kim):
    session = work(world)
    first = ask(world, session, kim)
    # Forced past the one-pending rule: the same manager already became effective meanwhile.
    AttendanceCorrection.objects.create(
        session=session,
        kind="client_manager",
        original_time=at("08:00"),
        requested_client_manager=kim,
        reason=REASON,
        requested_by=world["people"]["admin"].user,
        status="approved",
        decided_by=world["people"]["manager"].user,
        decided_at=at("12:30"),
    )
    assert code_of(lambda: approve(world, first)).code == "correction_no_change"


def test_the_sign_off_seam_is_consulted_on_request_approve_and_direct(world, kim, monkeypatch):
    session = work(world)
    pending = ask(world, session, kim)

    def refuse(_session):
        raise svc.CorrectionConflictError("A job sign-off covers this.", code="job_signoff_active")

    monkeypatch.setattr(svc, "refuse_if_signed_off", refuse)

    assert code_of(lambda: approve(world, pending)).code == "job_signoff_active"
    assert code_of(lambda: ask(world, work(world, who="lead"), kim, who="lead")).code == (
        "job_signoff_active"
    )
    error = code_of(
        lambda: svc.direct_correction(
            actor=world["people"]["admin"].user,
            session_id=session.pk,
            kind="client_manager",
            requested_client_manager_id=kim.pk,
            reason=REASON,
        )
    )
    assert error.code == "job_signoff_active"
    pending.refresh_from_db()
    assert pending.status == CorrectionStatus.PENDING


# --- Pay-neutral ----------------------------------------------------------------------------------


def test_it_is_allowed_on_a_paid_session_and_changes_nothing_about_the_run(world, kim):
    session = work(world)
    manager = world["people"]["manager"]
    run = runs.approve(runs.create_draft(PERIOD, manager.user), manager.user)
    run = runs.mark_paid(run, manager.user)
    lines_before = list(run.lines.values_list("pk", "payable_seconds", "gross_pay"))

    correction = ask(world, session, kim)  # not refused by the payroll lock
    approve(world, correction)

    run.refresh_from_db()
    assert run.status == "paid"
    assert list(run.lines.values_list("pk", "payable_seconds", "gross_pay")) == lines_before
    (group,) = run_summary(run)["jobs"]
    assert group["client_manager"] == {"id": kim.pk, "name": "Kim Second"}  # display follows


def test_a_pending_correction_does_not_hold_a_payroll_day_back(world, kim):
    session = work(world)
    ask(world, session, kim)

    day = workday(world["people"]["worker"], DAY)
    assert day.is_complete
    assert day.hours is not None
    manager = world["people"]["manager"]
    assert runs.create_draft(PERIOD, manager.user).lines.count() == 1
    assert session.pk


def test_a_pending_client_manager_correction_does_not_block_a_time_or_lunch_correction(world, kim):
    session = work(world)
    worker = world["people"]["worker"]
    ask(world, session, kim)

    time = svc.request_correction(
        actor=worker.user,
        session_id=session.pk,
        kind="clock_out",
        requested_time=at("13:00"),
        reason="Left later than the phone says.",
    )
    assert time.status == "pending"
    svc.withdraw_correction(actor=worker.user, correction_id=time.pk)
    lunch = svc.request_day_lunch_correction(
        actor=worker.user, work_date=DAY, requested_lunch="unpaid", reason="Took no paid lunch."
    )
    assert lunch.status == "pending"


def test_a_pending_pay_correction_does_not_block_a_client_manager_correction(world, kim):
    session = work(world)
    worker = world["people"]["worker"]
    svc.request_correction(
        actor=worker.user,
        session_id=session.pk,
        kind="clock_out",
        requested_time=at("13:00"),
        reason="Left later than the phone says.",
    )
    assert ask(world, session, kim).status == "pending"


def test_the_pending_indexes_are_split_by_kind(world, kim):
    session = work(world)
    jane = world["managers"]["jane"]
    ask(world, session, kim)
    assert code_of(lambda: ask(world, session, jane)).code == "correction_already_pending"
    base = {
        "session": session,
        "kind": "client_manager",
        "original_time": at("08:00"),
        "requested_client_manager": jane,
        "reason": REASON,
        "requested_by": world["people"]["worker"].user,
    }
    with pytest.raises(IntegrityError), transaction.atomic():
        AttendanceCorrection.objects.create(**base)  # a second pending Client Manager one


def test_the_database_checks_each_kind_has_its_own_fields(world, kim):
    session = work(world)
    base = {
        "session": session,
        "reason": REASON,
        "requested_by": world["people"]["worker"].user,
        "original_time": at("08:00"),
    }
    bad_rows = [
        {"kind": "client_manager"},  # no manager
        {"kind": "client_manager", "requested_client_manager": kim, "requested_time": at("09:00")},
        {"kind": "client_manager", "requested_client_manager": kim, "requested_lunch": "paid"},
        {"kind": "client_manager", "requested_client_manager": kim, "travel_minutes": 5},
        {"kind": "lunch", "requested_lunch": "paid", "requested_client_manager": kim},
        {"kind": "clock_out", "requested_time": at("13:00"), "requested_client_manager": kim},
        {"kind": "clock_out", "requested_time": at("13:00"), "original_client_manager": kim},
    ]
    for fields in bad_rows:
        with pytest.raises(IntegrityError), transaction.atomic():
            AttendanceCorrection.objects.create(**base, **fields)


def test_a_client_manager_change_never_makes_a_draft_stale(world, kim):
    session = work(world)
    manager = world["people"]["manager"]
    draft = runs.create_draft(PERIOD, manager.user)

    approve(world, ask(world, session, kim))

    assert runs._stale_details(draft) is None
    approved = runs.approve(draft, manager.user)  # not refused as stale
    assert approved.status == "approved"
    assert preview_period(PERIOD)["jobs"] == []  # the lines are already on the run


# --- The API --------------------------------------------------------------------------------------


def test_the_session_endpoint_takes_requested_client_manager_id(world, kim):
    session = work(world)
    client = api_for(world["people"]["worker"])
    target = reverse("v1:timekeeping:session-corrections", args=[session.pk])

    created = client.post(
        target,
        {"kind": "client_manager", "requested_client_manager_id": kim.pk, "reason": REASON},
        format="json",
    )
    refused = client.post(
        target,
        {"kind": "client_manager", "requested_client_manager_id": kim.pk, "reason": REASON},
        format="json",
    )

    assert created.status_code == 201
    assert created.json()["requested_client_manager"] == {"id": kim.pk, "name": "Kim Second"}
    assert (refused.status_code, refused.json()["error"]["code"]) == (
        409,
        "correction_already_pending",
    )


def test_staff_decide_it_through_the_usual_endpoints(world, kim):
    session = work(world)
    correction = ask(world, session, kim)
    staff = api_for(world["people"]["manager"])

    detail = staff.get(reverse("v1:staff_attendance:correction", args=[correction.pk])).json()
    approved = staff.post(
        reverse("v1:staff_attendance:correction-approve", args=[correction.pk]), {}, format="json"
    )

    assert detail["late_refused_clock_outs"] == []
    assert detail["requested_client_manager"]["name"] == "Kim Second"
    assert approved.status_code == 200


# --- A1: a crew-wide direct correction ------------------------------------------------------------


@pytest.fixture
def crew(world, make_employee, make_assignment):
    """Five employees clocked in together by their Crew Leader, for Jane."""
    members = [make_employee(role=Role.WORKER, name=f"Crew Member {i}") for i in range(1, 6)]
    for member in members:
        make_assignment(employee=member, job=world["jobs"]["acme"])
    record_attendance(
        actor=world["people"]["lead"].user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(),
            action_type="clock_in",
            job=world["jobs"]["acme"],
            captured_at=at("08:00"),
            employees=tuple(members),
            client_manager_id=world["managers"]["jane"].pk,
        ),
    )
    return members


def batch_correct(world, who, manager, session, **extra):
    return svc.direct_correction(
        actor=world["people"][who].user,
        session_id=session.pk,
        kind="client_manager",
        requested_client_manager_id=manager.pk,
        reason=REASON,
        apply_to_batch=True,
        **extra,
    )


def test_a_crew_of_five_is_corrected_in_one_call_with_an_audit_row_each(world, crew, kim):
    sessions = [session_of(m) for m in crew]

    result = batch_correct(world, "admin", kim, sessions[2])  # any session of the batch
    corrections = result.corrections

    assert (len(corrections), result.skipped) == (5, [])
    assert {c.session_id for c in corrections} == {s.pk for s in sessions}
    for correction in corrections:
        assert (correction.kind, correction.status) == ("client_manager", "approved")
        assert (
            correction.requested_by_id
            == correction.decided_by_id
            == world["people"]["admin"].user.pk
        )
        assert correction.original_client_manager_id == world["managers"]["jane"].pk
        assert correction.requested_client_manager_id == kim.pk
        assert correction.reason == REASON
    assert {effective(s)[0] for s in sessions} == {kim.pk}
    assert AttendanceCorrection.objects.filter(kind="client_manager").count() == 5


def test_the_endpoint_returns_one_correction_per_session(world, crew, kim):
    sessions = [session_of(m) for m in crew]
    response = api_for(world["people"]["manager"]).post(
        reverse("v1:staff_attendance:direct-correction", args=[sessions[0].pk]),
        {
            "kind": "client_manager",
            "requested_client_manager_id": kim.pk,
            "apply_to_batch": True,
            "reason": REASON,
        },
        format="json",
    )

    assert response.status_code == 201
    body = response.json()
    assert (body["count"], body["skipped"]) == (5, [])
    assert {c["session_id"] for c in body["results"]} == {s.pk for s in sessions}


def test_all_or_nothing_when_one_session_is_the_actors_own(
    world, crew, kim, make_employee, make_assignment
):
    manager = world["people"]["manager"]
    others = [make_employee(role=Role.WORKER, name=f"Late Member {i}") for i in (1, 2)]
    for member in others:
        make_assignment(employee=member, job=world["jobs"]["acme"])
    record_attendance(
        actor=world["people"]["lead"].user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(),
            action_type="clock_in",
            job=world["jobs"]["acme"],
            captured_at=at("09:00"),
            employees=(*others, manager),
            client_manager_id=world["managers"]["jane"].pk,
        ),
    )
    own = session_of(manager)

    error = code_of(lambda: batch_correct(world, "manager", kim, own))

    assert (error.code, error.status_code) == ("correction_batch_blocked", 409)
    assert error.details["session_count"] == 3
    assert error.details["blocked"] == [
        {
            "session_id": own.pk,
            "employee": {"id": manager.pk, "name": "Max Manager"},
            "code": "cannot_correct_own_session",
        }
    ]
    assert not AttendanceCorrection.objects.exists()
    assert {effective(session_of(m))[0] for m in others} == {world["managers"]["jane"].pk}


def test_a_blocked_session_is_listed_and_a_session_already_correct_is_skipped_not_blocked(
    world, crew, kim
):
    sessions = [session_of(m) for m in crew]
    pending = svc.request_correction(  # a pending Client Manager correction on member 1
        actor=crew[0].user,
        session_id=sessions[0].pk,
        kind="client_manager",
        requested_client_manager_id=kim.pk,
        reason=REASON,
    )
    svc.direct_correction(  # member 2 is already on Kim
        actor=world["people"]["admin"].user,
        session_id=sessions[1].pk,
        kind="client_manager",
        requested_client_manager_id=kim.pk,
        reason=REASON,
    )

    error = code_of(lambda: batch_correct(world, "admin", kim, sessions[4]))

    assert error.code == "correction_batch_blocked"
    assert [(b["session_id"], b["code"]) for b in error.details["blocked"]] == [
        (sessions[0].pk, "correction_already_pending")
    ]
    assert [(k["session_id"], k["code"]) for k in error.details["skipped"]] == [
        (sessions[1].pk, "already_on_requested_manager")
    ]
    assert AttendanceCorrection.objects.count() == 2  # only the two set up above
    assert pending.status == "pending"


def test_a_mixed_crew_changes_three_and_skips_the_two_already_correct(world, crew, kim):
    sessions = [session_of(m) for m in crew]
    for done in sessions[:2]:
        svc.direct_correction(
            actor=world["people"]["admin"].user,
            session_id=done.pk,
            kind="client_manager",
            requested_client_manager_id=kim.pk,
            reason=REASON,
        )

    result = batch_correct(world, "manager", kim, sessions[3])

    assert {c.session_id for c in result.corrections} == {s.pk for s in sessions[2:]}
    assert {(k["session_id"], k["code"]) for k in result.skipped} == {
        (sessions[0].pk, "already_on_requested_manager"),
        (sessions[1].pk, "already_on_requested_manager"),
    }
    assert {effective(s)[0] for s in sessions} == {kim.pk}
    assert AttendanceCorrection.objects.filter(kind="client_manager").count() == 5  # 2 + 3


def test_the_endpoint_lists_the_skipped_sessions(world, crew, kim):
    sessions = [session_of(m) for m in crew]
    svc.direct_correction(
        actor=world["people"]["admin"].user,
        session_id=sessions[0].pk,
        kind="client_manager",
        requested_client_manager_id=kim.pk,
        reason=REASON,
    )

    response = api_for(world["people"]["manager"]).post(
        reverse("v1:staff_attendance:direct-correction", args=[sessions[1].pk]),
        {
            "kind": "client_manager",
            "requested_client_manager_id": kim.pk,
            "apply_to_batch": True,
            "reason": REASON,
        },
        format="json",
    )

    assert response.status_code == 201
    body = response.json()
    assert body["count"] == 4
    assert body["skipped"] == [
        {
            "session_id": sessions[0].pk,
            "employee": {"id": crew[0].pk, "name": "Crew Member 1"},
            "code": "already_on_requested_manager",
        }
    ]


def test_a_crew_that_is_all_already_correct_is_refused_as_no_change(world, crew):
    sessions = [session_of(m) for m in crew]
    jane = world["managers"]["jane"]  # everyone was clocked in for Jane

    error = code_of(lambda: batch_correct(world, "admin", jane, sessions[0]))

    assert (error.code, error.status_code) == ("correction_no_change", 400)
    assert len(error.details["skipped"]) == 5
    assert not AttendanceCorrection.objects.exists()


def test_a_client_that_does_not_use_managers_or_an_inactive_manager_blocks_everything(
    world, crew, kim
):
    sessions = [session_of(m) for m in crew]
    inactive = world["managers"]["joe"]

    error = code_of(lambda: batch_correct(world, "admin", inactive, sessions[0]))
    assert {b["code"] for b in error.details["blocked"]} == {"correction_client_manager_invalid"}
    assert len(error.details["blocked"]) == 5

    world["acme"].uses_client_managers = False
    world["acme"].save()
    error = code_of(lambda: batch_correct(world, "admin", kim, sessions[0]))
    assert {b["code"] for b in error.details["blocked"]} == {"correction_kind_invalid"}
    assert not AttendanceCorrection.objects.exists()


def test_only_managers_and_admins_may_correct_a_crew_at_once(world, crew, kim):
    session = session_of(crew[0])
    for who in ("lead", "worker"):
        response = api_for(world["people"][who]).post(
            reverse("v1:staff_attendance:direct-correction", args=[session.pk]),
            {
                "kind": "client_manager",
                "requested_client_manager_id": kim.pk,
                "apply_to_batch": True,
                "reason": REASON,
            },
            format="json",
        )
        assert response.status_code == 403
    assert not AttendanceCorrection.objects.exists()


def test_apply_to_batch_is_only_for_client_manager_corrections(world, crew):
    session = session_of(crew[0])
    error = code_of(
        lambda: svc.direct_correction(
            actor=world["people"]["admin"].user,
            session_id=session.pk,
            kind="clock_in",
            requested_time=at("07:30"),
            reason=REASON,
            apply_to_batch=True,
        )
    )
    assert error.code == "validation_error"


def test_a_single_session_direct_correction_leaves_the_rest_of_the_crew_alone(world, crew, kim):
    sessions = [session_of(m) for m in crew]
    svc.direct_correction(
        actor=world["people"]["admin"].user,
        session_id=sessions[0].pk,
        kind="client_manager",
        requested_client_manager_id=kim.pk,
        reason=REASON,
    )
    assert effective(sessions[0])[0] == kim.pk
    assert {effective(s)[0] for s in sessions[1:]} == {world["managers"]["jane"].pk}


@pytest.mark.django_db(transaction=True)
def test_a_crew_correction_and_a_punch_on_one_member_both_complete(world, crew, kim):
    sessions = [session_of(m) for m in crew]
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def correct():
        try:
            barrier.wait()
            batch_correct(world, "admin", kim, sessions[0])
            outcomes["correct"] = "ok"
        except Exception as error:  # collected for the assertions below
            outcomes["correct"] = getattr(error, "code", repr(error))
        finally:
            connection.close()

    def clock_out():
        try:
            barrier.wait()
            punch(crew[2], world["jobs"]["acme"], "clock_out", "12:00")
            outcomes["punch"] = "ok"
        except Exception as error:  # collected for the assertions below
            outcomes["punch"] = getattr(error, "code", repr(error))
        finally:
            connection.close()

    threads = [threading.Thread(target=correct), threading.Thread(target=clock_out)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert not any(thread.is_alive() for thread in threads), "deadlock"
    assert outcomes == {"correct": "ok", "punch": "ok"}
    assert AttendanceCorrection.objects.filter(kind="client_manager").count() == 5
    assert {effective(session_of(m))[0] for m in crew} == {kim.pk}
    assert session_of(crew[2]).session_status == "closed"


def test_the_session_payload_says_how_many_sessions_its_clock_in_created(world, crew):
    staff = api_for(world["people"]["manager"])
    member = session_of(crew[3])
    group = staff.get(reverse("v1:staff_attendance:detail", args=[member.pk])).json()
    assert group["clock_in_batch_sessions"] == 5

    single = work(world, who="worker")
    alone = staff.get(reverse("v1:staff_attendance:detail", args=[single.pk])).json()
    assert alone["clock_in_batch_sessions"] == 1
    own = api_for(world["people"]["worker"]).get(
        reverse("v1:timekeeping:session-detail", args=[single.pk])
    )
    assert own.json()["clock_in_batch_sessions"] == 1
