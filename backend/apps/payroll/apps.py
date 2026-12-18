from django.apps import AppConfig
from django.core.exceptions import ImproperlyConfigured


class PayrollConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.payroll"
    label = "payroll"
    verbose_name = "Payroll"

    def ready(self) -> None:
        from django.conf import settings

        from .start_date import signoff_gate_problem, start_date_problem

        # System checks do not run under gunicorn, so a misaligned start date
        # must also stop the app here (the check reports the same problem).
        problem = start_date_problem(getattr(settings, "PAYROLL_START_DATE", None))
        if problem is not None:
            raise ImproperlyConfigured(problem)
        problem = signoff_gate_problem(getattr(settings, "JOB_SIGNOFF_REQUIRED_FROM", None))
        if problem is not None:
            raise ImproperlyConfigured(problem)
