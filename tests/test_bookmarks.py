"""Spawn `node --test tests_js/bookmarks.test.mjs` and assert exit 0.

The bookmarks data layer lives in src/lectern/web/static/bookmarks.js
and ships as a plain browser script. Pure logic (add/remove/toggle,
per-instance isolation, legacy migration, corruption handling, storage
errors) is exercised by tests_js/bookmarks.test.mjs under Node's
built-in test runner.

This wrapper lets the project's pytest entry point (`pytest -q`) pick
up the JS test suite without standing up a full Node+jsdom harness. It
shells out to `node --test`, which Node has built in since v18.

Skipped automatically if Node isn't on PATH (CI without Node still runs
the rest of the Python suite).
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_TEST = REPO_ROOT / "tests_js" / "bookmarks.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node not installed")
def test_node_bookmarks_suite_passes():
    """The JS bookmarks suite must pass with exit code 0."""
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