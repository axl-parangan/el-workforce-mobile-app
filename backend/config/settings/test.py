"""Settings used by pytest. Selected through pytest.ini."""

from datetime import date

from .base import *  # noqa: F403

DEBUG = False

SECRET_KEY = "django-insecure-test-only-key-long-enough-for-hs256-signing"

ALLOWED_HOSTS = ["testserver", "localhost"]

EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
PUBLIC_BASE_URL = "https://workforce.example.test"

# Fast hashing keeps auth-heavy tests quick. Never use outside tests.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# Payroll tests build history from November 2026; tests of the start date itself
# override this. (A pay-period start: 2025-01-05 is 98 periods before the anchor.)
PAYROLL_START_DATE = date(2025, 1, 5)
