"""Submit tools, with the Moodle client mocked (no network)."""
import pytest

from lectern import moodle_service as svc
from lectern.moodle_client import MoodleError


class FakeClient:
    def __init__(self, fail=None, save_warnings=None, final_warnings=None):
        self.calls = []
        self.uploads = []
        self.fail = fail
        self.save_warnings = save_warnings or []
        self.final_warnings = final_warnings or []

    def call(self, fn, **params):
        self.calls.append((fn, params))
        if fn == self.fail:
            raise MoodleError("boom", "nope")
        if fn == "core_assign_save_submission":
            return self.save_warnings
        if fn == "core_assign_submit_for_grading":
            return self.final_warnings
        if fn == "mod_assign_get_submission_status":
            return {"lastattempt": {"submission": {"id": 77}}}
        raise AssertionError(fn)

    def upload_file(self, filename, content):
        self.uploads.append((filename, content))
        return 555

    def names(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def use(monkeypatch):
    def _use(client):
        monkeypatch.setattr(svc, "get_instance", lambda name: client)
        return client
    return _use


def test_text_happy_path(use):
    c = use(FakeClient())
    r = svc.submit_assignment_text(9, "my answer")
    assert r == {"status": "submitted", "submission_id": 77, "warnings": []}
    assert c.names() == [
        "core_assign_save_submission",
        "core_assign_submit_for_grading",
        "mod_assign_get_submission_status",
    ]
    assert c.calls[0][1]["plugindata"]["onlinetext_editor"]["text"] == "my answer"


def test_text_finalize_false_never_finalizes(use):
    c = use(FakeClient())
    r = svc.submit_assignment_text(9, "x", finalize=False)
    assert r["status"] == "draft"
    assert "core_assign_submit_for_grading" not in c.names()


def test_text_finalize_error_leaves_draft(use):
    use(FakeClient(fail="core_assign_submit_for_grading"))
    r = svc.submit_assignment_text(9, "x")
    assert r["status"] == "draft"
    assert r["warnings"][0]["item"] == "submit_for_grading"


def test_text_save_warning_is_failure_and_skips_finalize(use):
    c = use(FakeClient(save_warnings=[{"message": "locked"}]))
    r = svc.submit_assignment_text(9, "x")
    assert r["status"] == "failed"
    assert "core_assign_submit_for_grading" not in c.names()


def test_text_save_error_bubbles(use):
    use(FakeClient(fail="core_assign_save_submission"))
    with pytest.raises(MoodleError):
        svc.submit_assignment_text(9, "x")


def test_text_empty_rejected(use):
    c = use(FakeClient())
    with pytest.raises(ValueError):
        svc.submit_assignment_text(9, "   ")
    assert c.calls == []


def test_file_happy_path(use, tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(b"hi")
    c = use(FakeClient())
    r = svc.submit_assignment_file(9, str(f))
    assert r["status"] == "submitted"
    assert c.uploads == [("a.txt", b"hi")]
    assert c.calls[0][1]["plugindata"] == {"files_filemanager": 555}


def test_file_missing_and_filename_override(use, tmp_path):
    c = use(FakeClient())
    with pytest.raises(ValueError):
        svc.submit_assignment_file(9, str(tmp_path / "nope"))
    assert c.uploads == []
    f = tmp_path / "a.txt"
    f.write_bytes(b"x")
    svc.submit_assignment_file(9, str(f), filename="b.txt", finalize=False)
    assert c.uploads[0][0] == "b.txt"
