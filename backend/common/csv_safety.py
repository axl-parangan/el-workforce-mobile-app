"""CSV for spreadsheets: formula-injection protection and Excel-friendly encoding.

The same approach as the Phase 2d job reconciliation report
(``apps.jobs.selectors.reconciliation.csv_safe``): a text cell that starts with
``=``, ``+``, ``-``, ``@``, a tab or a carriage return is prefixed with an
apostrophe, so a spreadsheet shows it as text instead of running it. Numbers
(``int``, ``Decimal``) are written as they are, so a negative amount stays a
number. Files are UTF-8 with a byte-order mark, so Excel reads accents.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable

BOM = "\ufeff"
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value: object) -> object:
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def csv_text(rows: Iterable[Iterable[object]]) -> str:
    """Rows as CSV text (no BOM), every cell passed through ``csv_safe``."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    for row in rows:
        writer.writerow([csv_safe(cell) for cell in row])
    return buffer.getvalue()
