"""payroll.0002 adds required line columns; it refuses to run over existing lines."""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE_PAYROLL = ("payroll", "0001_initial")


def executor() -> MigrationExecutor:
    migration_executor = MigrationExecutor(connection)
    migration_executor.loader.build_graph()
    return migration_executor


def everything_but_payroll_0002():
    leaves = executor().loader.graph.leaf_nodes()
    # Billing sits on top of payroll's latest migration, so it is unapplied on the way back.
    return [leaf for leaf in leaves if leaf[0] not in ("payroll", "billing")] + [BEFORE_PAYROLL]


def migrate(targets):
    migration_executor = executor()
    migration_executor.migrate(targets)
    return migration_executor.loader.project_state(targets).apps


@pytest.mark.django_db(transaction=True)
def test_migration_refuses_existing_lines_and_runs_on_an_empty_table():
    targets = everything_but_payroll_0002()
    old = migrate(targets)
    try:
        User = old.get_model("accounts", "User")
        Employee = old.get_model("workforce", "Employee")
        Job = old.get_model("jobs", "Job")
        Assignment = old.get_model("jobs", "JobAssignment")
        Session = old.get_model("timekeeping", "WorkSession")
        Run = old.get_model("payroll", "PayrollRun")
        Line = old.get_model("payroll", "PayrollLine")

        user = User.objects.create(email="old-payroll@example.com", password="x", role="admin")
        employee = Employee.objects.create(name="Old", hourly_rate=Decimal("20"))
        job = Job.objects.create(
            job_number=f"J-{uuid.uuid4().hex[:6]}", name="Old", created_by=user
        )
        assignment = Assignment.objects.create(employee=employee, job=job, assigned_by=user)
        session = Session.objects.create(
            assignment=assignment, work_date=date(2026, 11, 3), session_status="closed"
        )
        run = Run.objects.create(
            period_start=date(2026, 10, 25), period_end=date(2026, 11, 7), created_by=user
        )
        line = Line.objects.create(
            payroll_run=run,
            session=session,
            hours_paid=Decimal("1.0000"),
            hourly_rate_applied=Decimal("20"),
            gross_pay=Decimal("20.00"),
            final_amount=Decimal("20.00"),
        )

        with pytest.raises(RuntimeError, match="empty payroll_payrollline"):
            migrate([("payroll", "0002_payrollline_time_breakdown")])

        # Nothing was changed: the line is intact and the columns were not added.
        assert Line.objects.filter(pk=line.pk).exists()
        with connection.cursor() as cursor:
            columns = {
                c.name
                for c in connection.introspection.get_table_description(
                    cursor, "payroll_payrollline"
                )
            }
        assert "payable_seconds" not in columns

        Line.objects.all().delete()
        migrate([("payroll", "0002_payrollline_time_breakdown")])
        with connection.cursor() as cursor:
            columns = {
                c.name
                for c in connection.introspection.get_table_description(
                    cursor, "payroll_payrollline"
                )
            }
        assert {"work_date", "is_prior_period", "payable_seconds", "travel_seconds"} <= columns
    finally:
        migration_executor = executor()
        migration_executor.migrate(migration_executor.loader.graph.leaf_nodes())
