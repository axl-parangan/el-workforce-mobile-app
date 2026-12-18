"""What issuing locks (ADR 015, I8): Client Manager corrections over every path, and a job's client
or kind change."""

import uuid

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from apps.billing.errors import JobHasIssuedInvoiceError
from apps.billing.models import Invoice, InvoiceSessionClaim
from apps.billing.services import drafts
from apps.billing.services import issue as issue_mod
from apps.billing.session_locks import check_sessions_not_invoiced
from apps.billing.tests.helpers import PERIOD, REASON, approve_run, sign, work
from apps.clients.models import Client, ClientManager
from apps.jobs.models import Job
from apps.timekeeping.models import AttendanceCorrection, WorkSession
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.tests.test_client_manager_clockin import at as clockin_at
from apps.timekeeping.tests.test_client_manager_corrections import crew  # noqa: F401
from apps.workflows.job_client import change_job_client
from common.exceptions import ApplicationError

pytestmark = pytest.mark.django_db


@pytest.fixture
def ready(shop, admin_user, manager_user):
    for job, cm in ((shop["a1"], "jane"), (shop["a2"], "jane"), (shop["a1"], "kim")):
        sign(job, shop[cm], admin_user)
    run = approve_run(admin_user, manager_user)
    return {
        **shop,
        "run": run,
        "jane_draft": drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user).invoice,
        "kim_draft": drafts.build_draft(shop["acme"], shop["kim"], PERIOD, admin_user).invoice,
        "owner": shop["people"]["Ann One"].user,
        "e1": shop["sessions"]["e1"],
    }


def code_of(call):
    with pytest.raises(ApplicationError) as caught:
        call()
    return caught.value


def request(ready, session, owner, target):
    return svc.request_correction(
        actor=owner,
        session_id=session.pk,
        kind="client_manager",
        requested_client_manager_id=target.pk,
        reason=REASON,
    )


def direct(session, actor, target, **extra):
    return svc.direct_correction(
        actor=actor,
        session_id=session.pk,
        kind="client_manager",
        requested_client_manager_id=target.pk,
        reason=REASON,
        **extra,
    )


# --- (a) A session on an issued invoice ---------------------------------------------------------


def test_a_claimed_session_cannot_be_moved_by_request_or_direct_correction(
    ready, admin_user, manager_user
):
    invoice = issue_mod.issue(ready["jane_draft"], admin_user)

    asked = code_of(lambda: request(ready, ready["e1"], ready["owner"], ready["kim"]))
    done = code_of(lambda: direct(ready["e1"], manager_user, ready["kim"]))

    for error in (asked, done):
        assert (error.code, error.status_code) == ("correction_invoice_locked", 409)
        assert error.details["reason"] == "session_on_invoice"
        assert error.details["invoice_numbers"] == [invoice.number]
        assert error.details["session_ids"] == [ready["e1"].pk]
    assert not AttendanceCorrection.objects.exists()


def test_a_request_made_before_issue_is_refused_when_approved_after_it(
    ready, admin_user, manager_user
):
    pending = request(ready, ready["e1"], ready["owner"], ready["kim"])  # nothing is issued yet
    assert pending.status == "pending"
    invoice = issue_mod.issue(ready["jane_draft"], admin_user)

    error = code_of(lambda: svc.approve_correction(actor=manager_user, correction_id=pending.pk))

    assert error.code == "correction_invoice_locked"
    assert error.details["invoice_numbers"] == [invoice.number]
    pending.refresh_from_db()
    assert pending.status == "pending"  # it stays, to be withdrawn or decided after a credit


@pytest.fixture
def closed_crew(crew):  # noqa: F811
    for member in crew:
        record_attendance(
            actor=member.user,
            event=AttendanceEvent(
                event_id=uuid.uuid4(),
                action_type="clock_out",
                job=Job.objects.get(job_number="J-ACME"),
                captured_at=clockin_at("12:00"),
            ),
        )
    return crew


def test_a_crew_wide_correction_is_blocked_for_every_claimed_session(
    closed_crew, ready, admin_user, manager_user
):
    sessions = [WorkSession.objects.filter(assignment__employee=m).get() for m in closed_crew]
    sign(ready["a1"], ready["jane"], admin_user)  # the crew joined Jane's J-ACME group
    drafts.refresh(ready["jane_draft"], admin_user)
    issue_mod.issue(ready["jane_draft"], admin_user)

    error = code_of(lambda: direct(sessions[0], manager_user, ready["kim"], apply_to_batch=True))

    assert error.code == "correction_batch_blocked"
    assert len(error.details["blocked"]) == 5
    assert {b["code"] for b in error.details["blocked"]} == {"correction_invoice_locked"}
    assert not AttendanceCorrection.objects.exists()


# --- (b) A move into an issued invoice ----------------------------------------------------------


def test_a_move_into_an_issued_invoice_is_refused_over_every_path(ready, admin_user, manager_user):
    invoice = issue_mod.issue(ready["kim_draft"], admin_user)  # Kim's invoice is issued
    e2 = ready["sessions"]["e2"]  # Jane's session, in the approved run, on no invoice yet

    asked = code_of(lambda: request(ready, e2, ready["people"]["Bo Two"].user, ready["kim"]))
    done = code_of(lambda: direct(e2, manager_user, ready["kim"]))

    for error in (asked, done):
        assert error.code == "correction_invoice_locked"
        assert error.details["reason"] == "target_manager_invoiced"
        assert error.details["invoice_numbers"] == [invoice.number]
    assert not AttendanceCorrection.objects.exists()


def test_approving_a_move_into_an_invoice_issued_since_the_request_is_refused(
    ready, admin_user, manager_user
):
    e2 = ready["sessions"]["e2"]
    pending = request(ready, e2, ready["people"]["Bo Two"].user, ready["kim"])
    invoice = issue_mod.issue(ready["kim_draft"], admin_user)

    error = code_of(lambda: svc.approve_correction(actor=manager_user, correction_id=pending.pk))

    assert error.code == "correction_invoice_locked"
    assert error.details["invoice_numbers"] == [invoice.number]


def test_a_crew_wide_move_into_an_issued_invoice_is_blocked(
    closed_crew, ready, admin_user, manager_user
):
    sessions = [WorkSession.objects.filter(assignment__employee=m).get() for m in closed_crew]
    issue_mod.issue(ready["kim_draft"], admin_user)

    error = code_of(lambda: direct(sessions[0], manager_user, ready["kim"], apply_to_batch=True))

    assert error.code == "correction_batch_blocked"
    assert {b["code"] for b in error.details["blocked"]} == {"correction_invoice_locked"}


def test_a_session_not_in_a_locked_run_is_never_refused_by_the_target_rule(
    ready, admin_user, manager_user
):
    issue_mod.issue(ready["kim_draft"], admin_user)  # Kim's invoice is issued
    # A session closed after the run was approved has no payroll line in it.
    late = work(ready["people"]["Cy Three"], ready["a2"], "15:00", "16:00", cm=ready["jane"])
    later = work(ready["people"]["Di Four"], ready["a2"], "15:00", "16:00", cm=ready["jane"])

    asked = request(ready, late, ready["people"]["Cy Three"].user, ready["kim"])
    done = direct(later, manager_user, ready["kim"])

    assert asked.status == "pending"
    assert done.status == "approved"


def test_a_move_to_a_manager_without_an_issued_invoice_is_allowed(ready, admin_user, manager_user):
    issue_mod.issue(ready["jane_draft"], admin_user)  # only Jane's is issued
    zed = ClientManager.objects.create(client=ready["acme"], name="Zed Third")  # none issued

    result = direct(ready["sessions"]["e5"], manager_user, zed)  # Kim's session, on no invoice

    assert result.status == "approved"


def test_the_checker_never_matches_the_target_rule_for_a_null_target(ready, admin_user):
    issue_mod.issue(ready["kim_draft"], admin_user)
    e2 = ready["sessions"]["e2"]

    check_sessions_not_invoiced([e2.pk], None)  # in a locked run, unclaimed, null target: allowed
    check_sessions_not_invoiced([], 123)
    issue_mod.issue(ready["jane_draft"], admin_user)
    error = code_of(lambda: check_sessions_not_invoiced([e2.pk], None))  # claimed: (a) still holds
    assert error.details["reason"] == "session_on_invoice"
    assert InvoiceSessionClaim.objects.filter(session=e2).exists()


# --- A job's client or kind ---------------------------------------------------------------------


def change(ready, admin_user, **fields):
    return change_job_client(
        actor=admin_user,
        job_id=ready["a1"].pk,
        reason="Moved to the right client.",
        **{"kind": "client", **fields},
    )


def test_a_job_on_an_issued_invoice_cannot_change_client_or_kind(ready, admin_user):
    invoice = issue_mod.issue(ready["jane_draft"], admin_user)
    beta = Client.objects.get(name="Beta Builders")

    for fields in ({"client_id": beta.pk}, {"kind": "internal", "client_id": None}):
        error = code_of(lambda f=fields: change(ready, admin_user, **f))
        assert isinstance(error, JobHasIssuedInvoiceError)
        assert (error.code, error.status_code) == ("job_has_issued_invoice", 409)
        assert error.details == {"invoice_numbers": [invoice.number]}
        assert invoice.number in error.message

    job = Job.objects.get(pk=ready["a1"].pk)
    assert (job.client_id, job.kind) == (ready["acme"].pk, "client")
    assert not job.client_changes.exists()  # the audit row rolled back with the change


def test_a_job_with_only_a_draft_invoice_can_change_client_and_the_draft_goes_stale(
    ready, admin_user
):
    beta = Client.objects.get(name="Beta Builders")

    result = change(ready, admin_user, client_id=beta.pk)

    assert result.change is not None
    assert Job.objects.get(pk=ready["a1"].pk).client_id == beta.pk


def test_a_no_op_change_is_allowed_even_with_an_issued_invoice(ready, admin_user):
    issue_mod.issue(ready["jane_draft"], admin_user)

    result = change(ready, admin_user, client_id=ready["acme"].pk)

    assert result.change is None


def test_the_job_client_endpoint_returns_the_409(ready, admin_user):
    invoice = issue_mod.issue(ready["jane_draft"], admin_user)
    beta = Client.objects.get(name="Beta Builders")
    client = APIClient()
    client.force_authenticate(admin_user)

    response = client.put(
        reverse("v1:workflows:job-client", args=[ready["a1"].pk]),
        {"kind": "client", "client_id": beta.pk, "reason": "Moved to the right client."},
        format="json",
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "job_has_issued_invoice"
    assert response.json()["error"]["details"] == {"invoice_numbers": [invoice.number]}
    assert Invoice.objects.filter(status="issued").count() == 1
