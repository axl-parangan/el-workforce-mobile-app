"""``report_job_reconciliation`` (ADR 012, Phase 2d): output, safety and read-only proofs."""

import ast
import csv
import hashlib
import re
from datetime import date
from io import StringIO
from pathlib import Path

import pytest
from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.jobs.models import Job, JobAssignment, JobClientChange, JobKind
from apps.jobs.selectors import reconciliation as rec
from apps.timekeeping.models import WorkSession

pytestmark = pytest.mark.django_db

COMMAND = "report_job_reconciliation"
BACKEND = Path(settings.BASE_DIR)


def run(*args, **kwargs) -> str:
    out = StringIO()
    call_command(COMMAND, *args, stdout=out, **kwargs)
    return out.getvalue()


def read_csv(path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


@pytest.fixture
def add_session(make_assignment, make_employee):
    def _add(job, status="closed"):
        assignment = make_assignment(employee=make_employee(role=None), job=job)
        return WorkSession.objects.create(
            assignment=assignment, work_date=date(2026, 11, 30), session_status=status
        )

    return _add


@pytest.fixture
def jobs(make_job, acme, add_session, manager):
    """A realistic mix: pending, with a client, and internal."""
    made = {
        "admin": make_job(job_number="ADMIN", name="Office time"),
        "shop": make_job(job_number="J-100", name="Shop"),
        "truck": make_job(job_number="J-101", name="Truck stop renovation"),
        "training": make_job(job_number="J-102", name="Training"),
        "demo": make_job(job_number="J-103", name="DEMO"),
        "na": make_job(job_number="N/A", name="Misc"),
        "client_number": make_job(job_number="26-2640-WTR", name="Shop"),
        "warehouse": make_job(job_number="J-104", name="Warehouse fit-out"),
        "plain": make_job(job_number="J-105", name="Roof repair"),
        "with_client": make_job(job_number="J-106", name="Shop", client=acme),
        "internal": make_job(job_number="J-107", name="Yard", kind=JobKind.INTERNAL),
    }
    add_session(made["shop"], "closed")
    add_session(made["admin"], "open")
    JobClientChange.objects.create(
        job=made["internal"],
        old_kind="client",
        new_kind="internal",
        changed_by=manager.user,
        reason="seed",
    )
    return made


# --- Summary and scope ---


def numbers(output: str) -> dict:
    return {
        re.sub(r"\s+", " ", m.group(1)).strip(): int(m.group(2))
        for m in re.finditer(r"^\s*([A-Za-z][^:\n]*?):\s+(\d+)\s*$", output, re.M)
    }


def test_default_scope_reports_client_pending_jobs_only(jobs):
    out = run()
    n = numbers(out)

    assert n["Jobs in the database"] == 11
    assert n["existing internal jobs"] == 1
    assert n["client jobs with a client"] == 1
    assert n["client-pending jobs"] == 9
    assert n["strong suggestions"] == 1  # J-100 "Shop"
    assert n["possible suggestions"] == 2  # truck stop, warehouse
    assert n["ambiguous suggestions"] == 4  # admin, training, demo, client-style number
    assert n["placeholder suggestions"] == 1
    assert n["no matching rule"] == 1
    assert n["Strong suggestions with attendance"] == 1
    assert "J-106" not in out
    assert "J-107" not in out  # not client-pending


def test_scope_all_also_examines_client_and_internal_jobs(jobs):
    out = run("--scope", "all")
    n = numbers(out)

    assert n["strong suggestions"] == 2  # + the existing internal "Yard"
    assert n["ambiguous suggestions"] == 5  # + the "Shop" job that already has a client
    assert "J-106" in out
    assert "J-107" in out


def test_advisory_banner_is_first_and_last(jobs):
    lines = [line for line in run().splitlines() if line.strip()]
    assert lines[0] == lines[-1] == "ADVISORY REPORT. No database records were changed."


def test_table_output_lists_the_reported_jobs(jobs):
    out = run()
    for number in ("J-100", "ADMIN", "N/A", "26-2640-WTR", "J-101", "J-104"):
        assert number in out
    assert "J-105" not in out  # no rule matched
    assert "J-105" in run("--include-unmatched")


def test_no_apply_option_exists(jobs):
    with pytest.raises(CommandError):
        call_command(COMMAND, "--apply", stdout=StringIO(), stderr=StringIO())


def test_an_empty_database_is_fine():
    out = run()
    assert "No jobs to report." in out
    assert numbers(out)["Jobs in the database"] == 0


# --- CSV ---


def test_csv_has_the_documented_columns_and_the_expected_rows(jobs, tmp_path):
    path = tmp_path / "report.csv"

    out = run("--output", str(path))

    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # byte-order mark, so Excel reads UTF-8
    assert f"written to {path}" in out
    rows = read_csv(path)
    assert list(rows[0]) == list(rec.CSV_COLUMNS)
    assert [r["job_number"] for r in rows] == [
        "J-100",  # strong
        "J-104",  # possible, premises
        "J-101",  # possible, vehicle
        "ADMIN",  # ambiguous: admin-office
        "J-103",  # ambiguous: demo
        "26-2640-WTR",  # ambiguous: premises (client-style number)
        "J-102",  # ambiguous: training
        "N/A",  # placeholder
    ]
    by_number = {r["job_number"]: r for r in rows}
    shop = by_number["J-100"]
    assert (shop["suggestion"], shop["confidence"], shop["category"]) == (
        "internal",
        "strong",
        "premises",
    )
    assert shop["matched_field"] == "name"
    assert shop["matched_text"] == "Shop"
    assert shop["rule"] == "premises/exact"
    assert shop["has_sessions"] == "true"
    assert shop["current_kind"] == "client"
    assert shop["client_id"] == ""
    assert shop["client_name"] == ""
    assert "Reclassifying needs a reason" in shop["explanation"]
    admin = by_number["ADMIN"]
    assert (admin["suggestion"], admin["confidence"]) == (
        "review",
        "ambiguous",
    )  # never an internal suggestion
    assert admin["has_sessions"] == "true"
    assert by_number["N/A"]["confidence"] == "placeholder"
    assert by_number["J-102"]["confidence"] == "ambiguous"
    assert by_number["J-103"]["confidence"] == "ambiguous"
    assert by_number["J-104"]["has_sessions"] == "false"


def test_scope_all_csv_shows_client_and_current_kind(jobs, tmp_path):
    path = tmp_path / "all.csv"
    run("--scope", "all", "--include-unmatched", "--output", str(path))

    by_number = {r["job_number"]: r for r in read_csv(path)}
    assert len(by_number) == 11
    assert by_number["J-106"]["client_name"] == "Acme Construction"
    assert by_number["J-106"]["confidence"] == "ambiguous"
    assert by_number["J-107"]["suggestion"] == "already_internal"
    assert by_number["J-105"]["suggestion"] == "none"
    assert by_number["J-105"]["confidence"] == "none"


def test_csv_round_trips_commas_quotes_newlines_and_accents(make_job, tmp_path):
    tricky = 'Admin, "Annex"\nsecond line — Administración ñ'
    make_job(job_number="J-T1", name=tricky, address='1, "Main" St\n', site="Cañón")
    path = tmp_path / "t.csv"

    run("--output", str(path), "--include-unmatched")

    (row,) = read_csv(path)
    assert row["name"] == tricky
    assert row["address"] == '1, "Main" St\n'
    assert row["site"] == "Cañón"


@pytest.mark.parametrize("name", ['=HYPERLINK("http://x")', "+1+1", "-2+3", "@SUM(1)"])
def test_formula_injection_is_neutralised_in_every_text_cell(make_job, tmp_path, name):
    make_job(job_number="J-F1", name=name, address=name, site=name)
    path = tmp_path / "f.csv"

    run("--output", str(path), "--include-unmatched")

    (row,) = read_csv(path)
    assert row["name"] == "'" + name
    assert row["address"] == "'" + name
    assert row["site"] == "'" + name


def test_a_placeholder_job_number_of_a_single_dash_is_protected(make_job, tmp_path):
    make_job(job_number="-", name="Misc")
    path = tmp_path / "d.csv"
    run("--output", str(path))
    (row,) = read_csv(path)
    assert row["job_number"] == "'-"
    assert row["confidence"] == "placeholder"


# --- Output file protection and repeatability ---


def test_an_existing_output_file_is_never_overwritten_without_the_flag(jobs, tmp_path):
    path = tmp_path / "keep.csv"
    path.write_text("reviewed by hand")

    with pytest.raises(CommandError, match="already exists"):
        run("--output", str(path))

    assert path.read_text() == "reviewed by hand"
    run("--output", str(path), "--overwrite")
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_a_missing_output_folder_is_a_clear_error(jobs, tmp_path):
    with pytest.raises(CommandError, match="does not exist"):
        run("--output", str(tmp_path / "nope" / "r.csv"))


def test_repeated_runs_are_byte_identical(jobs, tmp_path):
    first, second = tmp_path / "1.csv", tmp_path / "2.csv"

    out1 = run("--scope", "all", "--output", str(first))
    out2 = run("--scope", "all", "--output", str(second))

    assert first.read_bytes() == second.read_bytes()
    assert out1.replace(str(first), "X") == out2.replace(str(second), "X")
    assert run() == run()


def test_order_does_not_depend_on_creation_order(make_job, tmp_path):
    for number, name in (("Z-1", "Shop"), ("A-1", "Shop"), ("M-1", "Truck"), ("B-2", "Shop")):
        make_job(job_number=number, name=name)
    path = tmp_path / "o.csv"
    run("--output", str(path))
    assert [r["job_number"] for r in read_csv(path)] == ["A-1", "B-2", "Z-1", "M-1"]


@pytest.mark.parametrize("status", ["open", "closed"])
@pytest.mark.parametrize("review", ["not_required", "pending", "approved", "rejected"])
def test_has_sessions_counts_every_state_on_every_assignment(
    make_job, make_assignment, make_employee, manager, status, review, tmp_path
):
    job = make_job(job_number="J-S1", name="Shop")
    ended = make_assignment(employee=make_employee(role=None), job=job)
    fields = {"assignment": ended, "work_date": date(2026, 11, 1), "session_status": status}
    if review in ("approved", "rejected"):
        fields.update(review_status=review, reviewed_by=manager.user, reviewed_at=job.created_at)
    elif review == "pending":
        fields["review_status"] = review
    WorkSession.objects.create(**fields)
    JobAssignment.objects.filter(pk=ended.pk).update(status="ended")
    path = tmp_path / "s.csv"

    run("--output", str(path))

    assert read_csv(path)[0]["has_sessions"] == "true"


# --- Read-only proofs ---


def snapshot() -> str:
    """A hash of every row of every table (all models), timestamps included."""
    digest = hashlib.sha256()
    for model in sorted(apps.get_models(), key=lambda m: m._meta.label):
        rows = list(model._base_manager.order_by("pk").values())
        digest.update(model._meta.label.encode())
        digest.update(repr(rows).encode())
    return digest.hexdigest()


def test_no_record_or_timestamp_changes(jobs, tmp_path):
    before = snapshot()
    count_before = Job.objects.count(), JobClientChange.objects.count()

    run("--scope", "all", "--include-unmatched")
    run("--output", str(tmp_path / "a.csv"))
    run("--scope", "all", "--output", str(tmp_path / "b.csv"))

    assert snapshot() == before
    assert (Job.objects.count(), JobClientChange.objects.count()) == count_before
    assert JobClientChange.objects.count() == 1  # only the seeded row: no audit row created


WRITE_STATEMENT = re.compile(
    r"^\s*(INSERT|UPDATE|DELETE|ALTER|CREATE|DROP|TRUNCATE|GRANT|REVOKE|COPY)\b", re.I
)


def test_only_reads_are_executed_and_the_transaction_is_read_only_first(jobs):
    with CaptureQueriesContext(connection) as captured:
        run("--scope", "all")

    statements = [q["sql"] for q in captured.captured_queries]
    assert not [s for s in statements if WRITE_STATEMENT.match(s)], statements
    read_only = next(
        i for i, s in enumerate(statements) if s.upper().startswith("SET TRANSACTION READ ONLY")
    )
    first_select = next(i for i, s in enumerate(statements) if "jobs_job" in s)
    assert read_only < first_select  # before any data is queried


def test_postgresql_rejects_a_write_inside_the_command_transaction(jobs, monkeypatch):
    def sneaky_write(*args, **kwargs):
        Job.objects.update(name="CHANGED")
        yield from ()

    monkeypatch.setattr(rec, "iter_job_facts", sneaky_write)
    before = snapshot()

    with pytest.raises(Exception, match="read-only transaction"):
        run()

    assert Job.objects.filter(name="CHANGED").count() == 0
    assert snapshot() == before


def test_the_surrounding_transaction_is_not_left_read_only(jobs):
    run()
    Job.objects.filter(pk=jobs["plain"].pk).update(name="Still writable")  # must not raise
    assert Job.objects.get(pk=jobs["plain"].pk).name == "Still writable"


@pytest.mark.django_db(transaction=True)
def test_a_write_is_rejected_in_a_real_outermost_transaction_too(jobs, monkeypatch):
    def sneaky_write(*args, **kwargs):
        Job.objects.update(name="CHANGED")
        yield from ()

    monkeypatch.setattr(rec, "iter_job_facts", sneaky_write)

    with pytest.raises(Exception, match="read-only transaction"):
        run()

    assert not connection.in_atomic_block
    assert Job.objects.filter(name="CHANGED").count() == 0
    Job.objects.filter(pk=jobs["plain"].pk).update(
        name="writable"
    )  # the connection is usable again
    assert Job.objects.get(pk=jobs["plain"].pk).name == "writable"


@pytest.mark.django_db(transaction=True)
def test_a_normal_run_in_a_real_transaction_changes_nothing(jobs, tmp_path):
    before = snapshot()
    run("--scope", "all", "--output", str(tmp_path / "r.csv"))
    assert snapshot() == before
    assert not connection.in_atomic_block


# --- Import boundaries and static read-only guard ---

MODULES = (
    "apps/jobs/selectors/reconciliation.py",
    "apps/jobs/management/commands/report_job_reconciliation.py",
)
FORBIDDEN_IMPORTS = (
    "apps.jobs.services",
    "apps.jobs.api",
    "apps.workflows",
    "apps.clients.services",
    "rest_framework",
)
WRITE_CALLS = {
    "save",
    "update",
    "create",
    "delete",
    "bulk_create",
    "bulk_update",
    "get_or_create",
    "update_or_create",
    "full_clean",
}


def imported(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module
            yield from (f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Import):
            yield from (a.name for a in node.names)


@pytest.mark.parametrize("module", MODULES)
def test_the_command_modules_import_no_services_workflows_or_api(module):
    tree = ast.parse((BACKEND / module).read_text())
    offences = [
        name
        for name in imported(tree)
        if any(name == f or name.startswith(f + ".") for f in FORBIDDEN_IMPORTS)
    ]
    assert offences == []


@pytest.mark.parametrize("module", MODULES)
def test_the_command_modules_call_no_write_methods(module):
    tree = ast.parse((BACKEND / module).read_text())
    calls = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert calls & WRITE_CALLS == set()


def test_the_modules_use_only_the_standard_library_for_text_and_csv():
    allowed_roots = {
        "__future__",
        "re",
        "unicodedata",
        "csv",
        "collections",
        "dataclasses",
        "pathlib",
    }
    for module in MODULES:
        for name in imported(ast.parse((BACKEND / module).read_text())):
            root = name.split(".")[0]
            assert root in allowed_roots | {"django", "apps"}, (module, name)


# --- Efficiency ---


def bulk_jobs(user, count, prefix):
    Job.objects.bulk_create(
        Job(job_number=f"{prefix}-{i}", name="Shop" if i % 3 == 0 else "Roof", created_by=user)
        for i in range(count)
    )


def test_the_number_of_queries_does_not_grow_with_the_number_of_jobs(manager):
    bulk_jobs(manager.user, 5, "S")
    with CaptureQueriesContext(connection) as small:
        run("--scope", "all", "--include-unmatched")
    bulk_jobs(manager.user, 300, "L")
    with CaptureQueriesContext(connection) as large:
        run("--scope", "all", "--include-unmatched")

    assert len(large) == len(small)
    assert len(large) <= 8  # the read-only statement, one streaming query, no per-job queries
