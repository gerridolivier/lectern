"""HIGH-priority tools, against a mocked Moodle client."""
import csv
import io

from lectern import moodle_service as svc


class Fake:
    userid = 1
    name = "x"

    def __init__(self, replies=None, fail=None):
        self.calls, self.replies, self.fail = [], replies or {}, fail

    def call(self, fn, **p):
        self.calls.append((fn, p))
        if self.fail and self.fail in fn:
            raise svc.MoodleError("boom", "nope")
        r = self.replies.get(fn, [])
        return r(p) if callable(r) else r


def patch(monkeypatch, client):
    monkeypatch.setattr(svc, "get_instance", lambda n: client)
    return client


def test_calendar_roundtrip(monkeypatch):
    c = patch(monkeypatch, Fake({"core_calendar_create_calendar_events": {"events": [{"id": 7}]}}))
    assert svc.add_calendar_event("Study", "2026-10-01T09:00:00+00:00", 3600) == {"status": "created", "event_id": 7}
    sent = c.calls[-1][1]["events"][0]
    assert sent["timestart"] == 1790845200 and sent["eventtype"] == "user"
    r = svc.update_calendar_event(7, "Study 2", 1790845200)
    assert r["status"] == "updated" and r["replaced_event_id"] == 7
    assert svc.delete_calendar_event(7) == {"status": "deleted", "event_id": 7}


def test_calendar_errors(monkeypatch):
    patch(monkeypatch, Fake())
    assert svc.add_calendar_event("x", "not a time")["status"] == "error"
    assert svc.add_calendar_event("", 1)["status"] == "error"
    patch(monkeypatch, Fake(fail="delete"))
    assert svc.delete_calendar_event(1)["status"] == "error"


def test_submission_status(monkeypatch):
    patch(monkeypatch, Fake({"mod_assign_get_submission_status": {
        "lastattempt": {"gradingstatus": "graded", "submission": {"status": "submitted", "plugins": [
            {"type": "onlinetext", "editorfields": [{"text": "<p>my answer</p>"}]}]}},
        "feedback": {"gradefordisplay": "8/10", "grade": {"grade": "8.0"}, "plugins": [
            {"type": "comments", "editorfields": [{"text": "<p>good</p>"}]}]}}}))
    r = svc.get_submission_status(3)
    assert (r["status"], r["submission_text"], r["feedback_text"], r["grade"]) == ("submitted", "my answer", "good", "8.0")
    patch(monkeypatch, Fake({"mod_assign_get_submission_status": {"lastattempt": {}}}))
    assert svc.get_submission_status(3)["status"] == "not submitted"
    patch(monkeypatch, Fake(fail="submission_status"))
    assert svc.get_submission_status(3)["status"] == "error"


def _rubric_client(with_rubric):
    return Fake({
        "core_enrol_get_users_courses": [{"id": 1, "fullname": "C"}],
        "mod_assign_get_assignments": {"courses": [{"assignments": [{"id": 3, "cmid": 30}]}]},
        "core_grading_get_definitions": {"areas": [{"definitions": [{"rubric": {"rubric_criteria": [
            {"id": 1, "description": "<b>Clarity</b>", "levels": [{"id": 1, "score": 0, "definition": "poor"},
                                                                  {"id": 2, "score": 5, "definition": "great"}]}]}}]}]}
        if with_rubric else {"areas": []},
    })


def test_rubric(monkeypatch):
    patch(monkeypatch, _rubric_client(True))
    r = svc.get_assignment_rubric(3)
    assert r["criteria"][0]["max_score"] == 5 and len(r["criteria"][0]["levels"]) == 2
    patch(monkeypatch, _rubric_client(False))
    assert svc.get_assignment_rubric(3)["criteria"] == []
    assert svc.get_assignment_rubric(99)["status"] == "error"


def test_grades_csv(monkeypatch):
    monkeypatch.setattr(svc, "get_grades", lambda **k: [
        {"course": "C1", "itemname": "T1", "itemtype": "quiz", "graderaw": 8, "out_of": 10, "feedback": "ok"},
        {"course": "C2", "itemname": "T2", "itemtype": "manual", "graderaw": None, "out_of": 20}])
    rows = list(csv.reader(io.StringIO(svc.export_grades_csv())))
    assert rows[0] == svc.CSV_COLUMNS and len(rows) == 3 and rows[1][5] == "80.0 %" and rows[2][7] == "no mark"


def test_forum_subscription_and_read(monkeypatch):
    c = patch(monkeypatch, Fake({"mod_forum_get_forum_discussions": {"discussions": [{"discussion": 1}, {"discussion": 2}]},
                                 "mod_forum_set_subscription_state": {"id": 1, "userstate": {"subscribed": False}}}))
    r = svc.set_forum_subscription(5, False)
    assert r == {"forum_id": 5, "subscribed": False, "applied": 2, "failed": []}
    assert svc.set_forum_subscription(5, False)["applied"] == 2  # idempotent
    assert svc.mark_discussion_read(1) == svc.mark_discussion_read(1) == {"discussion_id": 1, "read": True}
    assert svc.mark_forum_read(5)["discussions"] == 2
    patch(monkeypatch, Fake(fail="view_forum"))
    assert svc.mark_discussion_read(1)["status"] == "error"
    del c


def test_notifications(monkeypatch):
    patch(monkeypatch, Fake({"message_popup_get_popup_notifications": {"notifications": [{"read": False}, {"read": True}, {"read": False}]}}))
    assert svc.mark_all_notifications_read() == {"marked": 2}
    assert svc.mark_notification_read(4) == {"notification_id": 4, "read": True}
    patch(monkeypatch, Fake(fail="mark_notification_read"))
    assert svc.mark_notification_read(0)["status"] == "error"


def test_search_messages(monkeypatch):
    patch(monkeypatch, Fake({"core_message_search_messages": {"contacts": [
        {"id": 1, "smallmessage": "foo a", "timecreated": 10}, {"id": 2, "smallmessage": "foo b", "timecreated": 20}]}}))
    assert [m["message_id"] for m in svc.search_messages("foo")] == [2, 1]
    assert svc.search_messages("  ")["status"] == "error"


def test_favourite(monkeypatch):
    patch(monkeypatch, Fake())
    assert svc.set_course_favourite(1, True) == {"course_id": 1, "favourited": True}
    assert svc.set_course_favourite(1, False) == {"course_id": 1, "favourited": False}


def test_completion_overview(monkeypatch):
    patch(monkeypatch, Fake({"core_completion_get_activities_completion_status": {"statuses": [
        {"cmid": 1, "modname": "quiz", "state": 1, "timecompleted": 100}, {"cmid": 2, "modname": "assign", "state": 0, "timecompleted": 0},
        {"cmid": 3, "modname": "quiz", "state": 1, "timecompleted": 200}]}}))
    monkeypatch.setattr(svc, "enrolled_courses", lambda i: [{"id": 1, "shortname": "C"}])
    monkeypatch.setattr(svc, "module_titles", lambda c, i: {})
    rows = svc.get_completion_overview()
    assert [r["cmid"] for r in rows] == [3, 1, 2]


def test_all_announcements(monkeypatch):
    monkeypatch.setattr(svc, "enrolled_courses", lambda i: [{"id": 1, "shortname": "A"}, {"id": 2, "shortname": "B"}])
    data = {1: [{"name": "a1", "timemodified": {"epoch": 5}}, {"name": "a2", "timemodified": {"epoch": 9}}, {"name": "a3", "timemodified": {"epoch": 1}}],
            2: [{"name": "b1", "timemodified": {"epoch": 7}}]}
    monkeypatch.setattr(svc, "get_announcements", lambda cid, i: list(data[cid]))
    r = svc.get_all_announcements(max_per_course=2)
    assert [a["name"] for a in r] == ["a2", "b1", "a1"]
