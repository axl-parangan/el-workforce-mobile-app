import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.company.models import CompanySettings
from apps.jobs.models import Job

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_user():
    return User.objects.create_superuser(email="root@example.com", password="x")


@pytest.fixture
def admin_client(client, admin_user):
    client.force_login(admin_user)
    return client


def test_creating_a_job_with_an_assignment_records_audit_users(
    admin_client, admin_user, make_employee
):
    employee = make_employee()
    prefix = "assignments"

    response = admin_client.post(
        reverse("admin:jobs_job_add"),
        {
            "job_number": "J-900",
            "name": "Warehouse fit-out",
            "status": "active",
            "geofence_radius_meters": "100",
            f"{prefix}-TOTAL_FORMS": "1",
            f"{prefix}-INITIAL_FORMS": "0",
            f"{prefix}-0-employee": str(employee.pk),
            f"{prefix}-0-status": "active",
        },
    )

    assert response.status_code == 302, response.context["adminform"].form.errors
    job = Job.objects.get(job_number="J-900")
    assert job.created_by == admin_user
    assert job.updated_by == admin_user
    assert job.assignments.get().assigned_by == admin_user


def test_admin_can_toggle_worker_note_creation(admin_client, admin_user):
    CompanySettings.load()

    response = admin_client.post(
        reverse("admin:company_companysettings_change", args=[1]),
        {"workers_can_create_notes": "on"},
    )

    assert response.status_code == 302
    settings = CompanySettings.load()
    assert settings.workers_can_create_notes is True
    assert settings.updated_by == admin_user


# --- Client, kind and site (ADR 012, D6) -------------------------------------------------


def _job_change_form(job, **overrides) -> dict:
    data = {
        "job_number": job.job_number,
        "name": job.name,
        "status": job.status,
        "address": job.address,
        "site": job.site,
        "geofence_radius_meters": str(job.geofence_radius_meters),
        "assignments-TOTAL_FORMS": "0",
        "assignments-INITIAL_FORMS": "0",
    }
    data.update(overrides)
    return data


def test_job_client_and_kind_are_read_only_and_site_is_editable(admin_client, make_job):
    from apps.clients.models import Client

    acme = Client.objects.create(name="Acme")
    job = make_job()

    page = admin_client.get(reverse("admin:jobs_job_change", args=[job.pk]))
    assert page.status_code == 200
    form_fields = page.context["adminform"].form.fields
    assert "site" in form_fields
    assert "client" not in form_fields
    assert "kind" not in form_fields

    response = admin_client.post(
        reverse("admin:jobs_job_change", args=[job.pk]),
        _job_change_form(job, site="Tower B", kind="internal", client=str(acme.pk)),
    )

    assert response.status_code == 302, response.context["adminform"].form.errors
    job.refresh_from_db()
    assert job.site == "Tower B"
    assert (job.kind, job.client_id) == ("client", None)


def test_job_client_change_admin_is_read_only(admin_client, make_job):
    from apps.clients.models import Client
    from apps.jobs.models import JobClientChange

    job = make_job()
    row = JobClientChange.objects.create(
        job=job,
        old_kind="client",
        new_kind="client",
        new_client=Client.objects.create(name="Acme"),
        changed_by=job.created_by,
        reason="Contract",
    )

    assert admin_client.get(reverse("admin:jobs_jobclientchange_changelist")).status_code == 200
    assert admin_client.get(reverse("admin:jobs_jobclientchange_add")).status_code == 403
    assert (
        admin_client.get(reverse("admin:jobs_jobclientchange_delete", args=[row.pk])).status_code
        == 403
    )
    detail = admin_client.get(reverse("admin:jobs_jobclientchange_change", args=[row.pk]))
    assert detail.status_code == 200
    assert detail.context["has_change_permission"] is False
