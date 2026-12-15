"""Thin HTTP layer for payroll (ADR 005). Everything needs ``payroll.manage``
(Managers and Admins). Business rules live in apps.payroll.services.runs."""

from __future__ import annotations

from datetime import timedelta

from django.db.models import Count, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.authorization import Capability
from apps.payroll.models import PayrollRun, PayrollRunEvent, PayrollRunStatus
from apps.payroll.selectors.export import run_csv
from apps.payroll.selectors.runs import preview_period, run_summary
from apps.payroll.services import runs as services
from apps.payroll.start_date import is_before_start
from common.csv_safety import BOM
from common.pagination import StandardPagination
from common.pay_periods import PayPeriod, period_for
from common.permissions import requires
from common.timezones import work_date_for

from . import serializers as s

CanManagePayroll = requires(Capability.PAYROLL_MANAGE)

#: How many periods ``GET periods/`` lists around the requested one.
PERIODS_BEFORE = 3
PERIODS_AFTER = 2


def _validated(serializer_class, data) -> dict:
    serializer = serializer_class(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _run_queryset():
    return PayrollRun.objects.select_related("created_by__employee", "approved_by__employee")


def _detail(run: PayrollRun, status_code=status.HTTP_200_OK) -> Response:
    run = _run_queryset().get(pk=run.pk)
    events = PayrollRunEvent.objects.filter(run=run).select_related("user__employee")
    return Response(
        {
            **s.run_data(run),
            **s.summary_data(run_summary(run)),
            "events": [s.event_data(event) for event in events],  # newest first
        },
        status=status_code,
    )


class PeriodListView(APIView):
    """The period around a date (default: today, company time), with neighbours."""

    permission_classes = (CanManagePayroll,)

    def get(self, request: Request) -> Response:
        today = work_date_for(services.now())
        around = _validated(s.AroundSerializer, request.query_params).get("around") or today
        centre = period_for(around)
        periods = [period_for(centre.start - timedelta(days=14 * PERIODS_BEFORE))]
        while len(periods) < PERIODS_BEFORE + 1 + PERIODS_AFTER:
            periods.append(periods[-1].next())
        runs = {
            run.period_start: run
            for run in PayrollRun.objects.filter(
                period_start__in=[p.start for p in periods]
            ).exclude(status=PayrollRunStatus.CANCELLED)
        }
        return Response(
            {
                "today": today.isoformat(),
                "results": [_period_data(p, today, runs.get(p.start)) for p in periods],
            }
        )


def _period_data(period: PayPeriod, today, run) -> dict:
    return {
        # False for a period that ends before the payroll start date: it was paid
        # outside this system, so no run can be created or previewed for it.
        "available": not is_before_start(period),
        "period_start": period.start.isoformat(),
        "period_end": period.end.isoformat(),
        "is_current": today in period,
        "has_ended": today > period.end,
        "run": None if run is None else {"id": run.pk, "status": run.status},
    }


class PreviewView(APIView):
    """What a run for a period would hold now. Stores nothing."""

    permission_classes = (CanManagePayroll,)

    def get(self, request: Request) -> Response:
        period = _validated(s.PeriodStartSerializer, request.query_params)["period_start"]
        return Response(s.summary_data(preview_period(period)))


class RunListCreateView(APIView):
    """Runs, newest period first (standard pagination), with line count and totals."""

    permission_classes = (CanManagePayroll,)

    def get(self, request: Request) -> Response:
        queryset = (
            _run_queryset()
            .annotate(
                line_count=Count("lines"),
                total_payable_seconds=Sum("lines__payable_seconds"),
                total_final_amount=Sum("lines__final_amount"),
            )
            .order_by("-period_start", "-id")
        )
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response([s.run_list_data(run) for run in page])

    def post(self, request: Request) -> Response:
        period = _validated(s.PeriodStartSerializer, request.data)["period_start"]
        run = services.create_draft(period, request.user)
        return _detail(run, status.HTTP_201_CREATED)


class RunDetailView(APIView):
    permission_classes = (CanManagePayroll,)

    def get(self, request: Request, pk: int) -> Response:
        return _detail(get_object_or_404(PayrollRun, pk=pk))


class _RunActionView(APIView):
    permission_classes = (CanManagePayroll,)
    action: str

    def post(self, request: Request, pk: int) -> Response:
        run = get_object_or_404(PayrollRun, pk=pk)
        run = getattr(services, self.action)(run, request.user)
        return _detail(run)


class RegenerateView(_RunActionView):
    action = "regenerate"


class ApproveView(_RunActionView):
    action = "approve"


class MarkPaidView(_RunActionView):
    action = "mark_paid"


class CancelView(_RunActionView):
    action = "cancel"


class ReopenView(APIView):
    """Approved -> draft, with ``{"reason": "..."}`` (required)."""

    permission_classes = (CanManagePayroll,)

    def post(self, request: Request, pk: int) -> Response:
        run = get_object_or_404(PayrollRun, pk=pk)
        reason = _validated(s.ReopenSerializer, request.data)["reason"]
        return _detail(services.reopen(run, request.user, reason))


class ExportView(APIView):
    """``?kind=summary|detail|timelog`` (default summary): the run as a CSV download.

    UTF-8 with a byte-order mark, formula-injection protection. Drafts are named
    ``…_DRAFT.csv`` and start with a row saying the figures are not final.
    """

    permission_classes = (CanManagePayroll,)

    def get(self, request: Request, pk: int) -> HttpResponse:
        run = get_object_or_404(PayrollRun, pk=pk)
        kind = _validated(s.ExportSerializer, request.query_params)["kind"]
        filename, text = run_csv(run, kind)
        response = HttpResponse(
            (BOM + text).encode("utf-8"), content_type="text/csv; charset=utf-8"
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response
