"""Concurrency of the job-client workflow on PostgreSQL (ADR 012, Phase 2b-3; lock order R1).

Each scenario freezes one transaction in the middle of its work with a
``threading.Event`` (a *holder*), starts a second request, and waits until
PostgreSQL itself reports that request's backend as blocked on a lock
(``pg_stat_activity.wait_event_type = 'Lock'``). Only then is the holder
released. No fixed sleeps decide the order of events: the poll in
``wait_until_blocked`` ends the moment the condition holds.

Lock order exercised: Job -> Client (the client is only taken after the job).
"""

import threading
import time

import pytest
from django.db import connection, transaction

from apps.clients.models import Client
from apps.clients.services.clients import (
    ClientInactiveError,
    update_client,
)
from apps.jobs.models import AssignmentStatus, Job, JobAssignment, JobClientChange
from apps.jobs.services.jobs import JobPermissionError, lock_job
from apps.workflows.job_client import change_job_client

pytestmark = pytest.mark.django_db(transaction=True)

TIMEOUT = 15


class Runner(threading.Thread):
    """Runs ``fn`` on its own database connection and records what happened."""

    def __init__(self, fn):
        super().__init__(daemon=True)
        self.fn = fn
        self.pid = None
        self.ready = threading.Event()
        self.result = None
        self.error = None

    def body(self):
        return self.fn()

    def run(self):
        try:
            connection.ensure_connection()
            self.pid = connection.connection.info.backend_pid
            self.ready.set()
            self.result = self.body()
        except BaseException as exc:  # reported to the test thread
            self.error = exc
        finally:
            self.ready.set()
            self.finished()
            connection.close()

    def finished(self):
        pass

    def start_and_wait_ready(self):
        self.start()
        assert self.ready.wait(TIMEOUT)
        return self

    def finish(self):
        self.join(TIMEOUT)
        assert not self.is_alive(), "thread did not finish"
        return self


class Holder(Runner):
    """Runs ``fn`` inside a transaction and keeps it open until ``release`` is set."""

    def __init__(self, fn):
        super().__init__(fn)
        self.holding = threading.Event()
        self.release = threading.Event()

    def body(self):
        with transaction.atomic():
            value = self.fn()
            self.holding.set()
            assert self.release.wait(TIMEOUT), "holder was never released"
            return value

    def finished(self):
        self.holding.set()  # never leave the test thread waiting

    def hold(self):
        self.start()
        assert self.holding.wait(TIMEOUT)
        assert self.error is None, self.error
        return self


def wait_until_blocked(runner: Runner) -> None:
    """Return as soon as PostgreSQL reports ``runner``'s backend waiting on a lock."""
    deadline = time.monotonic() + TIMEOUT
    with connection.cursor() as cursor:
        while True:
            cursor.execute(
                "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [runner.pid]
            )
            row = cursor.fetchone()
            if row and row[0] == "Lock":
                return
            assert runner.is_alive(), f"finished without blocking: {runner.error!r}"
            assert time.monotonic() < deadline, "never blocked on a lock"
            time.sleep(0.005)  # poll interval of the condition above, not a timing assumption


def reassign(actor, job, client, *, kind="client", reason=""):
    return lambda: change_job_client(
        actor=actor.user,
        job_id=job.pk,
        kind=kind,
        client_id=None if client is None else client.pk,
        reason=reason,
    )


def deactivate(actor, client):
    return lambda: update_client(actor=actor.user, client=client, data={"is_active": False})


def chain(job):
    return [
        (r.old_kind, r.new_kind, r.old_client_id, r.new_client_id)
        for r in JobClientChange.objects.filter(job=job).order_by("id")
    ]


@pytest.fixture
def clients(acme, beta):
    gamma = Client.objects.create(name="Gamma")
    return acme, beta, gamma


# --- Two requests for one job ---------------------------------------------------------------


def test_concurrent_reassignments_of_one_job_form_a_continuous_audit_chain(
    manager, admin, client_job, acme, beta, clients
):
    _, _, gamma = clients
    first = Holder(
        reassign(manager, client_job, beta, reason="")
    ).hold()  # Acme -> Beta, uncommitted
    second = Runner(reassign(admin, client_job, gamma)).start_and_wait_ready()
    wait_until_blocked(second)  # it is waiting for the job lock

    assert second.is_alive()
    first.release.set()
    first.finish()
    second.finish()

    assert first.error is None
    assert second.error is None
    # The second request saw the first one's result: Acme -> Beta -> Gamma, no gap, no overlap.
    assert chain(client_job) == [
        ("client", "client", acme.pk, beta.pk),
        ("client", "client", beta.pk, gamma.pk),
    ]
    assert Job.objects.get(pk=client_job.pk).client_id == gamma.pk


def test_a_repeated_request_is_a_no_op_once_the_first_commits(manager, client_job, beta):
    first = Holder(reassign(manager, client_job, beta)).hold()
    repeat = Runner(reassign(manager, client_job, beta)).start_and_wait_ready()
    wait_until_blocked(repeat)

    first.release.set()
    first.finish()
    repeat.finish()

    assert repeat.error is None
    assert repeat.result.change is None  # D4: same state, so no second audit row
    assert len(chain(client_job)) == 1


# --- Client deactivation versus reassignment (D2, lock order Job -> Client) ------------------


def test_deactivation_committing_first_makes_the_reassignment_fail(manager, client_job, beta):
    deactivation = Holder(deactivate(manager, beta)).hold()  # Beta inactive, uncommitted
    request = Runner(reassign(manager, client_job, beta)).start_and_wait_ready()
    wait_until_blocked(request)  # it holds the job lock and waits for the client row

    deactivation.release.set()
    deactivation.finish()
    request.finish()

    assert deactivation.error is None
    assert isinstance(request.error, ClientInactiveError)
    assert request.error.code == "client_inactive"
    assert Job.objects.get(pk=client_job.pk).client_id != beta.pk  # never assigned
    assert chain(client_job) == []
    assert Client.objects.get(pk=beta.pk).is_active is False


def test_reassignment_committing_first_lets_the_deactivation_proceed_and_the_job_keeps_the_client(
    manager, client_job, beta
):
    assignment = Holder(reassign(manager, client_job, beta, reason="")).hold()
    deactivation = Runner(deactivate(manager, beta)).start_and_wait_ready()
    wait_until_blocked(deactivation)  # the client lock held by the reassignment blocks it

    assignment.release.set()
    assignment.finish()
    deactivation.finish()

    assert assignment.error is None
    assert deactivation.error is None
    assert Client.objects.get(pk=beta.pk).is_active is False
    job = Job.objects.get(pk=client_job.pk)
    assert job.client_id == beta.pk  # D2: an existing job keeps a client deactivated later
    assert chain(client_job)[-1][-1] == beta.pk


def test_reassigning_the_client_a_job_already_has_never_locks_it(manager, client_job, acme):
    """Correction B: keeping the current client needs no client lock and no active check."""
    Client.objects.filter(pk=acme.pk).update(is_active=False)
    deactivation = Holder(deactivate(manager, acme)).hold()  # holds Acme's row lock

    no_op = Runner(reassign(manager, client_job, acme)).start_and_wait_ready().finish()

    assert no_op.error is None
    assert no_op.result.change is None  # completed while Acme was locked
    deactivation.release.set()
    deactivation.finish()


# --- Authorisation is evaluated on the freshly locked job -----------------------------------


def test_a_crew_leader_who_loses_management_before_the_lock_is_refused(
    manager, leadhand, client_job, beta
):
    """The request passed its earlier checks, then management ended while it waited."""
    assignment = JobAssignment.objects.get(job=client_job, employee=leadhand)

    def end_their_assignment():
        lock_job(client_job.pk)
        JobAssignment.objects.filter(pk=assignment.pk).update(status=AssignmentStatus.ENDED)

    ending = Holder(end_their_assignment).hold()
    request = Runner(reassign(leadhand, client_job, beta)).start_and_wait_ready()
    wait_until_blocked(request)

    ending.release.set()
    ending.finish()
    request.finish()

    assert isinstance(request.error, JobPermissionError)
    assert request.error.code == "job_not_editable"
    assert Job.objects.get(pk=client_job.pk).client_id != beta.pk
    assert chain(client_job) == []


def test_a_crew_leader_is_refused_when_the_job_became_internal_before_the_lock(
    admin, leadhand, client_job, beta
):
    """The locked row is re-read: a stale ``kind`` would still look like a client job."""
    internal = Holder(reassign(admin, client_job, None, kind="internal")).hold()
    request = Runner(reassign(leadhand, client_job, beta)).start_and_wait_ready()
    wait_until_blocked(request)

    internal.release.set()
    internal.finish()
    request.finish()

    assert isinstance(request.error, JobPermissionError)
    assert request.error.code == "job_not_editable"
    job = Job.objects.get(pk=client_job.pk)
    assert (job.kind, job.client_id) == ("internal", None)
    assert len(chain(client_job)) == 1


def test_a_session_created_while_waiting_makes_the_reason_mandatory(
    manager, client_job, beta, add_session
):
    """The reason rule is evaluated on the locked job's current attendance."""
    holder = Holder(lambda: (lock_job(client_job.pk), add_session(client_job, "open"))).hold()
    request = Runner(reassign(manager, client_job, beta, reason="")).start_and_wait_ready()
    wait_until_blocked(request)

    holder.release.set()
    holder.finish()
    request.finish()

    assert request.error is not None
    assert request.error.code == "client_change_reason_required"
    assert chain(client_job) == []
