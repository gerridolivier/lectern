"""Limits, labels and isolation added from the July 2026 review backlog."""
import importlib.util
import time
from datetime import datetime
from pathlib import Path

import httpx
import pytest

from lectern import instances, moodle_client, moodle_service as svc, server
from lectern.moodle_client import MoodleClient, MoodleError
from lectern.util import fmt_time

DAY = 86400


class Fake:
    base_url = "https://school.example.edu"
    userid = 7

    def __init__(self, **answers):
        self.answers = answers
        self.calls = []

    def call(self, function, **params):
        self.calls.append(function)
        answer = self.answers[function]
        return answer(**params) if callable(answer) else answer

    def download_file(self, url):
        return self.answers["file"]


@pytest.fixture
def use(monkeypatch):
    def install(**answers):
        fake = Fake(**answers)
        for module in (svc, server):
            monkeypatch.setattr(module, "get_instance", lambda name: fake)
        return fake
    return install


# ---- read_course_file ----

def pdf(monkeypatch, texts):
    class Page:
        def __init__(self, text): self.text = text
        def extract_text(self): return self.text

    class Reader:
        def __init__(self, stream): self.pages = [Page(t) for t in texts]

    monkeypatch.setattr("pypdf.PdfReader", Reader)


def test_long_pdf_comes_back_in_parts(use, monkeypatch):
    use(file=b"%PDF")
    pdf(monkeypatch, [f"text {n}" for n in range(1, 46)])
    first = server.read_course_file("https://x/a.pdf")
    assert "[Page 20]" in first and "[Page 21]" not in first
    assert "Call again with start_page=21" in first
    last = server.read_course_file("https://x/a.pdf", start_page=41)
    assert "[Page 45]" in last and "Call again" not in last
    assert "[Page 31]" not in server.read_course_file("https://x/a.pdf", max_pages=999)
    assert "has 45 pages" in server.read_course_file("https://x/a.pdf", start_page=46)


def test_dense_pages_stop_early_without_skipping_any(use, monkeypatch):
    use(file=b"%PDF")
    pdf(monkeypatch, ["a" * 40_000, "b" * 40_000, "c" * 70_000])
    assert "start_page=2 " in server.read_course_file("https://x/a.pdf")
    assert "start_page=3 " in server.read_course_file("https://x/a.pdf", start_page=2)
    huge = server.read_course_file("https://x/a.pdf", start_page=3)
    assert "Truncated" in huge and len(huge) < 61_000


def test_long_text_file_says_it_was_cut(use):
    use(file=b"x" * 70_000)
    assert "Truncated" in server.read_course_file("https://x/a.txt")


def test_download_stops_at_the_size_limit(monkeypatch):
    client = MoodleClient("school", "https://school.example.edu", "sekret")
    client._http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"12345")))
    url = "https://school.example.edu/webservice/pluginfile.php/1/a.pdf"
    assert client.download_file(url) == b"12345"
    monkeypatch.setattr(moodle_client, "MAX_DOWNLOAD_BYTES", 4)
    with pytest.raises(MoodleError, match="larger than") as caught:
        client.download_file(url)
    assert "sekret" not in str(caught.value)


# ---- get_todo ----

@pytest.fixture
def todo(use, monkeypatch):
    now = int(time.time())
    monkeypatch.setattr(svc, "course_names", lambda client: {1: "Course"})

    def run(assignment=None, quiz=None, status=None, attempts=()):
        use(
            mod_assign_get_assignments={"courses": [{"assignments": [
                {"id": 1, "course": 1, "name": "Essay", **{k: now + v for k, v in assignment.items()}}] if assignment else []}]},
            mod_quiz_get_quizzes_by_courses={"quizzes": [
                {"id": 2, "course": 1, "name": "Quiz", "attempts": quiz[1], "timeclose": now + quiz[0]}] if quiz else []},
            mod_assign_get_submission_status={"lastattempt": status or {}},
            mod_quiz_get_user_attempts={"attempts": [{"state": s} for s in attempts]},
        )
        return svc.get_todo()
    run.now = now
    return run


def flags(result):
    return [(i["overdue"], i["closed"]) for i in result["outstanding"]]


def test_old_assignment_stays_while_late_work_is_accepted(todo):
    assert flags(todo({"duedate": -40 * DAY, "cutoffdate": 2 * DAY})) == [(True, False)]
    assert flags(todo({"duedate": -40 * DAY, "cutoffdate": -DAY})) == []
    assert flags(todo({"duedate": -40 * DAY})) == []


def test_assignment_past_its_cutoff_is_closed_not_overdue(todo):
    result = todo({"duedate": -3 * DAY, "cutoffdate": -DAY})
    assert flags(result) == [(False, True)]
    assert (result["counts"]["overdue"], result["counts"]["closed"]) == (0, 1)
    assert flags(todo({"duedate": -3 * DAY})) == [(True, False)]


def test_personal_extension_reopens_an_assignment(todo):
    status = {"extensionduedate": todo.now + DAY}
    result = todo({"duedate": -3 * DAY, "cutoffdate": -DAY}, status=status)
    assert flags(result) == [(False, False)]
    assert result["outstanding"][0]["due"]["epoch"] == todo.now + DAY


@pytest.mark.parametrize("closes, allowed, attempts, listed", [
    (DAY, 1, ["abandoned"], False),
    (DAY, 2, ["abandoned"], True),
    (DAY, 0, ["abandoned"], True),
    (-DAY, 0, ["abandoned"], False),
    (DAY, 0, ["abandoned", "finished"], False),
    (DAY, 2, ["abandoned", "inprogress"], True),
])
def test_abandoned_quiz_attempts(todo, closes, allowed, attempts, listed):
    assert bool(todo(quiz=(closes, allowed), attempts=attempts)["outstanding"]) is listed


# ---- instances ----

def test_other_programs_tokens_are_not_moodle_sites():
    found = instances._discover(
        {"SCHOOL_BASE_URL": "https://school.example.edu", "SCHOOL_TOKEN": "a", "EMPTY_BASE_URL": "https://x.example", "EMPTY_TOKEN": None},
        {"GITLAB_BASE_URL": "https://gitlab.example", "GITLAB_TOKEN": "b",
         "MOODLE_COLLEGE_BASE_URL": "https://college.example.edu", "MOODLE_COLLEGE_TOKEN": "c"},
    )
    assert {name: client.token for name, client in found.items()} == {"school": "a", "college": "c"}


# ---- times ----

def test_times_carry_their_offset():
    when = datetime.fromisoformat(fmt_time(1_750_000_000)["iso"])
    assert when.tzinfo is not None and when.timestamp() == pytest.approx(1_750_000_000, abs=60)


# ---- limits ----

def test_announcements_and_posts_return_the_newest(use):
    use(
        mod_forum_get_forums_by_courses=[{"id": 5, "type": "news"}],
        # Moodle puts the pinned one first although it is the oldest.
        mod_forum_get_forum_discussions={"discussions": [{"discussion": n, "timemodified": n} for n in [1, *range(40, 1, -1)]]},
        mod_forum_get_discussion_posts={"posts": [{"id": n, "timecreated": n} for n in range(1, 41)]},
    )
    assert [a["id"] for a in server.get_announcements(3)] == list(range(40, 20, -1))
    assert [p["id"] for p in server.get_discussion_posts(3, limit=2)] == [40, 39]
    # The dashboard asks without a limit and keeps Moodle's own order.
    assert [a["id"] for a in svc.get_announcements(3)][:2] == [1, 40]
    assert len(svc.get_discussion_posts(3)) == 40


# ---- preferences ----

def test_preference_that_already_had_the_value_is_unchanged(use):
    stored = {"a": "1", "b": "1", "c": "1"}

    def write(userid, preferences):
        stored.update({p["type"]: p["value"] for p in preferences if p["type"] != "c"})

    use(core_user_get_user_preferences=lambda: {"preferences": [{"name": k, "value": v} for k, v in stored.items()]},
        core_user_update_user_preferences=write)
    result = svc.update_user_preferences([{"name": n, "value": v} for n, v in (("a", "0"), ("b", "1"), ("c", "0"))])
    assert [[p["name"] for p in result[k]] for k in ("applied", "unchanged", "rejected")] == [["a"], ["b"], ["c"]]


# ---- search ----

def test_snippet_shows_the_rarest_term(use, monkeypatch):
    body = "exam " * 100 + "covers eigenvalues in depth " + "exam " * 100
    monkeypatch.setattr(svc, "enrolled_courses", lambda i: [{"id": 1, "fullname": "Course"}])
    monkeypatch.setattr(svc, "course_sections", lambda c, i: [{"name": "Week 1", "summary": body}])
    use(mod_assign_get_assignments={"courses": []})
    assert "eigenvalues" in svc.search_courses("exam eigenvalues")["results"][0]["snippet"]


# ---- grades ----

@pytest.mark.parametrize("formatted, label", [
    ("24.00", None), ("1 024,50", None), ("85 %", None), ("-", None), ("", None), (None, None),
    ("Present", "Present"), ("B+", "B+"), ("Good (80.00)", "Good (80.00)"),
])
def test_formatted_mark_is_kept_only_when_it_adds_something(formatted, label):
    assert svc.grade_label(formatted) == label


# ---- scripts/check_wsfunctions.py ----

def test_function_list_comes_from_the_source():
    path = Path(__file__).parent.parent / "scripts" / "check_wsfunctions.py"
    spec = importlib.util.spec_from_file_location("check_wsfunctions", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    names = script.used_functions()
    assert len(names) > 100
    # Reached through a variable, and called directly.
    assert {"mod_page_get_pages_by_courses", "mod_quiz_start_attempt"} <= set(names)
    assert not {"message_count", "message_id", "mod_quiz"} & set(names)
