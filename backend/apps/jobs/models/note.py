"""Job notes (ADR 017): separate plain-text entries on a job, with an append-only audit.

A ``JobNote`` is the current state of one note. Every change (creation, edit, deletion) also
appends a ``JobNoteRevision``; revisions are never modified or deleted: ``save()`` on an existing
row, ``delete()``, and the QuerySet's ``update()`` and ``delete()`` all refuse, the Django admin is
read-only, and the foreign keys are ``PROTECT``. Not covered (and never used by application code):
raw SQL, ``_base_manager``, historical models in data migrations and ``TRUNCATE``.

A note is soft-deleted (``deleted_at`` and ``deleted_by`` together) and then hidden. Its
``version`` starts at 1 and goes up by one with every change; an edit must name the version it
started from, so nobody silently overwrites someone else's change.

(``team_notes.JobNote`` is an older, unused model from ADR 009. It has no API and no services.)
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Length
from django.db.models.lookups import LessThanOrEqual
from django.utils import timezone

from .job import Job

MAX_NOTE_LENGTH = 2000


class JobNoteRevisionImmutableError(Exception):
    """Job note revisions are append-only."""


_IMMUTABLE = "Job note revisions are append-only and cannot be modified or deleted."


class JobNote(models.Model):
    job = models.ForeignKey(Job, on_delete=models.PROTECT, related_name="job_notes")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="authored_job_notes"
    )
    text = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)
    last_edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    last_edited_at = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = [models.Index(fields=("job", "-created_at"), name="jobs_jobnote_job_created")]
        constraints = [
            # At least one visible character, and at most MAX_NOTE_LENGTH.
            models.CheckConstraint(
                condition=Q(text__regex=r"\S"), name="jobs_jobnote_text_not_blank"
            ),
            models.CheckConstraint(
                condition=Q(LessThanOrEqual(Length("text"), MAX_NOTE_LENGTH)),
                name="jobs_jobnote_text_max_length",
            ),
            models.CheckConstraint(
                condition=Q(deleted_at__isnull=True, deleted_by__isnull=True)
                | Q(deleted_at__isnull=False, deleted_by__isnull=False),
                name="jobs_jobnote_deleted_by_and_at_together",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1), name="jobs_jobnote_version_positive"
            ),
        ]

    def __str__(self) -> str:
        return f"Note {self.pk} on {self.job} (v{self.version})"

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None


class JobNoteRevisionQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise JobNoteRevisionImmutableError(_IMMUTABLE)

    def delete(self):
        raise JobNoteRevisionImmutableError(_IMMUTABLE)


class NoteAction(models.TextChoices):
    CREATED = "created", "Created"
    EDITED = "edited", "Edited"
    DELETED = "deleted", "Deleted"


class JobNoteRevision(models.Model):
    """One change to a note: the text and version it had afterwards."""

    note = models.ForeignKey(JobNote, on_delete=models.PROTECT, related_name="revisions")
    action = models.CharField(max_length=8, choices=NoteAction.choices)
    text = models.TextField()
    edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    edited_at = models.DateTimeField(default=timezone.now)
    version = models.PositiveIntegerField()

    objects = JobNoteRevisionQuerySet.as_manager()

    class Meta:
        ordering = ("note_id", "version")
        constraints = [
            models.UniqueConstraint(fields=("note", "version"), name="jobs_noterevision_unique"),
            models.CheckConstraint(
                condition=Q(version__gte=1), name="jobs_noterevision_version_positive"
            ),
            models.CheckConstraint(
                condition=Q(action__in=NoteAction.values), name="jobs_noterevision_action_valid"
            ),
        ]

    def __str__(self) -> str:
        return f"Note {self.note_id} v{self.version} ({self.action})"

    def save(self, *args, **kwargs) -> None:
        if self.pk is not None:
            raise JobNoteRevisionImmutableError(_IMMUTABLE)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise JobNoteRevisionImmutableError(_IMMUTABLE)
