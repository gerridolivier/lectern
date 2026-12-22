"""Handing in assignments, against a pretend Moodle that treats a save the way
the real one does: unsent text is blanked, a new file set replaces the old one,
and unwanted files vanish without a word. No network."""
import httpx
import pytest

from lectern import moodle_service as svc
from lectern.moodle_client import MoodleError

BASE = "https://moodle.example.edu/pluginfile.php/1/"


class Moodle:
    def __init__(self, *, drafts=1, kinds=("onlinetext", "file"), configs=(), files=(), text="", status="new",
                 canedit=True, team=0, **assignment):
        enabled = [{"subtype": "assignsubmission", "plugin": k, "name": "enabled", "value": "1"} for k in kinds]
        extra = [{"subtype": "assignsubmission", "plugin": p, "name": n, "value": v} for p, n, v in configs]
        self.assignment = {"id": 9, "submissiondrafts": drafts, "teamsubmission": team, "configs": enabled + extra, **assignment}
        self.files, self.text, self.status, self.canedit = dict(files), text, status, canedit
        self.time, self.calls, self.drafts = 1, [], {}
        self.save_warnings, self.final_warnings, self.fail, self.drop = [], [], {}, set()
        self.ignore_hand_in = False
        self.own_status = None  # a group member's own part
        self.on_upload = None

    def call(self, fn, **p):
        self.calls.append((fn, p))
        if fn in self.fail:
            raise self.fail[fn]
        if fn == "mod_assign_get_assignments":
            return {"courses": [{"assignments": [{"id": 1}, self.assignment]}]}
        if fn == "mod_assign_get_submission_status":
            sub = {"id": 77, "status": self.status, "timemodified": self.time, "plugins": [
                {"type": "onlinetext", "editorfields": [{"name": "onlinetext", "text": self.text, "format": 1}]},
                {"type": "file", "fileareas": [{"files": [
                    {"filename": n, "filepath": "/", "filesize": len(c), "fileurl": BASE + n} for n, c in self.files.items()]}]},
            ]}
            key = "teamsubmission" if self.assignment["teamsubmission"] else "submission"
            own = {"submission": {"status": self.own_status}} if self.own_status else {}
            return {"lastattempt": {**own, key: sub, "canedit": self.canedit, "locked": False}}
        if fn == "mod_assign_save_submission":
            assert p["assignmentid"] == 9
            if self.save_warnings:
                return self.save_warnings
            data = p["plugindata"]
            self.text = (data.get("onlinetext_editor") or {}).get("text", "")
            if "files_filemanager" in data:
                self.files = {n: c for n, c in self.drafts[data["files_filemanager"]].items() if n not in self.drop}
            self.status, self.time = "draft" if self.assignment["submissiondrafts"] else "submitted", self.time + 1
            return []
        if fn == "mod_assign_submit_for_grading":
            if self.final_warnings:
                return self.final_warnings
            if not self.ignore_hand_in:
                self.status = "submitted"
            return []
        raise AssertionError(fn)

    def upload_file(self, filename, content, itemid=0):
        itemid = itemid or 555
        self.drafts.setdefault(itemid, {})[filename] = content
        if self.on_upload:
            self.on_upload()
        return itemid

    def download_file(self, url):
        return self.files[url.removeprefix(BASE)]

    def wrote(self):
        return [fn for fn, _ in self.calls if fn in ("mod_assign_save_submission", "mod_assign_submit_for_grading")]


SAVE, HAND_IN = "mod_assign_save_submission", "mod_assign_submit_for_grading"


@pytest.fixture
def use(monkeypatch):
    def _use(**kw):
        client = Moodle(**kw)
        monkeypatch.setattr(svc, "get_instance", lambda name: client)
        return client
    return _use


@pytest.fixture
def path(tmp_path):
    f = tmp_path / "essay.pdf"
    f.write_bytes(b"new")
    return str(f)


# ---- drafts and handing in ----


def test_text_is_a_draft_unless_asked(use):
    m = use()
    assert svc.submit_assignment_text(9, "my answer") == {"status": "draft", "submission_id": 77, "warnings": []}
    assert m.wrote() == [SAVE] and m.status == "draft"


def test_file_is_a_draft_unless_asked(use, path):
    m = use()
    assert svc.submit_assignment_file(9, path)["status"] == "draft"
    assert m.wrote() == [SAVE] and m.files == {"essay.pdf": b"new"}


def test_the_mcp_tools_default_to_a_draft(use, path):
    from lectern import server
    m = use()
    assert server.submit_assignment_text(9, "x")["status"] == "draft"
    assert server.submit_assignment_file(9, path)["status"] == "draft"
    assert HAND_IN not in m.wrote()
    assert server.hand_in_assignment(9)["status"] == "submitted"


def test_finalize_hands_it_in(use):
    m = use()
    assert svc.submit_assignment_text(9, "x", finalize=True)["status"] == "submitted"
    assert m.wrote() == [SAVE, HAND_IN]


def test_no_drafts_means_saving_is_handing_in(use):
    m = use(drafts=0)
    with pytest.raises(ValueError, match="hands it in straight away"):
        svc.submit_assignment_text(9, "x")
    assert m.wrote() == []
    assert svc.save_assignment_draft(9, text="x")["status"] == "error"
    assert m.wrote() == []
    assert svc.submit_assignment_text(9, "x", finalize=True)["status"] == "submitted"
    assert m.wrote() == [SAVE]


def test_hand_in_sends_the_draft_as_it_is(use):
    m = use(status="draft", text="<p>edited in Moodle</p>")
    assert svc.hand_in_assignment(9)["status"] == "submitted"
    assert m.wrote() == [HAND_IN] and m.text == "<p>edited in Moodle</p>"


def test_hand_in_needs_a_draft(use):
    m = use()
    with pytest.raises(ValueError, match="no saved draft"):
        svc.hand_in_assignment(9)
    m.status = "submitted"
    assert "already handed in" in svc.hand_in_assignment(9)["warnings"][0]
    assert m.wrote() == []


@pytest.mark.parametrize("drafts", [0, 1])
def test_statement_is_shown_never_assumed(use, drafts):
    m = use(drafts=drafts, requiresubmissionstatement=1, submissionstatement="<p>My own work.</p>")
    r = svc.submit_assignment_text(9, "x", finalize=True)
    assert r["status"] == "statement_required" and r["statement"] == "My own work." and m.wrote() == []
    assert svc.submit_assignment_text(9, "x", finalize=True, accept_statement=True)["status"] == "submitted"
    if drafts:
        assert m.calls[-2][1]["acceptsubmissionstatement"] is True


def test_statement_for_an_existing_draft(use):
    m = use(status="draft", requiresubmissionstatement=1)
    r = svc.hand_in_assignment(9)
    assert r["status"] == "statement_required" and r["statement"] and m.wrote() == []
    assert svc.hand_in_assignment(9, accept_statement=True)["status"] == "submitted"


# ---- the status is what Moodle says, not what was asked ----


def test_hand_in_refused_leaves_a_draft(use):
    m = use()
    m.final_warnings = [{"message": "closed"}]
    r = svc.submit_assignment_text(9, "x", finalize=True)
    assert r["status"] == "draft" and r["warnings"] == [{"message": "closed"}]


def test_hand_in_error_leaves_a_draft(use):
    m = use()
    m.fail[HAND_IN] = MoodleError("boom", "nope")
    r = svc.submit_assignment_text(9, "x", finalize=True)
    assert r["status"] == "draft" and r["warnings"][0]["item"] == "submit_for_grading"


def test_lost_connection_does_not_leak_the_address(use):
    m = use(status="draft")
    m.fail[HAND_IN] = httpx.ReadTimeout("https://moodle.example.edu/?wstoken=secret")
    r = svc.hand_in_assignment(9)
    assert r["status"] == "draft" and "secret" not in str(r)


def test_silent_non_hand_in_is_reported(use):
    m = use()
    m.ignore_hand_in = True
    r = svc.submit_assignment_text(9, "x", finalize=True)
    assert r["status"] == "draft" and "has not marked this as handed in" in r["warnings"][0]


def test_save_refused(use):
    m = use()
    m.save_warnings = [{"message": "locked"}]
    r = svc.submit_assignment_text(9, "x", finalize=True)
    assert r["status"] == "failed" and m.wrote() == [SAVE]


def test_save_error_bubbles(use):
    use().fail[SAVE] = MoodleError("boom", "nope")
    with pytest.raises(MoodleError):
        svc.submit_assignment_text(9, "x")


def test_file_moodle_dropped_is_not_handed_in(use, path):
    m = use()
    m.drop = {"essay.pdf"}
    r = svc.submit_assignment_file(9, path, finalize=True)
    assert r["status"] == "failed" and "left out essay.pdf" in r["warnings"][0]
    assert m.wrote() == [SAVE]


# ---- nothing already there is lost ----


def test_file_keeps_the_typed_answer(use, path):
    m = use(status="draft", text="<p>keep <b>me</b></p>")
    svc.submit_assignment_file(9, path)
    assert m.text == "<p>keep <b>me</b></p>"


def test_text_keeps_the_files(use):
    m = use(status="draft", files={"a.pdf": b"a"})
    svc.submit_assignment_text(9, "x")
    assert m.files == {"a.pdf": b"a"}


def test_other_files_stay_and_same_name_is_replaced(use, path):
    m = use(status="draft", files={"a.pdf": b"a", "essay.pdf": b"old"}, configs=[("file", "maxfilesubmissions", "3")])
    svc.submit_assignment_file(9, path)
    assert m.files == {"a.pdf": b"a", "essay.pdf": b"new"}


def test_single_file_is_replaced_and_a_full_set_refused(use, path):
    m = use(status="draft", files={"a.pdf": b"a"})
    svc.submit_assignment_file(9, path)
    assert m.files == {"essay.pdf": b"new"}
    m = use(status="draft", files={"a.pdf": b"a", "b.pdf": b"b"}, configs=[("file", "maxfilesubmissions", "2")])
    with pytest.raises(ValueError, match="already has 2"):
        svc.submit_assignment_file(9, path)
    assert m.wrote() == []


def test_change_elsewhere_during_upload_stops_the_save(use, path):
    m = use(status="draft", text="mine")
    m.on_upload = lambda: setattr(m, "time", 99)
    with pytest.raises(ValueError, match="changed somewhere else"):
        svc.submit_assignment_file(9, path)
    assert m.wrote() == []


def test_embedded_pictures_are_not_lost(use, path):
    m = use(status="draft", text=f'<img src="{BASE}x.png">')
    for go in (lambda: svc.submit_assignment_text(9, "x"), lambda: svc.submit_assignment_file(9, path)):
        with pytest.raises(ValueError, match="pictures"):
            go()
    assert m.wrote() == []


# ---- refused before anything is sent ----


@pytest.mark.parametrize("kw", [
    {"canedit": False}, {"nosubmissions": 1}, {"timelimit": 60}, {"kinds": ("file",)}, {"kinds": ()},
    {"kinds": ("onlinetext", "other")},
    {"configs": [("onlinetext", "wordlimitenabled", "1"), ("onlinetext", "wordlimit", "1")]},
])
def test_text_refused_up_front(use, kw):
    m = use(**kw)
    with pytest.raises(ValueError):
        svc.submit_assignment_text(9, "two words", finalize=True)
    assert m.wrote() == []


@pytest.mark.parametrize("configs", [
    [("file", "filetypeslist", ".docx,.txt")], [("file", "maxsubmissionsizebytes", "2")],
])
def test_file_refused_up_front(use, path, configs):
    m = use(configs=configs)
    with pytest.raises(ValueError):
        svc.submit_assignment_file(9, path)
    assert m.drafts == {} and m.wrote() == []


def test_empty_and_missing_input(use, tmp_path):
    m = use()
    empty = tmp_path / "e.txt"
    empty.write_bytes(b"")
    for go in (lambda: svc.submit_assignment_text(9, "   "), lambda: svc.submit_assignment_file(9, str(tmp_path / "nope")),
               lambda: svc.submit_assignment_file(9, str(empty)), lambda: svc.submit_assignment_text(404, "x")):
        with pytest.raises(ValueError):
            go()
    assert m.wrote() == []


# ---- details ----


def test_plain_text_keeps_its_lines_and_symbols(use):
    m = use()
    assert svc.submit_assignment_text(9, "if a < b\nthen c\n\nnext")["status"] == "draft"
    assert m.text == "<p>if a &lt; b<br>then c</p><p>next</p>"


def test_filename_override_and_cleaning(use, path):
    m = use()
    assert svc.submit_assignment_file(9, path, filename="my: re\u0301sume\u0301.pdf")["status"] == "draft"
    assert list(m.files) == ["my r\u00e9sum\u00e9.pdf"]


def test_group_submission(use):
    use(team=1)
    r = svc.submit_assignment_text(9, "x")
    assert r["status"] == "draft" and r["group_submission"] is True


def test_group_waiting_for_other_members(use):
    """Seen on the demo site: the group's work stays a draft until all hand in."""
    m = use(team=1, status="draft")
    m.ignore_hand_in, m.own_status = True, "submitted"
    r = svc.hand_in_assignment(9)
    assert r["status"] == "draft" and "waiting for the other group members" in r["warnings"][0]


def test_draft_tool(use, path):
    m = use()
    assert svc.save_assignment_draft(9, text="hello", files=[path])["status"] == "draft"
    assert m.text == "<p>hello</p>" and m.files == {"essay.pdf": b"new"} and m.wrote() == [SAVE]
    assert svc.save_assignment_draft(9)["status"] == "error"
    assert svc.save_assignment_draft(9, files=["/nope/x.txt"])["status"] == "error"
    assert svc.save_assignment_draft(9, files=[path, path])["status"] == "error"
