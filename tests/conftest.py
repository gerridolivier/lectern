"""Suite-wide isolation: no test may read the developer's saved Moodle sites."""
import os

# Before any lectern import: the fakes throughout the suite answer to "school",
# so make that the literal default instance name (see moodle_service.DEFAULT_INSTANCE).
os.environ["LECTERN_DEFAULT_INSTANCE"] = "school"

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_sites_dir(tmp_path_factory, monkeypatch):
    # A per-test empty sites store. Tests that need one set LECTERN_SITES_DIR
    # themselves; monkeypatch then overrides this default.
    monkeypatch.setenv("LECTERN_SITES_DIR", str(tmp_path_factory.mktemp("sites")))
