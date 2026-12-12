"""Dry run of a payroll period as CSV: the preview, from current data. Read-only.

Writes the same CSV as the run export (``GET payroll/runs/{id}/export/``), built
from ``preview_period``'s calculation, for a period that may have no run yet.
It stores nothing: everything runs in a PostgreSQL ``READ ONLY`` transaction
that is always rolled back, and it takes no locks. Meant for dry runs on a copy
of real data.

    python manage.py payroll_preview --period-start 2026-11-22
    python manage.py payroll_preview --period-start 2026-11-22 --kind detail --output /tmp/p.csv
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.payroll.selectors.export import KINDS, preview_csv
from apps.payroll.start_date import require_payable_period
from common.csv_safety import BOM
from common.exceptions import ApplicationError
from common.pay_periods import period_for


class Command(BaseCommand):
    help = "Read-only payroll preview of one pay period, as CSV. Stores nothing."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--period-start", required=True, metavar="YYYY-MM-DD")
        parser.add_argument("--kind", choices=KINDS, default="summary")
        parser.add_argument(
            "--output", metavar="PATH", help="Write UTF-8 CSV with a BOM here (default: stdout)."
        )
        parser.add_argument(
            "--overwrite", action="store_true", help="Replace --output if it already exists."
        )

    def handle(self, *args, **options) -> None:
        try:
            start = date.fromisoformat(options["period_start"])
        except ValueError:
            raise CommandError("--period-start must be a date, YYYY-MM-DD.") from None
        period = period_for(start)
        if period.start != start:
            raise CommandError(
                f"{start} does not start a pay period; the period containing it starts "
                f"on {period.start}."
            )
        output = options["output"]
        path = Path(output) if output else None
        if path is not None and path.exists() and not options["overwrite"]:
            raise CommandError(f"{path} already exists. Use --overwrite to replace it.")

        try:
            require_payable_period(period)
        except ApplicationError as error:
            raise CommandError(error.message) from None

        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
            text = preview_csv(period, options["kind"])
            transaction.set_rollback(True)

        if path is None:
            self.stdout.write(text, ending="")
        else:
            with path.open("w" if options["overwrite"] else "x", encoding="utf-8", newline="") as f:
                f.write(BOM + text)
            self.stderr.write(f"Preview written to {path}. Nothing was stored.")
