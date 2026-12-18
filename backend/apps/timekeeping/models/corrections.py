from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Length, Mod, Trim
from django.db.models.lookups import Exact, GreaterThanOrEqual
from django.utils import timezone

from .choices import MAX_TRAVEL_MINUTES, TRAVEL_STEP_MINUTES
from .workdays import LunchType

#: Minimum length of a correction reason, after trimming (ADR 013).
MIN_CORRECTION_REASON_LENGTH = 10


class CorrectionKind(models.TextChoices):
    CLOCK_IN = "clock_in", "Clock-in time"
    CLOCK_OUT = "clock_out", "Clock-out time"
    CLOSE_OPEN_SESSION = "close_open_session", "Close an open session"
    #: The paid/unpaid lunch of the employee-day (ADR 013, lunch addendum). Attached to one
    #: session of the day; changes pay only, never the session's times.
    LUNCH = "lunch", "Lunch"
    #: The Client Manager the session's time is for (ADR 012, Phase 4 revised). Attached to the
    #: session itself. Pay-neutral: it never holds a payroll day back and is never refused
    #: because of a payroll lock.
    CLIENT_MANAGER = "client_manager", "Client Manager"


class CorrectionStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    WITHDRAWN = "withdrawn", "Withdrawn"


#: Corrections that change a session's times (every kind except ``lunch``).
TIME_KINDS = (
    CorrectionKind.CLOCK_IN,
    CorrectionKind.CLOCK_OUT,
    CorrectionKind.CLOSE_OPEN_SESSION,
)

#: Corrections that can change what a session is paid (everything except ``client_manager``).
PAY_KINDS = (*TIME_KINDS, CorrectionKind.LUNCH)

#: Corrections that set the effective clock-out (and release a clock_out_rejected hold).
CLOCK_OUT_KINDS = (CorrectionKind.CLOCK_OUT, CorrectionKind.CLOSE_OPEN_SESSION)


class AttendanceCorrectionQuerySet(models.QuerySet):
    """Corrections are append-only: bulk updates and deletes are refused."""

    def update(self, **kwargs):
        raise ValueError("Attendance corrections cannot be changed in bulk.")

    def delete(self):
        raise ValueError("Attendance corrections are append-only and cannot be deleted.")


class AttendanceCorrection(models.Model):
    """A request to change a work session's clock-in or clock-out time (ADR 013).

    Punches and batches are never modified (ADR 003): an **approved** correction
    overrides the punch time when effective session times are read
    (``selectors.attendance.with_session_times``). A row moves out of ``pending``
    once (approved, rejected or withdrawn) and is immutable afterwards.
    """

    session = models.ForeignKey(
        "timekeeping.WorkSession", on_delete=models.PROTECT, related_name="corrections"
    )
    kind = models.CharField(max_length=24, choices=CorrectionKind.choices)
    # The effective time being replaced, as it was when the request was made.
    # Null only for close_open_session (there was no clock-out).
    # For ``lunch``: a snapshot of the carrying session's effective clock-out, used only to say
    # how late the request came (A2).
    original_time = models.DateTimeField(null=True, blank=True)
    # Null exactly for ``lunch`` (see ``timekeeping_correction_lunch_fields_match_kind``).
    requested_time = models.DateTimeField(null=True, blank=True)
    # ``lunch`` only: the lunch asked for, and the effective one when it was asked
    # (null = the day had no choice).
    # Null (not "") means "not a lunch correction" / "the day had no choice": the checks rely on it.
    # ``client_manager`` only: the manager asked for, and the effective one when it was asked
    # (null = none was chosen). ``requested_time`` is null for this kind; ``original_time`` is
    # the session's clock-in (how late the request came).
    requested_client_manager = models.ForeignKey(
        "clients.ClientManager",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    original_client_manager = models.ForeignKey(
        "clients.ClientManager",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    requested_lunch = models.CharField(  # noqa: DJ001
        max_length=8, choices=LunchType.choices, null=True, blank=True
    )
    original_lunch = models.CharField(  # noqa: DJ001
        max_length=8, choices=LunchType.choices, null=True, blank=True
    )
    reason = models.TextField()
    # clock_out and close_open_session only: travel to the site, as at a clock-out (0-480
    # in steps of 5; null = not given). An approved correction's travel overrides the
    # clock-out punch's answer; a session closed by correction has no punch, so this
    # supplies its travel.
    travel_minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="attendance_corrections_requested",
    )
    status = models.CharField(
        max_length=16, choices=CorrectionStatus.choices, default=CorrectionStatus.PENDING
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="attendance_corrections_decided",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    objects = AttendanceCorrectionQuerySet.as_manager()

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = [models.Index(fields=("session", "status"))]
        constraints = [
            models.CheckConstraint(
                condition=Q(kind__in=CorrectionKind.values),
                name="timekeeping_correction_kind_valid",
            ),
            models.CheckConstraint(
                condition=Q(status__in=CorrectionStatus.values),
                name="timekeeping_correction_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(
                    GreaterThanOrEqual(Length(Trim("reason")), MIN_CORRECTION_REASON_LENGTH)
                ),
                name="timekeeping_correction_reason_min_length",
            ),
            models.CheckConstraint(
                condition=Q(kind=CorrectionKind.CLOSE_OPEN_SESSION, original_time__isnull=True)
                | (~Q(kind=CorrectionKind.CLOSE_OPEN_SESSION) & Q(original_time__isnull=False)),
                name="timekeeping_correction_original_matches_kind",
            ),
            models.CheckConstraint(
                condition=Q(travel_minutes__isnull=True)
                | Q(kind__in=[CorrectionKind.CLOCK_OUT, CorrectionKind.CLOSE_OPEN_SESSION]),
                name="timekeeping_correction_travel_only_on_clock_out_kinds",
            ),
            models.CheckConstraint(
                condition=Q(travel_minutes__isnull=True)
                | Q(
                    Q(travel_minutes__lte=MAX_TRAVEL_MINUTES),
                    Exact(Mod("travel_minutes", TRAVEL_STEP_MINUTES), 0),
                ),
                name="timekeeping_correction_travel_in_range_and_steps",
            ),
            models.CheckConstraint(
                condition=Q(
                    kind=CorrectionKind.LUNCH,
                    requested_lunch__isnull=False,
                    requested_time__isnull=True,
                    requested_client_manager__isnull=True,
                    original_client_manager__isnull=True,
                )
                | Q(
                    kind=CorrectionKind.CLIENT_MANAGER,
                    requested_client_manager__isnull=False,
                    requested_time__isnull=True,
                    requested_lunch__isnull=True,
                    original_lunch__isnull=True,
                )
                | (
                    ~Q(kind__in=[CorrectionKind.LUNCH, CorrectionKind.CLIENT_MANAGER])
                    & Q(
                        requested_time__isnull=False,
                        requested_lunch__isnull=True,
                        original_lunch__isnull=True,
                        requested_client_manager__isnull=True,
                        original_client_manager__isnull=True,
                    )
                ),
                name="timekeeping_correction_kind_fields_match",
            ),
            models.CheckConstraint(
                condition=(
                    Q(requested_lunch__isnull=True) | Q(requested_lunch__in=LunchType.values)
                )
                & (Q(original_lunch__isnull=True) | Q(original_lunch__in=LunchType.values)),
                name="timekeeping_correction_lunch_values_valid",
            ),
            # Two pending indexes: a billing-only Client Manager correction must never block
            # (or be blocked by) a correction that changes pay.
            models.UniqueConstraint(
                fields=("session",),
                condition=Q(status=CorrectionStatus.PENDING)
                & ~Q(kind=CorrectionKind.CLIENT_MANAGER),
                name="timekeeping_correction_one_pending_per_session",
            ),
            models.UniqueConstraint(
                fields=("session",),
                condition=Q(status=CorrectionStatus.PENDING, kind=CorrectionKind.CLIENT_MANAGER),
                name="timekeeping_correction_one_pending_client_manager_per_session",
            ),
            models.CheckConstraint(
                condition=Q(
                    status=CorrectionStatus.PENDING,
                    decided_by__isnull=True,
                    decided_at__isnull=True,
                )
                | Q(
                    status__in=(CorrectionStatus.APPROVED, CorrectionStatus.REJECTED),
                    decided_by__isnull=False,
                    decided_at__isnull=False,
                )
                | Q(
                    status=CorrectionStatus.WITHDRAWN,
                    decided_by__isnull=True,
                    decided_at__isnull=False,
                ),
                name="timekeeping_correction_decision_fields",
            ),
            models.CheckConstraint(
                condition=~Q(status=CorrectionStatus.REJECTED) | ~Q(decision_note__regex=r"^\s*$"),
                name="timekeeping_correction_reject_needs_note",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} ({self.get_status_display()}), session {self.session_id}"

    def save(self, *args, **kwargs) -> None:
        if self.pk is not None:
            stored = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if stored is not None and stored != CorrectionStatus.PENDING:
                raise ValueError("A decided attendance correction cannot be changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Attendance corrections are append-only and cannot be deleted.")
