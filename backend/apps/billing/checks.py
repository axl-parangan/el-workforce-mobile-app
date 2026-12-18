from django.core.checks import Error, register


@register()
def check_session_lock_checker_registered(app_configs, **kwargs):
    from common import session_locks

    if session_locks.is_registered():
        return []
    return [
        Error(
            "The billing app is installed but no session-lock checker is registered.",
            hint="BillingConfig.ready() registers apps.billing.session_locks; do not reset it.",
            id="billing.E001",
        )
    ]
