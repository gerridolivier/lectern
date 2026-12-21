"""Spawn `node --test tests_js/course-sections.test.mjs` and assert exit 0.

The per-course section open/closed state lives in
src/lectern/web/static/course-sections.js and ships as a plain browser
script. Pure logic (instance-scoped keys, round-tripping, corrupt
storage, hostile storage) is exercised by the Node test.

This wrapper lets `pytest -q` pick up the JS suite without standing up a
Node+jsdom harness; it is skipped when Node is not on PATH.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_TEST = REPO_ROOT / "tests_js" / "course-sections.test.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node not installed")
def test_node_course_sections_suite_passes():
    """The JS course-sections suite must pass with exit code 0."""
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