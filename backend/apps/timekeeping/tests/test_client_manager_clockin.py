"""Client Manager at clock-in (ADR 012, Phase 4 revised): who may choose, what is stored, that a
bad choice never rejects a punch, the replay comparison (K1) and the payloads."""

import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.authorization import ROLE_CAPABILITIES, Capability
from apps.accounts.models import Role
from apps.clients.models import Client, ClientManager
from apps.timekeeping.models import AttendanceBatch, PunchType, TimePunch, WorkSession
from apps.timekeeping.selectors.attendance import (
    with_client_manager_name,
    with_session_times,
)
from apps.timekeeping.services.attendance import (
    AttendanceEvent,
    IdempotencyConflictError,
    record_attendance,
)

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
DAY = date(2026, 11, 24)


def at(hhmm: str) -> datetime:
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(DAY.year, DAY.month, DAY.day, hours, minutes, tzinfo=TORONTO)


@pytest.fixture
def world(make_employee, make_job, make_assignment):
    acme = Client.objects.create(name="Acme Construction", uses_client_managers=True)
    beta = Client.objects.create(name="Beta Builders", uses_client_managers=True)
    plain = Client.objects.create(name="Plain Co", uses_client_managers=False)
    managers = {
        "jane": ClientManager.objects.create(
            client=acme, name="Jane Smith", email="jane@acme.test", phone="555-0100"
        ),
        "joe": ClientManager.objects.create(
            client=acme, name="Joe Old", email="joe@acme.test", is_active=False
        ),
        "bob": ClientManager.objects.create(client=beta, name="Bob Other", email="bob@beta.test"),
        "pat": ClientManager.objects.create(client=plain, name="Pat Plain"),
    }
    lead = make_employee(role=Role.LEADHAND, name="Lee Lead")
    people = {
        "worker": make_employee(role=Role.WORKER, name="Wendy Worker"),
        "lead": lead,
        "manager": make_employee(role=Role.MANAGER, name="Max Manager"),
        "admin": make_employee(role=Role.ADMIN, name="Ada Admin"),
    }
    jobs = {
        "acme": make_job(job_number="J-ACME", client=acme, lead_hand=lead),
        "plain": make_job(job_number="J-PLAIN", client=plain, lead_hand=lead),
        "internal": make_job(job_number="J-INT", kind="internal", lead_hand=lead),
    }
    for employee in people.values():
        for job in jobs.values():
            make_assignment(employee=employee, job=job)
    return {"managers": managers, "people": people, "jobs": jobs, "acme": acme}


def punch(employee, job, action="clock_in", hhmm="08:00", **extra):
    return record_attendance(
        actor=employee.user,
        event=AttendanceEvent(
            event_id=extra.pop("event_id", uuid.uuid4()),
            action_type=action,
            job=job,
            captured_at=at(hhmm),
            **extra,
        ),
    )


def session_of(employee) -> WorkSession:
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


def effective(session):
    row = (
        with_client_manager_name(with_session_times(WorkSession.objects.filter(pk=session.pk)))
        .values("effective_client_manager_id", "effective_client_manager_name")
        .get()
    )
    return row["effective_client_manager_id"], row["effective_client_manager_name"]


# --- Who may choose (R-A) -------------------------------------------------------------------------


def test_all_four_roles_hold_the_capability():
    for role in (Role.WORKER, Role.LEADHAND, Role.MANAGER, Role.ADMIN):
        assert Capability.ATTENDANCE_CHOOSE_CLIENT_MANAGER in ROLE_CAPABILITIES[role]


@pytest.mark.parametrize("who", ["worker", "lead", "manager", "admin"])
def test_every_role_can_choose_for_a_self_punch(world, who):
    employee, jane = world["people"][who], world["managers"]["jane"]

    result = punch(employee, world["jobs"]["acme"], client_manager_id=jane.pk)

    batch = result.batch
    assert (batch.client_manager_id, batch.client_manager_requested_id) == (jane.pk, jane.pk)
    assert effective(session_of(employee)) == (jane.pk, "Jane Smith")


def test_a_crew_leader_chooses_once_for_a_group_punch(world):
    lead, jane = world["people"]["lead"], world["managers"]["jane"]
    crew = [world["people"][k] for k in ("worker", "manager", "admin")]

    result = record_attendance(
        actor=lead.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(),
            action_type="clock_in",
            job=world["jobs"]["acme"],
            captured_at=at("08:00"),
            employees=tuple(crew),
            client_manager_id=jane.pk,
        ),
    )

    assert result.batch.client_manager_id == jane.pk  # one choice for the whole group
    assert {effective(session_of(e)) for e in crew} == {(jane.pk, "Jane Smith")}
    assert WorkSession.objects.count() == 3


def test_a_manager_choosing_for_others_is_an_admin_entry_and_may_choose(world):
    manager, jane = world["people"]["manager"], world["managers"]["jane"]
    crew = [world["people"]["worker"], world["people"]["lead"]]
    now = datetime.now(TORONTO)

    result = record_attendance(
        actor=manager.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(),
            action_type="clock_in",
            job=world["jobs"]["acme"],
            captured_at=now,
            employees=tuple(crew),
            client_manager_id=jane.pk,
        ),
    )

    assert result.batch.source == "admin_entry"
    assert result.batch.client_manager_id == jane.pk


# --- A bad choice never rejects a punch -----------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "pick"),
    [
        ("unknown id", lambda m: 999_999),
        ("inactive manager", lambda m: m["joe"].pk),
        ("another client's manager", lambda m: m["bob"].pk),
        ("a manager of a client that does not use them", lambda m: m["pat"].pk),
    ],
)
def test_an_invalid_choice_never_rejects_the_punch(world, label, pick):
    raw = pick(world["managers"])

    result = punch(world["people"]["worker"], world["jobs"]["acme"], client_manager_id=raw)

    item = result.batch.items.get()
    assert (item.result_status, item.result_code) == ("accepted", "clocked_in"), label
    assert result.batch.client_manager_id is None  # the validated field stays null
    assert result.batch.client_manager_requested_id == raw  # the raw value is kept (K1)
    assert effective(session_of(world["people"]["worker"])) == (None, None)


def test_a_choice_on_a_job_whose_client_does_not_use_managers_is_ignored(world):
    pat = world["managers"]["pat"]
    result = punch(world["people"]["worker"], world["jobs"]["plain"], client_manager_id=pat.pk)
    assert result.batch.items.get().result_status == "accepted"
    assert result.batch.client_manager_id is None
    assert result.batch.client_manager_requested_id == pat.pk


def test_a_choice_on_an_internal_job_is_ignored(world):
    jane = world["managers"]["jane"]
    result = punch(world["people"]["worker"], world["jobs"]["internal"], client_manager_id=jane.pk)
    assert result.batch.items.get().result_status == "accepted"
    assert result.batch.client_manager_id is None


def test_a_deactivated_manager_is_remembered_as_chosen_but_new_choices_must_be_active(world):
    jane = world["managers"]["jane"]
    punch(world["people"]["worker"], world["jobs"]["acme"], client_manager_id=jane.pk)
    ClientManager.objects.filter(pk=jane.pk).update(is_active=False)

    # The earlier session keeps Jane (history); a new choice of her is no longer valid.
    assert effective(session_of(world["people"]["worker"]))[0] == jane.pk
    late = punch(world["people"]["lead"], world["jobs"]["acme"], client_manager_id=jane.pk)
    assert late.batch.client_manager_id is None


# --- The serializer: raw values, clock-in only ----------------------------------------------------


def api_for(employee):
    client = APIClient()
    client.force_authenticate(employee.user)
    return client


def body(job, **extra):
    return {
        "event_id": str(uuid.uuid4()),
        "job_id": job.pk,
        "captured_at": at("08:00").isoformat(),
        **extra,
    }


@pytest.mark.parametrize("raw", ["abc", 1.5, True, 0, -3, [1], {"id": 1}, "7"])
def test_a_malformed_choice_never_rejects_a_clock_in_over_http(world, raw):
    response = api_for(world["people"]["worker"]).post(
        reverse("v1:timekeeping:clock-in"),
        body(world["jobs"]["acme"], client_manager_id=raw),
        format="json",
    )

    assert response.status_code == 201, response.content
    batch = AttendanceBatch.objects.get()
    assert (batch.client_manager_id, batch.client_manager_requested_id) == (None, None)


def test_a_valid_choice_over_http_and_in_the_session_payload(world):
    worker, jane = world["people"]["worker"], world["managers"]["jane"]
    client = api_for(worker)

    response = client.post(
        reverse("v1:timekeeping:clock-in"),
        body(world["jobs"]["acme"], client_manager_id=jane.pk),
        format="json",
    )

    assert response.status_code == 201
    status = client.get(reverse("v1:timekeeping:status")).json()
    assert status["open_session"]["client_manager"] == {"id": jane.pk, "name": "Jane Smith"}
    assert status["open_session"]["client_manager_corrected"] is False


def test_a_clock_out_with_a_choice_is_refused_but_an_explicit_null_is_fine(world):
    worker, jane = world["people"]["worker"], world["managers"]["jane"]
    punch(worker, world["jobs"]["acme"])
    client = api_for(worker)
    out = reverse("v1:timekeeping:clock-out")

    refused = client.post(
        out, {**body(world["jobs"]["acme"]), "client_manager_id": jane.pk}, format="json"
    )
    assert refused.status_code == 400
    assert "client_manager_id" in refused.json()["error"]["details"]
    allowed = client.post(
        out, {**body(world["jobs"]["acme"]), "client_manager_id": None}, format="json"
    )
    assert allowed.status_code == 201


def test_the_database_refuses_a_choice_on_a_clock_out_batch(world, make_batch):
    jane = world["managers"]["jane"]
    with pytest.raises(IntegrityError), transaction.atomic():
        make_batch(
            job=world["jobs"]["acme"],
            performed_by=world["people"]["worker"].user,
            action_type=PunchType.CLOCK_OUT,
            client_manager=jane,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        make_batch(
            job=world["jobs"]["acme"],
            performed_by=world["people"]["worker"].user,
            action_type=PunchType.CLOCK_OUT,
            client_manager_requested_id=5,
        )


# --- D1: an explicit null, a missing field, and replay (K1) ---------------------------------------


def post_sync(client, job, **extra):
    event = {
        "event_id": str(uuid.uuid4()),
        "action_type": "clock_in",
        "job_id": job.pk,
        "captured_at": at("08:00").isoformat(),
        **extra,
    }
    return event, client.post(reverse("v1:timekeeping:sync"), {"events": [event]}, format="json")


def test_an_explicit_null_and_a_missing_field_are_both_stored_as_no_choice(world):
    acme = world["jobs"]["acme"]
    client = api_for(world["people"]["worker"])
    _old, response_old = post_sync(client, acme)  # an old queued event: no field at all
    assert response_old.json()["results"][0]["status"] == "processed"

    explicit = api_for(world["people"]["lead"])
    _event, response_null = post_sync(explicit, acme, client_manager_id=None)  # "Not sure"
    assert response_null.json()["results"][0]["status"] == "processed"

    batches = AttendanceBatch.objects.order_by("pk")
    assert [(b.client_manager_id, b.client_manager_requested_id) for b in batches] == [
        (None, None),
        (None, None),
    ]


def test_replaying_the_same_event_with_the_same_choice_is_a_replay(world):
    worker, jane = world["people"]["worker"], world["managers"]["jane"]
    event_id = uuid.uuid4()
    punch(worker, world["jobs"]["acme"], event_id=event_id, client_manager_id=jane.pk)

    again = punch(worker, world["jobs"]["acme"], event_id=event_id, client_manager_id=jane.pk)

    assert again.replayed is True
    assert AttendanceBatch.objects.count() == 1


def test_replaying_with_a_different_requested_id_conflicts(world):
    worker, jane = world["people"]["worker"], world["managers"]["jane"]
    event_id = uuid.uuid4()
    punch(worker, world["jobs"]["acme"], event_id=event_id, client_manager_id=jane.pk)

    with pytest.raises(IdempotencyConflictError):
        punch(
            worker,
            world["jobs"]["acme"],
            event_id=event_id,
            client_manager_id=world["managers"]["bob"].pk,
        )
    with pytest.raises(IdempotencyConflictError):
        punch(worker, world["jobs"]["acme"], event_id=event_id, client_manager_id=None)


def test_the_raw_id_is_what_replay_compares_even_when_it_was_invalid(world):
    worker = world["people"]["worker"]
    event_id = uuid.uuid4()
    punch(worker, world["jobs"]["acme"], event_id=event_id, client_manager_id=999_999)

    assert punch(
        worker, world["jobs"]["acme"], event_id=event_id, client_manager_id=999_999
    ).replayed
    with pytest.raises(IdempotencyConflictError):
        punch(worker, world["jobs"]["acme"], event_id=event_id, client_manager_id=999_998)


def test_an_explicit_null_replays_a_missing_field_and_the_other_way_round(world):
    worker = world["people"]["worker"]
    event_id = uuid.uuid4()
    punch(worker, world["jobs"]["acme"], event_id=event_id)  # stored from an old event

    assert punch(worker, world["jobs"]["acme"], event_id=event_id, client_manager_id=None).replayed


def test_a_clock_out_replay_ignores_the_field(world):
    worker = world["people"]["worker"]
    punch(worker, world["jobs"]["acme"])
    event_id = uuid.uuid4()
    punch(worker, world["jobs"]["acme"], "clock_out", "12:00", event_id=event_id)
    assert punch(worker, world["jobs"]["acme"], "clock_out", "12:00", event_id=event_id).replayed


def test_a_job_switch_asks_for_the_new_jobs_manager_on_its_clock_in(world):
    worker, jane = world["people"]["worker"], world["managers"]["jane"]
    punch(worker, world["jobs"]["plain"], hhmm="08:00")
    punch(worker, world["jobs"]["plain"], "clock_out", "10:00")
    punch(worker, world["jobs"]["acme"], hhmm="10:00", client_manager_id=jane.pk)

    plain, acme = WorkSession.objects.order_by("pk")
    assert effective(plain) == (None, None)
    assert effective(acme) == (jane.pk, "Jane Smith")
    assert TimePunch.objects.filter(session=acme, punch_type="clock_in").count() == 1
