"""Tests for the write routes (forum reply,
forum new-topic, course favourite toggle, bulk mark-all-read). All
service functions are monkey-patched; the suite never reaches Moodle.
"""
import json

from starlette.testclient import TestClient

from lectern.web import app as web


def _client():
    return TestClient(web.app)


# ---- POST /api/forums/{id}/discussions (new topic) ---------------------


def test_new_topic_happy_path(monkeypatch):
    seen = {}

    def fake(forum_id, subject, message, instance):
        seen.update(forum_id=forum_id, subject=subject, message=message, instance=instance)
        return {"status": "created", "discussion_id": 42, "warnings": []}

    monkeypatch.setattr(web.svc, "add_forum_discussion", fake)
    r = _client().post(
        "/api/forums/7/discussions?instance=school",
        json={"subject": "Hello", "message": "World"},
    )
    assert r.status_code == 201
    assert r.json() == {"status": "created", "discussion_id": 42, "warnings": []}
    assert seen == dict(forum_id=7, subject="Hello", message="World", instance="school")


def test_new_topic_permission_denied_maps_to_403(monkeypatch):
    monkeypatch.setattr(
        web.svc,
        "add_forum_discussion",
        lambda *a, **kw: {"status": "error", "reason": "Moodle refused to create the discussion (permission denied?)"},
    )
    r = _client().post("/api/forums/1/discussions", json={"subject": "S", "message": "M"})
    assert r.status_code == 403
    assert r.json()["status"] == "error"


def test_new_topic_validation_error_maps_to_400(monkeypatch):
    monkeypatch.setattr(
        web.svc,
        "add_forum_discussion",
        lambda *a, **kw: {"status": "error", "reason": "subject must not be empty"},
    )
    r = _client().post("/api/forums/1/discussions", json={"subject": "", "message": "x"})
    assert r.status_code == 400


def test_new_topic_invalid_json_returns_400(monkeypatch):
    # Service should not be called at all — the route validates the body
    # shape first. Patch to an exploding function and verify it wasn't hit.
    monkeypatch.setattr(web.svc, "add_forum_discussion", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("svc called")))
    r = _client().post("/api/forums/1/discussions", json="not-an-object")
    assert r.status_code == 400


# ---- POST /api/discussions/{id}/posts (reply) ---------------------------


def test_reply_happy_path(monkeypatch):
    seen = {}

    def fake(discussion_id, message, parent_post_id, instance):
        seen.update(discussion_id=discussion_id, message=message, parent_post_id=parent_post_id, instance=instance)
        return {"status": "created", "post_id": 99, "warnings": []}

    monkeypatch.setattr(web.svc, "add_forum_post", fake)
    r = _client().post(
        "/api/discussions/5/posts?instance=school",
        json={"message": "thanks!", "parent_post_id": 0},
    )
    assert r.status_code == 201
    assert r.json() == {"status": "created", "post_id": 99, "warnings": []}
    assert seen == dict(discussion_id=5, message="thanks!", parent_post_id=0, instance="school")


def test_reply_defaults_parent_post_id_to_zero(monkeypatch):
    seen = {}

    def fake(discussion_id, message, parent_post_id, instance):
        seen["parent_post_id"] = parent_post_id
        return {"status": "created", "post_id": 1, "warnings": []}

    monkeypatch.setattr(web.svc, "add_forum_post", fake)
    r = _client().post("/api/discussions/5/posts", json={"message": "hi"})
    assert r.status_code == 201
    assert seen["parent_post_id"] == 0


def test_reply_permission_denied_maps_to_403(monkeypatch):
    monkeypatch.setattr(
        web.svc,
        "add_forum_post",
        lambda *a, **kw: {"status": "error", "reason": "Moodle refused to add the post (permission denied?)"},
    )
    r = _client().post("/api/discussions/1/posts", json={"message": "x"})
    assert r.status_code == 403


def test_reply_empty_message_passes_through_to_service(monkeypatch):
    # The route doesn't second-guess the service's validation — empty
    # messages are a normal user error path that the service handles with
    # a clear ValueError reason.
    seen = {}

    def fake(discussion_id, message, parent_post_id, instance):
        seen["message"] = message
        return {"status": "error", "reason": "message must not be empty"}

    monkeypatch.setattr(web.svc, "add_forum_post", fake)
    r = _client().post("/api/discussions/1/posts", json={"message": ""})
    assert r.status_code == 400
    assert seen["message"] == ""


# ---- POST /api/courses/{id}/favourite ----------------------------------


def test_favourite_star(monkeypatch):
    seen = {}

    def fake(course_id, favourite, instance):
        seen.update(course_id=course_id, favourite=favourite, instance=instance)
        return {"course_id": course_id, "favourited": favourite}

    monkeypatch.setattr(web.svc, "set_course_favourite", fake)
    r = _client().post(
        "/api/courses/12/favourite?instance=school",
        json={"favourite": True},
    )
    assert r.status_code == 200
    assert r.json() == {"course_id": 12, "favourited": True}
    assert seen == dict(course_id=12, favourite=True, instance="school")


def test_favourite_unstar(monkeypatch):
    seen = {}

    def fake(course_id, favourite, instance):
        seen.update(course_id=course_id, favourite=favourite)
        return {"course_id": course_id, "favourited": favourite}

    monkeypatch.setattr(web.svc, "set_course_favourite", fake)
    r = _client().post("/api/courses/12/favourite", json={"favourite": False})
    assert r.status_code == 200
    assert r.json()["favourited"] is False
    assert seen["favourite"] is False


def test_favourite_defaults_to_true_when_body_is_empty_object(monkeypatch):
    """The star button sends {favourite: next} explicitly, but a stray
    request with {} (or no body at all) should still toggle ON rather
    than crash, matching the route's contract for 'no body = star on'."""
    seen = {}

    def fake(course_id, favourite, instance):
        seen["favourite"] = favourite
        return {"course_id": course_id, "favourited": favourite}

    monkeypatch.setattr(web.svc, "set_course_favourite", fake)
    r = _client().post("/api/courses/12/favourite", json={})
    assert r.status_code == 200
    assert seen["favourite"] is True


# ---- POST /api/notifications/mark-all-read -----------------------------


def test_mark_all_read_calls_service(monkeypatch):
    seen = {}

    def fake(instance):
        seen["instance"] = instance
        return {"status": "ok", "count": 7}

    monkeypatch.setattr(web.svc, "mark_all_notifications_read", fake)
    r = _client().post("/api/notifications/mark-all-read?instance=college")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "count": 7}
    assert seen == {"instance": "college"}


def test_mark_all_read_default_instance(monkeypatch):
    seen = {}

    def fake(instance):
        seen["instance"] = instance
        return {"status": "ok", "count": 0}

    monkeypatch.setattr(web.svc, "mark_all_notifications_read", fake)
    r = _client().post("/api/notifications/mark-all-read")
    assert r.status_code == 200
    # No ?instance= → falls back to svc.DEFAULT_INSTANCE (school).
    assert seen["instance"] == web.svc.DEFAULT_INSTANCE


# ---- /api/courses surface change (isfavourite) -------------------------


def test_courses_list_includes_isfavourite(monkeypatch):
    monkeypatch.setattr(
        web.svc,
        "list_courses",
        lambda instance: [
            {"id": 1, "shortname": "CS101", "fullname": "Intro CS", "visible": True, "isfavourite": True},
            {"id": 2, "shortname": "MATH", "fullname": "Maths", "visible": True, "isfavourite": False},
        ],
    )
    r = _client().get("/api/courses")
    assert r.status_code == 200
    courses = r.json()
    assert courses[0]["isfavourite"] is True
    assert courses[1]["isfavourite"] is False


def test_courses_list_isfavourite_defaults_when_missing(monkeypatch):
    """Older backends may omit isfavourite entirely; the route should
    surface a strict boolean (False) rather than None / missing key.

    This test exercises the REAL list_courses (not a mock) with a fake
    `enrolled_courses` that returns a row without the field — verifies
    the service-layer normalisation, not the route passthrough."""
    monkeypatch.setattr(
        web.svc,
        "enrolled_courses",
        lambda instance: [{"id": 1, "shortname": "x", "fullname": "X", "visible": 1}],
    )
    r = _client().get("/api/courses")
    courses = r.json()
    assert courses[0]["isfavourite"] is False


# ---- /api/quizzes surface change (in_progress_attempt_id) --------------


def test_quizzes_list_surfaces_in_progress_attempt_id(monkeypatch):
    """list_quizzes now surfaces the in-progress attempt id so the
    dashboard's Resume button can GET /attempts/{id} instead of
    POSTing a fresh start (which would create a new attempt row)."""
    monkeypatch.setattr(
        web.svc,
        "list_quizzes",
        lambda **kw: [
            {
                "id": 1, "name": "Quiz A", "course": "C1", "course_id": 10,
                "in_progress": True,
                "in_progress_attempt_id": 99,  # the new field
                "attempts_taken": 1, "finished": 0,
            },
            {
                "id": 2, "name": "Quiz B", "course": "C1", "course_id": 10,
                "in_progress": False,
                "in_progress_attempt_id": None,
                "attempts_taken": 0, "finished": 0,
            },
        ],
    )
    r = _client().get("/api/quizzes")
    qs = r.json()
    assert qs[0]["in_progress_attempt_id"] == 99
    assert qs[1]["in_progress_attempt_id"] is None


def test_quizzes_list_no_in_progress_attempt_when_no_attempts(monkeypatch):
    """If the user has never started this quiz, in_progress_attempt_id
    must be null (not missing) so the UI can distinguish Resume from
    Start cleanly."""
    monkeypatch.setattr(
        web.svc,
        "list_quizzes",
        lambda **kw: [{
            "id": 1, "name": "Quiz", "course": "C", "course_id": 10,
            "in_progress": False,
            "in_progress_attempt_id": None,
            "attempts_taken": 0, "finished": 0,
        }],
    )
    r = _client().get("/api/quizzes")
    qs = r.json()
    assert "in_progress_attempt_id" in qs[0]
    assert qs[0]["in_progress_attempt_id"] is None


# ---- /api/quizzes/attempts/{id}/summary ---------------------------------


def test_attempt_summary_route_returns_service_result(monkeypatch):
    """The attempt page polls this for its live "N of M answered" bar."""
    monkeypatch.setattr(
        web.svc,
        "get_quiz_attempt_summary",
        lambda attempt_id, instance=None: {
            "attemptid": attempt_id, "totalunanswered": 2,
            "questions_total": 4, "by_state": {"answersaved": 2, "notyetanswered": 2},
            "questions": [],
        },
    )
    r = _client().get("/api/quizzes/attempts/99/summary")
    body = r.json()
    assert r.status_code == 200
    assert body["attemptid"] == 99
    assert body["totalunanswered"] == 2


def test_attempt_summary_route_passes_service_error_through(monkeypatch):
    """A closed quiz returns the service's {"status":"error"} envelope
    rather than a 500 — the UI hides the progress bar and carries on."""
    monkeypatch.setattr(
        web.svc,
        "get_quiz_attempt_summary",
        lambda attempt_id, instance=None: {
            "status": "error",
            "reason": "[attempterror] You are not allowed to attempt this quiz at this time",
        },
    )
    r = _client().get("/api/quizzes/attempts/99/summary")
    assert r.json()["status"] == "error"


# ---- question-image proxy ----------------------------------------------


def test_pluginfile_src_is_rewritten_to_the_proxy(monkeypatch):
    """Moodle emits ABSOLUTE pluginfile URLs. They must be repointed at
    lectern-web's own /api/moodle-file, which authenticates with the server
    token — the sandboxed question iframe has no Moodle session cookie."""
    monkeypatch.setattr(web.svc, "instance_base_url", lambda inst: "https://moodle.example")
    qs = [{
        "slot": 1,
        "html": (
            '<img src="https://moodle.example/pluginfile.php/12/question/questiontext/1/2/a.jpg">'
            '<img src="https://cdn.example/mathjax.js">'
            '<img src="https://moodle.example/theme/image.php/remui/i/unflagged">'
        ),
    }]
    web._rewrite_question_images(qs, "school", "http://127.0.0.1:8812")
    html = qs[0]["html"]
    assert 'src="http://127.0.0.1:8812/api/moodle-file?path=pluginfile.php%2F12' in html
    # A foreign host is NOT proxied — this is a file proxy, not a fetcher.
    assert "cdn.example/mathjax.js" in html
    # Non-pluginfile Moodle assets stay pointed at Moodle.
    assert "theme/image.php/remui/i/unflagged" in html


def test_proxy_url_is_absolute_not_root_relative(monkeypatch):
    """The question iframe carries <base href="https://moodle…">, and a
    src starting with "/" resolves against the BASE's origin — so a
    root-relative /api/moodle-file would be fetched from Moodle and 404.
    The rewrite must spell out the full lectern-web origin."""
    monkeypatch.setattr(web.svc, "instance_base_url", lambda inst: "https://moodle.example")
    qs = [{"html": '<img src="https://moodle.example/pluginfile.php/1/x.jpg">'}]
    web._rewrite_question_images(qs, "school", "http://127.0.0.1:8812/")
    assert 'src="/api/moodle-file' not in qs[0]["html"]
    assert qs[0]["html"].startswith('<img src="http://127.0.0.1:8812/api/moodle-file')


def test_rewrite_ignores_questions_without_images():
    qs = [{"slot": 1, "html": "<div>just text</div>"}, {"slot": 2}]
    web._rewrite_question_images(qs, "school", "http://127.0.0.1:8812")
    assert qs[0]["html"] == "<div>just text</div>"
    assert qs[1] == {"slot": 2}


def test_moodle_file_rejects_non_pluginfile_paths():
    """The proxy must not become a general fetcher."""
    for bad in ("https://evil.example/x", "../../etc/passwd", "theme/styles.php"):
        r = _client().get(f"/api/moodle-file?path={bad}&instance=school")
        assert r.status_code == 400, bad


def test_moodle_file_rejects_traversal_in_a_pluginfile_path():
    r = _client().get(
        "/api/moodle-file?path=pluginfile.php/../../webservice/rest/server.php&instance=school"
    )
    assert r.status_code == 400


# ---- Moodle PARAM_BOOL encoding (client-level) --------------------------


def test_flatten_encodes_python_bools_as_1_and_0():
    """httpx form-encodes True as "True"; Moodle's PARAM_BOOL rejects
    that with [invalidparameter]. _flatten coerces at the source so no
    call site has to remember — this bit finishattempt and forcenew."""
    from lectern.moodle_client import _flatten
    assert _flatten({"finishattempt": True}) == {"finishattempt": "1"}
    assert _flatten({"finishattempt": False}) == {"finishattempt": "0"}
    assert _flatten({"a": [True, False]}) == {"a[0]": "1", "a[1]": "0"}
    # nested dict-inside-list (the shape Moodle's `data` param takes)
    assert _flatten({"data": [{"x": True}]}) == {"data[0][x]": "1"}
    # non-bools pass through untouched
    assert _flatten({"n": 5, "s": "yes"}) == {"n": 5, "s": "yes"}


def test_service_error_body_carries_an_error_key():
    """The SPA's api() reads body.error; without it the user saw a bare
    "Request failed (400)" instead of Moodle's actual reason. Both keys
    must be present — `reason` is what quizErrorText pattern-matches."""
    from starlette.responses import JSONResponse
    r = web._service_error_response(
        {"status": "error", "reason": "[requireloginerror] Course or activity not accessible."}, 400
    )
    assert isinstance(r, JSONResponse) and r.status_code == 400
    body = json.loads(bytes(r.body))
    assert body["error"].startswith("[requireloginerror]")
    assert body["reason"] == body["error"]
    assert body["status"] == "error"


def test_start_attempt_error_status_is_readable_through_the_api(monkeypatch):
    """End-to-end through the route: a service error must come back with
    both an HTTP status and a body the frontend can display."""
    monkeypatch.setattr(
        web.svc, "start_quiz_attempt",
        lambda quiz_id, instance=None: {"status": "error", "reason": "[attemptstillinprogress] Attempt still in progress"},
    )
    r = _client().post("/api/quizzes/1/attempts?instance=school")
    assert r.status_code == 403          # reason contains "attempt"
    assert "attemptstillinprogress" in r.json()["error"]


def test_wrong_instance_start_names_the_right_instance(monkeypatch):
    """Quiz ids only mean something on the instance that owns them, and
    the ranges overlap between sites — so a "not accessible" refusal
    should say WHICH instance, not just fail."""
    monkeypatch.setattr(
        web.svc, "start_quiz_attempt",
        lambda quiz_id, instance=None: {"status": "error",
                                        "reason": "[requireloginerror] Course or activity not accessible."},
    )
    monkeypatch.setattr(
        web.svc, "find_quiz_elsewhere",
        lambda quiz_id, not_instance: {"instance": "college", "name": "Quiz 10"},
    )
    r = _client().post("/api/quizzes/4408/attempts?instance=school")
    assert r.status_code == 409
    body = r.json()
    assert "belongs to college" in body["error"]
    assert body["status"] == "error"


def test_wrong_instance_lookup_returns_none_when_id_is_unknown(monkeypatch):
    monkeypatch.setattr(web.svc, "get_instance", lambda n: (_ for _ in ()).throw(ValueError(n)))
    assert web.svc.find_quiz_elsewhere(999999, "school") is None


def test_resolve_quiz_instance_route(monkeypatch):
    monkeypatch.setattr(web.svc, "resolve_quiz_instance", lambda qid: "college" if str(qid) == "4409" else None)
    assert _client().get("/api/resolve-quiz-instance?id=4409").json() == {"instance": "college"}
    assert _client().get("/api/resolve-quiz-instance?id=1").json() == {"instance": None}


def test_start_without_an_instance_resolves_the_owner(monkeypatch):
    """A start with no `instance` must ask which Moodle owns the quiz
    rather than assuming school — a stale hash (deep link, reload, or
    any hash written before the instance was in the URL) silently sends an
    college quiz to school and fails with "not accessible"."""
    seen = {}
    monkeypatch.setattr(web.svc, "resolve_quiz_instance", lambda qid: "college")
    monkeypatch.setattr(web.svc, "start_quiz_attempt",
                        lambda quiz_id, instance=None: seen.update(
                            quiz_id=quiz_id, instance=instance) or
                        {"status": "started", "attemptid": 7, "state": "inprogress",
                         "questions": [], "page_count": 1, "warnings": []})
    r = _client().post("/api/quizzes/4409/attempts")   # note: no ?instance=
    assert r.status_code == 201
    assert seen["instance"] == "college"


def test_start_with_an_explicit_instance_skips_the_lookup(monkeypatch):
    def _boom(qid):
        raise AssertionError("should not resolve when instance is given")
    monkeypatch.setattr(web.svc, "resolve_quiz_instance", _boom)
    monkeypatch.setattr(web.svc, "start_quiz_attempt",
                        lambda quiz_id, instance=None: {"status": "started", "attemptid": 1,
                                                         "state": "inprogress", "questions": [],
                                                         "page_count": 1, "warnings": []})
    assert _client().post("/api/quizzes/4409/attempts?instance=college").status_code == 201
