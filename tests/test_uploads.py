"""Upload links for the remote mode, against the pretend Moodle in test_submit.
No network."""
import re

import pytest
from mcp.server.fastmcp import FastMCP
from starlette.testclient import TestClient

from lectern import moodle_service as svc
from lectern import server, uploads
from tests.test_submit import HAND_IN, SAVE, Moodle

BASE = "https://lectern.example.edu"
PDF = {"file": ("essay.pdf", b"new", "application/pdf")}


def _remote_server():
    m = FastMCP("test", instructions="BASE")
    for t in server.mcp._tool_manager.list_tools():
        m.add_tool(t.fn, name=t.name, description=t.description)
    uploads.use_upload_links(m, BASE + "/")
    return m


@pytest.fixture
def remote(monkeypatch):
    """remote(**assignment) -> (pretend Moodle, get a link, browser)."""
    m = _remote_server()
    browser = TestClient(m.streamable_http_app(), base_url=BASE, headers={"accept": "text/html"})
    tool = m._tool_manager.get_tool("get_assignment_upload_link").fn

    def _remote(**kw):
        moodle = Moodle(**{"name": "Essay 1", **kw})
        monkeypatch.setattr(svc, "get_instance", lambda name: moodle)
        return moodle, tool, browser
    return _remote


def test_remote_mode_swaps_the_file_path_tool_for_links():
    m = _remote_server()
    names = {t.name for t in m._tool_manager.list_tools()}
    assert "get_assignment_upload_link" in names and "submit_assignment_file" not in names
    assert "get_assignment_upload_link" in m._mcp_server.instructions


def test_no_link_tool_when_the_toolset_is_not_loaded():
    m = FastMCP("test")
    uploads.use_upload_links(m, BASE)
    assert not m._tool_manager.list_tools()


def test_upload_saves_a_draft_and_the_link_then_stops_working(remote):
    moodle, link, browser = remote()
    got = link(9)
    assert got["url"].startswith(BASE + "/upload/") and got["hands_in"] is False and got["assignment"] == "Essay 1"
    page = browser.get(got["url"])
    assert page.status_code == 200 and "Essay 1" in page.text and "not handed in" in page.text
    assert moodle.wrote() == []
    done = browser.post(got["url"], files=PDF)
    assert done.status_code == 200 and "Saved as a draft" in done.text
    assert moodle.files == {"essay.pdf": b"new"} and moodle.wrote() == [SAVE] and moodle.status == "draft"
    assert browser.get(got["url"]).status_code == 404
    assert browser.post(got["url"], files=PDF).status_code == 404
    assert moodle.wrote() == [SAVE]


def test_a_draft_upload_never_hands_in_even_if_asked(remote):
    moodle, link, browser = remote()
    browser.post(link(9)["url"], files=PDF, data={"hand_in": "yes", "statement": "yes"})
    assert moodle.status == "draft" and HAND_IN not in moodle.wrote()


def test_without_drafts_the_student_must_confirm(remote):
    moodle, link, browser = remote(drafts=0)
    got = link(9)
    assert got["hands_in"] is True
    assert "hands your file in straight away" in browser.get(got["url"]).text
    refused = browser.post(got["url"], files=PDF)
    assert refused.status_code == 400 and "Nothing was sent" in refused.text and moodle.wrote() == []
    done = browser.post(got["url"], files=PDF, data={"hand_in": "yes"})
    assert "Handed in" in done.text and moodle.status == "submitted"


def test_without_drafts_the_statement_must_be_agreed_to(remote):
    moodle, link, browser = remote(drafts=0, requiresubmissionstatement=1, submissionstatement="<p>My <b>own</b> work</p>")
    url = link(9)["url"]
    assert "own" in browser.get(url).text
    assert browser.post(url, files=PDF, data={"hand_in": "yes"}).status_code == 400 and moodle.wrote() == []
    browser.post(url, files=PDF, data={"hand_in": "yes", "statement": "yes"})
    assert moodle.status == "submitted"


def test_a_refused_file_can_be_corrected_on_the_same_link(remote):
    moodle, link, browser = remote(configs=[("file", "filetypeslist", ".pdf")])
    url = link(9)["url"]
    refused = browser.post(url, files={"file": ("essay.txt", b"x")})
    assert refused.status_code == 400 and "type this assignment takes" in refused.text.replace("&#x27;", "'")
    assert moodle.wrote() == []
    assert browser.post(url, files=PDF).status_code == 200


def test_moodle_refusing_the_save_is_reported(remote):
    moodle, link, browser = remote()
    moodle.save_warnings = [{"message": "Could not save"}]
    page = browser.post(link(9)["url"], files=PDF)
    assert page.status_code == 400 and "Could not save" in page.text


def test_no_file_and_oversized_files_are_refused(remote, monkeypatch):
    moodle, link, browser = remote()
    url = link(9)["url"]
    assert browser.post(url, data={"x": "y"}).status_code == 400
    monkeypatch.setattr(uploads, "MAX_UPLOAD_BYTES", 10)
    monkeypatch.setattr(uploads, "_FORM_OVERHEAD_BYTES", 0)
    assert browser.post(url, files=PDF).status_code == 413
    assert moodle.wrote() == []


def test_links_expire_and_unknown_links_are_refused(remote, monkeypatch):
    moodle, link, browser = remote()
    url = link(9)["url"]
    assert browser.get(BASE + "/upload/guess").status_code == 404
    now = uploads.time.time()
    monkeypatch.setattr(uploads.time, "time", lambda: now + uploads.LINK_TTL_SECONDS + 1)
    assert browser.post(url, files=PDF).status_code == 404 and moodle.wrote() == []


@pytest.mark.parametrize("assignment", [{"kinds": ("onlinetext",)}, {"canedit": False}, {"timelimit": 60}, {"nosubmissions": 1}])
def test_no_link_for_assignments_that_cannot_take_a_file(remote, assignment):
    _, link, _ = remote(**assignment)
    with pytest.raises(ValueError):
        link(9)


def test_names_are_escaped_and_the_page_is_locked_down(remote):
    _, link, browser = remote(name="<script>alert(1)</script>")
    url = link(9)["url"]
    page = browser.get(url)
    assert "<script" not in page.text
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store" and page.headers["referrer-policy"] == "no-referrer"
    done = browser.post(url, files={"file": ("<img src=x>.pdf", b"x")})
    assert not re.search(r"<img", done.text)


def test_the_assistant_can_send_the_file_itself(remote):
    moodle, link, browser = remote()
    got = link(9)
    assert got["url"] in got["upload_command"] and "confirm_options" not in got
    done = browser.post(got["url"], files=PDF, headers={"accept": "*/*"})
    assert done.headers["content-type"].startswith("text/plain") and "<" not in done.text
    assert "essay.pdf is saved to Essay 1" in done.text and "not handed in yet" in done.text
    assert moodle.files == {"essay.pdf": b"new"} and moodle.status == "draft"


def test_the_assistant_is_told_when_uploading_hands_in(remote):
    moodle, link, browser = remote(drafts=0, requiresubmissionstatement=1, submissionstatement="My own work")
    got = link(9)
    assert got["hands_in"] is True and got["statement"] == "My own work"
    assert got["confirm_options"] == "-F hand_in=yes -F statement=yes"
    refused = browser.post(got["url"], files=PDF, headers={"accept": "*/*"})
    assert refused.status_code == 400 and "Nothing was sent" in refused.text and moodle.wrote() == []
