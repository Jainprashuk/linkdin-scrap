"""
Runs harvest_js_test.mjs so the injected collector is exercised by `pytest`
too, not just by hand. Skipped if node isn't installed.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent / "harvest_js_test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_harvest_js_against_a_synthetic_dom():
    result = subprocess.run(
        ["node", str(SCRIPT)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "harvest.js ok" in result.stdout
