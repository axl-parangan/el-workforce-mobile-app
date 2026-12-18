"""Gapless document numbers (ADR 015, I9): ``INV-2026-0001`` and ``CRN-2026-0001``.

A number is taken **inside the issue (or credit) transaction**, as the very last lock of the lock
order, so a rolled-back issue consumes none and numbers never repeat. The year is the issue date's
year in America/Toronto, and the counter restarts each January.
"""

from __future__ import annotations

from datetime import datetime

from django.db import transaction

from apps.billing.models import DocumentSequence
from common.timezones import to_company_time

INVOICE_SERIES = "INV"
CREDIT_NOTE_SERIES = "CRN"


def sequence_year(instant: datetime) -> int:
    """The numbering year of an issue instant: its year in company time, not in UTC."""
    return to_company_time(instant).year


def format_number(series: str, year: int, number: int) -> str:
    return f"{series}-{year}-{number:04d}"


def take_number(series: str, instant: datetime) -> str:
    """The next number of ``series`` for the year of ``instant``. Needs an open transaction."""
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("A document number is taken inside the issue transaction.")
    year = sequence_year(instant)
    # INSERT ... ON CONFLICT DO NOTHING, then SELECT ... FOR UPDATE: two issuers of a new year
    # cannot both create the row, and the second waits for the first's number.
    DocumentSequence.objects.bulk_create(
        [DocumentSequence(series=series, year=year, last_number=0)], ignore_conflicts=True
    )
    sequence = DocumentSequence.objects.select_for_update().get(series=series, year=year)
    sequence.last_number += 1
    sequence.save()
    return format_number(series, year, sequence.last_number)
