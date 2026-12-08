"""The payroll lock (ADR 005, R8).

Every payroll write (create, regenerate, approve, mark paid, cancel) takes the
**exclusive** advisory lock, so runs change one at a time. A review decision on
a work session takes the **shared** lock, so it never interleaves with a run
being approved: either the review commits first and approval sees it (and
refuses a stale draft), or the run is approved first and the review sees a
locked session and is refused. Reviews do not block each other.

Both are transaction-level locks, released at commit or rollback.
"""

from django.db import connection

#: pg_advisory_xact_lock key shared by every payroll write ("PAYR").
PAYROLL_LOCK_KEY = 0x50415952


def lock_payroll() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [PAYROLL_LOCK_KEY])


def lock_payroll_shared() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock_shared(%s)", [PAYROLL_LOCK_KEY])
