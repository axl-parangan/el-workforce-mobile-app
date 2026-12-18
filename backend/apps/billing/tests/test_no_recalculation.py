"""Billing never recalculates hours (ADR 015, I2): it reads payroll's job groups and sign-offs
(``period_job_groups`` and ``group_states``) and copies their numbers."""

import ast

from tests.test_import_boundaries import imported_modules, production_modules

CALCULATIONS = {
    "calculate_period",
    "calculate_workday_lines",
    "calculate_workday_hours",
    "calculate_hourly_pay",
    "workday_warnings",
}
FORBIDDEN_MODULES = (
    "apps.payroll.services.calculations",
    "apps.payroll.selectors.runs",
    "apps.payroll.selectors.workdays",
)


def names_used(tree) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.alias):
            names.add(node.name.split(".")[-1])
    return names


def test_billing_never_calls_the_payroll_calculations_or_reads_payroll_lines():
    modules = list(production_modules("billing"))
    assert len(modules) >= 10
    for path, tree in modules:
        assert not (names_used(tree) & CALCULATIONS), path
        # Only the session-lock checker looks at a payroll line, to find a session's locked run
        # (ADR 015, I8 b); no hours come from it.
        if path != "apps/billing/session_locks.py":
            assert "PayrollLine" not in names_used(tree), path
        for module in imported_modules(tree):
            assert not any(
                module == name or module.startswith(f"{name}.") for name in FORBIDDEN_MODULES
            ), f"{path} imports {module}"


def test_the_draft_service_reads_the_period_through_group_states():
    by_path = dict(production_modules("billing"))
    names = names_used(by_path["apps/billing/services/drafts.py"])
    assert "group_states" in names
    assert "period_run" in names
    period = names_used(by_path["apps/billing/selectors/period.py"])
    assert "group_states" in period
