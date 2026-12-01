"""Migration jobs.0002 (ADR 012, Phase 2a) must preserve every existing job and its history."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

TIMEKEEPING = ("timekeeping", "0004_workday_closure")
BEFORE = [("jobs", "0001_initial"), TIMEKEEPING]
AFTER = [("jobs", "0002_job_kind_client_site_jobclientchange"), TIMEKEEPING]

JOB_FIELDS = (
    "id",
    "job_number",
    "name",
    "address",
    "status",
    "latitude",
    "longitude",
    "geofence_radius_meters",
    "start_date",
    "end_date",
    "lead_hand_id",
    "created_by_id",
    "updated_by_id",
    "created_at",
    "updated_at",
)


def migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


def migrate_to_latest():
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(executor.loader.graph.leaf_nodes())


def table_exists(name: str) -> bool:
    with connection.cursor() as cursor:
        return name in connection.introspection.table_names(cursor)


def column_names(table: str) -> set[str]:
    with connection.cursor() as cursor:
        return {c.name for c in connection.introspection.get_table_description(cursor, table)}


def counts(apps) -> dict:
    return {
        label: apps.get_model(app, model).objects.count()
        for label, (app, model) in {
            "assignments": ("jobs", "JobAssignment"),
            "batches": ("timekeeping", "AttendanceBatch"),
            "items": ("timekeeping", "AttendanceBatchItem"),
            "sessions": ("timekeeping", "WorkSession"),
            "punches": ("timekeeping", "TimePunch"),
        }.items()
    }


@pytest.mark.django_db(transaction=True)
def test_existing_jobs_become_client_pending_and_history_is_untouched():
    old = migrate(BEFORE)
    try:
        User = old.get_model("accounts", "User")
        Employee = old.get_model("workforce", "Employee")
        Job = old.get_model("jobs", "Job")
        Assignment = old.get_model("jobs", "JobAssignment")
        Batch = old.get_model("timekeeping", "AttendanceBatch")
        Item = old.get_model("timekeeping", "AttendanceBatchItem")
        Session = old.get_model("timekeeping", "WorkSession")
        Punch = old.get_model("timekeeping", "TimePunch")

        lead_user = User.objects.create(email="lead@example.com", password="x", role="leadhand")
        lead = Employee.objects.create(name="Lee", hourly_rate=Decimal("30"), user=lead_user)
        jobs = [
            Job.objects.create(
                job_number="J-OLD-1",
                name="Warehouse",
                address="1 Main St",
                status="active",
                latitude=Decimal("43.642600"),
                longitude=Decimal("-79.387100"),
                geofence_radius_meters=150,
                start_date=date(2026, 11, 1),
                lead_hand=lead,
                created_by=lead_user,
                updated_by=lead_user,
            ),
            Job.objects.create(
                job_number="ADMIN", name="Office", status="completed", created_by=lead_user
            ),
        ]
        for index, job in enumerate(jobs, start=1):
            stamp = datetime(2026, 11, index, 9, tzinfo=UTC)
            Job.objects.filter(pk=job.pk).update(created_at=stamp, updated_at=stamp)
        assignment = Assignment.objects.create(employee=lead, job=jobs[0], assigned_by=lead_user)
        batch = Batch.objects.create(
            idempotency_key=uuid.uuid4(),
            job=jobs[0],
            performed_by=lead_user,
            action_type="clock_in",
            source="mobile_online",
            captured_at=datetime(2026, 11, 10, 12, tzinfo=UTC),
            location_status="verified",
        )
        item = Item.objects.create(
            batch=batch,
            employee=lead,
            assignment=assignment,
            result_status="accepted",
            result_code="clocked_in",
            result_message="ok",
            processed_at=datetime(2026, 11, 10, 12, 1, tzinfo=UTC),
        )
        session = Session.objects.create(assignment=assignment, work_date=date(2026, 11, 10))
        Punch.objects.create(session=session, batch_item=item, punch_type="clock_in")
        before_jobs = {row["id"]: row for row in Job.objects.values(*JOB_FIELDS)}
        before_counts = counts(old)

        new = migrate(AFTER)

        NewJob = new.get_model("jobs", "Job")
        after = {
            row["id"]: row for row in NewJob.objects.values(*JOB_FIELDS, "kind", "client", "site")
        }
        assert set(after) == set(before_jobs)
        for pk, row in after.items():
            assert (row.pop("kind"), row.pop("client"), row.pop("site")) == ("client", None, "")
            assert row == before_jobs[pk]  # every original field, updated_at included
        assert new.get_model("jobs", "JobClientChange").objects.count() == 0
        assert counts(new) == before_counts
    finally:
        migrate_to_latest()


@pytest.mark.django_db(transaction=True)
def test_code_that_predates_the_columns_can_still_insert_jobs(make_user):
    """db_default: an INSERT that omits kind, client and site gets the defaults."""
    user = make_user()
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO jobs_job (job_number, name, address, status, geofence_radius_meters,"
            " created_by_id, created_at, updated_at)"
            " VALUES ('J-RAW', 'Raw', '', 'active', 100, %s, now(), now())"
            " RETURNING kind, client_id, site",
            [user.pk],
        )
        assert cursor.fetchone() == ("client", None, "")


@pytest.mark.django_db(transaction=True)
def test_reversing_0002_keeps_jobs_and_drops_the_new_schema(make_user):
    user_id = make_user().pk
    migrate(AFTER)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO jobs_job (job_number, name, address, status, geofence_radius_meters,"
                " created_by_id, created_at, updated_at, site)"
                " VALUES ('J-KEEP', 'Kept', '', 'active', 100, %s, now(), now(), 'Tower A')",
                [user_id],
            )

        old = migrate(BEFORE)

        assert old.get_model("jobs", "Job").objects.filter(job_number="J-KEEP").exists()
        assert not table_exists("jobs_jobclientchange")
        assert {"kind", "client_id", "site"}.isdisjoint(column_names("jobs_job"))
    finally:
        migrate_to_latest()
    assert table_exists("jobs_jobclientchange")
