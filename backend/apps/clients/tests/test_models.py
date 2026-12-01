"""Database rules for Client Managers (ADR 012, D3, D5-D7).

Constraint cases use raw SQL so the database itself is tested, not the service.
"""

import sys
import unicodedata

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError, Value

from apps.clients.models import WHITESPACE, Client, ClientManager, ClientManagerDeletionError

pytestmark = pytest.mark.django_db

NOT_BLANK = "clients_manager_name_not_blank"
TRIMMED = "clients_manager_name_trimmed"
UNIQUE = "clients_manager_client_name_ci_unique"


def raw_insert(client_id: int, name: str, *, is_active: bool = True) -> str | None:
    """Insert with raw SQL; the violated constraint's name, or None when accepted."""
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO clients_clientmanager"
                " (client_id, name, email, phone, is_active, created_at, updated_at)"
                " VALUES (%s, %s, '', '', %s, now(), now())",
                [client_id, name, is_active],
            )
    except IntegrityError as exc:
        return exc.__cause__.diag.constraint_name
    return None


def _constraint(name):
    return next(c for c in ClientManager._meta.constraints if c.name == name)


# (case, name, contains non-whitespace, already trimmed)
CASES = [
    ("empty", "", False, False),
    ("spaces", "   ", False, False),
    ("tab", "\t", False, False),
    ("newlines", "\n\r\n", False, False),
    ("vertical tab and form feed", "\x0b\x0c", False, False),
    ("next line U+0085", "\u0085", False, False),
    ("no-break space U+00A0", "\u00a0", False, False),
    ("ideographic and em spaces", "\u3000\u2003", False, False),
    ("leading space", " Jane", True, False),
    ("trailing tab", "Jane\t", True, False),
    ("trailing no-break space", "Jane\u00a0", True, False),
    ("plain", "Jane Smith", True, True),
    ("inner double space (D3)", "Jane  Smith", True, True),
    ("inner newline", "Jane\nSmith", True, True),
    ("single character", "J", True, True),
    ("zero-width space only (not whitespace in Python)", "\u200b", True, True),
]


def test_whitespace_class_matches_python_str_isspace_exactly():
    python = {chr(c) for c in range(sys.maxunicode + 1) if chr(c).isspace()}
    candidates = [
        chr(c) for c in range(1, sys.maxunicode + 1) if unicodedata.category(chr(c)) != "Cs"
    ]
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT c FROM unnest(%s::text[]) AS c WHERE c ~ %s", [candidates, f"[{WHITESPACE}]"]
        )
        database = {row[0] for row in cursor.fetchall()}
    assert database == python
    assert len(database) == 29


@pytest.mark.parametrize(("case", "name", "not_blank", "trimmed"), CASES, ids=[c[0] for c in CASES])
def test_name_constraints_match_python_strip(case, name, not_blank, trimmed):
    # Python's own view of the name agrees with the expected outcome...
    assert (name.strip() != "", name == name.strip() and name.strip() != "") == (
        not_blank,
        trimmed,
    )
    # ...and so does PostgreSQL, evaluating the model's own constraint expressions.
    assert _constraint(NOT_BLANK).condition.check({"name": Value(name)}) is not_blank
    assert _constraint(TRIMMED).condition.check({"name": Value(name)}) is trimmed
    # A raw INSERT is refused by the first failing check, or accepted.
    acme = Client.objects.create(name="Acme")
    violated = raw_insert(acme.pk, name)
    if not not_blank:
        assert violated in {NOT_BLANK, TRIMMED}
    elif not trimmed:
        assert violated == TRIMMED
    else:
        assert violated is None


@pytest.mark.parametrize(
    ("name", "codes"), [("\t", {"blank", "untrimmed"}), (" Jane", {"untrimmed"})]
)
def test_model_validation_reports_constraint_codes(name, codes):
    acme = Client.objects.create(name="Acme")
    with pytest.raises(ValidationError) as excinfo:
        ClientManager(client=acme, name=name).validate_constraints()
    assert {error.code for error in excinfo.value.error_dict["__all__"]} == codes


def test_names_are_unique_per_client_ignoring_case_including_inactive(acme, other_client):
    assert raw_insert(acme.pk, "Jane Smith") is None
    assert raw_insert(acme.pk, "JANE SMITH") == UNIQUE
    assert raw_insert(acme.pk, "jane smith") == UNIQUE
    # Outer whitespace never reaches the index: the trimmed check refuses it first.
    assert raw_insert(acme.pk, " Jane Smith") == TRIMMED
    assert raw_insert(acme.pk, "Jane Smith\u00a0") == TRIMMED
    # Inner spaces are significant (D3), and another client may reuse the name.
    assert raw_insert(acme.pk, "Jane  Smith") is None
    assert raw_insert(other_client.pk, "JANE SMITH") is None

    ClientManager.objects.filter(client=acme, name="Jane Smith").update(is_active=False)
    assert raw_insert(acme.pk, "jane SMITH") == UNIQUE
    with pytest.raises(ValidationError) as excinfo:
        ClientManager(client=acme, name="JANE SMITH").validate_constraints()
    assert [e.code for e in excinfo.value.error_dict["__all__"]] == ["client_manager_name_taken"]


def test_boolean_database_defaults(acme):
    """D6: DEFAULT values stay in PostgreSQL for inserts that omit the columns."""
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO clients_client (name, is_active, created_at, updated_at)"
            " VALUES ('Raw', true, now(), now()) RETURNING uses_client_managers"
        )
        assert cursor.fetchone()[0] is False
        cursor.execute(
            "INSERT INTO clients_clientmanager (client_id, name, email, phone, created_at,"
            " updated_at) VALUES (%s, 'Raw CM', '', '', now(), now()) RETURNING is_active",
            [acme.pk],
        )
        assert cursor.fetchone()[0] is True


# --- Deletion protections (D4, D8 declined) ------------------------------------------------


def test_instance_delete_is_refused(jane):
    with pytest.raises(ClientManagerDeletionError):
        jane.delete()
    assert ClientManager.objects.filter(pk=jane.pk).exists()


def test_queryset_delete_is_refused(jane):
    with pytest.raises(ClientManagerDeletionError):
        ClientManager.objects.all().delete()
    with pytest.raises(ClientManagerDeletionError):
        ClientManager.objects.filter(pk=jane.pk).delete()
    assert ClientManager.objects.count() == 1


def test_related_manager_delete_is_refused(acme, jane):
    with pytest.raises(ClientManagerDeletionError):
        acme.client_managers.all().delete()
    assert acme.client_managers.count() == 1


def test_a_client_with_client_managers_cannot_be_deleted(acme, jane):
    with pytest.raises(ProtectedError):
        acme.delete()
    assert Client.objects.filter(pk=acme.pk).exists()
