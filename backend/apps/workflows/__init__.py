"""Cross-domain workflows (ADR 012, decision K6).

A **plain Python package, not a Django app**: no models, migrations or
``INSTALLED_APPS`` entry, and it owns no data. Each workflow opens one
transaction and calls the domain services in the approved lock order, so that
neither domain has to import the other. No signals and no hidden side effects.

Dependency rules (enforced by ``tests/test_import_boundaries.py``):

- ``jobs`` and ``clients`` never import ``apps.workflows``.
- ``workflows`` reaches the jobs domain only through its services and selectors,
  never through ``apps.jobs.api`` (ADR 001, rule 4).
"""
