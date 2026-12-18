"""Invoicing models (ADR 015). Hours only: no rates, amounts or tax anywhere.

An invoice is one (client, Client Manager, pay period) built from the current job sign-offs
(ADR 014). Seconds are the unit of record on lines and totals; hours are display only. A draft is
free to change; an issued invoice changes once, ``issued -> credited``, and nothing else is ever
edited or deleted (the model and the QuerySets refuse it, as for ``PayrollLine``).
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class InvoiceKind(models.TextChoices):
    INVOICE = "invoice", "Invoice"
    CREDIT_NOTE = "credit_note", "Credit note"


class InvoiceStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    ISSUED = "issued", "Issued"
    CREDITED = "credited", "Credited"


class InvoiceLockedError(ValueError):
    """An issued, credited or credit-note invoice, or one of its lines, was about to change."""


def _status_of(invoice_id: int | None) -> str | None:
    if invoice_id is None:
        return None
    return Invoice.objects.filter(pk=invoice_id).values_list("status", flat=True).first()


class InvoiceQuerySet(models.QuerySet):
    """Bulk changes may only touch drafts."""

    def update(self, **kwargs):
        if self.exclude(status=InvoiceStatus.DRAFT).exists():
            raise InvoiceLockedError("Only draft invoices can be changed in bulk.")
        return super().update(**kwargs)

    def delete(self):
        if self.exclude(status=InvoiceStatus.DRAFT).exists():
            raise InvoiceLockedError("Only draft invoices can be deleted.")
        return super().delete()


class Invoice(models.Model):
    """An invoice or a credit note for (client, Client Manager, pay period)."""

    kind = models.CharField(max_length=12, choices=InvoiceKind.choices, default=InvoiceKind.INVOICE)
    status = models.CharField(
        max_length=8, choices=InvoiceStatus.choices, default=InvoiceStatus.DRAFT
    )
    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="invoices")
    # Null: a client that does not use Client Managers.
    client_manager = models.ForeignKey(
        "clients.ClientManager",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="invoices",
    )
    period_start = models.DateField()
    period_end = models.DateField()
    # Names at the time of the last build, so an issued document never changes with a rename.
    client_name = models.CharField(max_length=200, blank=True, default="")
    client_manager_name = models.CharField(max_length=200, blank=True, default="")
    # The approved or paid run an issued invoice was issued against.
    payroll_run = models.ForeignKey(
        "payroll.PayrollRun",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="invoices",
    )
    # Seconds: session_count, elapsed, lunch, travel, payable (and per job). No money.
    totals = models.JSONField(default=dict)
    # Null until issued; unique. "INV-2026-0001" or "CRN-2026-0001".
    number = models.CharField(max_length=20, null=True, blank=True, unique=True)
    # A credit note points at the invoice it cancels (one note per invoice).
    credits = models.OneToOneField(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="credit_note",
    )
    credit_reason = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="invoices_created"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="invoices_issued",
    )
    issued_at = models.DateTimeField(null=True, blank=True)

    objects = InvoiceQuerySet.as_manager()

    class Meta:
        ordering = ("-period_start", "client__name", "id")
        constraints = [
            # I1 and "one open draft": at most one draft or issued original per key; a credited
            # invoice leaves the index, so a new one can follow it. Nulls are equal.
            models.UniqueConstraint(
                fields=("client", "client_manager", "period_start"),
                condition=Q(kind="invoice", status__in=("draft", "issued")),
                nulls_distinct=False,
                name="billing_invoice_one_open_per_client_manager_period",
            ),
            models.CheckConstraint(
                condition=Q(kind__in=InvoiceKind.values), name="billing_invoice_kind_valid"
            ),
            models.CheckConstraint(
                condition=Q(status__in=InvoiceStatus.values), name="billing_invoice_status_valid"
            ),
            models.CheckConstraint(
                condition=Q(period_end__gte=F("period_start")),
                name="billing_invoice_period_ordered",
            ),
            # An invoice credits nothing; a credit note credits an invoice and is never itself
            # credited. (That the target is an invoice is checked by the service.)
            models.CheckConstraint(
                condition=Q(kind="invoice", credits__isnull=True)
                | Q(kind="credit_note", credits__isnull=False, status__in=("draft", "issued")),
                name="billing_invoice_credit_note_shape",
            ),
            # Number, issue time and issuer are set exactly when the document isn't a draft.
            models.CheckConstraint(
                condition=Q(
                    status="draft",
                    number__isnull=True,
                    issued_at__isnull=True,
                    issued_by__isnull=True,
                )
                | (
                    ~Q(status="draft")
                    & Q(number__isnull=False, issued_at__isnull=False, issued_by__isnull=False)
                    & ~Q(number="")
                ),
                name="billing_invoice_number_and_issue_set_when_not_draft",
            ),
            # An issued or credited invoice names the run it was issued against; a draft none.
            models.CheckConstraint(
                condition=Q(kind="credit_note")
                | Q(status="draft", payroll_run__isnull=True)
                | (~Q(status="draft") & Q(payroll_run__isnull=False)),
                name="billing_invoice_run_set_when_issued",
            ),
        ]
        indexes = [models.Index(fields=("period_start", "client"))]

    # Everything except the status is frozen once a document is issued.
    _FROZEN_FIELDS = (
        "kind",
        "client_id",
        "client_manager_id",
        "period_start",
        "period_end",
        "client_name",
        "client_manager_name",
        "payroll_run_id",
        "totals",
        "number",
        "credits_id",
        "credit_reason",
        "created_by_id",
        "issued_by_id",
        "issued_at",
    )

    def __str__(self) -> str:
        return self.number or f"Draft {self.client_id}/{self.client_manager_id} {self.period_start}"

    def save(self, *args, **kwargs) -> None:
        if self.pk is not None:
            stored = (
                type(self)
                .objects.filter(pk=self.pk)
                .values("status", "kind", *self._FROZEN_FIELDS)
                .first()
            )
            if stored is not None and stored["status"] != InvoiceStatus.DRAFT:
                crediting = (
                    stored["status"] == InvoiceStatus.ISSUED
                    and stored["kind"] == InvoiceKind.INVOICE
                    and self.status == InvoiceStatus.CREDITED
                    and all(getattr(self, f) == stored[f] for f in self._FROZEN_FIELDS)
                )
                if not crediting:
                    raise InvoiceLockedError(
                        f"Invoice {self.pk} is {stored['status']}; an issued invoice changes "
                        "only by being credited."
                    )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if _status_of(self.pk) != InvoiceStatus.DRAFT:
            raise InvoiceLockedError("Only a draft invoice can be deleted.")
        return super().delete(*args, **kwargs)


class _DraftOnlyQuerySet(models.QuerySet):
    """Rows of an invoice that isn't a draft are never changed, deleted or added in bulk."""

    def _refuse_locked(self, action: str) -> None:
        if self.exclude(invoice__status=InvoiceStatus.DRAFT).exists():
            raise InvoiceLockedError(f"Lines of an issued invoice cannot be {action}.")

    def update(self, **kwargs):
        self._refuse_locked("changed")
        return super().update(**kwargs)

    def delete(self):
        self._refuse_locked("deleted")
        return super().delete()

    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        for invoice_id in {obj.invoice_id for obj in objs}:  # one lookup per invoice
            if _status_of(invoice_id) != InvoiceStatus.DRAFT:
                raise InvoiceLockedError(
                    "Only the rows of a draft invoice can be added or changed."
                )
        return super().bulk_create(objs, *args, **kwargs)


class _ClaimQuerySet(models.QuerySet):
    def release_credited(self, invoice: Invoice) -> int:
        """Delete the claims of a **credited** invoice: the one sanctioned removal (``credit``)."""
        if _status_of(invoice.pk) != InvoiceStatus.CREDITED:
            raise InvoiceLockedError("Claims are released only for a credited invoice.")
        deleted, _ = models.QuerySet.delete(self.filter(invoice=invoice))
        return deleted

    def update(self, **kwargs):
        raise InvoiceLockedError("Session claims cannot be changed.")

    def delete(self):
        raise InvoiceLockedError("A session claim is released only by crediting its invoice.")

    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        for invoice_id in {obj.invoice_id for obj in objs}:  # one lookup per invoice
            if _status_of(invoice_id) != InvoiceStatus.DRAFT:
                raise InvoiceLockedError(
                    "A session is claimed only while its invoice is being issued."
                )
        return super().bulk_create(objs, *args, **kwargs)


class _DraftOnlyModel(models.Model):
    class Meta:
        abstract = True

    def save(self, *args, **kwargs) -> None:
        self._require_draft_parent()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._require_draft_parent()
        return super().delete(*args, **kwargs)

    def _require_draft_parent(self) -> None:
        if _status_of(self.invoice_id) != InvoiceStatus.DRAFT:
            raise InvoiceLockedError("Only the rows of a draft invoice can be added or changed.")


class InvoiceSource(_DraftOnlyModel):
    """A job sign-off an invoice was built from (ADR 015, I2)."""

    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="sources")
    signoff = models.ForeignKey(
        "payroll.JobPeriodSignOff", on_delete=models.PROTECT, related_name="invoice_sources"
    )
    job = models.ForeignKey("jobs.Job", on_delete=models.PROTECT, related_name="invoice_sources")

    objects = _DraftOnlyQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("invoice", "signoff"), name="billing_source_one_per_invoice_and_signoff"
            )
        ]

    def __str__(self) -> str:
        return f"Invoice {self.invoice_id} from sign-off {self.signoff_id}"


class InvoiceLine(_DraftOnlyModel):
    """One session of an invoice: a copy of its sign-off snapshot plus display fields.

    Seconds are negative on a credit note's lines (all of them, or none): the identity
    ``payable = elapsed - lunch + travel`` holds either way, and so does "lunch within elapsed".
    """

    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="lines")
    session = models.ForeignKey(
        "timekeeping.WorkSession", on_delete=models.PROTECT, related_name="invoice_lines"
    )
    job = models.ForeignKey("jobs.Job", on_delete=models.PROTECT, related_name="invoice_lines")
    signoff = models.ForeignKey(
        "payroll.JobPeriodSignOff", on_delete=models.PROTECT, related_name="invoice_lines"
    )
    work_date = models.DateField()
    job_number = models.CharField(max_length=50)
    employee_name = models.CharField(max_length=200)
    start = models.DateTimeField(null=True, blank=True)
    finish = models.DateTimeField(null=True, blank=True)
    elapsed_seconds = models.IntegerField()
    lunch_deduction_seconds = models.IntegerField()
    travel_seconds = models.IntegerField()
    payable_seconds = models.IntegerField()
    # The TIME LOG's "Corrected" flag (an approved correction changed the session's pay) when the
    # line was built. Informational: it is not part of a draft's staleness.
    corrected = models.BooleanField(default=False)

    objects = _DraftOnlyQuerySet.as_manager()

    class Meta:
        ordering = ("job_number", "work_date", "employee_name", "start", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("invoice", "session"), name="billing_line_one_per_invoice_and_session"
            ),
            models.CheckConstraint(
                condition=Q(
                    payable_seconds=F("elapsed_seconds")
                    - F("lunch_deduction_seconds")
                    + F("travel_seconds")
                ),
                name="billing_line_payable_is_elapsed_minus_lunch_plus_travel",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        elapsed_seconds__gte=0,
                        lunch_deduction_seconds__gte=0,
                        travel_seconds__gte=0,
                        lunch_deduction_seconds__lte=F("elapsed_seconds"),
                    )
                    | Q(
                        elapsed_seconds__lte=0,
                        lunch_deduction_seconds__lte=0,
                        travel_seconds__lte=0,
                        lunch_deduction_seconds__gte=F("elapsed_seconds"),
                    )
                ),
                name="billing_line_seconds_all_positive_or_all_negative",
            ),
        ]
        indexes = [models.Index(fields=("session",))]

    def __str__(self) -> str:
        return f"{self.job_number} {self.work_date} {self.employee_name}"


class InvoiceSessionClaim(models.Model):
    """A session billed on an issued invoice that isn't credited (ADR 015, I6).

    One row per session, unique: the constraint-backed "billed once" rule. Rows are inserted by
    ``issue`` (while the invoice is still the draft being issued) and removed only by ``credit``
    (CP-11e). They are never updated; the model and QuerySet refuse everything else. It is also what
    ``session_locks`` reads to refuse a Client Manager change of an invoiced session.
    """

    session = models.OneToOneField(
        "timekeeping.WorkSession", on_delete=models.PROTECT, related_name="invoice_claim"
    )
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="claims")

    objects = _ClaimQuerySet.as_manager()

    def __str__(self) -> str:
        return f"Session {self.session_id} on invoice {self.invoice_id}"

    def save(self, *args, **kwargs) -> None:
        if self.pk is not None:
            raise InvoiceLockedError("A session claim cannot be changed.")
        if _status_of(self.invoice_id) != InvoiceStatus.DRAFT:
            raise InvoiceLockedError("A session is claimed only while its invoice is being issued.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise InvoiceLockedError("A session claim is released only by crediting its invoice.")


class DocumentSequence(models.Model):
    """The gapless counter of one document series and year (ADR 015, I9).

    A number is taken inside the issue or credit transaction under ``SELECT ... FOR UPDATE``, so a
    rolled-back issue consumes none. The counter never goes down and a row is never deleted.
    """

    series = models.CharField(max_length=3)
    year = models.PositiveSmallIntegerField()
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("series", "year"), name="billing_sequence_unique"),
            models.CheckConstraint(
                condition=Q(series__in=("INV", "CRN")), name="billing_sequence_series_valid"
            ),
            models.CheckConstraint(
                condition=Q(year__gte=2000), name="billing_sequence_year_plausible"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.series}-{self.year}: {self.last_number}"

    def save(self, *args, **kwargs) -> None:
        if self.pk is not None:
            stored = type(self).objects.filter(pk=self.pk).values_list("last_number", flat=True)
            stored = stored.first()
            if stored is not None and self.last_number < stored:
                raise InvoiceLockedError("A document counter never goes down.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise InvoiceLockedError("A document sequence cannot be deleted.")
