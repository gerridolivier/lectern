"""MEDIUM-priority tools against a mocked client."""
from lectern import moodle_service as svc


class Fake:
    userid = 1
    name = "x"
    base_url = "https://x.example"

    def __init__(self, replies=None):
        self.calls, self.replies = [], replies or {}

    def call(self, fn, **p):
        self.calls.append((fn, p))
        r = self.replies.get(fn, [])
        return r(p) if callable(r) else r

    def upload_file(self, name, content):
        return 55


def patch(monkeypatch, c):
    monkeypatch.setattr(svc, "get_instance", lambda n: c)
    monkeypatch.setattr(svc, "enrolled_courses", lambda i: [{"id": 1, "shortname": "C1", "fullname": "Course 1"}])
    return c


def test_forum_post_ownership(monkeypatch):
    mine = patch(monkeypatch, Fake({"mod_forum_get_discussion_post": {"post": {"author": {"id": 1}}}}))
    assert svc.update_forum_post(9, "s", "m")["status"] == "updated"
    assert svc.delete_forum_post(9)["status"] == "deleted"
    patch(monkeypatch, Fake({"mod_forum_get_discussion_post": {"post": {"author": {"id": 2}}}}))
    assert svc.update_forum_post(9, "s", "m") == {"status": "error", "reason": "not your post"}
    assert svc.delete_forum_post(9)["reason"] == "not your post"
    assert svc.update_forum_post(9, "", "m")["status"] == "error"
    del mine


def test_scorm(monkeypatch):
    patch(monkeypatch, Fake({"mod_scorm_get_scorm_sco_tracks": {"data": {"attempt": 1, "tracks": [
        {"element": "cmi.core.lesson_status", "value": "passed"}, {"element": "cmi.core.score.raw", "value": "90"}]}}}))
    r = svc.get_scorm_status(4)
    assert (r["status"], r["score"], r["attempts"]) == ("passed", "90", 1)
    patch(monkeypatch, Fake({"mod_scorm_get_scorm_sco_tracks": {"data": {"tracks": []}}}))
    assert svc.get_scorm_status(4) == {}


def test_badges_groups(monkeypatch):
    patch(monkeypatch, Fake({"core_badges_get_user_badges": {"badges": [{"id": 1, "name": "B", "courseid": 1, "dateissued": 5}]},
                             "core_group_get_course_user_groups": {"groups": [{"id": 3, "name": "G", "courseid": 1}]},
                             "core_group_get_group_members": [{"groupid": 3, "userids": [7]}],
                             "core_user_get_users_by_field": [{"id": 7, "fullname": "Ann"}]}))
    assert svc.get_user_badges()[0]["course_shortname"] == "C1"
    assert svc.get_my_groups()[0]["name"] == "G"
    assert svc.get_group_members(3) == [{"user_id": 7, "fullname": "Ann"}]
    patch(monkeypatch, Fake({"core_badges_get_user_badges": {"badges": []}, "core_group_get_course_user_groups": {"groups": []}}))
    assert svc.get_user_badges() == [] and svc.get_my_groups() == []


def test_data_export_raw(monkeypatch):
    patch(monkeypatch, Fake({"tool_dataprivacy_create_data_request": {"requestid": 3}}))
    assert svc.request_data_export() == {"status": "requested", "response": {"requestid": 3}}


def test_draft(monkeypatch, tmp_path):
    c = patch(monkeypatch, Fake({"core_assign_save_submission": []}))
    monkeypatch.setattr(svc, "_submission_id", lambda *a: 5)
    r = svc.save_assignment_draft(2, text="hello")
    assert r["status"] == "draft" and not any(f == "core_assign_submit_for_grading" for f, _ in c.calls)
    assert svc.save_assignment_draft(2)["status"] == "error"
    assert svc.save_assignment_draft(2, files=["/nope/x.txt"])["status"] == "error"
    f = tmp_path / "a.txt"; f.write_text("x")
    assert svc.save_assignment_draft(2, files=[str(f)])["status"] == "draft"


def test_ics_url_cached(monkeypatch):
    c = patch(monkeypatch, Fake({"core_calendar_get_calendar_export_token": {"token": "tok"}}))
    svc._EXPORT_TOKENS.clear()
    u = svc.get_calendar_ics_url()
    assert u.startswith("https://") and "authtoken=tok" in u
    svc.get_calendar_ics_url()
    assert sum(1 for f, _ in c.calls if "export_token" in f) == 1


def test_study_load(monkeypatch):
    import time
    now = int(time.time())
    monkeypatch.setattr(svc, "get_todo", lambda **k: {"outstanding": [
        {"overdue": True, "due": {"epoch": now - 100}}, {"overdue": False, "due": {"epoch": now + 3 * 86400}},
        {"overdue": False, "due": {"epoch": now + 10 * 86400}}]})
    monkeypatch.setattr(svc, "get_grades", lambda **k: [{"course": "C1", "graderaw": None, "itemtype": "mod"}, {"course": "C1", "graderaw": 5, "itemtype": "mod"}])
    r = svc.get_study_load()
    assert (len(r["overdue"]), len(r["dueNext7Days"]), len(r["dueNext14Days"])) == (1, 1, 2)
    assert r["ungradedByCourse"] == [{"course": "C1", "items": 1}] and 0 <= r["loadScore"] <= 1
    monkeypatch.setattr(svc, "get_todo", lambda **k: {"outstanding": []})
    assert svc.get_study_load()["loadScore"] == 0


def test_recent_changes(monkeypatch):
    import time
    now = int(time.time())
    monkeypatch.setattr(svc, "get_all_announcements", lambda n, i: [{"name": "a", "timemodified": {"epoch": now - 10}}, {"name": "old", "timemodified": {"epoch": now - 99 * 86400}}])
    monkeypatch.setattr(svc, "get_notifications", lambda limit, instance: [
        {"subject": "Assignment graded", "component": "mod_assign", "timecreated": {"epoch": now - 20}},
        {"subject": "New assignment posted", "component": "mod_assign", "timecreated": {"epoch": now - 30}}])
    r = svc.get_recent_changes()
    assert [a["name"] for a in r["newAnnouncements"]] == ["a"]
    assert len(r["newGrades"]) == 1 and len(r["newAssignments"]) == 1


def test_predict_course_mark(monkeypatch):
    monkeypatch.setattr(svc, "get_grades", lambda **k: [
        {"course": "C1", "itemname": "T1", "itemtype": "mod", "graderaw": 24, "out_of": 30},
        {"course": "C1", "itemname": "T2", "itemtype": "mod", "graderaw": None, "out_of": 70},
        {"course": "C1", "itemname": "Total", "itemtype": "course", "graderaw": 24, "out_of": 100}])
    r = svc.predict_course_mark(1)
    assert r["currentMark"] == 24.0 and r["expectedMark"] == 80.0 and r["maxPossible"] == 100
    assert r["remainingItems"][0]["name"] == "T2" and "own arithmetic" in r["disclaimer"]
    monkeypatch.setattr(svc, "get_grades", lambda **k: [])
    assert svc.predict_course_mark(1)["currentMark"] is None


def test_summarize_feedback(monkeypatch):
    monkeypatch.setattr(svc, "list_assignments", lambda c, i: [{"id": 1}])
    monkeypatch.setattr(svc, "get_submission_status", lambda a, i: {"feedback_text": "Clear working, clear answer"})
    monkeypatch.setattr(svc, "get_grades", lambda **k: [{"course": "C1", "itemname": "T1", "graderaw": 2, "out_of": 10, "feedback": "show your working"}])
    r = svc.summarize_feedback(1)
    assert r["commentCount"] == 2 and r["commonPhrases"][0] == {"phrase": "clear", "count": 2} or r["commonPhrases"][0]["count"] >= 2
    assert r["flaggedGrades"][0]["item"] == "T1"
    monkeypatch.setattr(svc, "list_assignments", lambda c, i: [])
    monkeypatch.setattr(svc, "get_grades", lambda **k: [])
    assert svc.summarize_feedback(1) == {"courseShortName": None, "commentCount": 0, "commonPhrases": [], "flaggedGrades": []}


def test_server_registers_tools():
    from lectern import extended_server
    names = {t.name for t in extended_server.mcp._tool_manager.list_tools()}
    # 13 originally; +2 for add_forum_discussion + add_forum_post ; +16 for the wave-3 write
    # surface (polls, annotations, contributions, messaging).
    assert len(names) == 31 and "predict_course_mark" in names and "add_forum_discussion" in names and "add_forum_post" in names
    # The wave-3 write tools must all be registered — they are the whole
    # point of the extended server's "write" half.
    for tool in (
        "vote_in_poll",
        "get_polls",
        "mark_activity_complete",
        "comment_on_activity",
        "rate_activity",
        "create_course_note",
        "favourite_forum_post",
        "submit_workshop_work",
        "set_journal_entry",
        "withdraw_assignment",
        "get_contribution_status",
        "get_messaging_overview",
        "find_message_recipient",
        "send_message",
        "send_direct_message",
        "reply_to_discussion",
    ):
        assert tool in names, f"{tool} is not registered"
