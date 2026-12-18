"""The session-lock registry (ADR 015, A2 and I8): it fails closed, the system check catches a
missing checker, and every Client Manager correction path calls it."""

import ast
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import SystemCheckError

from apps.billing.checks import check_session_lock_checker_registered
from apps.billing.session_locks import check_sessions_not_invoiced
from apps.clients.models import ClientManager
from apps.timekeeping.models import AttendanceCorrection
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.tests.test_client_manager_corrections import (  # noqa: F401
    REASON,
    ask,
    batch_correct,
    code_of,
    crew,
    session_of,
    work,
    world,
)
from common import session_locks
from common.exceptions import ApplicationError

pytestmark = pytest.mark.django_db


@pytest.fixture
def kim(world):  # noqa: F811
    return ClientManager.objects.create(client=world["acme"], name="Kim Second")


@pytest.fixture
def unregistered():
    saved = session_locks._checker
    session_locks.reset()
    yield
    session_locks._checker = saved


class Locked(ApplicationError):
    status_code = 409
    default_code = "correction_invoice_locked"


def refusing(monkeypatch):
    calls = []

    def checker(session_ids, target_manager_id):
        calls.append((list(session_ids), target_manager_id))
        raise Locked("An invoice locks this session.")

    monkeypatch.setattr(session_locks, "_checker", checker)
    return calls


# --- Fail closed (A2) ---------------------------------------------------------------------------


def test_billing_registers_its_checker_when_it_starts():
    assert session_locks.is_registered()
    assert session_locks._checker is check_sessions_not_invoiced


def test_with_no_checker_and_billing_installed_the_call_raises_instead_of_passing(unregistered):
    with pytest.raises(ImproperlyConfigured, match="no session-lock checker"):
        session_locks.refuse_if_locked([1], 2)


def test_a_correction_cannot_slip_through_with_no_checker(world, kim, unregistered):  # noqa: F811
    session = work(world)
    with pytest.raises(ImproperlyConfigured):
        ask(world, session, kim)
    assert not AttendanceCorrection.objects.exists()


def test_the_system_check_fails_with_no_checker(unregistered):
    errors = check_session_lock_checker_registered(None)
    assert [e.id for e in errors] == ["billing.E001"]
    with pytest.raises(SystemCheckError, match=r"billing\.E001"):
        call_command("check")


def test_the_system_check_passes_when_registered():
    assert check_session_lock_checker_registered(None) == []
    call_command("check")


def test_another_checker_cannot_replace_the_registered_one():
    with pytest.raises(ImproperlyConfigured, match="already registered"):
        session_locks.register(lambda ids, manager: None)
    session_locks.register(check_sessions_not_invoiced)  # the same one again is harmless


def test_without_the_billing_app_there_is_nothing_to_lock(monkeypatch, unregistered):
    monkeypatch.setattr(session_locks.apps, "is_installed", lambda name: False)
    assert session_locks.refuse_if_locked([1], None) is None


def test_until_cp_11d_the_registered_checker_allows_everything():
    assert check_sessions_not_invoiced([1, 2], None) is None


# --- Every Client Manager correction path calls it ----------------------------------------------


def test_a_request_is_refused_when_the_checker_refuses(world, kim, monkeypatch):  # noqa: F811
    calls = refusing(monkeypatch)
    session = work(world)

    error = code_of(lambda: ask(world, session, kim))

    assert error.code == "correction_invoice_locked"
    assert calls == [([session.pk], kim.pk)]
    assert not AttendanceCorrection.objects.exists()


def test_an_approval_is_refused_when_the_checker_refuses(world, kim, monkeypatch):  # noqa: F811
    session = work(world)
    pending = ask(world, session, kim)
    calls = refusing(monkeypatch)

    error = code_of(
        lambda: svc.approve_correction(
            actor=world["people"]["manager"].user, correction_id=pending.pk
        )
    )

    assert error.code == "correction_invoice_locked"
    assert calls == [([session.pk], kim.pk)]
    pending.refresh_from_db()
    assert pending.status == "pending"


def test_a_direct_correction_is_refused_when_the_checker_refuses(world, kim, monkeypatch):  # noqa: F811
    session = work(world)
    calls = refusing(monkeypatch)

    error = code_of(
        lambda: svc.direct_correction(
            actor=world["people"]["admin"].user,
            session_id=session.pk,
            kind="client_manager",
            requested_client_manager_id=kim.pk,
            reason=REASON,
        )
    )

    assert error.code == "correction_invoice_locked"
    assert calls == [([session.pk], kim.pk)]


def test_a_crew_wide_correction_blocks_on_the_checker_and_changes_nothing(
    world,  # noqa: F811
    crew,  # noqa: F811
    kim,
    monkeypatch,
):
    sessions = [session_of(member) for member in crew]
    calls = refusing(monkeypatch)

    error = code_of(lambda: batch_correct(world, "admin", kim, sessions[0]))

    assert error.code == "correction_batch_blocked"
    assert {b["code"] for b in error.details["blocked"]} == {"correction_invoice_locked"}
    assert sorted(c[0][0] for c in calls) == sorted(s.pk for s in sessions)
    assert not AttendanceCorrection.objects.exists()


def test_every_client_manager_path_goes_through_the_one_prepare_function():
    tree = ast.parse(Path(svc.__file__).read_text())
    functions = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}

    def calls(name):
        return {
            n.func.id
            for n in ast.walk(functions[name])
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
        }

    for entry in (
        "request_correction",
        "approve_correction",
        "direct_correction",
        "_direct_client_manager_for_batch",
    ):
        assert "_prepare_client_manager" in calls(entry), entry
    prepare = functions["_prepare_client_manager"]
    attributes = {
        (n.func.value.id, n.func.attr)
        for n in ast.walk(prepare)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name)
    }
    assert ("session_locks", "refuse_if_locked") in attributes
