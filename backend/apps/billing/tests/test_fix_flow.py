# ruff: noqa: PT018
"""The whole fix, end to end through the API (ADR 015): an invoice is issued for manager A, a
session turns out to belong to manager B, the locks refuse the correction, credit-and-reissue
frees it, and both managers are invoiced with every session billed once."""

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from apps.billing.models import Invoice, InvoiceSessionClaim
from apps.billing.tests.helpers import PERIOD, REASON, sign
from apps.timekeeping.services.review import review_session

pytestmark = pytest.mark.django_db


def api(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def url(name, *args):
    return reverse(f"v1:invoicing:{name}", args=args)


def test_a_session_that_belongs_to_the_other_manager_is_fixed_by_credit_and_reissue(
    shop, admin_user, manager_user
):
    from apps.billing.services import drafts
    from apps.billing.tests.helpers import approve_run

    jane, kim = shop["jane"], shop["kim"]
    admin = api(admin_user)
    # Kim has nothing billed yet: her one session is rejected before payroll is approved.
    review_session(
        session_id=shop["sessions"]["e5"].pk,
        reviewer=manager_user,
        decision="rejected",
        reason="Not worked.",
    )
    for job in (shop["a1"], shop["a2"]):
        sign(job, jane, admin_user)
    run = approve_run(admin_user, manager_user)
    draft = drafts.build_draft(shop["acme"], jane, PERIOD, admin_user).invoice

    # 1. Issue INV for manager A (Jane).
    issued = admin.post(url("invoice-issue", draft.pk))
    assert (issued.status_code, issued.json()["number"]) == (200, "INV-2026-0001")
    original = issued.json()
    e2 = shop["sessions"]["e2"]  # a session that actually belongs to manager B (Kim)

    # 2. The correction is refused: the session is on an issued invoice.
    refused = admin.post(
        reverse("v1:staff_attendance:direct-correction", args=[e2.pk]),
        {"kind": "client_manager", "requested_client_manager_id": kim.pk, "reason": REASON},
        format="json",
    )
    assert (refused.status_code, refused.json()["error"]["code"]) == (
        409,
        "correction_invoice_locked",
    )
    assert refused.json()["error"]["details"]["invoice_numbers"] == ["INV-2026-0001"]

    # 3. Credit with reissue: a credit note, and a new draft for Jane.
    credited = admin.post(
        url("invoice-credit", draft.pk), {"reason": "e2 was Kim's.", "reissue": True}, format="json"
    )
    assert credited.status_code == 201
    body = credited.json()
    assert (body["credit_note"]["number"], body["credited"]["status"]) == (
        "CRN-2026-0001",
        "credited",
    )
    assert body["draft"]["status"] == "draft" and body["refusal"] is None
    assert not InvoiceSessionClaim.objects.exists()

    # 4. The correction is now allowed.
    allowed = admin.post(
        reverse("v1:staff_attendance:direct-correction", args=[e2.pk]),
        {"kind": "client_manager", "requested_client_manager_id": kim.pk, "reason": REASON},
        format="json",
    )
    assert allowed.status_code == 201

    # 5. Re-sign both groups (allowed on the approved run): Jane's a1 is stale, Kim's is new.
    for job, manager in ((shop["a1"], jane), (shop["a1"], kim)):
        resp = admin.post(
            reverse("v1:payroll:signoffs"),
            {
                "job_id": job.pk,
                "client_manager_id": manager.pk,
                "period_start": PERIOD.start.isoformat(),
            },
            format="json",
        )
        assert resp.status_code == 201, resp.json()
    run.refresh_from_db()
    assert run.status == "approved"

    # 6. Refresh A's draft, build B's, then issue both.
    refreshed = admin.post(url("invoice-refresh", body["draft"]["id"]))
    assert refreshed.status_code == 200
    kim_draft = admin.post(
        url("drafts"),
        {
            "client_id": shop["acme"].pk,
            "client_manager_id": kim.pk,
            "period_start": PERIOD.start.isoformat(),
        },
        format="json",
    )
    assert kim_draft.status_code == 201
    a = admin.post(url("invoice-issue", refreshed.json()["id"])).json()
    b = admin.post(url("invoice-issue", kim_draft.json()["id"])).json()

    assert (a["number"], b["number"]) == ("INV-2026-0002", "INV-2026-0003")
    # Every session is claimed exactly once, and A + B add up to the original.
    claimed = list(InvoiceSessionClaim.objects.values_list("session_id", flat=True))
    assert len(claimed) == len(set(claimed)) == 4
    assert {s.pk for s in (shop["sessions"][k] for k in ("e1", "e2", "e3", "e4"))} == set(claimed)
    for field in ("session_count", "elapsed_seconds", "payable_seconds"):
        assert a["total"][field] + b["total"][field] == original["total"][field], field
    assert (a["total"]["session_count"], b["total"]["session_count"]) == (3, 1)
    assert Invoice.objects.filter(status="issued", kind="invoice").count() == 2
    assert Invoice.objects.get(pk=draft.pk).status == "credited"
