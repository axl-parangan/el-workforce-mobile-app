# ruff: noqa: F401, F811  (fixtures are re-exported from the timekeeping tests)
import pytest

from apps.accounts.models import Role
from apps.billing.tests.helpers import NOW, PERIOD, sign, work
from apps.clients.models import Client, ClientManager
from apps.payroll.services import runs
from apps.timekeeping.tests.test_client_manager_clockin import world


@pytest.fixture(autouse=True)
def payroll_clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: NOW)


@pytest.fixture
def admin_user(world):
    return world["people"]["admin"].user


@pytest.fixture
def manager_user(world):
    return world["people"]["manager"].user


@pytest.fixture
def kim(world):
    return ClientManager.objects.create(client=world["acme"], name="Kim Second")


@pytest.fixture
def shop(world, kim, make_employee, make_assignment, make_job):
    """Acme has two jobs (A1, A2). Jane: e1 and e2 on A1, e3 and e4 on A2. Kim: e5 on A1."""
    acme, jane = world["acme"], world["managers"]["jane"]
    a1, a2 = world["jobs"]["acme"], make_job(job_number="J-ACME2", client=acme)
    people = {
        name: make_employee(role=Role.WORKER, name=name)
        for name in ("Ann One", "Bo Two", "Cy Three", "Di Four", "Ed Five")
    }
    for employee in people.values():
        for job in (a1, a2):
            make_assignment(employee=employee, job=job)
    e1, e2, e3, e4, e5 = people.values()
    sessions = {
        "e1": work(e1, a1, "08:00", "12:00", cm=jane),
        "e2": work(e2, a1, "08:00", "11:00", cm=jane),
        "e3": work(e3, a2, "08:00", "10:00", cm=jane),
        "e4": work(e4, a2, "09:00", "12:00", cm=jane),
        "e5": work(e5, a1, "08:00", "12:00", cm=kim),
    }
    return {
        "world": world,
        "acme": acme,
        "a1": a1,
        "a2": a2,
        "jane": jane,
        "kim": kim,
        "people": people,
        "sessions": sessions,
    }


@pytest.fixture
def ready(shop, admin_user, manager_user):
    """Jane's two groups and Kim's one signed off, the run approved, both drafts built."""
    from apps.billing.services import drafts
    from apps.billing.tests.helpers import approve_run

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
