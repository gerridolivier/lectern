"""Spawn `node --test tests_js/routing.test.mjs` and assert exit 0.

Instance routing lives in src/lectern/web/static/routing.js and ships as
a plain browser script. It is deliberately a separate, pure module: the
rule it encodes — which Moodle the dashboard is talking to — is the one
whose failure mode is SILENT rather than loud.

When it was inlined in app.js, a hash without `?i=` fell through to a
hardcoded `DEFAULT_INSTANCE`. Because `api()` stamps the instance on
every request, that fallback made the dashboard serve the other
university's courses, grades and notifications at HTTP 200 with no error
anywhere. Extracting it makes the precedence rules assertable.

This wrapper lets `pytest -q` pick up the JS suite without a Node+jsdom
harness; it is skipped when Node is not on PATH.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_TEST = REPO_ROOT / "tests_js" / "routing.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node not installed")
def test_node_routing_suite_passes():
    """The JS routing suite must pass with exit code 0."""
    proc = subprocess.run(
        ["node", "--test", str(JS_TEST)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, (
        "node --test failed (exit "
        + str(proc.returncode)
        + ")\n--- stdout ---\n"
        + proc.stdout
        + "\n--- stderr ---\n"
        + proc.stderr
    )