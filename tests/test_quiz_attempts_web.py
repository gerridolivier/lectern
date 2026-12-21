"""Tests for the quiz-attempt web routes (start/save/submit/resume).
Mock-no-network: every service function is monkey-patched, so the suite
never reaches Moodle."""
from starlette.testclient import TestClient

from lectern.web import app as web


def _client():
    return TestClient(web.app)


# ---- POST /api/quizzes/{id}/attempts -----------------------------------


def test_start_attempt_happy_path(monkeypatch):
    seen = {}

    def fake(quiz_id, instance):
        seen.update(quiz_id=quiz_id, instance=instance)
        return {"attemptid": 42, "questions": [{"slot": 1, "type": "multichoice"}]}

    monkeypatch.setattr(web.svc, "start_quiz_attempt", fake)
    r = _client().post("/api/quizzes/7/attempts?instance=school")
    assert r.status_code == 201
    assert r.json() == {"attemptid": 42, "questions": [{"slot": 1, "type": "multichoice"}]}
    assert seen == dict(quiz_id=7, instance="school")


def test_start_attempt_permission_denied_maps_to_403(monkeypatch):
    monkeypatch.setattr(
        web.svc,
        "start_quiz_attempt",
        lambda *a, **kw: {"status": "error", "reason": "No more attempts allowed"},
    )
    r = _client().post("/api/quizzes/1/attempts")
    assert r.status_code == 403


def test_start_attempt_validation_error_maps_to_400(monkeypatch):
    monkeypatch.setattr(
        web.svc,
        "start_quiz_attempt",
        lambda *a, **kw: {"status": "error", "reason": "Quiz is closed"},
    )
    r = _client().post("/api/quizzes/1/attempts")
    assert r.status_code == 400


# ---- PATCH /api/quizzes/attempts/{attemptid} --------------------------


def test_save_answers_happy_path(monkeypatch):
    seen = {}

    def fake(attempt_id, answers, finish, instance):
        seen.update(attempt_id=attempt_id, answers=answers, finish=finish, instance=instance)
        return {"status": "saved", "attempt_id": attempt_id, "warnings": []}

    monkeypatch.setattr(web.svc, "save_quiz_answers", fake)
    r = _client().patch(
        "/api/quizzes/attempts/99?instance=school",
        json={"answers": [{"slot": 1, "value": "42"}], "finish": False},
    )
    assert r.status_code == 200
    assert r.json()["status"] == "saved"
    assert seen == dict(
        attempt_id=99, answers=[{"slot": 1, "value": "42"}], finish=False, instance="school"
    )


def test_save_answers_finish_true_is_passed_through(monkeypatch):
    seen = {}

    def fake(attempt_id, answers, finish, instance):
        seen["finish"] = finish
        return {"status": "saved", "attempt_id": attempt_id, "warnings": []}

    monkeypatch.setattr(web.svc, "save_quiz_answers", fake)
    r = _client().patch(
        "/api/quizzes/attempts/99",
        json={"answers": [{"slot": 1, "value": "x"}], "finish": True},
    )
    assert r.status_code == 200
    assert seen["finish"] is True


def test_save_answers_invalid_body_returns_400(monkeypatch):
    # Real service raises ValueError on bad shape; the route maps that
    # to 400 via _error_response. Verify the contract, not the
    # internals: an exception from the service surfaces as 4xx, not 5xx.
    def fake(*a, **kw):
        raise ValueError("answers must be a list of {slot, value} or {name, value} objects")
    monkeypatch.setattr(web.svc, "save_quiz_answers", fake)
    r = _client().patch("/api/quizzes/attempts/99", json={"answers": "not-a-list"})
    assert r.status_code == 400
    assert "list" in r.json()["error"]


def test_save_answers_service_error_maps_to_400(monkeypatch):
    monkeypatch.setattr(
        web.svc,
        "save_quiz_answers",
        lambda *a, **kw: {"status": "error", "reason": "answers must be a list"},
    )
    r = _client().patch("/api/quizzes/attempts/99", json={"answers": []})
    assert r.status_code == 400


# ---- POST /api/quizzes/attempts/{attemptid}/submit --------------------


def test_submit_happy_path(monkeypatch):
    seen = {}

    def fake(attempt_id, instance):
        seen.update(attempt_id=attempt_id, instance=instance)
        return {"attempt_id": attempt_id, "state": "finished", "grade": 8.5, "warnings": []}

    monkeypatch.setattr(web.svc, "submit_quiz_attempt", fake)
    r = _client().post("/api/quizzes/attempts/99/submit?instance=school")
    assert r.status_code == 200
    assert r.json()["grade"] == 8.5
    assert seen == dict(attempt_id=99, instance="school")


def test_submit_permission_denied_maps_to_403(monkeypatch):
    monkeypatch.setattr(
        web.svc,
        "submit_quiz_attempt",
        lambda *a, **kw: {"status": "error", "reason": "permission denied"},
    )
    r = _client().post("/api/quizzes/attempts/99/submit")
    assert r.status_code == 403


# ---- GET /api/quizzes/attempts/{attemptid} ----------------------------


def test_get_attempt_passes_through(monkeypatch):
    seen = {}

    def fake(attempt_id, instance):
        seen.update(attempt_id=attempt_id, instance=instance)
        return {"attemptid": attempt_id, "state": "inprogress", "questions": [{"slot": 1}]}

    monkeypatch.setattr(web.svc, "get_quiz_attempt", fake)
    r = _client().get("/api/quizzes/attempts/99?instance=school")
    assert r.status_code == 200
    assert r.json()["state"] == "inprogress"
    assert seen == dict(attempt_id=99, instance="school")


def test_get_attempt_default_instance(monkeypatch):
    seen = {}

    def fake(attempt_id, instance):
        seen["instance"] = instance
        return {"attemptid": attempt_id}

    monkeypatch.setattr(web.svc, "get_quiz_attempt", fake)
    _client().get("/api/quizzes/attempts/99")
    assert seen["instance"] == web.svc.DEFAULT_INSTANCE
