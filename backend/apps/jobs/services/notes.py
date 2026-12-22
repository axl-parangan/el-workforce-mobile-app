"""Add, edit and delete job notes, with an append-only audit (ADR 017).

Every function opens a transaction, locks the note row where there is one, **re-checks who the
caller is against the current assignment inside the transaction**, then writes the note and one
``JobNoteRevision``. Nothing computed earlier for display is trusted.

Order of refusals for an edit or delete: not allowed (403 ``note_not_editable``), then deleted
(409 ``note_deleted``), then, for an edit, a stale version (409 ``note_edit_conflict``).
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from rest_framework import status

from apps.accounts.models import User
from apps.jobs.models import MAX_NOTE_LENGTH, Job, JobNote, JobNoteRevision, NoteAction
from apps.jobs.selectors.notes import NoteAccess, note_access
from common.exceptions import ApplicationError


class NoteValidationError(ApplicationError):
    default_code = "validation_error"


class NoteNotEditableError(ApplicationError):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "note_not_editable"


class NoteDeletedError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "note_deleted"


class NoteEditConflictError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "note_edit_conflict"


class NoteNotFoundError(ApplicationError):
    """The caller has no access to this job's notes at all (rendered as 404 by the API)."""

    status_code = status.HTTP_404_NOT_FOUND
    default_code = "not_found"


def clean_text(text: str | None) -> str:
    """Strip the ends, normalise line breaks to ``\\n``, and check 1 to 2,000 characters."""
    value = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not value:
        raise NoteValidationError(
            "A note cannot be empty.", details={"text": ["A note cannot be empty."]}
        )
    if len(value) > MAX_NOTE_LENGTH:
        raise NoteValidationError(
            f"A note can be at most {MAX_NOTE_LENGTH:,} characters.",
            details={
                "text": [f"At most {MAX_NOTE_LENGTH:,} characters (you have {len(value):,})."]
            },
        )
    return value


def _person(user: User | None) -> dict | None:
    if user is None:
        return None
    employee = getattr(user, "employee", None)
    return {"id": user.pk, "name": user.get_full_name() or (employee.name if employee else "")}


def _revision(note: JobNote, action: str, actor: User, at) -> None:
    JobNoteRevision.objects.create(
        note=note,
        action=action,
        text=note.text,
        edited_by=actor,
        edited_at=at,
        version=note.version,
    )


def _lock_for_change(actor: User, note_id: int) -> tuple[JobNote, NoteAccess]:
    """The note, locked, and the actor's rights on its job right now."""
    note = JobNote.objects.select_for_update().filter(pk=note_id).first()
    if note is None:
        raise NoteNotFoundError("No such note.")
    access = note_access(actor, note.job_id)
    if not access.can_view:
        raise NoteNotFoundError("No such note.")
    return note, access


def add_note(*, actor: User, job: Job, text: str) -> JobNote:
    """Add a note: assigned users only (Managers and Admins only if they are assigned)."""
    text = clean_text(text)
    with transaction.atomic():
        access = note_access(actor, job.pk)
        if not access.can_view:
            raise NoteNotFoundError("No such job.")
        if not access.can_write:
            raise NoteNotEditableError(
                "You can add notes only to jobs you are assigned to.",
            )
        now = timezone.now()
        note = JobNote.objects.create(job=job, author=actor, text=text, created_at=now)
        _revision(note, NoteAction.CREATED, actor, now)
    return note


def edit_note(*, actor: User, note: JobNote, text: str, base_version: int) -> JobNote:
    """Edit a note from the version the caller started from."""
    text = clean_text(text)
    with transaction.atomic():
        locked, access = _lock_for_change(actor, note.pk)
        if not access.can_write:
            raise NoteNotEditableError(
                "You can edit notes only on jobs you are assigned to.",
            )
        if locked.is_deleted:
            raise NoteDeletedError("This note was deleted.")
        if locked.version != base_version:
            raise NoteEditConflictError(
                "Someone else changed this note.",
                details={
                    "text": locked.text,
                    "version": locked.version,
                    "edited_by": _person(locked.last_edited_by or locked.author),
                    "edited_at": (locked.last_edited_at or locked.created_at).isoformat(),
                },
            )
        if text == locked.text:
            return locked  # nothing changed: no new version and no revision
        now = timezone.now()
        locked.text = text
        locked.version += 1
        locked.last_edited_by = actor
        locked.last_edited_at = now
        locked.save(update_fields=["text", "version", "last_edited_by", "last_edited_at"])
        _revision(locked, NoteAction.EDITED, actor, now)
    return locked


def delete_note(*, actor: User, note: JobNote) -> JobNote:
    """Soft-delete a note: assigned users, or Managers and Admins (moderation)."""
    with transaction.atomic():
        locked, access = _lock_for_change(actor, note.pk)
        if not access.can_delete:
            raise NoteNotEditableError("You cannot delete this note.")
        if locked.is_deleted:
            raise NoteDeletedError("This note was already deleted.")
        now = timezone.now()
        locked.deleted_by = actor
        locked.deleted_at = now
        locked.version += 1
        locked.save(update_fields=["deleted_by", "deleted_at", "version"])
        _revision(locked, NoteAction.DELETED, actor, now)
    return locked
