"""Job notes (ADR 017): who may do what, the audit, versions, limits and query counts."""

from datetime import date, timedelta

import pytest
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.jobs.models import (
    AssignmentStatus,
    Job,
    JobAssignment,
    JobNote,
    JobNoteRevision,
    JobNoteRevisionImmutableError,
    NoteAction,
)
from apps.jobs.services import notes as services

pytestmark = pytest.mark.django_db

TEXT = "Gate code changed to 4411.\nCall Lee first."


def url(name, **kwargs):
    return reverse(f"v1:jobs:{name}", kwargs=kwargs)


def api_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def job(make_job):
    return make_job(job_number="J-N1", name="Notes job")


@pytest.fixture
def other_job(make_job):
    return make_job(job_number="J-N2")


@pytest.fixture
def person(make_employee, make_assignment):
    """``person(role, job=…, assigned=True)``: an employee with a login, optionally assigned."""

    def _person(role, job=None, *, assigned=True, name=None):
        employee = make_employee(role=role, **({"name": name} if name else {}))
        if assigned and job is not None:
            make_assignment(employee=employee, job=job)
        return employee.user

    return _person


@pytest.fixture
def lead(person, job):
    """A Crew Leader who leads the job (so they are assigned to it)."""
    user = person(Role.LEADHAND, job, name="Lee Lead")
    Job.objects.filter(pk=job.pk).update(lead_hand=user.employee)
    return user


def note_for(job, author, text="First note"):
    return services.add_note(actor=author, job=job, text=text)


# --- The permission matrix --------------------------------------------------------------------

# (who, assigned?) -> (can_view, can_add_and_edit, can_delete)
MATRIX = [
    ("worker_assigned", True, True, True),
    ("lead_leading", True, True, True),
    ("lead_view_any_not_assigned", False, False, False),
    ("worker_ended_assignment", False, False, False),
    ("worker_other_job", False, False, False),
    ("manager_not_assigned", True, False, True),
    ("manager_assigned", True, True, True),
    ("admin_not_assigned", True, False, True),
    ("admin_assigned", True, True, True),
]


@pytest.fixture
def actors(person, job, other_job, make_assignment, lead):
    ended = person(Role.WORKER, job, name="Ex Worker")
    JobAssignment.objects.filter(employee__user=ended).update(
        status=AssignmentStatus.ENDED, end_date=date.today() - timedelta(days=1)
    )
    return {
        "worker_assigned": person(Role.WORKER, job),
        "lead_leading": lead,
        "lead_view_any_not_assigned": person(Role.LEADHAND, other_job),
        "worker_ended_assignment": ended,
        "worker_other_job": person(Role.WORKER, other_job),
        "manager_not_assigned": person(Role.MANAGER, assigned=False),
        "manager_assigned": person(Role.MANAGER, job),
        "admin_not_assigned": person(Role.ADMIN, assigned=False),
        "admin_assigned": person(Role.ADMIN, job),
    }


@pytest.mark.parametrize(("who", "view", "write", "delete"), MATRIX)
def test_the_permission_matrix(actors, job, who, view, write, delete):
    user = actors[who]
    author = actors["worker_assigned"]
    note = note_for(job, author)
    api = api_for(user)

    listed = api.get(url("notes", pk=job.pk))
    if not view:
        assert listed.status_code == 404
        assert api.post(url("notes", pk=job.pk), {"text": "x"}, format="json").status_code == 404
        edit = api.patch(
            url("note-detail", pk=job.pk, note_id=note.pk),
            {"text": "x", "version": 1},
            format="json",
        )
        assert edit.status_code == 404
        assert api.delete(url("note-detail", pk=job.pk, note_id=note.pk)).status_code == 404
        note.refresh_from_db()
        assert (note.text, note.version, note.deleted_at) == ("First note", 1, None)
        return

    assert listed.status_code == 200
    body = listed.json()
    assert body["can_add"] is write
    (row,) = body["results"]
    assert (row["can_edit"], row["can_delete"]) == (write, delete)

    added = api.post(url("notes", pk=job.pk), {"text": "Mine"}, format="json")
    assert added.status_code == (201 if write else 403)
    if not write:
        assert added.json()["error"]["code"] == "note_not_editable"
    edited = api.patch(
        url("note-detail", pk=job.pk, note_id=note.pk),
        {"text": "Changed", "version": 1},
        format="json",
    )
    assert edited.status_code == (200 if write else 403)
    deleted = api.delete(url("note-detail", pk=job.pk, note_id=note.pk))
    assert deleted.status_code == (204 if delete else 403)


def test_a_job_that_does_not_exist_is_404_for_everyone(actors):
    for who in ("worker_assigned", "manager_not_assigned", "admin_assigned"):
        assert api_for(actors[who]).get(url("notes", pk=999999)).status_code == 404


def test_a_note_of_another_job_is_404_even_with_access(actors, job, other_job, person):
    note = note_for(other_job, person(Role.WORKER, other_job))
    api = api_for(actors["admin_assigned"])
    assert api.delete(url("note-detail", pk=job.pk, note_id=note.pk)).status_code == 404
    assert (
        api.patch(
            url("note-detail", pk=job.pk, note_id=note.pk),
            {"text": "x", "version": 1},
            format="json",
        ).status_code
        == 404
    )


def test_access_ends_the_moment_the_assignment_ends(actors, job):
    worker = actors["worker_assigned"]
    note = note_for(job, worker)
    api = api_for(worker)
    assert api.get(url("notes", pk=job.pk)).status_code == 200

    JobAssignment.objects.filter(employee__user=worker, job=job).update(
        status=AssignmentStatus.ENDED
    )

    assert api.get(url("notes", pk=job.pk)).status_code == 404
    edit = api.patch(
        url("note-detail", pk=job.pk, note_id=note.pk), {"text": "x", "version": 1}, format="json"
    )
    assert edit.status_code == 404
    # An Employee cannot see the job any more either: the same 404.
    assert api.get(url("detail", pk=job.pk)).status_code == 404


def test_a_service_call_refuses_an_assignment_that_ended_after_the_page_loaded(actors, job):
    worker = actors["worker_assigned"]
    note = note_for(job, worker)
    JobAssignment.objects.filter(employee__user=worker).update(status=AssignmentStatus.ENDED)
    with pytest.raises(services.NoteNotFoundError):
        services.edit_note(actor=worker, note=note, text="late", base_version=1)
    with pytest.raises(services.NoteNotFoundError):
        services.delete_note(actor=worker, note=note)
    with pytest.raises(services.NoteNotFoundError):
        services.add_note(actor=worker, job=job, text="late")


def test_a_manager_who_loses_an_assignment_keeps_reading_and_deleting_only(
    person, job, make_assignment
):
    manager = person(Role.MANAGER, job)
    api = api_for(manager)
    assert api.get(url("notes", pk=job.pk)).json()["can_add"] is True
    JobAssignment.objects.filter(employee__user=manager).update(status=AssignmentStatus.ENDED)
    body = api.get(url("notes", pk=job.pk)).json()
    assert body["can_add"] is False


# --- Add, edit, delete -------------------------------------------------------------------------


def test_add_writes_the_note_and_its_first_revision(actors, job):
    worker = actors["worker_assigned"]
    response = api_for(worker).post(url("notes", pk=job.pk), {"text": f"  {TEXT}  "}, format="json")

    assert response.status_code == 201
    body = response.json()
    assert body["text"] == TEXT  # stripped, line break kept
    assert body["version"] == 1
    assert body["author"]["id"] == worker.pk
    assert body["last_edited_at"] is None
    assert (body["can_edit"], body["can_delete"]) == (True, True)
    (revision,) = JobNoteRevision.objects.all()
    assert (revision.action, revision.version, revision.text) == (NoteAction.CREATED, 1, TEXT)
    assert revision.edited_by == worker


def test_edit_bumps_the_version_and_appends_a_revision(actors, job):
    author, editor = actors["worker_assigned"], actors["lead_leading"]
    note = note_for(job, author)

    response = api_for(editor).patch(
        url("note-detail", pk=job.pk, note_id=note.pk),
        {"text": "Better text", "version": 1},
        format="json",
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["text"], body["version"]) == ("Better text", 2)
    assert body["author"]["id"] == author.pk  # the author never changes
    assert body["last_edited_by"]["id"] == editor.pk
    assert body["last_edited_at"] is not None
    revisions = list(JobNoteRevision.objects.order_by("version"))
    assert [(r.version, r.action, r.text, r.edited_by) for r in revisions] == [
        (1, NoteAction.CREATED, "First note", author),
        (2, NoteAction.EDITED, "Better text", editor),
    ]


def test_any_assigned_user_may_edit_any_note_on_the_job(actors, job):
    note = note_for(job, actors["worker_assigned"])
    for who in ("lead_leading", "manager_assigned", "admin_assigned"):
        current = JobNote.objects.get(pk=note.pk)
        response = api_for(actors[who]).patch(
            url("note-detail", pk=job.pk, note_id=note.pk),
            {"text": f"By {who}", "version": current.version},
            format="json",
        )
        assert response.status_code == 200, who


def test_an_unchanged_edit_writes_no_new_version(actors, job):
    note = note_for(job, actors["worker_assigned"])
    response = api_for(actors["worker_assigned"]).patch(
        url("note-detail", pk=job.pk, note_id=note.pk),
        {"text": "First note  ", "version": 1},
        format="json",
    )
    assert response.status_code == 200
    assert response.json()["version"] == 1
    assert JobNoteRevision.objects.count() == 1


def test_delete_is_soft_hides_the_note_and_writes_a_revision(actors, job):
    note = note_for(job, actors["worker_assigned"])
    moderator = actors["manager_not_assigned"]

    response = api_for(moderator).delete(url("note-detail", pk=job.pk, note_id=note.pk))

    assert response.status_code == 204
    note.refresh_from_db()
    assert (note.deleted_by, note.version) == (moderator, 2)
    assert note.deleted_at is not None
    assert api_for(moderator).get(url("notes", pk=job.pk)).json()["results"] == []
    assert api_for(moderator).get(url("detail", pk=job.pk)).json()["notes_count"] == 0
    last = JobNoteRevision.objects.order_by("version").last()
    assert (last.action, last.version, last.text, last.edited_by) == (
        NoteAction.DELETED,
        2,
        "First note",
        moderator,
    )
    assert JobNote.objects.filter(pk=note.pk).exists()  # soft: the row stays


def test_editing_or_deleting_a_deleted_note_is_refused(actors, job):
    worker = actors["worker_assigned"]
    note = note_for(job, worker)
    api = api_for(worker)
    api.delete(url("note-detail", pk=job.pk, note_id=note.pk))

    edit = api.patch(
        url("note-detail", pk=job.pk, note_id=note.pk), {"text": "x", "version": 2}, format="json"
    )
    again = api.delete(url("note-detail", pk=job.pk, note_id=note.pk))

    assert (edit.status_code, edit.json()["error"]["code"]) == (409, "note_deleted")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "note_deleted")
    assert JobNoteRevision.objects.count() == 2


def test_not_editable_comes_before_deleted_for_someone_who_may_not_edit(actors, job):
    note = note_for(job, actors["worker_assigned"])
    api_for(actors["worker_assigned"]).delete(url("note-detail", pk=job.pk, note_id=note.pk))
    response = api_for(actors["manager_not_assigned"]).patch(
        url("note-detail", pk=job.pk, note_id=note.pk), {"text": "x", "version": 2}, format="json"
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "note_not_editable"


# --- Versions -----------------------------------------------------------------------------------


def test_a_stale_edit_is_refused_with_the_current_text_version_and_editor(actors, job):
    first, second = actors["worker_assigned"], actors["lead_leading"]
    note = note_for(job, first)
    api_for(second).patch(
        url("note-detail", pk=job.pk, note_id=note.pk),
        {"text": "Lee's version", "version": 1},
        format="json",
    )

    response = api_for(first).patch(
        url("note-detail", pk=job.pk, note_id=note.pk),
        {"text": "My version", "version": 1},
        format="json",
    )

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "note_edit_conflict"
    details = error["details"]
    assert (details["text"], details["version"]) == ("Lee's version", 2)
    assert details["edited_by"]["id"] == second.pk
    assert details["edited_at"]
    note.refresh_from_db()
    assert (note.text, note.version) == ("Lee's version", 2)  # nothing was overwritten
    assert JobNoteRevision.objects.count() == 2


def test_re_applying_on_the_latest_version_works(actors, job):
    note = note_for(job, actors["worker_assigned"])
    api = api_for(actors["worker_assigned"])
    api_for(actors["lead_leading"]).patch(
        url("note-detail", pk=job.pk, note_id=note.pk), {"text": "L", "version": 1}, format="json"
    )
    response = api.patch(
        url("note-detail", pk=job.pk, note_id=note.pk),
        {"text": "Mine", "version": 2},
        format="json",
    )
    assert (response.status_code, response.json()["version"]) == (200, 3)


def test_a_version_is_required_and_positive(actors, job):
    note = note_for(job, actors["worker_assigned"])
    api = api_for(actors["worker_assigned"])
    for body in ({"text": "x"}, {"text": "x", "version": 0}, {"text": "x", "version": "a"}):
        response = api.patch(url("note-detail", pk=job.pk, note_id=note.pk), body, format="json")
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "validation_error"


# --- Text limits --------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["", "   ", "\n\n\t ", None])
def test_an_empty_or_whitespace_only_note_is_refused(actors, job, text):
    response = api_for(actors["worker_assigned"]).post(
        url("notes", pk=job.pk), {"text": text}, format="json"
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "validation_error"
    assert JobNote.objects.count() == 0


def test_2000_characters_are_accepted_and_2001_refused(actors, job):
    api = api_for(actors["worker_assigned"])
    ok = api.post(url("notes", pk=job.pk), {"text": "a" * 2000}, format="json")
    too_long = api.post(url("notes", pk=job.pk), {"text": "a" * 2001}, format="json")
    assert ok.status_code == 201
    assert too_long.status_code == 400
    assert too_long.json()["error"]["details"]["text"]


def test_the_limit_counts_after_stripping_and_line_breaks_are_kept(actors, job):
    api = api_for(actors["worker_assigned"])
    padded = api.post(url("notes", pk=job.pk), {"text": "  " + "a" * 2000 + "\n\n "}, format="json")
    assert padded.status_code == 201
    multi = api.post(url("notes", pk=job.pk), {"text": "one\n\ntwo\r\nthree"}, format="json")
    assert multi.json()["text"] == "one\n\ntwo\nthree"


def test_the_database_refuses_blank_long_and_half_deleted_notes(actors, job):
    author = actors["worker_assigned"]

    def create(**fields):
        with transaction.atomic():
            return JobNote.objects.create(job=job, author=author, **{"text": "ok", **fields})

    for bad in ({"text": ""}, {"text": "   \n"}, {"text": "a" * 2001}, {"version": 0}):
        with pytest.raises(IntegrityError):
            create(**bad)
    with pytest.raises(IntegrityError):
        create(deleted_by=author)
    assert create(text="a" * 2000).pk


# --- Revisions are immutable --------------------------------------------------------------------


def test_revisions_are_append_only(actors, job):
    note = note_for(job, actors["worker_assigned"])
    revision = JobNoteRevision.objects.get(note=note)

    revision.text = "tampered"
    with pytest.raises(JobNoteRevisionImmutableError):
        revision.save()
    with pytest.raises(JobNoteRevisionImmutableError):
        revision.delete()
    with pytest.raises(JobNoteRevisionImmutableError):
        JobNoteRevision.objects.update(text="x")
    with pytest.raises(JobNoteRevisionImmutableError):
        JobNoteRevision.objects.all().delete()
    with pytest.raises(IntegrityError), transaction.atomic():
        JobNoteRevision.objects.create(
            note=note, action="edited", text="dup", edited_by=revision.edited_by, version=1
        )
    assert JobNoteRevision.objects.get(note=note).text == "First note"


def test_the_admin_models_allow_no_changes(actors, job):
    from django.contrib import admin

    note_admin = admin.site._registry[JobNote]
    revision_admin = admin.site._registry[JobNoteRevision]
    for model_admin in (note_admin, revision_admin):
        assert not model_admin.has_add_permission(None)
        assert not model_admin.has_change_permission(None)
        assert not model_admin.has_delete_permission(None)


# --- Order, names, query counts -------------------------------------------------------------------


def test_the_list_is_newest_first_with_names_and_the_edited_label(actors, job):
    first = note_for(job, actors["worker_assigned"], "Oldest")
    second = note_for(job, actors["lead_leading"], "Middle")
    third = note_for(job, actors["manager_assigned"], "Newest")
    api_for(actors["admin_assigned"]).patch(
        url("note-detail", pk=job.pk, note_id=first.pk),
        {"text": "Oldest, edited", "version": 1},
        format="json",
    )

    rows = api_for(actors["worker_assigned"]).get(url("notes", pk=job.pk)).json()["results"]

    assert [r["id"] for r in rows] == [third.pk, second.pk, first.pk]
    assert rows[1]["author"]["name"] == "Lee Lead"
    assert rows[1]["last_edited_by"] is None
    assert rows[2]["last_edited_by"]["id"] == actors["admin_assigned"].pk
    assert rows[2]["last_edited_at"]


@pytest.mark.parametrize("viewer", ["worker_assigned", "manager_not_assigned"])
def test_the_list_costs_the_same_queries_for_1_and_50_notes(actors, job, viewer):
    api = api_for(actors[viewer])
    author, editor = actors["worker_assigned"], actors["lead_leading"]

    def count_queries():
        with CaptureQueriesContext(connection) as queries:
            response = api.get(url("notes", pk=job.pk), {"page_size": 100})
        assert response.status_code == 200
        return len(queries), len(response.json()["results"])

    note = note_for(job, author)
    services.edit_note(actor=editor, note=note, text="edited", base_version=1)
    one_queries, one_rows = count_queries()
    for i in range(49):
        n = note_for(job, [author, editor][i % 2], f"Note {i}")
        if i % 3 == 0:
            services.edit_note(actor=[editor, author][i % 2], note=n, text="e", base_version=1)
    many_queries, many_rows = count_queries()

    assert (one_rows, many_rows) == (1, 50)
    assert many_queries == one_queries
    assert one_queries <= 8


# --- The job detail ----------------------------------------------------------------------------


def test_the_job_detail_has_notes_count_and_can_view_notes(actors, job):
    note_for(job, actors["worker_assigned"], "One")
    note_for(job, actors["lead_leading"], "Two")
    deleted = note_for(job, actors["lead_leading"], "Gone")
    services.delete_note(actor=actors["lead_leading"], note=deleted)

    for who, expected in (
        ("worker_assigned", (True, 2)),
        ("lead_leading", (True, 2)),
        ("manager_not_assigned", (True, 2)),
        ("admin_not_assigned", (True, 2)),
        ("lead_view_any_not_assigned", (False, 0)),
        ("worker_ended_assignment", (False, 0)),
    ):
        response = api_for(actors[who]).get(url("detail", pk=job.pk))
        if response.status_code == 404:  # an Employee whose assignment ended cannot see the job
            assert expected == (False, 0)
            continue
        body = response.json()
        assert (body["can_view_notes"], body["notes_count"]) == expected, who


def test_the_job_list_has_the_same_fields_without_a_query_per_job(actors, job, make_job):
    for i in range(6):
        extra = make_job(job_number=f"J-X{i}")
        JobAssignment.objects.create(
            job=extra, employee=actors["worker_assigned"].employee, assigned_by=extra.created_by
        )
        note_for(extra, actors["worker_assigned"], f"n{i}")
    api = api_for(actors["worker_assigned"])

    with CaptureQueriesContext(connection) as few:
        api.get(url("list"), {"page_size": 2})
    with CaptureQueriesContext(connection) as many:
        response = api.get(url("list"), {"page_size": 7})

    assert len(many) == len(few)
    assert all(
        "can_view_notes" in row and "notes_count" in row for row in response.json()["results"]
    )
