from django.apps import AppConfig
from django.core.exceptions import ImproperlyConfigured


class BillingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.billing"
    label = "billing"
    verbose_name = "Billing"

    def ready(self) -> None:
        from common import session_locks

        from . import checks  # noqa: F401  (registers system check billing.E001)
        from .session_locks import check_sessions_not_invoiced

        session_locks.register(check_sessions_not_invoiced)
        # System checks do not run under gunicorn, so a missing checker must also stop the app here.
        if not session_locks.is_registered():
            raise ImproperlyConfigured("billing must register its session-lock checker.")
