"""
Shared test setup.

The one thing here is a guard: no test may write into the real `data/` or
`runs/`. This is not hypothetical -- a harvest test that forgot to pass
`brief_path` silently replaced my actual data/new-leads.json with two fake
leads, and nothing failed. Every module-level default path is redirected into a
per-test sandbox, so forgetting the argument can no longer reach real data.

config.json is deliberately NOT redirected: tests should run against the real
rules, and test_config.py already restores the default after pointing at a
temp copy.
"""

from __future__ import annotations

import pytest

from jobleads import brief, runs, store


@pytest.fixture(autouse=True)
def sandbox_default_paths(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("sandbox")
    monkeypatch.setattr(brief, "DEFAULT_PATH", root / "new-leads.json")
    monkeypatch.setattr(runs, "DEFAULT_DIR", root / "runs")
    monkeypatch.setattr(store, "DEFAULT_PATH", root / "leads.json")
    return root
