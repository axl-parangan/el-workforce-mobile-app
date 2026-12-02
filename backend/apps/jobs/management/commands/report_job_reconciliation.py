"""Advisory report of existing jobs that may need to be classified as internal.

ADR 012, Phase 2 D9 (Phase 2d). **Strictly read-only and advisory**: it never
changes a job, a client or an audit row, never classifies anything, and has no
``--apply`` option. Reclassify jobs with ``PUT jobs/{id}/client/``.

Safety:

- Everything runs in a transaction made ``READ ONLY`` by PostgreSQL itself
  (``SET TRANSACTION READ ONLY``) as the first statement, so any write is
  rejected by the database. The transaction is always rolled back at the end.
- It imports no services, workflows or API code; it only calls the read-only
  selector ``apps.jobs.selectors.reconciliation``.
- An existing output file is never overwritten unless ``--overwrite`` is given.

Examples::

    python manage.py report_job_reconciliation
    python manage.py report_job_reconciliation --scope all --output /tmp/jobs.csv
"""

from __future__ import annotations

import csv
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.jobs.selectors import reconciliation as rec

BANNER = "ADVISORY REPORT. No database records were changed."


class Command(BaseCommand):
    help = (
        "Read-only, advisory report of jobs that may need to be classified as internal. "
        "Changes nothing; reclassify jobs through the audited PUT jobs/{id}/client/ endpoint."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--output",
            metavar="PATH",
            help="Write the report as CSV (UTF-8 with a byte-order mark, for Excel) to this file.",
        )
        parser.add_argument(
            "--overwrite",
            action="store_true",
            help="Replace --output if it already exists (otherwise the command refuses).",
        )
        parser.add_argument(
            "--scope",
            choices=(rec.SCOPE_PENDING, rec.SCOPE_ALL),
            default=rec.SCOPE_PENDING,
            help=(
                "pending (default): client-pending jobs only. "
                "all: every job, including jobs that already have a client and internal jobs."
            ),
        )
        parser.add_argument(
            "--include-unmatched",
            action="store_true",
            help="Also list jobs that no rule matched (default: suggestions only).",
        )

    def handle(self, *args, **options) -> None:
        output = self._checked_output_path(options["output"], options["overwrite"])

        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
            report = rec.build_report(
                scope=options["scope"], include_unmatched=options["include_unmatched"]
            )
            # Nothing was written, and nothing may be: always roll back.
            transaction.set_rollback(True)

        self.stdout.write(self.style.WARNING(BANNER))
        if output is not None:
            self._write_csv(output, report.rows, options["overwrite"])
        else:
            self._write_table(report.rows)
        self._write_summary(report.summary, options["scope"], output)
        self.stdout.write(self.style.WARNING(BANNER))

    # ---- output ---------------------------------------------------------------------------

    @staticmethod
    def _checked_output_path(raw: str | None, overwrite: bool) -> Path | None:
        if not raw:
            return None
        path = Path(raw)
        if path.exists() and not overwrite:
            raise CommandError(f"{path} already exists. Use --overwrite to replace it.")
        if not path.parent.is_dir():
            raise CommandError(f"The folder {path.parent} does not exist.")
        return path

    @staticmethod
    def _write_csv(path: Path, rows: list[rec.ReportRow], overwrite: bool) -> None:
        # Exclusive creation unless --overwrite, so a report is never clobbered by a race.
        mode = "w" if overwrite else "x"
        try:
            with path.open(mode, encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(rec.CSV_COLUMNS)
                for row in rows:
                    writer.writerow(row.as_csv())
        except FileExistsError:
            raise CommandError(f"{path} already exists. Use --overwrite to replace it.") from None

    def _write_table(self, rows: list[rec.ReportRow]) -> None:
        if not rows:
            self.stdout.write("No jobs to report.")
            return
        header = (
            "ID",
            "JOB NUMBER",
            "NAME",
            "KIND",
            "CLIENT",
            "CONFIDENCE",
            "CATEGORY",
            "SESSIONS",
        )
        lines = [header] + [
            (
                str(r.job_id),
                r.job_number[:20],
                r.name[:34],
                r.current_kind,
                r.client_name[:18] or "-",
                f"{r.classification.suggestion}/{r.classification.confidence}",
                ",".join(r.classification.categories) or "-",
                "yes" if r.has_sessions else "no",
            )
            for r in rows
        ]
        widths = [max(len(line[i]) for line in lines) for i in range(len(header))]
        for line in lines:
            self.stdout.write("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(line)))

    def _write_summary(self, s: rec.Summary, scope: str, output: Path | None) -> None:
        write = self.stdout.write
        write("")
        write("SUMMARY")
        write(f"  Jobs in the database:               {s.total_jobs}")
        write(f"    existing internal jobs:           {s.internal_jobs}")
        write(f"    client jobs with a client:        {s.client_jobs_with_client}")
        write(f"    client-pending jobs:              {s.client_pending_jobs}")
        write(f"  Jobs examined (scope: {scope}):  {s.examined}")
        for label in (rec.STRONG, rec.POSSIBLE, rec.AMBIGUOUS, rec.PLACEHOLDER, rec.NONE):
            name = {"none": "no matching rule"}.get(label, f"{label} suggestions")
            write(f"    {name + ':':<34}{s.by_confidence.get(label, 0)}")
        write(f"  Strong suggestions with attendance: {s.strong_with_sessions}")
        if s.by_category:
            write(
                "  By category: " + ", ".join(f"{k}={v}" for k, v in sorted(s.by_category.items()))
            )
        where = f" written to {output}" if output else " shown above"
        write(f"  Rows reported: {s.rows_reported}{where}")
