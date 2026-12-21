"""Latency regression tests for /api/todo and /api/grades.

These mock the underlying moodle_client.call to sleep per-call, then
assert the endpoint still returns within budget. They exist because
the same payload shape can be produced by either a serial or parallel
implementation, and a passing behavioural test can't distinguish
between them. The latency assertion catches the regression.

Mock-no-network: every wsfunction call is monkey-patched to sleep, so
the suite never reaches Moodle.
"""
from __future__ import annotations

import time
from unittest.mock import patch

from starlette.testclient import TestClient

from lectern import instances
from lectern.moodle_client import MoodleClient
from lectern.web import app as web


def _client():
    return TestClient(web.app)


def _fake_call_factory(per_call_delay: float):
    """Return a fake MoodleClient.call that sleeps `per_call_delay`
    seconds per invocation, then returns a minimal but shape-correct
    response so the service layer doesn't crash on missing fields.

    The dict returned varies by wsfunction so the todo / grades
    pipelines see something they recognise.
    """
    def fake_call(self, wsfunction, _headers=None, **params):
        time.sleep(per_call_delay)
        if wsfunction == "core_enrol_get_users_courses":
            # enrolled_courses: produce N courses so the fan-out has
            # something to iterate over. courseid-keyed name map.
            n = int(params.get("n", 5))
            return {"courses": [
                {"id": i + 1, "fullname": f"Course {i + 1}", "shortname": f"C{i + 1}"}
                for i in range(n)
            ]}
        if wsfunction == "mod_assign_get_assignments":
            return {"courses": []}
        if wsfunction == "mod_quiz_get_quizzes_by_courses":
            return {"quizzes": []}
        if wsfunction == "gradereport_user_get_grade_items":
            return {"usergrades": []}
        return {}

    return fake_call


def _patch_moodle_client(monkeypatch, per_call_delay: float, n_courses: int = 5):
    """Monkeypatch MoodleClient.call so every wsfunction call sleeps
    `per_call_delay` seconds and returns a small canned response with
    `n_courses` enrolled courses. Returns the patched call.

    Also monkeypatches the lazy `userid` property so it doesn't try
    to call core_webservice_get_site_info through the fake (the fake
    doesn't have a canonical site-info response).
    """
    def fake_call(self, wsfunction, _headers=None, **params):
        time.sleep(per_call_delay)
        if wsfunction == "core_enrol_get_users_courses":
            # core_enrol_get_users_courses returns a bare list (NOT
            # wrapped in {"courses": ...}). The moodle_service layer
            # iterates the result directly as a list of course dicts.
            return [
                {"id": i + 1, "fullname": f"Course {i + 1}", "shortname": f"C{i + 1}"}
                for i in range(n_courses)
            ]
        if wsfunction == "core_webservice_get_site_info":
            return {"userid": 1, "sitename": "Test site"}
        if wsfunction == "mod_assign_get_assignments":
            return {"courses": []}
        if wsfunction == "mod_quiz_get_quizzes_by_courses":
            return {"quizzes": []}
        if wsfunction == "gradereport_user_get_grade_items":
            return {"usergrades": []}
        return {}

    # The userid property in MoodleClient triggers core_webservice_get_site_info
    # on first access; short-circuit it so the latency test exercises only the
    # service-layer fan-outs, not the lazy-property call.
    # A fake instance, so the test never depends on the developer's .env.
    monkeypatch.setitem(
        instances._INSTANCES, "school",
        MoodleClient("school", "https://school.example.invalid", "0" * 32),
    )
    monkeypatch.setattr(MoodleClient, "userid", property(lambda self: 1))
    monkeypatch.setattr(MoodleClient, "call", fake_call)


# ---------- /api/todo ----------


def test_todo_latency_under_1s_with_5_courses(monkeypatch):
    """With 5 enrolled courses and a 0.2s per-call delay, /api/todo
    must return in under 1s. The pre-parallel implementation would
    have been ~1s+ serial. The current implementation runs the two
    listing calls + the per-item fan-outs concurrently, so the wall
    time is dominated by one round-trip (~0.2s) plus small overhead.
    """
    _patch_moodle_client(monkeypatch, per_call_delay=0.2, n_courses=5)
    # The service-layer cache for course_names might have been hit in
    # a previous test; force a cold start so the latency assertion is
    # actually measuring the parallelisation path.
    from lectern import moodle_service
    try:
        moodle_service.enrolled_courses.cache_clear()
    except AttributeError:
        pass
    t0 = time.monotonic()
    r = _client().get("/api/todo?instance=school")
    elapsed = time.monotonic() - t0
    assert r.status_code == 200, r.text
    assert elapsed < 1.0, f"/api/todo took {elapsed:.2f}s; expected <1s (parallelisation regressed?)"


def test_todo_returns_empty_payload_with_no_assignments(monkeypatch):
    """With 5 mocked courses and no assignments/quizzes, /api/todo
    must return a well-formed empty outstanding list. Catches the
    refactor where we might have broken the empty-payload shape.
    """
    _patch_moodle_client(monkeypatch, per_call_delay=0.01, n_courses=5)
    from lectern import moodle_service
    try:
        moodle_service.enrolled_courses.cache_clear()
    except AttributeError:
        pass
    r = _client().get("/api/todo?instance=school")
    assert r.status_code == 200
    body = r.json()
    assert "outstanding" in body
    assert isinstance(body["outstanding"], list)
    assert body["outstanding"] == []


# ---------- /api/grades ----------


def test_grades_latency_under_1s_with_5_courses(monkeypatch):
    """With 5 enrolled courses and a 0.2s per-call delay, /api/grades
    must return in under 1s. The pre-cache implementation re-fetched
    every render; the current implementation hits the 5min per-course
    cache, so the second call (after the cache warm-up) is sub-100ms.
    """
    _patch_moodle_client(monkeypatch, per_call_delay=0.2, n_courses=5)
    from lectern import moodle_service
    try:
        moodle_service.enrolled_courses.cache_clear()
        moodle_service._cached_grade_items.cache_clear()
    except AttributeError:
        pass
    # Warm the cache via a first call.
    _client().get("/api/grades?instance=school")
    t0 = time.monotonic()
    r = _client().get("/api/grades?instance=school")
    elapsed = time.monotonic() - t0
    assert r.status_code == 200, r.text
    assert elapsed < 1.0, f"/api/grades (cache-warm) took {elapsed:.2f}s; expected <1s (cache regressed?)"


def test_grades_returns_empty_payload_with_no_grade_items(monkeypatch):
    """With 5 mocked courses and no grade items, /api/grades must
    return an empty list. Behavioural sanity check alongside the
    latency assertion.
    """
    _patch_moodle_client(monkeypatch, per_call_delay=0.01, n_courses=5)
    from lectern import moodle_service
    try:
        moodle_service.enrolled_courses.cache_clear()
        moodle_service._cached_grade_items.cache_clear()
    except AttributeError:
        pass
    r = _client().get("/api/grades?instance=school")
    assert r.status_code == 200
    assert r.json() == []