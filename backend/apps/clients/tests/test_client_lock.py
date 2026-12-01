"""``lock_client_for_reference``: the lock other domains take on a newly chosen client.

ADR 012, decision D2 and lock order R1 (Job, Client, Client Manager). The lock is
``FOR NO KEY UPDATE``: it must conflict with deactivating the client (so a client
is never newly assigned after it was deactivated), yet not block foreign-key
inserts that merely reference the client (Client Managers, jobs).
"""

import threading
import time

import psycopg
import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from apps.clients.models import Client
from apps.clients.services.clients import (
    ClientInactiveError,
    ClientValidationError,
    lock_client_for_reference,
)

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def other_connection():
    """A second, independent PostgreSQL connection (autocommit off)."""
    settings = connection.settings_dict
    conn = psycopg.connect(
        host=settings["HOST"],
        port=settings["PORT"],
        dbname=settings["NAME"],
        user=settings["USER"],
        password=settings["PASSWORD"],
    )
    yield conn
    conn.rollback()
    conn.close()


def is_blocked(conn, sql: str, client_id: int) -> bool:
    """Would ``sql`` have to wait for a lock on the client's row?"""
    conn.rollback()
    with conn.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '150ms'")
        try:
            cursor.execute(sql, [client_id])
        except psycopg.errors.LockNotAvailable:
            blocked = True
        else:
            blocked = False
    conn.rollback()
    return blocked


def test_the_lock_is_for_no_key_update_without_a_needless_order_by(acme):
    with transaction.atomic(), CaptureQueriesContext(connection) as queries:
        assert lock_client_for_reference(acme.pk) == acme

    sql = queries.captured_queries[0]["sql"]
    assert sql.endswith("FOR NO KEY UPDATE")
    assert "ORDER BY" not in sql


def test_the_lock_conflicts_with_deactivation_and_other_writers_but_not_with_foreign_keys(
    acme, other_connection
):
    with transaction.atomic():
        lock_client_for_reference(acme.pk)

        # update_client's FOR UPDATE: a concurrent deactivation must wait.
        assert is_blocked(
            other_connection, "SELECT id FROM clients_client WHERE id = %s FOR UPDATE", acme.pk
        )
        # Any plain UPDATE (e.g. the Django admin) must wait too.
        assert is_blocked(
            other_connection, "UPDATE clients_client SET is_active = false WHERE id = %s", acme.pk
        )
        # Another job assigning the same client waits its turn.
        assert is_blocked(
            other_connection,
            "SELECT id FROM clients_client WHERE id = %s FOR NO KEY UPDATE",
            acme.pk,
        )
        # Rows that merely reference the client (a new job, a Client Manager) need FOR KEY SHARE.
        assert not is_blocked(
            other_connection, "SELECT id FROM clients_client WHERE id = %s FOR KEY SHARE", acme.pk
        )

    # Released at commit.
    assert not is_blocked(
        other_connection, "SELECT id FROM clients_client WHERE id = %s FOR UPDATE", acme.pk
    )


def test_an_uncommitted_deactivation_makes_the_lock_wait_then_refuse(acme, other_connection):
    """A deactivation that commits first wins: the lock re-reads the row and refuses it."""
    other_connection.rollback()
    with other_connection.cursor() as cursor:
        cursor.execute("UPDATE clients_client SET is_active = false WHERE id = %s", [acme.pk])

    outcome = {}
    ready = threading.Event()

    def locker():
        try:
            connection.ensure_connection()
            outcome["pid"] = connection.connection.info.backend_pid
            ready.set()
            with transaction.atomic():
                lock_client_for_reference(acme.pk)
            outcome["result"] = "assigned"
        except ClientInactiveError:
            outcome["result"] = "inactive"
        finally:
            ready.set()
            connection.close()

    thread = threading.Thread(target=locker, daemon=True)
    thread.start()
    assert ready.wait(10)
    deadline = time.monotonic() + 10
    with connection.cursor() as cursor:  # until PostgreSQL reports the locker as blocked
        while True:
            cursor.execute(
                "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [outcome["pid"]]
            )
            row = cursor.fetchone()
            if row and row[0] == "Lock":
                break
            assert thread.is_alive()
            assert time.monotonic() < deadline
            time.sleep(0.005)
    other_connection.commit()  # the deactivation commits first
    thread.join(10)

    assert outcome["result"] == "inactive"


def test_unknown_and_inactive_clients_are_refused(acme):
    Client.objects.filter(pk=acme.pk).update(is_active=False)
    with transaction.atomic():
        with pytest.raises(ClientInactiveError):
            lock_client_for_reference(acme.pk)
        with pytest.raises(ClientValidationError):
            lock_client_for_reference(999_999)
