"""Tests for the human-error layer and the routes that use it.

Every case here came from a real raw string that reached the DOM. The
single funnel (`_error_response`) used to emit `str(exc)` verbatim, so
`[disabled] Messaging is disabled on this site` and a PHP fatal
(`Call to a member function get_forum_id() on null`) were both rendered
as-is for the user to read.
"""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from lectern.moodle_client import MoodleError
from lectern.web import app as web
from lectern.web.errors import (
    explain,
    is_disabled_feature,
    review_denied_message,
    route_error_message,
)


def _client():
    return TestClient(web.app)


def _moodle(code):
    return MoodleError(code, {
        "disabled": "Messaging is disabled on this site",
        "noreview": "You are not allowed to review this quiz",
        "attempterror": "You are not allowed to attempt this quiz at this time because: {$a}",
        "unknown": "Call to a member function get_forum_id() on null",
    }.get(code, "Something Moodle said"))


# ---- the mapping table ---------------------------------------------------


@pytest.mark.parametrize("code,fragment", [
    ("attemptstillinprogress", "attempt in progress"),
    ("attemptalreadyclosed", "already been submitted"),
    ("attempterror", "isn't open right now"),
    ("noreview", "turned off review"),
    ("invalidrecord", "no longer exists"),
    ("invalidparameter", "Moodle rejected"),
    ("invalidtoken", "session has expired"),
    ("requireloginerror", "instance selector"),
])
def test_known_codes_map_to_a_sentence(code, fragment):
    out = explain(_moodle(code))
    assert fragment.lower() in out.lower()
    assert not out.startswith("["), "never surface a Moodle code to the user"


def test_disabled_feature_is_a_state_not_an_error():
    e = _moodle("disabled")
    assert "isn't switched on" in explain(e)
    assert is_disabled_feature(e)


def test_php_fatal_becomes_a_sentence():
    out = explain(_moodle("unknown"))
    assert "Call to a member function" not in out
    assert "go back" in out.lower() or "picked another" in out.lower()


def test_unmapped_code_still_never_leaks_brackets():
    out = explain(MoodleError("somebrandnewcode", "Something nobody mapped yet"))
    assert not out.startswith("[")
    assert out.strip()


def test_a_prose_reason_is_passed_through():
    assert explain("No remaining attempts on this quiz.") == "No remaining attempts on this quiz."


def test_very_long_reasons_are_capped():
    out = explain("x" * 5000)
    assert len(out) <= 201


# ---- the review discrimination ------------------------------------------


def test_review_denied_blames_permissions_only_when_it_is_permissions():
    # No cross-instance match => we really are being denied.
    msg = review_denied_message(None)
    assert "not allowed" in msg.lower()
    assert "routing" not in msg.lower()


def test_review_routing_failure_never_claims_a_permission_problem():
    # The user DID have permission; the call went to the wrong Moodle.
    # Saying otherwise costs them a mark.
    msg = review_denied_message("college")
    assert "routing problem" in msg.lower()
    assert "not allowed" not in msg.lower()
    assert "college" in msg


def test_route_error_message_mentions_the_selector():
    assert "instance selector" in route_error_message("[requireloginerror] Course or activity not accessible.")


# ---- routes --------------------------------------------------------------


def test_messages_returns_a_state_when_messaging_is_disabled(monkeypatch):
    """Messaging is off on both instances. That must be a 200 with
    `enabled: false`, not a 400 that renders as an error banner on a nav
    item that can never work."""
    def _boom(*a, **k):
        raise MoodleError("disabled", "Messaging is disabled on this site")

    monkeypatch.setattr(web.svc, "list_conversations", _boom)
    r = _client().get("/api/messages/conversations?instance=school")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled"] is False
    assert "isn't switched on" in body["message"]


def test_unknown_route_error_body_is_human(monkeypatch):
    def _boom(*a, **k):
        raise MoodleError("invalidrecord", "Can't find data record in table quiz.")

    monkeypatch.setattr(web.svc, "get_course_contents", _boom)
    r = _client().get("/api/courses/999999/contents?instance=school")
    assert r.status_code == 400
    assert "no longer exists" in r.json()["error"]


def test_review_answers_409_when_the_attempt_is_on_another_instance(monkeypatch):
    monkeypatch.setattr(
        web.svc, "get_quiz_attempt_review",
        lambda *a, **k: {"status": "error",
                         "reason": "[requireloginerror] Course or activity not accessible."})
    monkeypatch.setattr(web, "_attempt_quiz_elsewhere", lambda aid, inst: "college")
    r = _client().get("/api/quizzes/attempts/830518/review?instance=school")
    assert r.status_code == 409
    body = r.json()
    assert body["routing"] is True and body["right_instance"] == "college"
    assert "not allowed" not in body["error"].lower()


def test_review_answers_403_when_it_is_a_real_permission_denial(monkeypatch):
    monkeypatch.setattr(
        web.svc, "get_quiz_attempt_review",
        lambda *a, **k: {"status": "error",
                         "reason": "[nopermissions] Review your own attempts"})
    monkeypatch.setattr(web, "_attempt_quiz_elsewhere", lambda aid, inst: None)
    r = _client().get("/api/quizzes/attempts/830454/review?instance=college")
    assert r.status_code == 403
    assert "not allowed" in r.json()["error"].lower()


def test_review_returns_markup_unchanged_on_success(monkeypatch):
    monkeypatch.setattr(
        web.svc, "get_quiz_attempt_review",
        lambda *a, **k: {"attemptid": 1, "grade": 17, "state": "finished",
                         "correct": 9, "partial": 1, "incorrect": 1,
                         "questions_total": 11,
                         "questions": [{"slot": 1, "html": "<div>x</div>"}]})
    monkeypatch.setattr(web.svc, "instance_base_url", lambda i: None)
    r = _client().get("/api/quizzes/attempts/1/review?instance=college")
    assert r.status_code == 200
    assert r.json()["grade"] == 17


def test_course_lookup_copy_does_not_name_an_mcp_tool():
    out = explain("No enrolled course matches '999999'. Open Courses to see the list.")
    assert "list_courses" not in out