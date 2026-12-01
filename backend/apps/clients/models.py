"""Clients and Client Managers (ADR 010, ADR 012).

A client is separate from employees, Crew Leaders and Admins, and has no app
access. Some clients split their work between Client Managers, each invoiced
separately; ``Client.uses_client_managers`` says whether a client does.

Client Managers are master data: they are deactivated, never deleted, and
every write goes through ``apps/clients/services/client_managers.py`` (name
normalisation, reactivation, locking and duplicate handling). The database
backs the name rules with three constraints:

- ``clients_manager_name_not_blank``: at least one non-whitespace character;
- ``clients_manager_name_trimmed``: no leading or trailing whitespace;
- ``clients_manager_client_name_ci_unique``: one name per client, ignoring
  case and outer whitespace, including inactive records.

"Whitespace" is exactly what Python's ``str.strip()`` removes (``WHITESPACE``),
independent of the database locale.

Deletion protection (D8: no database trigger). ``ClientManager.delete()`` and
``ClientManager.objects...delete()`` (including related managers such as
``client.client_managers.all().delete()``) raise ``ClientManagerDeletionError``;
``Client`` deletion is blocked by ``PROTECT`` while it has Client Managers;
the Django admin offers no delete; the API has no delete endpoints. Not
covered, and therefore never used by application code: raw SQL,
``QuerySet._raw_delete``, ``ClientManager._base_manager``, historical models
in data migrations (the custom manager is not used in migrations),
``TRUNCATE``, and reversing migration ``clients.0002``.
"""

from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower, Trim

# Exactly the characters for which Python's str.isspace() is true, i.e. what
# str.strip() removes. A raw string: PostgreSQL interprets the escapes, so the
# constraint does not depend on the database locale. A test checks parity.
WHITESPACE = r"\t\n\v\f\r\x1c-\x1f \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000"


class Client(models.Model):
    name = models.CharField(max_length=200)
    is_active = models.BooleanField(default=True)
    # db_default keeps DEFAULT false in PostgreSQL, so code that predates the
    # column can still insert clients (D6).
    uses_client_managers = models.BooleanField(default=False, db_default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name


class ClientManagerDeletionError(Exception):
    """Client Managers are deactivated, never deleted."""


_NOT_DELETABLE = "Client Managers cannot be deleted; deactivate them instead."


class ClientManagerQuerySet(models.QuerySet):
    def delete(self):
        raise ClientManagerDeletionError(_NOT_DELETABLE)


class ClientManager(models.Model):
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="client_managers")
    name = models.CharField(max_length=200)
    email = models.EmailField(max_length=254, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    is_active = models.BooleanField(default=True, db_default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ClientManagerQuerySet.as_manager()

    class Meta:
        ordering = ("client", "name")
        constraints = [
            models.CheckConstraint(
                condition=Q(name__regex=rf"[^{WHITESPACE}]"),
                name="clients_manager_name_not_blank",
                violation_error_code="blank",
            ),
            models.CheckConstraint(
                condition=Q(name__regex=rf"^[^{WHITESPACE}](.*[^{WHITESPACE}])?$"),
                name="clients_manager_name_trimmed",
                violation_error_code="untrimmed",
            ),
            models.UniqueConstraint(
                F("client"),
                Lower(Trim("name")),
                name="clients_manager_client_name_ci_unique",
                violation_error_code="client_manager_name_taken",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    def delete(self, *args, **kwargs):
        raise ClientManagerDeletionError(_NOT_DELETABLE)
