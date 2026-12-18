# ruff: noqa: PT018
"""The invoicing API (ADR 015): capabilities, drafts, the period view, the detail, the CSV and
query counts. Hours only: no money field is ever exposed."""

import csv
import io
import uuid
from datetime import date, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.billing.models import Invoice
from apps.billing.selectors.invoices import invoice_detail
from apps.billing.selectors.period import period_billing
from apps.billing.services import drafts
from apps.billing.tests.helpers import PERIOD, approve_run, issued_invoice, sign, work
from apps.payroll.selectors.export import TIMELOG_COLUMNS

pytestmark = pytest.mark.django_db


def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def url(name, *args):
    return reverse(f"v1:invoicing:{name}", args=args)


def body_of(shop, **extra):
    return {
        "client_id": shop["acme"].pk,
        "client_manager_id": shop["jane"].pk,
        "period_start": PERIOD.start.isoformat(),
        **extra,
    }


def sign_jane(shop, admin_user):
    sign(shop["a1"], shop["jane"], admin_user)
    sign(shop["a2"], shop["jane"], admin_user)


def code(response):
    return response.json()["error"]["code"]


# --- Capabilities -------------------------------------------------------------------------------


def endpoints(invoice_id):
    return {
        "view": [
            ("get", url("periods")),
            ("get", url("period", PERIOD.start)),
            ("get", url("invoices")),
            ("get", url("invoice-detail", invoice_id)),
            ("get", url("invoice-export", invoice_id)),
        ],
        "manage": [
            ("post", url("drafts")),
            ("post", url("invoice-refresh", invoice_id)),
            ("delete", url("invoice-detail", invoice_id)),
        ],
    }


def test_a_manager_reads_but_cannot_manage_and_staff_below_get_nothing(
    shop, admin_user, manager_user
):
    sign_jane(shop, admin_user)
    invoice = drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user).invoice
    world = shop["world"]
    calls = endpoints(invoice.pk)

    manager = api(manager_user)
    for method, path in calls["view"]:
        assert getattr(manager, method)(path).status_code == 200, path
    for method, path in calls["manage"]:
        assert getattr(manager, method)(path, body_of(shop), format="json").status_code == 403, path
    for who in ("worker", "lead"):
        employee = api(world["people"][who].user)
        for method, path in calls["view"] + calls["manage"]:
            assert getattr(employee, method)(path).status_code == 403, (who, path)
    for method, path in calls["view"] + calls["manage"]:
        assert getattr(APIClient(), method)(path).status_code in (401, 403), path
    assert Invoice.objects.filter(pk=invoice.pk).exists()


# --- Building drafts ----------------------------------------------------------------------------


def test_posting_a_draft_builds_it_then_refreshes_it_and_shows_its_state(shop, admin_user):
    sign_jane(shop, admin_user)

    first = api(admin_user).post(url("drafts"), body_of(shop), format="json")
    second = api(admin_user).post(url("drafts"), body_of(shop), format="json")

    assert (first.status_code, second.status_code) == (201, 200)
    data = first.json()
    assert second.json()["id"] == data["id"]
    assert data["status"] == "draft" and data["number"] is None and data["kind"] == "invoice"
    assert data["client"] == {"id": shop["acme"].pk, "name": "Acme Construction"}
    assert data["client_manager"]["name"] == "Jane Smith"
    assert (data["state"], data["state_reasons"]) == ("current", [])
    assert [b["code"] for b in data["blockers"]] == ["payroll_not_approved"]
    assert data["can_issue"] is False
    assert data["totals"]["session_count"] == 4 and data["total"]["session_count"] == 4
    assert {s["job_number"] for s in data["sources"]} == {"J-ACME", "J-ACME2"}


@pytest.mark.parametrize(
    ("change", "status_code", "error"),
    [
        ({"client_manager_id": None}, 400, "invoice_no_client_manager"),
        ({"client_id": "bob"}, 400, "validation_error"),
        ({"client_id": 99999}, 400, "validation_error"),
        ({"client_manager_id": 99999}, 400, "validation_error"),
        ({"period_start": "2026-11-23"}, 400, "validation_error"),
        ({"period_start": "before"}, 400, "payroll_period_before_start"),
    ],
)
def test_drafts_refuse_bad_input_with_a_code(
    shop, admin_user, settings, change, status_code, error
):
    settings.PAYROLL_START_DATE = PERIOD.start
    if change.get("period_start") == "before":
        change = {"period_start": (PERIOD.start - timedelta(days=14)).isoformat()}
    sign_jane(shop, admin_user)

    response = api(admin_user).post(url("drafts"), body_of(shop, **change), format="json")

    assert (response.status_code, code(response)) == (status_code, error)
    assert not Invoice.objects.exists()


def test_a_missing_manager_key_is_a_validation_error(shop, admin_user):
    payload = body_of(shop)
    del payload["client_manager_id"]
    response = api(admin_user).post(url("drafts"), payload, format="json")
    assert (response.status_code, code(response)) == (400, "validation_error")


def test_other_refusals_surface_as_conflicts_and_bad_requests(
    shop, world, admin_user, manager_user
):
    wrong = api(admin_user).post(
        url("drafts"), body_of(shop, client_manager_id=world["managers"]["bob"].pk), format="json"
    )
    assert (wrong.status_code, code(wrong)) == (400, "invoice_manager_invalid")
    bob = world["managers"]["bob"]
    nothing = api(admin_user).post(
        url("drafts"),
        {
            "client_id": bob.client_id,
            "client_manager_id": bob.pk,
            "period_start": PERIOD.start.isoformat(),
        },
        format="json",
    )
    assert (nothing.status_code, code(nothing)) == (400, "invoice_nothing_to_bill")
    sign_jane(shop, admin_user)
    run = approve_run(admin_user, manager_user)
    issued = issued_invoice(shop["acme"], shop["jane"], run, admin_user)
    exists = api(admin_user).post(url("drafts"), body_of(shop), format="json")
    assert (exists.status_code, code(exists)) == (409, "invoice_exists")
    assert exists.json()["error"]["details"]["invoice_id"] == issued.pk


def test_refresh_and_delete_work_on_drafts_only_and_404_otherwise(shop, admin_user, manager_user):
    sign(shop["a1"], shop["jane"], admin_user)
    invoice = drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user).invoice
    sign(shop["a2"], shop["jane"], admin_user)
    admin = api(admin_user)

    refreshed = admin.post(url("invoice-refresh", invoice.pk))
    assert (refreshed.status_code, refreshed.json()["total"]["session_count"]) == (200, 4)
    assert admin.delete(url("invoice-detail", invoice.pk)).status_code == 204
    assert not Invoice.objects.exists()
    assert admin.get(url("invoice-detail", invoice.pk)).status_code == 404
    assert admin.post(url("invoice-refresh", 99999)).status_code == 404

    run = approve_run(admin_user, manager_user)
    issued = issued_invoice(shop["acme"], shop["jane"], run, admin_user)
    for response in (
        admin.post(url("invoice-refresh", issued.pk)),
        admin.delete(url("invoice-detail", issued.pk)),
    ):
        assert (response.status_code, code(response)) == (409, "invoice_not_draft")


# --- Detail, list, period view ------------------------------------------------------------------


def test_the_detail_groups_lines_by_job_with_subtotals_and_flags_prior_period_lines(
    shop, admin_user, manager_user
):
    work(
        shop["people"]["Ann One"],
        shop["a1"],
        "08:00",
        "10:00",
        cm=shop["jane"],
        day=date(2026, 11, 10),
    )
    sign_jane(shop, admin_user)
    invoice = drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user).invoice

    data = api(manager_user).get(url("invoice-detail", invoice.pk)).json()

    assert [j["job_number"] for j in data["jobs"]] == ["J-ACME", "J-ACME2"]
    a1 = data["jobs"][0]
    assert [(x["work_date"], x["employee_name"], x["prior_period"]) for x in a1["lines"]] == [
        ("2026-11-10", "Ann One", True),
        ("2026-11-24", "Ann One", False),
        ("2026-11-24", "Bo Two", False),
    ]
    assert a1["totals"]["session_count"] == 3
    assert a1["totals"]["payable_seconds"] == (2 + 4 + 3) * 3600
    assert a1["totals"]["total_hours"] == "9.00" and a1["totals"]["work_hours"] == "9.00"
    assert [x["corrected"] for x in a1["lines"]] == [False, False, False]
    first = a1["lines"][1]
    assert (first["start"], first["finish"]) == (
        "2026-11-24T08:00:00-05:00",
        "2026-11-24T12:00:00-05:00",
    )
    assert (first["work_hours"], first["travel_hours"], first["total_hours"]) == (
        "4.00",
        "0.00",
        "4.00",
    )
    assert data["total"]["total_hours"] == "14.00"
    assert data["total"]["payable_seconds"] == 14 * 3600


def test_the_list_filters_and_sorts_by_client_then_manager(shop, world, admin_user):
    sign(shop["a1"], shop["jane"], admin_user)
    sign(shop["a1"], shop["kim"], admin_user)
    work(world["people"]["worker"], world["jobs"]["plain"], "08:00", "10:00")
    sign(world["jobs"]["plain"], None, admin_user)
    kim = drafts.build_draft(shop["acme"], shop["kim"], PERIOD, admin_user).invoice
    jane = drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user).invoice
    plain = drafts.build_draft(world["jobs"]["plain"].client, None, PERIOD, admin_user).invoice
    manager = api(admin_user)

    listing = manager.get(url("invoices")).json()["results"]
    assert [i["id"] for i in listing] == [jane.pk, kim.pk, plain.pk]
    only = manager.get(url("invoices"), {"client_id": shop["acme"].pk, "status": "draft"})
    assert [i["id"] for i in only.json()["results"]] == [jane.pk, kim.pk]
    none = manager.get(url("invoices"), {"period_start": "2026-12-06"})
    assert none.json()["results"] == []
    assert manager.get(url("invoices"), {"status": "weird"}).status_code == 400
    assert manager.get(url("invoices"), {"period_start": "2026-11-23"}).status_code == 400


def test_the_period_endpoints_show_the_rows_the_unbillable_groups_and_the_periods(
    shop, admin_user, manager_user
):
    work(shop["world"]["people"]["admin"], shop["a1"], "13:00", "14:00")  # no Client Manager
    sign_jane(shop, admin_user)
    drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user)

    view = api(manager_user).get(url("period", PERIOD.start))
    assert view.status_code == 200
    data = view.json()
    assert [(r["client"]["name"], r["client_manager"]["name"]) for r in data["rows"]] == [
        ("Acme Construction", "Jane Smith"),
        ("Acme Construction", "Kim Second"),
    ]
    assert data["rows"][0]["invoice_state"] == "draft"
    assert data["rows"][0]["invoice"]["state"] == "current"
    assert data["unbillable"][0]["reason"] == "no_client_manager"
    assert data["run"] is None

    assert api(manager_user).get(url("period", "2026-11-23")).status_code == 400
    listing = api(manager_user).get(url("periods"), {"around": "2026-11-24"}).json()
    current = next(p for p in listing["results"] if p["period_start"] == PERIOD.start.isoformat())
    assert current["invoices"] == {"draft": 1, "issued": 0}
    assert current["available"] is True and current["run"] is None
    assert api(manager_user).get(url("periods"), {"around": "nope"}).status_code == 400


def walk(value, path=""):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield f"{path}/{key}", key
            yield from walk(inner, f"{path}/{key}")
    elif isinstance(value, list):
        for inner in value:
            yield from walk(inner, path)


def test_no_payload_exposes_a_rate_an_amount_tax_or_money(shop, admin_user, manager_user):
    sign_jane(shop, admin_user)
    invoice = drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user).invoice
    approve_run(admin_user, manager_user)
    forbidden = {
        "rate",
        "rates",
        "amount",
        "gross",
        "money",
        "price",
        "tax",
        "final",
        "cost",
        "pay",
    }
    client = api(admin_user)

    payloads = [
        client.get(url("periods")).json(),
        client.get(url("period", PERIOD.start)).json(),
        client.get(url("invoices")).json(),
        client.get(url("invoice-detail", invoice.pk)).json(),
    ]

    for payload in payloads:
        for _, key in walk(payload):
            assert not (set(key.split("_")) & forbidden), key


# --- CSV ----------------------------------------------------------------------------------------


def rows_of(response):
    text = response.content.decode("utf-8")
    assert text.startswith("\ufeff")
    return list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))


def test_the_csv_uses_the_time_log_columns_sorted_by_job_employee_date_start(
    shop, admin_user, manager_user
):
    work(
        shop["people"]["Ann One"],
        shop["a1"],
        "08:00",
        "10:00",
        cm=shop["jane"],
        day=date(2026, 11, 10),
    )
    sign_jane(shop, admin_user)
    invoice = drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user).invoice

    response = api(manager_user).get(url("invoice-export", invoice.pk))

    assert response.status_code == 200
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["Content-Disposition"] == (
        'attachment; filename="DRAFT_acme-construction_jane-smith_2026-11-22.csv"'
    )
    rows = rows_of(response)
    header, data = rows[0], rows[1:]
    assert header == list(TIMELOG_COLUMNS)
    col = {name: i for i, name in enumerate(header)}
    assert [(r[col["Job#"]], r[col["Employee"]], r[col["Date"]]) for r in data] == [
        ("J-ACME", "Ann One", "2026-11-10"),
        ("J-ACME", "Ann One", "2026-11-24"),
        ("J-ACME", "Bo Two", "2026-11-24"),
        ("J-ACME2", "Cy Three", "2026-11-24"),
        ("J-ACME2", "Di Four", "2026-11-24"),
    ]
    assert [r[col["Notes"]] for r in data] == ["Prior period", "", "", "", ""]
    ann = data[1]
    assert (
        ann[col["Client"]],
        ann[col["Manager"]],
        ann[col["Start"]],
        ann[col["Finish"]],
        ann[col["Work Hours"]],
        ann[col["Total Hours"]],
        ann[col["Travel"]],
        ann[col["Lunch Deducted"]],
        ann[col["Corrected"]],
        ann[col["Session ID"]],
    ) == (
        "Acme Construction",
        "Jane Smith",
        "08:00",
        "12:00",
        "4.00",
        "4.00",
        "0.00",
        "0.00",
        "false",
        str(shop["sessions"]["e1"].pk),
    )
    assert len(data) == 5  # one row per line: no totals row, no marker rows


def test_the_csv_file_name_is_ascii_and_names_the_manager_or_no_manager(world, admin_user):
    from apps.billing.selectors.invoices import export_filename

    plain = world["jobs"]["plain"]
    work(world["people"]["worker"], plain, "08:00", "09:00")
    sign(plain, None, admin_user)
    invoice = drafts.build_draft(plain.client, None, PERIOD, admin_user).invoice
    invoice.client_name = "Café Ñandú & Sons / Ltd"
    invoice.save()

    assert export_filename(invoice) == "DRAFT_cafe-nandu-sons-ltd_no-manager_2026-11-22.csv"
    assert export_filename(invoice).isascii()


def test_a_manager_exports_and_a_worker_cannot(shop, admin_user):
    sign_jane(shop, admin_user)
    invoice = drafts.build_draft(shop["acme"], shop["jane"], PERIOD, admin_user).invoice
    assert (
        api(shop["world"]["people"]["worker"].user)
        .get(url("invoice-export", invoice.pk))
        .status_code
        == 403
    )


# --- Query counts -------------------------------------------------------------------------------


def test_query_counts_stay_flat_from_2_to_12_employees_and_1_to_6_jobs(
    shop, world, admin_user, make_employee, make_assignment, make_job
):
    jane = shop["jane"]
    acme = shop["acme"]
    admin = api(admin_user)
    jobs = [shop["a1"]]
    employees = []

    def grow(employee_count, job_count):
        while len(jobs) < job_count:
            jobs.append(make_job(job_number=f"J-X{len(jobs)}", client=acme))
        for _ in range(employee_count):
            employee = make_employee(role=Role.WORKER, name=f"Counted {uuid.uuid4().hex[:6]}")
            for job in jobs:
                make_assignment(employee=employee, job=job)
            employees.append(employee)
            work(employee, jobs[len(employees) % len(jobs)], "13:00", "15:00", cm=jane)
        for job in jobs:
            sign(job, jane, admin_user)
        return drafts.build_draft(acme, jane, PERIOD, admin_user).invoice

    def counts(invoice):
        out = {}
        for label, call in {
            "period_view": lambda: period_billing(PERIOD),
            "detail": lambda: invoice_detail(Invoice.objects.get(pk=invoice.pk)),
            "api_period": lambda: admin.get(url("period", PERIOD.start)),
            "api_detail": lambda: admin.get(url("invoice-detail", invoice.pk)),
            "api_list": lambda: admin.get(url("invoices")),
            "api_csv": lambda: admin.get(url("invoice-export", invoice.pk)),
        }.items():
            with CaptureQueriesContext(connection) as queries:
                call()
            out[label] = len(queries)
        return out

    few = counts(grow(2, 1))
    many = counts(grow(10, 6))

    assert len(employees) == 12 and len(jobs) == 6
    assert many == few, (few, many)
    assert Invoice.objects.get().totals["session_count"] == 14  # e1, e2 and the 12 grown
