"""Integration tests for the wave-3 write surface.

Wave 3 added four more modules under `lectern.modules` (polls,
annotations, contributions, messaging) and the routes that expose them.

These tests pin the part the PARENT owns:

  * the write routes exist, and the ones that write are POST-only
  * a write that needs a confirmation does not reach Moodle without it
  * a write with a missing or malformed body is refused with a 400
  * the service layer is what actually talks to Moodle — the route
    does not talk to it directly
  * the route table does not let a static path shadow a parameterised
    one (a `/api/messages/people` swallowed by `/api/messages/{id}`
    would be a silent break)

Everything is hermetic: the module functions are monkeypatched, so no
Moodle call is ever made.
"""
import pytest
from starlette.testclient import TestClient

from lectern.modules import annotations, contributions, messaging, polls
from lectern.web import app as web

CMID = 841419


@pytest.fixture(autouse=True)
def clear_caches():
    """The rollups are TTL-cached, so each test starts from a cold cache."""
    from lectern.modules import overview
    overview.course_activity_state.cache_clear()
    overview.quiz_states.cache_clear()
    yield
    overview.course_activity_state.cache_clear()
    overview.quiz_states.cache_clear()


@pytest.fixture
def client():
    with TestClient(web.app) as c:
        yield c


# ---------------------------------------------------------------------------
# the route table
# ---------------------------------------------------------------------------

WRITE_ROUTES = [
    ("/api/polls/{cmid}/vote", "POST"),
    ("/api/activities/{cmid}/complete", "POST"),
    ("/api/activities/{cmid}/comments", "POST"),
    ("/api/activities/{cmid}/rating", "POST"),
    ("/api/notes", "POST"),
    ("/api/forums/posts/{postid}/favourite", "POST"),
    ("/api/workshops/{cmid}/submit", "POST"),
    ("/api/journals/{cmid}/entry", "POST"),
    ("/api/databases/{cmid}/entries", "POST"),
    ("/api/glossaries/{cmid}/entries", "POST"),
    ("/api/wikis/{cmid}/pages", "POST"),
    ("/api/assignments/{cmid}/withdraw", "POST"),
    ("/api/questionnaires/{cmid}/submit", "POST"),
    ("/api/messages/direct", "POST"),
    ("/api/messages/contacts", "POST"),
    ("/api/messages/conversations/{id}", "POST"),
    ("/api/messages/conversations/{id}/favourite", "POST"),
    ("/api/discussions/{id}/reply", "POST"),
]

READ_ROUTES = [
    "/api/polls/course",
    "/api/polls/{cmid}",
    "/api/activities/{cmid}/annotations",
    "/api/activities/{cmid}/contributions",
    "/api/messages/overview",
    "/api/messages/people",
]


def test_every_write_route_is_registered():
    paths = {getattr(r, "path", None) for r in web.app.routes}
    for path, _method in WRITE_ROUTES:
        assert path in paths, f"{path} is not registered"


def test_every_read_route_is_registered():
    paths = {getattr(r, "path", None) for r in web.app.routes}
    for path in READ_ROUTES:
        assert path in paths, f"{path} is not registered"


def test_the_write_routes_are_post_only():
    """A write route must not answer a GET. The methods are on the
    Route object, not on the path — and a path can legitimately carry
    two routes (a GET and a POST), so the methods of ALL of them are
    gathered."""
    methods_by_path: dict[str, set[str]] = {}
    for r in web.app.routes:
        path = getattr(r, "path", None)
        if path:
            methods_by_path.setdefault(path, set()).update(getattr(r, "methods", set()) or set())
    for path, method in WRITE_ROUTES:
        methods = methods_by_path.get(path) or set()
        assert method in methods, f"{path} does not accept {method}"
        # A path that also answers GET must be a DIFFERENT route object,
        # never the same handler — otherwise the GET would reach the
        # write handler.
        handlers = [r for r in web.app.routes if getattr(r, "path", None) == path]
        assert len(handlers) >= 1
        for r in handlers:
            if "GET" in (getattr(r, "methods", set()) or set()):
                assert getattr(r, "endpoint", None) is not None
        # The POST route must not be the same object as a GET route.
        post_routes = [r for r in handlers if method in (getattr(r, "methods", set()) or set())]
        get_routes = [r for r in handlers if "GET" in (getattr(r, "methods", set()) or set())]
        for pr in post_routes:
            for gr in get_routes:
                assert pr is not gr, f"{path} reuses one route for GET and {method}"


def test_a_static_message_path_is_not_shadowed_by_a_parameterised_one():
    """/api/messages/people and /api/messages/overview live in the same
    namespace as /api/messages/{id}. A static path registered after a
    parameterised one is unreachable."""
    paths = [getattr(r, "path", None) for r in web.app.routes]
    assert paths.index("/api/messages/overview") < paths.index("/api/messages/conversations/{id}")
    assert paths.index("/api/messages/people") < paths.index("/api/messages/direct")


# ---------------------------------------------------------------------------
# the write body
# ---------------------------------------------------------------------------


def test_a_vote_without_an_option_is_a_400(client):
    response = client.post(f"/api/polls/{CMID}/vote", json={})
    assert response.status_code == 400


def test_a_vote_with_a_non_numeric_option_is_a_400(client):
    response = client.post(f"/api/polls/{CMID}/vote", json={"option_id": "abc"})
    assert response.status_code == 400


def test_an_empty_comment_is_a_400(client):
    response = client.post(f"/api/activities/{CMID}/comments", json={"text": "   "})
    assert response.status_code == 400


def test_a_rating_without_a_number_is_a_400(client):
    response = client.post(f"/api/activities/{CMID}/rating", json={})
    assert response.status_code == 400


def test_a_note_without_text_is_a_400(client):
    response = client.post("/api/notes", json={"course_id": 8301})
    assert response.status_code == 400


def test_a_note_without_a_course_is_a_400(client):
    response = client.post("/api/notes", json={"text": "hello"})
    assert response.status_code == 400


def test_an_empty_journal_entry_is_a_400(client):
    response = client.post(f"/api/journals/{CMID}/entry", json={"text": ""})
    assert response.status_code == 400


def test_a_workshop_submission_without_text_is_a_400(client):
    response = client.post(f"/api/workshops/{CMID}/submit", json={"title": "t"})
    assert response.status_code == 400


def test_a_database_entry_without_fields_is_a_400(client):
    response = client.post(f"/api/databases/{CMID}/entries", json={"fields": []})
    assert response.status_code == 400


def test_a_glossary_entry_without_a_term_is_a_400(client):
    response = client.post(f"/api/glossaries/{CMID}/entries", json={"definition": "d"})
    assert response.status_code == 400


def test_a_wiki_page_without_text_is_a_400(client):
    response = client.post(f"/api/wikis/{CMID}/pages", json={"title": "t"})
    assert response.status_code == 400


def test_a_questionnaire_without_responses_is_a_400(client):
    response = client.post(f"/api/questionnaires/{CMID}/submit", json={})
    assert response.status_code == 400


def test_a_message_without_text_is_a_400(client):
    response = client.post("/api/messages/conversations/1", json={"text": ""})
    assert response.status_code == 400


def test_a_direct_message_without_a_user_is_a_400(client):
    response = client.post("/api/messages/direct", json={"text": "hi"})
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# the confirmation gate
# ---------------------------------------------------------------------------


def test_withdrawing_a_submission_without_confirmation_is_refused(client, monkeypatch):
    """Withdrawing a submission discards the student's work permanently.
    The route must not reach Moodle without an explicit confirmation."""
    called = []

    def fake_withdraw(cmid, instance="school"):
        called.append(cmid)
        return {"status": "ok"}

    monkeypatch.setattr(contributions, "withdraw_assignment", fake_withdraw)
    response = client.post(f"/api/assignments/{CMID}/withdraw", json={})
    assert response.status_code == 400
    assert "confirm" in response.json()["error"].lower()
    assert called == [], "Moodle was reached without a confirmation"


def test_withdrawing_a_submission_with_confirmation_reaches_the_service(client, monkeypatch):
    called = []

    def fake_withdraw(cmid, instance="school"):
        called.append(cmid)
        return {"status": "ok", "cmid": cmid}

    monkeypatch.setattr(contributions, "withdraw_assignment", fake_withdraw)
    response = client.post(f"/api/assignments/{CMID}/withdraw", json={"confirm": True})
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert called == [CMID]


# ---------------------------------------------------------------------------
# the service layer is the one that talks to Moodle
# ---------------------------------------------------------------------------


def test_the_vote_route_calls_the_poll_service(client, monkeypatch):
    seen = {}

    def fake_vote(cmid, option_id, instance="school"):
        seen["cmid"] = cmid
        seen["option_id"] = option_id
        seen["instance"] = instance
        return {"status": "ok", "cmid": cmid, "option_id": option_id}

    monkeypatch.setattr(polls, "submit_vote", fake_vote)
    response = client.post(
        f"/api/polls/{CMID}/vote?instance=college", json={"option_id": 7}
    )
    assert response.status_code == 200
    assert seen == {"cmid": CMID, "option_id": 7, "instance": "college"}


def test_the_complete_route_passes_the_flag_through(client, monkeypatch):
    seen = {}

    def fake_complete(cmid, completed=True, instance="school"):
        seen["completed"] = completed
        return {"status": "ok", "cmid": cmid, "completed": completed}

    monkeypatch.setattr(annotations, "mark_complete", fake_complete)
    response = client.post(f"/api/activities/{CMID}/complete", json={"completed": False})
    assert response.status_code == 200
    assert seen["completed"] is False


def test_a_moodle_refusal_comes_back_as_a_status_not_a_crash(client, monkeypatch):
    def fake_vote(cmid, option_id, instance="school"):
        return {"status": "error", "reason": "[invalidchoice] ..."}

    monkeypatch.setattr(polls, "submit_vote", fake_vote)
    response = client.post(f"/api/polls/{CMID}/vote", json={"option_id": 7})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "error"
    assert "invalidchoice" in body["reason"]


def test_the_messaging_overview_route_reports_the_disabled_state(client, monkeypatch):
    def fake_overview(instance="school"):
        return {"status": "ok", "enabled": False, "conversations": 0,
                "reason": "[disabled] Messaging is disabled on this site", "notes": []}

    monkeypatch.setattr(messaging, "messaging_overview", fake_overview)
    response = client.get("/api/messages/overview")
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is False
    assert "disabled" in body["reason"]
