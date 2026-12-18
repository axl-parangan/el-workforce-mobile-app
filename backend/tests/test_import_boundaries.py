"""Architecture guards for the client and workflow code (ADR 001 rule 4, ADR 012 K6).

- ``jobs`` and ``clients`` never import ``apps.workflows`` (the workflow depends
  on the domains, never the reverse), so no circular dependency can form.
- ``workflows`` reaches the jobs domain only through its services and selectors,
  never through ``apps.jobs.api``.
- ``clients`` never imports ``apps.jobs``: the two domains stay independent.
- ``workflows`` is a plain package: not an installed app, no models or migrations.
- No signals are used for these cross-domain workflows.
"""

import ast
from pathlib import Path

from django.conf import settings

BACKEND = Path(settings.BASE_DIR)


def production_modules(package: str):
    for path in sorted((BACKEND / "apps" / package).rglob("*.py")):
        parts = set(path.relative_to(BACKEND).parts)
        if parts & {"tests", "migrations", "__pycache__"}:
            continue
        yield path.relative_to(BACKEND).as_posix(), ast.parse(path.read_text())


def imported_modules(tree: ast.AST) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def offences(package: str, forbidden: tuple[str, ...]) -> list[str]:
    return [
        f"{path} imports {module}"
        for path, tree in production_modules(package)
        for module in sorted(imported_modules(tree))
        if any(module == name or module.startswith(f"{name}.") for name in forbidden)
    ]


def test_the_guard_scans_real_modules():
    assert "apps/workflows/job_client.py" in [p for p, _ in production_modules("workflows")]
    assert "apps/jobs/services/client_changes.py" in [p for p, _ in production_modules("jobs")]
    assert "apps/clients/services/clients.py" in [p for p, _ in production_modules("clients")]


def test_jobs_and_clients_never_import_the_workflows_package():
    assert offences("jobs", ("apps.workflows",)) == []
    assert offences("clients", ("apps.workflows",)) == []


def test_workflows_never_import_the_jobs_api_package():
    assert offences("workflows", ("apps.jobs.api",)) == []


def test_clients_never_import_jobs():
    assert offences("clients", ("apps.jobs",)) == []


def test_workflows_is_a_plain_package():
    root = BACKEND / "apps" / "workflows"
    assert "apps.workflows" not in settings.INSTALLED_APPS
    assert not (root / "models.py").exists()
    assert not (root / "migrations").exists()


def test_cross_domain_workflows_use_no_signals():
    for package in ("workflows", "jobs", "clients"):
        for path, tree in production_modules(package):
            assert not any(m.startswith("django.dispatch") for m in imported_modules(tree)), path


# --- Billing (ADR 015, I4) ---------------------------------------------------------------------

BILLING_ALLOWED_APPS = {"payroll", "timekeeping", "clients", "jobs", "workforce", "accounts"}


def test_the_billing_guard_scans_real_modules():
    paths = [p for p, _ in production_modules("billing")]
    assert "apps/billing/models.py" in paths
    assert "apps/billing/session_locks.py" in paths


def test_no_other_app_imports_billing():
    others = sorted(
        p.name
        for p in (BACKEND / "apps").iterdir()
        if p.is_dir() and p.name not in {"billing", "workflows", "__pycache__"}
    )
    assert {"payroll", "timekeeping", "jobs", "clients", "workforce", "accounts"} <= set(others)
    for package in others:
        assert offences(package, ("apps.billing",)) == [], package
    assert offences("common", ("apps.billing",)) == [] if (BACKEND / "common").exists() else True


def test_billing_never_imports_workflows():
    assert offences("billing", ("apps.workflows",)) == []


def test_billing_imports_only_the_apps_adr_015_lists_and_only_their_read_side():
    allowed = BILLING_ALLOWED_APPS | {"billing"}
    for path, tree in production_modules("billing"):
        for module in imported_modules(tree):
            parts = module.split(".")
            if parts[0] == "apps":
                assert parts[1] in allowed, f"{path} imports {module}"
    # Never the HTTP layer of another app, nor payroll's or timekeeping's write services.
    forbidden = (
        *(f"apps.{app}.api" for app in BILLING_ALLOWED_APPS),
        "apps.payroll.services.runs",
        "apps.payroll.services.signoffs.sign_off",
        "apps.payroll.services.signoffs.revoke",
        "apps.timekeeping.services",
        "apps.jobs.services",
        "apps.clients.services",
        "apps.workforce.services",
    )
    assert offences("billing", forbidden) == []


def test_the_common_session_lock_registry_does_not_import_billing_by_module():
    tree = ast.parse((BACKEND / "common" / "session_locks.py").read_text())
    assert not any(m.startswith("apps.billing.") for m in imported_modules(tree))
