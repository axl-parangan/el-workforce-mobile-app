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
