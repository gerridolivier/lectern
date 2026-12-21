"""Integration tests for the wave-2 per-activity state surface.

Wave 2 added five family modules under `lectern.modules` (quiz_extras,
progress, submissions, feedback, social) and one parent-owned rollup,
`lectern.modules.overview`, that joins them by cmid so the dashboard can
put a single state line on every activity card.

These tests pin the ROLLUP's contract, which is the part the parent owns:

  * the state vocabulary is exactly six words, and a family's own word
    ("not attempted", "finished", "submitted") maps onto one of them
  * every activity in the course gets a row, even when no family knows
    anything about it
  * one family's refusal never empties the join
  * the counts tally over the six states
  * the routes serve the rollup, and the route table does not let a
    static path shadow a parameterised one

Everything here is hermetic: each family is monkeypatched with a canned
payload, so no Moodle call is ever made.
"""
import pytest
from starlette.testclient import TestClient

from lectern.modules import overview
from lectern.web import app as web


# ---------------------------------------------------------------------------
# fixture data
# ---------------------------------------------------------------------------

COURSE_ID = 101

# A course with one activity of each kind the rollup knows about.
CONTENTS = [
    {
        "id": 1,
        "name": "Week 1",
        "summary": "",
        "modules": [
            {"id": 11, "name": "Reading quiz", "modname": "quiz"},
            {"id": 12, "name": "Problem set", "modname": "assign"},
            {"id": 13, "name": "Course survey", "modname": "feedback"},
            {"id": 14, "name": "Group project", "modname": "workshop"},
            {"id": 15, "name": "Lesson 1", "modname": "lesson"},
            {"id": 16, "name": "Handbook", "modname": "page"},
        ],
    }
]

QUIZZ_RESULT = {
    "status": "ok",
    "course_id": COURSE_ID,
    "quizzes": [
        {
            "cmid": 11,
            "instance": 900,
            "name": "Reading quiz",
            "best_grade": 8.0,
            "max_grade": 10.0,
            "num_attempts": 2,
            "timeopen": 0,
            "timeclose": 0,
            "open": False,
            "window": "Closed — the quiz window has passed",
        }
    ],
    "notes": [],
}

ASSIGNMENT_RESULT = {
    "status": "ok",
    "assignments": [
        {
            "cmid": 12,
            "instance": 901,
            "courseid": COURSE_ID,
            "name": "Problem set",
            "submitted": True,
            "submitted_at": 1_700_000_000,
            "grade": None,
            "maxgrade": 100.0,
            "feedback": "",
            "state": "submitted",
            "due": 1_700_000_000,
        }
    ],
    "notes": [],
}

FEEDBACK_RESULT = {
    "status": "ok",
    "course_id": COURSE_ID,
    "feedbacks": [
        {"cmid": 13, "name": "Course survey", "completed": True,
         "completed_at": 1_700_000_000, "answered": 3, "total": 3}
    ],
    "notes": [],
}

SUBMISSION_RESULT = {
    "status": "ok",
    "course_id": COURSE_ID,
    "activities": [
        {"cmid": 14, "name": "Group project", "modname": "workshop",
         "state": "submitted", "detail": "Submitted 3 days ago"}
    ],
    "notes": [],
}

LESSON_RESULT = {
    "status": "ok",
    "course_id": COURSE_ID,
    "lessons": [
        {"cmid": 15, "instance": 902, "name": "Lesson 1", "pages_total": 5,
         "pages_viewed": 2, "attempt_status": "inprogress", "grade": None,
         "max_grade": None, "last_seen": 1_700_000_000}
    ],
    "notes": [],
}

H5P_RESULT = {"status": "ok", "course_id": COURSE_ID, "activities": [], "notes": []}
SCORM_RESULT = {"status": "ok", "course_id": COURSE_ID, "scorms": [], "notes": []}

SOCIAL_RESULT = {
    "status": "ok",
    "course_id": COURSE_ID,
    "activities": [
        {"cmid": 16, "name": "Handbook", "comment_count": 3,
         "rating_average": None, "has_note": False}
    ],
    "notes": [],
}


@pytest.fixture(autouse=True)
def clear_caches():
    """The rollups are TTL-cached, so each test starts from a cold cache."""
    overview.course_activity_state.cache_clear()
    overview.quiz_states.cache_clear()
    yield
    overview.course_activity_state.cache_clear()
    overview.quiz_states.cache_clear()


@pytest.fixture
def patched(monkeypatch):
    """Every family answers with its canned payload."""
    monkeypatch.setattr(overview, "resolve_course", lambda ref, inst: COURSE_ID)
    monkeypatch.setattr(overview, "get_course_contents",
                        lambda cid, instance: CONTENTS)
    monkeypatch.setattr(overview, "list_assignments_detailed",
                        lambda instance: ASSIGNMENT_RESULT)
    monkeypatch.setattr(overview, "quiz_best_grades",
                        lambda cid, instance: QUIZZ_RESULT)
    monkeypatch.setattr(overview, "feedback_overview",
                        lambda cid, instance: FEEDBACK_RESULT)
    monkeypatch.setattr(overview, "submissions_overview",
                        lambda cid, instance: SUBMISSION_RESULT)
    monkeypatch.setattr(overview, "lesson_progress",
                        lambda cid, instance: LESSON_RESULT)
    monkeypatch.setattr(overview, "h5p_attempts",
                        lambda cid, instance: H5P_RESULT)
    monkeypatch.setattr(overview, "scorm_progress",
                        lambda cid, instance: SCORM_RESULT)
    monkeypatch.setattr(overview, "social_overview",
                        lambda cid, instance: SOCIAL_RESULT)
    return monkeypatch


# ---------------------------------------------------------------------------
# the state vocabulary
# ---------------------------------------------------------------------------


def test_the_vocabulary_is_exactly_six_states():
    assert overview.STATES == (
        "graded",
        "submitted",
        "completed",
        "in_progress",
        "not_started",
        "unknown",
    )


@pytest.mark.parametrize(
    "word,expected",
    [
        ("graded", "graded"),
        ("submitted", "submitted"),
        ("draft", "submitted"),
        ("finished", "completed"),
        ("done", "completed"),
        ("in progress", "in_progress"),
        ("in_progress", "in_progress"),
        ("not attempted", "not_started"),
        ("not_submitted", "not_started"),
        ("not submitted", "not_started"),
        ("never attempted", "not_started"),
        ("something unheard of", "unknown"),
        (None, "unknown"),
        ("", "unknown"),
    ],
)
def test_a_familys_own_word_maps_onto_the_vocabulary(word, expected):
    assert overview._normalise_state(word) == expected


# ---------------------------------------------------------------------------
# the join
# ---------------------------------------------------------------------------


def test_every_activity_gets_a_row(patched):
    result = overview.course_activity_state(COURSE_ID, instance="school")
    assert result["status"] == "ok"
    assert result["course_id"] == COURSE_ID
    cmids = [row["cmid"] for row in result["activities"]]
    # The handbook has no family state of its own, but it still gets a row.
    assert cmids == [11, 12, 13, 14, 15, 16]


def test_each_family_fills_in_its_own_activities(patched):
    result = overview.course_activity_state(COURSE_ID, instance="school")
    by_cmid = {row["cmid"]: row for row in result["activities"]}

    assert by_cmid[11]["state"] == "graded"
    assert by_cmid[11]["detail"] == "Best 8/10"
    assert by_cmid[11]["source"] == "quiz"

    assert by_cmid[12]["state"] == "submitted"
    assert by_cmid[12]["detail"] == "Submitted, awaiting mark"

    assert by_cmid[13]["state"] == "completed"
    assert by_cmid[13]["detail"] == "3/3 answered"

    assert by_cmid[14]["state"] == "submitted"
    assert by_cmid[14]["detail"] == "Submitted 3 days ago"

    assert by_cmid[15]["state"] == "in_progress"
    assert by_cmid[15]["detail"] == "2/5 pages viewed"

    # Nobody knows about the handbook, so it stays "unknown" — and the
    # social layer's comment count is surfaced as its detail.
    assert by_cmid[16]["state"] == "unknown"
    assert by_cmid[16]["detail"] == "3 comments"


def test_the_counts_tally_over_the_six_states(patched):
    result = overview.course_activity_state(COURSE_ID, instance="school")
    counts = result["counts"]
    assert counts["graded"] == 1
    assert counts["submitted"] == 2
    assert counts["completed"] == 1
    assert counts["in_progress"] == 1
    assert counts["unknown"] == 1
    assert counts["not_started"] == 0
    assert sum(counts.values()) == len(result["activities"])


def test_one_family_failing_does_not_empty_the_join(patched):
    patched.setattr(
        overview, "quiz_best_grades",
        lambda cid, instance: {"status": "error", "reason": "[invalidrecord] ..."},
    )
    result = overview.course_activity_state(COURSE_ID, instance="school")
    assert result["status"] == "ok"
    # The quiz row survives, it just has no state.
    assert len(result["activities"]) == 6
    by_cmid = {row["cmid"]: row for row in result["activities"]}
    assert by_cmid[11]["state"] == "unknown"
    # and the other families still filled in
    assert by_cmid[12]["state"] == "submitted"


def test_a_family_returning_a_rubbish_payload_is_ignored(patched):
    patched.setattr(overview, "feedback_overview", lambda cid, instance: "not a dict")
    result = overview.course_activity_state(COURSE_ID, instance="school")
    assert result["status"] == "ok"
    assert len(result["activities"]) == 6


def test_an_unresolvable_course_is_an_error_not_a_crash(patched):
    patched.setattr(
        overview, "resolve_course",
        lambda ref, inst: (_ for _ in ()).throw(ValueError("No enrolled course has id 999.")),
    )
    result = overview.course_activity_state(999, instance="school")
    assert result["status"] == "error"
    assert "No enrolled course" in result["reason"]


# ---------------------------------------------------------------------------
# quiz_states — the cross-course rollup
# ---------------------------------------------------------------------------


def test_quiz_states_spans_every_course(monkeypatch):
    monkeypatch.setattr(
        overview, "enrolled_courses",
        lambda inst: [{"id": 101, "fullname": "Intro to CS"},
                       {"id": 202, "fullname": "Calculus"}],
    )

    def fake_overview(course_id, instance):
        return {
            "status": "ok",
            "quizzes": [
                {"cmid": course_id * 10, "instance": course_id * 100,
                 "name": f"Quiz in {course_id}", "num_attempts": 1,
                 "best_grade": 5.0, "max_grade": 10.0, "open": True,
                 "window": "Open"}
            ],
            "notes": [],
        }

    monkeypatch.setattr(overview, "quiz_best_grades", fake_overview)
    result = overview.quiz_states(instance="school")
    assert result["status"] == "ok"
    assert len(result["quizzes"]) == 2
    assert {q["course"] for q in result["quizzes"]} == {"Intro to CS", "Calculus"}
    assert all(q["best_grade"] == 5.0 for q in result["quizzes"])


def test_quiz_states_reports_a_course_it_could_not_read(monkeypatch):
    monkeypatch.setattr(
        overview, "enrolled_courses",
        lambda inst: [{"id": 101, "fullname": "Intro to CS"}],
    )
    monkeypatch.setattr(
        overview, "quiz_best_grades",
        lambda cid, instance: {"status": "error", "reason": "boom"},
    )
    result = overview.quiz_states(instance="school")
    assert result["status"] == "ok"
    assert result["quizzes"] == []
    assert any("boom" in n for n in result["notes"])


# ---------------------------------------------------------------------------
# the routes
# ---------------------------------------------------------------------------


def test_the_course_state_route_serves_the_rollup(patched):
    with TestClient(web.app) as client:
        response = client.get(f"/api/courses/{COURSE_ID}/state?instance=school")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert len(body["activities"]) == 6


def test_the_quiz_states_route_serves_the_rollup(monkeypatch):
    monkeypatch.setattr(
        overview, "enrolled_courses",
        lambda inst: [{"id": 101, "fullname": "Intro to CS"}],
    )
    monkeypatch.setattr(
        overview, "quiz_best_grades",
        lambda cid, instance: {"status": "ok", "quizzes": [], "notes": []},
    )
    with TestClient(web.app) as client:
        response = client.get("/api/quizzes/state?instance=school")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_a_static_quiz_path_is_not_shadowed_by_the_attempts_route():
    """`/api/quizzes/state` must not be read as a quiz id.

    Starlette matches the route table in order, and `/api/quizzes/{id}/attempts`
    sits in the same namespace. A static path registered after a
    parameterised one is unreachable.
    """
    paths = [getattr(r, "path", None) for r in web.app.routes]
    assert "/api/quizzes/state" in paths
    assert "/api/quizzes/attempts/{attemptid}/view" in paths
    assert paths.index("/api/quizzes/state") < paths.index("/api/quizzes/{id}/attempts")
    assert paths.index("/api/quizzes/attempts/{attemptid}/view") < paths.index(
        "/api/quizzes/attempts/{attemptid}/submit"
    )


def test_the_activity_progress_route_requires_a_cmid():
    with TestClient(web.app) as client:
        response = client.get("/api/progress/activity")
    assert response.status_code == 400
