"""Thin HTTP layer for invoicing (ADR 015). Viewing needs ``invoicing.view`` (Managers and
Admins); building, refreshing and discarding drafts need ``invoicing.manage`` (Admins). Business
rules live in ``apps.billing.services``; hours only, no money."""

from __future__ import annotations

from datetime import date, timedelta

from django.db.models import Count
from django.db.models.functions import Lower
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.authorization import Capability
from apps.billing.models import Invoice
from apps.billing.selectors.differs import differs_for
from apps.billing.selectors.invoices import invoice_csv, invoice_detail
from apps.billing.selectors.period import period_billing
from apps.billing.services import credit, drafts, issue
from apps.clients.models import Client, ClientManager
from apps.payroll.models import PayrollRun, PayrollRunStatus
from apps.payroll.start_date import is_before_start
from common.csv_safety import BOM
from common.pagination import StandardPagination
from common.pay_periods import PayPeriod, period_for
from common.permissions import requires
from common.timezones import work_date_for

from . import serializers as s

CanView = requires(Capability.INVOICING_VIEW)
CanManage = requires(Capability.INVOICING_MANAGE)

PERIODS_BEFORE = 3
PERIODS_AFTER = 2


def _validated(serializer_class, data) -> dict:
    serializer = serializer_class(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _invoices():
    return Invoice.objects.select_related(
        "client",
        "client_manager",
        "created_by__employee",
        "issued_by__employee",
        "payroll_run",
        "credits",
        "credit_note",
    )


def _detail(invoice: Invoice, status_code=status.HTTP_200_OK) -> Response:
    invoice = _invoices().get(pk=invoice.pk)
    return Response(s.detail_data(invoice_detail(invoice)), status=status_code)


class PeriodListView(APIView):
    """The pay periods around a date, with their payroll run and how many invoices they hold."""

    permission_classes = (CanView,)

    def get(self, request: Request) -> Response:
        today = work_date_for(timezone.now())
        raw = request.query_params.get("around")
        try:
            around = date.fromisoformat(raw) if raw else today
        except ValueError:
            raise ValidationError({"around": ["Enter a valid date."]}) from None
        centre = period_for(around)
        periods = [period_for(centre.start - timedelta(days=14 * PERIODS_BEFORE))]
        while len(periods) < PERIODS_BEFORE + 1 + PERIODS_AFTER:
            periods.append(periods[-1].next())
        starts = [p.start for p in periods]
        runs = {
            r.period_start: r
            for r in PayrollRun.objects.filter(period_start__in=starts).exclude(
                status=PayrollRunStatus.CANCELLED
            )
        }
        counts: dict[date, dict[str, int]] = {}
        for row in (
            Invoice.objects.filter(period_start__in=starts, kind="invoice")
            .values("period_start", "status")
            .annotate(n=Count("pk"))
        ):
            counts.setdefault(row["period_start"], {})[row["status"]] = row["n"]
        return Response(
            {
                "today": today.isoformat(),
                "results": [
                    {
                        "available": not is_before_start(p),
                        "period_start": p.start.isoformat(),
                        "period_end": p.end.isoformat(),
                        "is_current": today in p,
                        "has_ended": today > p.end,
                        "run": (
                            None
                            if p.start not in runs
                            else {"id": runs[p.start].pk, "status": runs[p.start].status}
                        ),
                        "invoices": {
                            "draft": counts.get(p.start, {}).get("draft", 0),
                            "issued": counts.get(p.start, {}).get("issued", 0),
                        },
                    }
                    for p in periods
                ],
            }
        )


class PeriodBillingView(APIView):
    """One period's billing view: a row per (client, Client Manager), and what can't be invoiced."""

    permission_classes = (CanView,)

    def get(self, request: Request, period_start: date) -> Response:
        period = s.aligned_period_or_400(period_start)
        return Response(s.period_data(period_billing(period)))


class InvoiceListView(APIView):
    """Invoices, sorted Client then Client Manager (standard pagination)."""

    permission_classes = (CanView,)

    def get(self, request: Request) -> Response:
        filters = _validated(s.InvoiceFilterSerializer, request.query_params)
        queryset = _invoices()
        if "period_start" in filters:
            queryset = queryset.filter(period_start=filters["period_start"])
        if "client_id" in filters:
            queryset = queryset.filter(client_id=filters["client_id"])
        if "status" in filters:
            queryset = queryset.filter(status=filters["status"])
        if "kind" in filters:
            queryset = queryset.filter(kind=filters["kind"])
        queryset = queryset.order_by(
            "-period_start",
            Lower("client__name"),
            "client_manager__name",  # a client without Client Managers (null) sorts last
            "id",
        )
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        differs = differs_for(list(page))
        return paginator.get_paginated_response([s.invoice_data(i, differs[i.pk]) for i in page])


class InvoiceDetailView(APIView):
    def get_permissions(self):
        permission = CanManage if self.request.method == "DELETE" else CanView
        return [permission()]

    def get(self, request: Request, pk: int) -> Response:
        return _detail(get_object_or_404(Invoice, pk=pk))

    def delete(self, request: Request, pk: int) -> Response:
        drafts.discard_draft(get_object_or_404(Invoice, pk=pk))
        return Response(status=status.HTTP_204_NO_CONTENT)


class DraftCreateView(APIView):
    """Build (201) or refresh in place (200) the one open draft of (client, manager, period)."""

    permission_classes = (CanManage,)

    def post(self, request: Request) -> Response:
        data = _validated(s.DraftSerializer, request.data)
        client = Client.objects.filter(pk=data["client_id"]).first()
        if client is None:
            raise ValidationError({"client_id": ["No such client."]})
        manager = None
        if data["client_manager_id"] is not None:
            manager = ClientManager.objects.filter(pk=data["client_manager_id"]).first()
            if manager is None:
                raise ValidationError({"client_manager_id": ["No such Client Manager."]})
        period: PayPeriod = data["period_start"]
        built = drafts.build_draft(client, manager, period, request.user)
        return _detail(
            built.invoice, status.HTTP_201_CREATED if built.created else status.HTTP_200_OK
        )


class InvoiceRefreshView(APIView):
    permission_classes = (CanManage,)

    def post(self, request: Request, pk: int) -> Response:
        built = drafts.refresh(get_object_or_404(_invoices(), pk=pk), request.user)
        return _detail(built.invoice)


class InvoiceIssueView(APIView):
    """Issue a draft: number it, claim its sessions and freeze it (ADR 015)."""

    permission_classes = (CanManage,)

    def post(self, request: Request, pk: int) -> Response:
        issued = issue.issue(get_object_or_404(_invoices(), pk=pk), request.user)
        return _detail(issued)


class InvoiceCreditView(APIView):
    """Credit an issued invoice in full (``reason`` required); ``reissue: true`` then builds a new
    draft for the same key. The credit stands even if that build is refused (``draft`` is null and
    ``refusal`` says why)."""

    permission_classes = (CanManage,)

    def post(self, request: Request, pk: int) -> Response:
        data = _validated(s.CreditSerializer, request.data)
        original = get_object_or_404(_invoices(), pk=pk)
        draft = refusal = None
        if data["reissue"]:
            result = credit.reissue(original, data["reason"], request.user)
            note, draft, error = result.credit_note, result.draft, result.refusal
            if error is not None:
                refusal = {"code": error.code, "message": error.message}
        else:
            note = credit.credit(original, data["reason"], request.user)
        return Response(
            {
                "credit_note": s.detail_data(invoice_detail(_invoices().get(pk=note.pk))),
                "credited": s.detail_data(invoice_detail(_invoices().get(pk=original.pk))),
                "draft": (
                    None
                    if draft is None
                    else s.detail_data(invoice_detail(_invoices().get(pk=draft.pk)))
                ),
                "refusal": refusal,
            },
            status=status.HTTP_201_CREATED,
        )


class InvoiceExportView(APIView):
    """The invoice as a CSV download in the TIME LOG layout (UTF-8 with a byte-order mark)."""

    permission_classes = (CanView,)

    def get(self, request: Request, pk: int) -> HttpResponse:
        invoice = get_object_or_404(_invoices(), pk=pk)
        filename, text = invoice_csv(invoice)
        response = HttpResponse(
            (BOM + text).encode("utf-8"), content_type="text/csv; charset=utf-8"
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response
