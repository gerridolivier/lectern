"""Niche read-only readers against a mocked client."""
import pytest

from lectern import moodle_service as svc


class Fake:
    userid = 1
    name = "x"

    def __init__(self, replies=None, error=None):
        self.calls, self.replies, self.error = [], replies or {}, error

    def call(self, fn, **p):
        self.calls.append((fn, p))
        if self.error:
            raise svc.MoodleError(self.error, "not allowed")
        r = self.replies.get(fn, {})
        return r(p) if callable(r) else r

    def download_file(self, url):
        return b"<p>chapter</p>"


def patch(monkeypatch, c):
    monkeypatch.setattr(svc, "get_instance", lambda n: c)
    monkeypatch.setattr(svc, "enrolled_courses", lambda i: [{"id": 1}])
    return c


def test_lesson(monkeypatch):
    patch(monkeypatch, Fake({"mod_lesson_get_lessons_by_courses": {"lessons": [{"id": 4, "name": "L", "intro": "<p>hi</p>"}]},
                             "mod_lesson_get_pages": {"pages": [{"page": {"id": 9, "title": "P1", "typestring": "Content"}}]}}))
    r = svc.get_lesson_status(4)
    assert r["name"] == "L" and r["pages"] == [{"id": 9, "title": "P1", "type": "Content"}]
    assert svc.get_lesson_status(99)["status"] == "error"
    patch(monkeypatch, Fake({"mod_lesson_get_lessons_by_courses": {"lessons": [{"id": 4}]}, "mod_lesson_get_pages": {"pages": []}}))
    assert svc.get_lesson_status(4)["pages"] == []


def test_workshop(monkeypatch):
    patch(monkeypatch, Fake({"mod_workshop_get_workshops_by_courses": {"workshops": [{"id": 2, "name": "W", "phase": 30}]},
                             "mod_workshop_get_submissions": {"submissions": [{"id": 5}]},
                             "mod_workshop_get_reviewer_assessments": {"assessments": []}}))
    r = svc.get_workshop_status(2)
    assert r["phase"] == "assessment" and r["your_submission"] == {"id": 5} and r["your_assessments"] == []


def test_database_and_glossary(monkeypatch):
    patch(monkeypatch, Fake({"mod_data_get_entries": {"entries": [{"id": 1, "contents": [{"fieldid": 3, "content": "x"}]}]},
                             "mod_glossary_get_entries_by_letter": {"entries": [{"id": 1, "concept": "c", "definition": "<b>d</b>", "userfullname": "A"}]}}))
    assert svc.get_database_entries(1) == [{"id": 1, "fields": {"3": "x"}}]
    assert svc.get_glossary_entries(1)[0]["definition"] == "d"
    patch(monkeypatch, Fake())
    assert svc.get_database_entries(1) == [] and svc.get_glossary_entries(1) == []


def test_choice(monkeypatch):
    patch(monkeypatch, Fake({"mod_choice_get_choices_by_courses": {"choices": [{"id": 1, "name": "C", "intro": "<p>Q?</p>"}]},
                             "mod_choice_get_choice_results": {"options": [
                                 {"id": 1, "text": "yes", "numberofuser": 2, "userresponses": [{"userid": 1}]},
                                 {"id": 2, "text": "no", "numberofuser": 1, "userresponses": []}]}}))
    r = svc.get_choice_results(1)
    assert r["your_vote"] == "yes" and r["total_responses"] == 3 and r["question"] == "Q?"
    patch(monkeypatch, Fake())
    assert svc.get_choice_results(1)["options"] == []


def test_survey_is_honest(monkeypatch):
    patch(monkeypatch, Fake({"mod_survey_get_questions": {"questions": [{"text": "Q1"}]}}))
    r = svc.get_my_survey_responses(1)
    assert r["status"] == "error" and r["questions"] == ["Q1"]


def test_wiki(monkeypatch):
    patch(monkeypatch, Fake({"mod_wiki_get_subwiki_pages": {"pages": [{"id": 3, "title": "T", "timemodified": 10}]},
                             "mod_wiki_get_page_contents": {"page": {"cachedcontent": "<p>x</p>"}}}))
    assert svc.get_wiki_pages(1)[0]["html_content"] == "<p>x</p>"
    patch(monkeypatch, Fake())
    assert svc.get_wiki_pages(1) == []


def test_attendance(monkeypatch):
    patch(monkeypatch, Fake({"mod_attendance_get_sessions": [{"sessdate": 5, "status": "Present"}, {"sessdate": 6, "status": "Late"}]}))
    r = svc.get_my_attendance(1)
    assert r["summary"] == {"present": 1, "absent": 0, "late": 1, "excused": 0}
    patch(monkeypatch, Fake(error="invalidrecord"))
    assert svc.get_my_attendance(1) == {"error": "no attendance access"}
    patch(monkeypatch, Fake({"mod_attendance_get_sessions": []}))
    assert svc.get_my_attendance(1)["sessions"] == []


def test_book(monkeypatch):
    patch(monkeypatch, Fake())
    monkeypatch.setattr(svc, "course_sections", lambda c, i: [{"modules": [{"modname": "book", "instance": 8, "contents": [
        {"filename": "structure", "content": '[{"title": "Ch1", "href": "1/index.html", "hidden": 0}, {"title": "Ch2", "href": "2/index.html", "hidden": 1}]'},
        {"filename": "index.html", "filepath": "/1/", "fileurl": "u1"}]}]}])
    r = svc.get_book_chapters(8)
    assert r[0]["content_html"] == "<p>chapter</p>" and r[1]["hidden"] is True and r[1]["content_html"] is None
    assert svc.get_book_chapters(99) == []


def test_feedback(monkeypatch):
    patch(monkeypatch, Fake({"mod_feedback_get_finished_responses": {"responses": [{"answers": [{"name": "Q", "printval": "A"}]}]}}))
    assert svc.get_my_feedback_responses(1) == [{"question": "Q", "your_response": "A"}]
    patch(monkeypatch, Fake())
    assert svc.get_my_feedback_responses(1) == []


@pytest.mark.parametrize("fn", ["get_lesson_status", "get_workshop_status", "get_database_entries", "get_glossary_entries",
                                "get_choice_results", "get_my_survey_responses", "get_wiki_pages", "get_book_chapters",
                                "get_my_feedback_responses"])
def test_permission_refusal_is_structured(monkeypatch, fn):
    patch(monkeypatch, Fake(error="accessexception"))
    monkeypatch.setattr(svc, "course_sections", lambda c, i: (_ for _ in ()).throw(svc.MoodleError("accessexception", "no")))
    r = getattr(svc, fn)(1)
    assert r["status"] == "error"


def test_niche_server_registers_ten_readonly_tools():
    from lectern import niche_server
    names = {t.name for t in niche_server.mcp._tool_manager.list_tools()}
    assert len(names) == 10 and all(n.startswith("get_") for n in names)
