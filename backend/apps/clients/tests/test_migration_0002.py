"""Migration 0002 must preserve existing clients and add Client Managers safely."""

from datetime import UTC, datetime

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("clients", "0001_initial")]
AFTER = [("clients", "0002_client_uses_client_managers_clientmanager")]


def migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


def migrate_to_latest():
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(executor.loader.graph.leaf_nodes())


def table_exists(name: str) -> bool:
    with connection.cursor() as cursor:
        return name in connection.introspection.table_names(cursor)


def column_names(table: str) -> set[str]:
    with connection.cursor() as cursor:
        return {c.name for c in connection.introspection.get_table_description(cursor, table)}


@pytest.mark.django_db(transaction=True)
def test_existing_clients_are_preserved_and_default_to_no_client_managers():
    old = migrate(BEFORE)
    try:
        Client = old.get_model("clients", "Client")
        rows = [
            Client.objects.create(name="Legacy A", is_active=True),
            Client.objects.create(name="Legacy A", is_active=False),  # names are not unique
            Client.objects.create(name="Legacy B", is_active=True),
        ]
        # Pin distinct timestamps, so "unchanged" is meaningful.
        for index, row in enumerate(rows, start=1):
            stamp = datetime(2026, 11, index, 10, tzinfo=UTC)
            Client.objects.filter(pk=row.pk).update(created_at=stamp, updated_at=stamp)
        before = {
            row["id"]: row
            for row in Client.objects.values("id", "name", "is_active", "created_at", "updated_at")
        }

        new = migrate(AFTER)

        NewClient = new.get_model("clients", "Client")
        after = {
            row["id"]: row
            for row in NewClient.objects.values(
                "id", "name", "is_active", "created_at", "updated_at", "uses_client_managers"
            )
        }
        assert set(after) == set(before)
        for pk, row in after.items():
            assert row.pop("uses_client_managers") is False
            assert row == before[pk]
        assert new.get_model("clients", "ClientManager").objects.count() == 0

        # db_default (D6): code that predates the column can still insert clients.
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO clients_client (name, is_active, created_at, updated_at)"
                " VALUES ('Older code', true, now(), now()) RETURNING uses_client_managers"
            )
            assert cursor.fetchone()[0] is False
    finally:
        migrate_to_latest()


@pytest.mark.django_db(transaction=True)
def test_reversing_0002_keeps_clients_and_drops_client_managers():
    migrate(AFTER)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO clients_client (name, is_active, created_at, updated_at)"
                " VALUES ('Kept', true, now(), now()) RETURNING id"
            )
            client_id = cursor.fetchone()[0]
            cursor.execute(
                "INSERT INTO clients_clientmanager (client_id, name, email, phone,"
                " created_at, updated_at) VALUES (%s, 'Dropped', '', '', now(), now())",
                [client_id],
            )

        old = migrate(BEFORE)

        assert not table_exists("clients_clientmanager")
        assert "uses_client_managers" not in column_names("clients_client")
        assert old.get_model("clients", "Client").objects.filter(name="Kept").exists()
    finally:
        migrate_to_latest()
    assert table_exists("clients_clientmanager")
