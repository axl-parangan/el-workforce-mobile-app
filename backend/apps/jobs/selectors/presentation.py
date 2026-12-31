"""Read-side presentation of jobs and assignments (ADR 012, decision C2).

Shared by the jobs API and the cross-domain workflows API (``apps/workflows``),
so neither has to import the other's ``api`` package (ADR 001, rule 4). Output
formatting only: no request handling, validation or business rules.

Clients appear only as ``{id, name, uses_client_managers}``, and a job's **active** Client
Managers as ``client_managers: [{id, name}]`` beside it (K7, Phase 4): names only, so a crew
member can choose one at clock-in, also offline. Emails and phones are never part of job or
assignment data; they come only from the ``clients/`` endpoints (``clients.manage``).
"""

from __future__ import annotations

from rest_framework import serializers

from apps.clients.models import Client
from apps.jobs.models import Job, JobAssignment, JobClientChange, JobKind, JobNote


def _decimal(value) -> str | None:
    return None if value is None else str(value)


def _datetime(value) -> str | None:
    return None if value is None else serializers.DateTimeField().to_representation(value)


def _date(value) -> str | None:
    return None if value is None else value.isoformat()


def _person(user) -> dict | None:
    """A user shown by name only; emails are not exposed in job data."""
    if user is None:
        return None
    employee = getattr(user, "employee", None)
    name = user.get_full_name() or (employee.name if employee else "")
    return {"id": user.pk, "name": name}


def client_summary(client: Client | None) -> dict | None:
    """The only client shape in job and assignment data."""
    if client is None:
        return None
    return {
        "id": client.pk,
        "name": client.name,
        "uses_client_managers": client.uses_client_managers,
    }


def client_managers_data(client: Client | None) -> list[dict]:
    """A job's active Client Managers as ``{id, name}``, for jobs of a client that uses them.

    Reads ``client.active_client_managers`` when the queryset prefetched it
    (``selectors.jobs.with_client_managers``), so a page costs no extra query per row."""
    if client is None or not client.uses_client_managers:
        return []
    managers = getattr(client, "active_client_managers", None)
    if managers is None:
        managers = client.client_managers.filter(is_active=True).order_by("name")
    return [{"id": manager.pk, "name": manager.name} for manager in managers]


def _client_identity(client: Client | None) -> dict | None:
    """A client in history: its id and **current** name, nothing else (D2).

    ``uses_client_managers`` is deliberately absent: it is a current setting, not
    something that was true when the change was made. The audit row stores only
    the client's id, so the name is that record's current one.
    """
    return None if client is None else {"id": client.pk, "name": client.name}


def client_change_data(change: JobClientChange) -> dict:
    """One audit row, exactly as recorded. No Client Manager data, no pay data."""
    return {
        "id": change.pk,
        "old_kind": change.old_kind,
        "new_kind": change.new_kind,
        "old_client": _client_identity(change.old_client),
        "new_client": _client_identity(change.new_client),
        "changed_by": _person(change.changed_by),
        "changed_at": _datetime(change.changed_at),
        "reason": change.reason,
    }


def job_data(job: Job, viewer: dict) -> dict:
    configured = job.latitude is not None and job.longitude is not None
    return {
        "id": job.pk,
        "job_number": job.job_number,
        "name": job.name,
        "address": job.address,
        "status": job.status,
        "start_date": _date(job.start_date),
        "end_date": _date(job.end_date),
        "geofence": {
            "configured": configured,
            "latitude": _decimal(job.latitude),
            "longitude": _decimal(job.longitude),
            "radius_meters": job.geofence_radius_meters,
        },
        "lead_hand": None
        if job.lead_hand_id is None
        else {"employee_id": job.lead_hand_id, "name": job.lead_hand.name},
        "viewer": {
            "manages_job": job.pk in viewer["managed_job_ids"],
            "is_lead_hand": job.lead_hand_id is not None
            and job.lead_hand_id == viewer["my_employee_id"],
            "my_assignment_id": viewer["my_assignment_ids"].get(job.pk),
        },
        "kind": job.kind,
        "client": client_summary(job.client),
        "client_managers": client_managers_data(job.client),
        # A client job without a client yet (a legitimate state, ADR 012 K2).
        "client_pending": job.kind == JobKind.CLIENT and job.client_id is None,
        "site": job.site,
        # D7/R2: always present. A boolean only for viewers who may change the
        # client (true when the job has any work session, so a reason is needed);
        # null for everyone else. Decided by the server only.
        "client_change_requires_reason": (
            job.pk in viewer["jobs_with_sessions"]
            if job.pk in viewer["client_changeable_job_ids"]
            else None
        ),
        # Job notes (ADR 017): whether the viewer may open them, and how many there are. The count
        # is 0 when they may not, so it reveals nothing.
        "can_view_notes": job.pk in viewer["notes_job_ids"],
        "notes_count": viewer["notes_counts"].get(job.pk, 0)
        if job.pk in viewer["notes_job_ids"]
        else 0,
        "created_by": _person(job.created_by),
        "updated_by": _person(job.updated_by),
        "created_at": _datetime(job.created_at),
        "updated_at": _datetime(job.updated_at),
    }


def note_data(note: JobNote, access) -> dict:
    """One note as the notes API shows it. ``can_edit`` and ``can_delete`` are the caller's."""
    edited = note.last_edited_at is not None
    return {
        "id": note.pk,
        "text": note.text,
        "author": _person(note.author),
        "created_at": _datetime(note.created_at),
        "last_edited_by": _person(note.last_edited_by) if edited else None,
        "last_edited_at": _datetime(note.last_edited_at),
        "version": note.version,
        "can_edit": access.can_write,
        "can_delete": access.can_delete,
    }


def assignment_data(assignment: JobAssignment) -> dict:
    employee, job = assignment.employee, assignment.job
    return {
        "id": assignment.pk,
        "job": {
            "id": job.pk,
            "job_number": job.job_number,
            "name": job.name,
            "client": client_summary(job.client),
            # K7 (Phase 4): the active Client Managers, names only.
            "client_managers": client_managers_data(job.client),
        },
        "employee": {
            "id": employee.pk,
            "name": employee.name,
            "employee_number": employee.employee_number,
            "has_account": employee.user_id is not None,
        },
        "status": assignment.status,
        "start_date": _date(assignment.start_date),
        "end_date": _date(assignment.end_date),
        "is_lead_hand": job.lead_hand_id == employee.pk,
        "assigned_at": _datetime(assignment.assigned_at),
        "assigned_by": _person(assignment.assigned_by),
        "updated_at": _datetime(assignment.updated_at),
    }
