"""Spawn `node tests_js/tiles.test.mjs` and assert it exits 0.

The tile-customisation logic lives in src/lectern/web/static/tiles.js and
ships as a plain browser script. Pure logic (registry, ordering,
persistence round-trip, edge cases) is exercised by tests_js/tiles.test.mjs
under Node's built-in test runner.

This wrapper lets the project's pytest entry point (`pytest -q`) pick up
the JS test suite without standing up a full Node+jsdom harness. It
shells out to `node --test`, which Node has built in since v18; the
project requires Python 3.10+ and Node 18+ is the current LTS, so no
extra dev dependency is needed.

Skipped automatically if Node isn't on PATH (CI without Node still runs
the rest of the Python suite).
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_TEST = REPO_ROOT / "tests_js" / "tiles.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node not installed")
def test_node_tile_logic_suite_passes():
    """The JS tile-logic suite must pass with exit code 0."""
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