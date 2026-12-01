"""Job client, kind and site (ADR 012 Phase 2a): database rules and the append-only audit.

Constraint cases use raw SQL so PostgreSQL itself is tested, not only Django.
"""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError

from apps.clients.models import Client
from apps.jobs.models import Job, JobClientChange, JobClientChangeImmutableError, JobKind

pytestmark = pytest.mark.django_db


@pytest.fixture
def client_a():
    return Client.objects.create(name="Client A")


@pytest.fixture
def client_b():
    return Client.objects.create(name="Client B")


def violated(sql: str, params: list) -> str | None:
    """Run one raw statement; the violated constraint's name, or None when accepted."""
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql, params)
    except IntegrityError as exc:
        return exc.__cause__.diag.constraint_name
    return None


# --- Job ----------------------------------------------------------------------------------


def test_new_jobs_default_to_client_pending_with_no_site(make_job):
    job = make_job()
    assert (job.kind, job.client, job.site) == (JobKind.CLIENT, None, "")


def set_job(job, *, kind, client_id):
    return violated(
        "UPDATE jobs_job SET kind = %s, client_id = %s WHERE id = %s", [kind, client_id, job.pk]
    )


def test_database_rules_for_kind_and_client(make_job, client_a):
    job = make_job()
    assert set_job(job, kind="client", client_id=None) is None  # client-pending (K2)
    assert set_job(job, kind="client", client_id=client_a.pk) is None
    assert set_job(job, kind="internal", client_id=None) is None
    assert set_job(job, kind="internal", client_id=client_a.pk) == "jobs_job_internal_has_no_client"
    assert set_job(job, kind="other", client_id=None) == "jobs_job_kind_valid"


def test_model_validation_refuses_an_internal_job_with_a_client(make_job, client_a):
    job = make_job()
    job.kind, job.client = JobKind.INTERNAL, client_a
    with pytest.raises(ValidationError) as excinfo:
        job.full_clean()
    assert "client" in excinfo.value.error_dict


def test_site_is_free_text_up_to_200_characters(make_job):
    job = make_job(site="Tower B, level 3")
    job.full_clean()
    job.site = "x" * 201
    with pytest.raises(ValidationError):
        job.full_clean()


def test_a_client_used_by_a_job_cannot_be_deleted(make_job, client_a):
    make_job(client=client_a)
    with pytest.raises(ProtectedError):
        client_a.delete()


# --- JobClientChange: constraints ----------------------------------------------------------

INSERT_CHANGE = (
    "INSERT INTO jobs_jobclientchange"
    " (job_id, old_kind, new_kind, old_client_id, new_client_id, changed_by_id, changed_at)"
    " VALUES (%s, %s, %s, %s, %s, %s, now())"
)


def insert_change(job, old_kind, new_kind, old_client, new_client) -> str | None:
    return violated(
        INSERT_CHANGE,
        [
            job.pk,
            old_kind,
            new_kind,
            old_client and old_client.pk,
            new_client and new_client.pk,
            job.created_by_id,
        ],
    )


# (case, old_kind, new_kind, old_client, new_client, accepted) - "A"/"B" are client fixtures.
CHANGE_CASES = [
    ("NULL -> NULL, same kind", "client", "client", None, None, False),
    ("A -> A, same kind", "client", "client", "A", "A", False),
    ("NULL -> A", "client", "client", None, "A", True),
    ("A -> NULL", "client", "client", "A", None, True),
    ("A -> B", "client", "client", "A", "B", True),
    ("client -> internal, NULL -> NULL", "client", "internal", None, None, True),
    ("internal -> client, NULL -> A", "internal", "client", None, "A", True),
    ("client -> internal, A -> NULL", "client", "internal", "A", None, True),
]


@pytest.mark.parametrize(
    ("case", "old_kind", "new_kind", "old", "new", "accepted"),
    CHANGE_CASES,
    ids=[c[0] for c in CHANGE_CASES],
)
def test_a_change_row_must_record_a_change(
    make_job, client_a, client_b, case, old_kind, new_kind, old, new, accepted
):
    clients = {"A": client_a, "B": client_b, None: None}
    job = make_job()
    result = insert_change(job, old_kind, new_kind, clients[old], clients[new])
    assert result == (None if accepted else "jobs_clientchange_is_a_change")

    # Django's own validation agrees with the database.
    row = JobClientChange(
        job=job,
        old_kind=old_kind,
        new_kind=new_kind,
        old_client=clients[old],
        new_client=clients[new],
        changed_by=job.created_by,
    )
    if accepted:
        row.validate_constraints()
    else:
        with pytest.raises(ValidationError) as excinfo:
            row.validate_constraints()
        assert [e.code for e in excinfo.value.error_dict["__all__"]] == ["no_change"]


@pytest.mark.parametrize(
    ("old_kind", "new_kind", "old", "new", "constraint"),
    [
        ("internal", "client", "A", "B", "jobs_clientchange_old_internal_no_client"),
        ("client", "internal", "A", "B", "jobs_clientchange_new_internal_no_client"),
        ("client", "other", None, None, "jobs_clientchange_kinds_valid"),
        ("other", "client", None, "A", "jobs_clientchange_kinds_valid"),
    ],
)
def test_change_rows_respect_kind_rules(
    make_job, client_a, client_b, old_kind, new_kind, old, new, constraint
):
    clients = {"A": client_a, "B": client_b, None: None}
    result = insert_change(make_job(), old_kind, new_kind, clients[old], clients[new])
    assert result == constraint


# --- JobClientChange: append-only ----------------------------------------------------------


@pytest.fixture
def change(make_job, client_a):
    job = make_job()
    return JobClientChange.objects.create(
        job=job,
        old_kind=JobKind.CLIENT,
        new_kind=JobKind.CLIENT,
        old_client=None,
        new_client=client_a,
        changed_by=job.created_by,
        reason="Contract signed",
    )


def test_reason_defaults_to_blank(make_job, client_a):
    job = make_job()
    row = JobClientChange.objects.create(
        job=job,
        old_kind="client",
        new_kind="client",
        new_client=client_a,
        changed_by=job.created_by,
    )
    assert row.reason == ""


def test_existing_rows_cannot_be_saved_again(change):
    change.reason = "Edited"
    with pytest.raises(JobClientChangeImmutableError):
        change.save()
    change.refresh_from_db()
    assert change.reason == "Contract signed"


def test_rows_cannot_be_deleted(change):
    with pytest.raises(JobClientChangeImmutableError):
        change.delete()
    with pytest.raises(JobClientChangeImmutableError):
        JobClientChange.objects.all().delete()
    with pytest.raises(JobClientChangeImmutableError):
        change.job.client_changes.all().delete()
    assert JobClientChange.objects.count() == 1


def test_rows_cannot_be_bulk_updated(change):
    with pytest.raises(JobClientChangeImmutableError):
        JobClientChange.objects.update(reason="Edited")
    with pytest.raises(JobClientChangeImmutableError):
        change.job.client_changes.update(reason="Edited")
    change.refresh_from_db()
    assert change.reason == "Contract signed"


def test_referenced_jobs_and_clients_are_protected(change, client_a):
    with pytest.raises(ProtectedError):
        Job.objects.get(pk=change.job_id).delete()
    with pytest.raises(ProtectedError):
        client_a.delete()
