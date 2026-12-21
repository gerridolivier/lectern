"""Tests for lectern.modules.quiz_extras — the read-only per-quiz surfaces:

  * quiz_best_grades(course_id)   -> per-quiz best grade
  * quiz_access(quiz_id)           -> why a quiz is or is not open
  * quiz_grade_feedback(attempt)  -> the feedback attached to a grade
  * quiz_attempt_view(attempt)     -> a read-only view of one attempt
  * quiz_overview(course_id)       -> one aggregate for a course

These tests pin the CONTRACT (the shape of the returned dicts, how a
refusal is reported, and the fail-soft behaviour) rather than the
internals, so they stay valid however the implementation resolves each
Moodle call.

Everything here is hermetic: a fake Moodle client answers the
wsfunctions and records every call. No network, no token, no .env. The
patching pattern mirrors tests/test_dashboard_reads.py:

    monkeypatch.setattr(qx, "get_instance", lambda name: client)
    monkeypatch.setattr(qx, "course_names", lambda c: {...})
    monkeypatch.setattr(qx, "resolve_course", lambda ref, inst: 101)

The Moodle shapes below were captured live from college and school
(Moodle 4.5.8) on 2026-10-20, not guessed.
"""
import time

import pytest

from lectern import moodle_service as svc
from lectern.moodle_client import MoodleError
from lectern.modules import quiz_extras as qx


# ---------------------------------------------------------------------------
# fixture data — one consistent Moodle
# ---------------------------------------------------------------------------

NOW = int(time.time())
DAY = 86400
# A window that is still open, and one that has already closed. Relative to
# "now" so the tests never go stale.
OPEN_CLOSE = NOW + 10 * DAY
CLOSED_CLOSE = NOW - 10 * DAY

COURSES = [
    {"id": 101, "shortname": "CS101", "fullname": "Intro to CS"},
]

QUIZZES = [
    {"id": 501, "coursemodule": 2001, "course": 101, "name": "Quiz 1: Basics",
     "grade": 20, "timeopen": 0, "timeclose": 0},
    {"id": 502, "coursemodule": 2002, "course": 101, "name": "Quiz 2: Practice",
     "grade": 10, "timeopen": 0, "timeclose": OPEN_CLOSE},
    {"id": 503, "coursemodule": 2003, "course": 101, "name": "Poll: tutorial times",
     "grade": 0, "timeopen": 0, "timeclose": CLOSED_CLOSE},
    # Not in an enrolled course, so it is only reachable through the
    # cmid -> activity lookup. Its window is still open, so resolving it
    # that way has to find the dates too.
    {"id": 504, "coursemodule": 2004, "course": 999, "name": "Alien Quiz",
     "grade": 5, "timeopen": 0, "timeclose": OPEN_CLOSE},
]

# quiz id -> the best mark, or None when the user never got one.
BEST_GRADES = {501: 17.0, 502: None, 503: None, 504: None}

ATTEMPTS = {
    501: [{"id": 9001, "attempt": 1, "state": "finished", "quiz": 501}],
    502: [],
    503: [{"id": 9003, "attempt": 1, "state": "finished", "quiz": 503}],
    504: [],
}

ACCESS = {
    501: {
        "canattempt": True, "canmanage": False, "canpreview": False,
        "canreviewmyattempts": True, "canviewreports": False,
        "accessrules": [], "activerulenames": ["quizaccess_openclosedate"],
        "preventaccessreasons": [], "warnings": [],
    },
    502: {
        "canattempt": True, "canmanage": False, "canpreview": False,
        "canreviewmyattempts": True, "canviewreports": False,
        "accessrules": ["Attempts allowed: 1"],
        "activerulenames": ["quizaccess_numattempts", "quizaccess_openclosedate"],
        "preventaccessreasons": [], "warnings": [],
    },
    503: {
        "canattempt": True, "canmanage": False, "canpreview": False,
        "canreviewmyattempts": True, "canviewreports": False,
        "accessrules": ["Attempts allowed: 1"],
        "activerulenames": ["quizaccess_numattempts", "quizaccess_openclosedate"],
        # The window has passed AND the attempt limit is reached.
        "preventaccessreasons": ["This quiz is currently not available."],
        "warnings": [],
    },
}

ATTEMPT_ACCESS = {
    501: {"isfinished": False, "preventnewattemptreasons": [], "endtime": 0,
          "ispreflightcheckrequired": False, "warnings": []},
    502: {"isfinished": False, "preventnewattemptreasons": [], "endtime": 0,
          "ispreflightcheckrequired": False, "warnings": []},
    503: {"isfinished": True,
          "preventnewattemptreasons": ["No more attempts are allowed"],
          "endtime": 100, "ispreflightcheckrequired": False, "warnings": []},
}

# The live review payload: `mark` is a PARAM_RAW string, and it is empty
# for a question that was not answered.
REVIEWS = {
    9001: {
        "grade": 17.0,
        "attempt": {"id": 9001, "quiz": 501, "attempt": 1, "state": "finished",
                    "timestart": 100, "timefinish": 200},
        "additionaldata": [
            {"id": "feedback", "title": "Feedback", "content": "<p>Well done</p>"},
        ],
        "questions": [
            {"slot": 1, "type": "multichoice", "stateclass": "correct",
             "status": "Correct", "mark": "4.00", "maxmark": 4},
            {"slot": 2, "type": "numerical", "stateclass": "notanswered",
             "status": "Not answered", "mark": "", "maxmark": 5},
            {"slot": 3, "type": "numerical", "stateclass": "complete",
             "status": "Complete", "mark": "2.50", "maxmark": 5},
        ],
        "warnings": [],
    },
    # The lecturer switched the review off for this quiz.
    9003: MoodleError("noreview", "You are not allowed to review this quiz"),
}

SUMMARIES = {
    9001: {
        "questions": [
            {"slot": 1, "type": "multichoice", "stateclass": "answersaved",
             "status": "Answer saved", "maxmark": 4},
            {"slot": 2, "type": "numerical", "stateclass": "notyetanswered",
             "status": "Not yet answered", "maxmark": 5},
        ],
        "totalunanswered": 1,
        "warnings": [],
    },
    # The quiz window has closed, so Moodle refuses the live attempt screen.
    9003: MoodleError(
        "attempterror",
        "You are not allowed to attempt this quiz at this time because: {$a}",
    ),
}

# (quiz id, grade) -> the feedback text for that grade.
FEEDBACK = {(501, 17.0): "<p>Well done &amp; keep going</p>"}


# ---------------------------------------------------------------------------
# the fake Moodle client
# ---------------------------------------------------------------------------


class FakeMoodle:
    """A canned Moodle.

    Answers the wsfunctions the quiz surfaces read and records every call,
    so a test can assert both the returned data and the call that produced
    it. Unknown wsfunctions answer with an empty dict rather than blowing
    up — a caller asking for something the fixture does not model should
    see "no data", not a crash.
    """

    def __init__(self, instance="school", quizzes=None):
        self.name = instance
        self.base_url = "https://moodle.test"
        self.userid = 7
        self.calls = []
        self.requested_instances = []

        # failure injection
        self.fail_all = False
        self.fail_functions = set()
        self.fail_quizzes = set()

        # data (mutable so a test can trim it)
        self.courses = [dict(c) for c in COURSES]
        self.quizzes = [dict(q) for q in (quizzes if quizzes is not None else QUIZZES)]
        self.best_grades = dict(BEST_GRADES)
        self.attempts = {k: [dict(a) for a in v] for k, v in ATTEMPTS.items()}
        self.access = {k: dict(v) for k, v in ACCESS.items()}
        self.attempt_access = {k: dict(v) for k, v in ATTEMPT_ACCESS.items()}
        self.reviews = dict(REVIEWS)
        self.summaries = dict(SUMMARIES)
        self.feedback = dict(FEEDBACK)

    # -- helpers ---------------------------------------------------------
    def course_names(self):
        return {int(c["id"]): c.get("fullname") or c.get("shortname") for c in self.courses}

    def quiz_by_instance(self, qid):
        for q in self.quizzes:
            if int(q["id"]) == int(qid):
                return q
        return None

    # -- the ws dispatch -------------------------------------------------
    def call(self, fn, **params):
        self.calls.append((fn, dict(params)))
        if self.fail_all or fn in self.fail_functions:
            raise MoodleError("boom", "boom: fake moodle failure")
        handler = getattr(self, f"_ws_{fn}", None)
        if handler is None:
            return {}
        return handler(params)

    def _ws_core_enrol_get_users_courses(self, p):
        return [dict(c) for c in self.courses]

    def _ws_mod_quiz_get_quizzes_by_courses(self, p):
        ids = p.get("courseids") or []
        if isinstance(ids, (int, str)):
            ids = [ids]
        wanted = {int(i) for i in ids}
        quizzes = [
            dict(q) for q in self.quizzes
            if not wanted or int(q["course"]) in wanted
        ]
        return {"quizzes": quizzes, "warnings": []}

    def _ws_mod_quiz_get_user_best_grade(self, p):
        qid = int(p.get("quizid") or 0)
        if qid in self.fail_quizzes:
            raise MoodleError("boom", "boom: fake moodle failure")
        grade = self.best_grades.get(qid)
        if grade is None:
            return {"hasgrade": False, "warnings": []}
        return {"hasgrade": True, "grade": grade, "gradetopass": 5, "warnings": []}

    def _ws_mod_quiz_get_user_attempts(self, p):
        qid = int(p.get("quizid") or 0)
        rows = [dict(a) for a in (self.attempts.get(qid) or [])]
        if p.get("status") == "finished":
            rows = [a for a in rows if a.get("state") == "finished"]
        return {"attempts": rows, "warnings": []}

    def _ws_mod_quiz_get_quiz_access_information(self, p):
        qid = int(p.get("quizid") or 0)
        if qid in self.fail_quizzes:
            raise MoodleError("boom", "boom: fake moodle failure")
        return dict(self.access.get(qid) or {
            "canattempt": True, "canmanage": False, "canpreview": False,
            "canreviewmyattempts": True, "canviewreports": False,
            "accessrules": [], "activerulenames": [],
            "preventaccessreasons": [], "warnings": [],
        })

    def _ws_mod_quiz_get_attempt_access_information(self, p):
        qid = int(p.get("quizid") or 0)
        return dict(self.attempt_access.get(qid) or {
            "isfinished": False, "preventnewattemptreasons": [], "endtime": 0,
            "ispreflightcheckrequired": False, "warnings": [],
        })

    def _ws_mod_quiz_get_attempt_review(self, p):
        aid = int(p.get("attemptid") or 0)
        entry = self.reviews.get(aid)
        if isinstance(entry, Exception):
            raise entry
        if entry is None:
            raise MoodleError(
                "invalidrecord",
                "Can't find data record in database table quiz_attempts.",
            )
        return entry

    def _ws_mod_quiz_get_attempt_summary(self, p):
        aid = int(p.get("attemptid") or 0)
        entry = self.summaries.get(aid)
        if isinstance(entry, Exception):
            raise entry
        if entry is None:
            raise MoodleError(
                "invalidrecord",
                "Can't find data record in database table quiz_attempts.",
            )
        return entry

    def _ws_mod_quiz_get_quiz_feedback_for_grade(self, p):
        qid = int(p.get("quizid") or 0)
        try:
            grade = float(p.get("grade") or 0)
        except (TypeError, ValueError):
            grade = 0.0
        return {
            "feedbacktext": self.feedback.get((qid, grade), ""),
            "feedbacktextformat": 1,
            "warnings": [],
        }

    def _ws_core_course_get_course_module(self, p):
        cmid = int(p.get("cmid") or 0)
        for q in self.quizzes:
            if int(q["coursemodule"]) == cmid:
                return {
                    "cm": {
                        "id": cmid, "course": q["course"], "modname": "quiz",
                        "instance": q["id"], "name": q["name"],
                    },
                    "warnings": [],
                }
        return {}


def _resolve_course(ref, instance):
    """A stand-in for moodle_service.resolve_course over the fixture data."""
    ids = {int(c["id"]) for c in COURSES}
    if isinstance(ref, int) and ref in ids:
        return ref
    if isinstance(ref, str) and ref.isdigit() and int(ref) in ids:
        return int(ref)
    if isinstance(ref, str):
        for c in COURSES:
            if ref.lower() in str(c["shortname"]).lower():
                return int(c["id"])
    raise ValueError(f"No enrolled course matches {ref!r}. Open Courses to see the list.")


@pytest.fixture
def use(monkeypatch):
    """Point the module at a fake Moodle.

    Returns a callable that takes (optionally) a client and returns it, so
    a test can then tweak `client.fail_*` before calling the service.
    """
    def _use(client=None, instance="school"):
        client = client or FakeMoodle(instance)
        requested = client.requested_instances

        def _get_instance(name):
            requested.append(name)
            return client

        monkeypatch.setattr(qx, "get_instance", _get_instance)
        # course_names / resolve_course are @ttl_cache'd in moodle_service;
        # patching them keeps the tests hermetic AND stops one test's
        # Moodle leaking into the next one through the cache.
        monkeypatch.setattr(qx, "course_names", lambda c: client.course_names())
        monkeypatch.setattr(qx, "resolve_course", _resolve_course)
        monkeypatch.setattr(svc, "course_sections", lambda cid, i: [])
        return client

    return _use


# ---------------------------------------------------------------------------
# quiz_best_grades
# ---------------------------------------------------------------------------

BEST_GRADE_KEYS = {"cmid", "instance", "name", "best_grade", "max_grade", "num_attempts"}


def test_best_grades_returns_one_entry_per_quiz(use):
    c = use()
    r = qx.quiz_best_grades(101)
    assert r.get("status") == "ok", r
    assert r["course_id"] == 101
    # Quiz 504 lives in a course the user is not enrolled in.
    assert {e["instance"] for e in r["quizzes"]} == {501, 502, 503}


def test_best_grades_entries_carry_every_contract_key(use):
    c = use()
    for entry in qx.quiz_best_grades(101)["quizzes"]:
        missing = BEST_GRADE_KEYS - set(entry)
        assert not missing, f"quiz {entry.get('instance')} is missing {sorted(missing)}"


def test_best_grades_carries_the_best_grade_and_the_attempt_count(use):
    c = use()
    by = {e["instance"]: e for e in qx.quiz_best_grades(101)["quizzes"]}
    assert by[501]["best_grade"] == 17.0
    assert by[501]["max_grade"] == 20.0
    assert by[501]["num_attempts"] == 1
    assert by[501]["name"] == "Quiz 1: Basics"
    assert by[501]["cmid"] == 2001


def test_best_grades_of_a_never_attempted_quiz_has_no_grade(use):
    c = use()
    by = {e["instance"]: e for e in qx.quiz_best_grades(101)["quizzes"]}
    assert by[502]["best_grade"] is None
    assert by[502]["num_attempts"] == 0


def test_best_grades_one_broken_quiz_does_not_empty_the_list(use):
    """A single quiz whose grade Moodle refuses must not take the rest of
    the course's quizzes down with it."""
    c = use()
    c.fail_quizzes = {501}
    r = qx.quiz_best_grades(101)
    assert r.get("status") == "ok", r
    assert {e["instance"] for e in r["quizzes"]} == {501, 502, 503}
    by = {e["instance"]: e for e in r["quizzes"]}
    assert by[501]["best_grade"] is None
    assert r["notes"], "the failure must be reported as a note"


def test_best_grades_with_no_quizzes_returns_an_empty_list(use):
    c = use()
    c.quizzes = []
    r = qx.quiz_best_grades(101)
    assert r.get("status") == "ok", r
    assert r["quizzes"] == []


def test_best_grades_of_an_unknown_course_is_an_error_not_a_crash(use):
    c = use()
    r = qx.quiz_best_grades(4242)
    assert r.get("status") == "error", r
    assert "reason" in r


def test_best_grades_reports_a_moodle_refusal_as_an_error(use):
    c = use()
    c.fail_functions = {"mod_quiz_get_quizzes_by_courses"}
    r = qx.quiz_best_grades(101)
    assert r.get("status") == "error", r
    assert "boom" in r["reason"]


# ---------------------------------------------------------------------------
# quiz_access
# ---------------------------------------------------------------------------


def test_access_resolves_an_activity_instance_id(use):
    c = use()
    r = qx.quiz_access(501)
    assert r.get("status") == "ok", r
    assert r["instance"] == 501
    assert r["cmid"] == 2001


def test_access_resolves_a_course_module_id(use):
    """A cmid and the activity instance id must land on the same quiz."""
    c = use()
    by_instance = qx.quiz_access(501)
    by_cmid = qx.quiz_access(2001)
    assert by_cmid["status"] == "ok", by_cmid
    assert by_cmid["instance"] == by_instance["instance"]
    assert by_cmid["cmid"] == by_instance["cmid"]


def test_access_resolves_a_cmid_outside_the_enrolled_courses(use):
    """Quiz 504 is in a course the user is not enrolled in, so only the
    cmid -> activity lookup can find it."""
    c = use()
    r = qx.quiz_access(2004)
    assert r.get("status") == "ok", r
    assert r["instance"] == 504
    # The window dates are still found, so the summary can quote them.
    assert r["access"]["timeclose"] == OPEN_CLOSE
    assert r["summary"].startswith("Open until ")


def test_access_says_the_quiz_is_open_until_the_window_closes(use):
    c = use()
    r = qx.quiz_access(502)
    assert r["summary"] == f"Open until {time.strftime('%d %b %Y', time.localtime(OPEN_CLOSE)).lstrip('0')}"
    assert r["access"]["timeclose"] == OPEN_CLOSE
    assert r["access"]["preventaccessreasons"] == []


def test_access_says_the_window_has_passed(use):
    c = use()
    r = qx.quiz_access(503)
    assert r["summary"] == "Closed — the quiz window has passed"
    assert r["access"]["preventaccessreasons"]


def test_access_reports_the_attempt_limit(use):
    c = use()
    r = qx.quiz_access(503)
    assert r["access"]["attempt"]["preventnewattemptreasons"] == ["No more attempts are allowed"]
    assert r["access"]["attempt"]["isfinished"] is True


def test_access_of_an_unknown_quiz_is_an_error(use):
    c = use()
    r = qx.quiz_access(987654)
    assert r.get("status") == "error", r
    assert "reason" in r


def test_access_reports_a_moodle_refusal_as_an_error(use):
    c = use()
    c.fail_functions = {"mod_quiz_get_quiz_access_information"}
    r = qx.quiz_access(501)
    assert r.get("status") == "error", r
    assert "boom" in r["reason"]


def test_access_survives_a_malformed_payload(use):
    """Moodle answering with something that is not a dict must not raise."""
    c = use()
    c.access[501] = ["not", "a", "dict"]
    r = qx.quiz_access(501)
    assert r.get("status") == "error", r
    assert "reason" in r


# ---------------------------------------------------------------------------
# quiz_grade_feedback
# ---------------------------------------------------------------------------


def test_grade_feedback_returns_the_configured_feedback(use):
    c = use()
    r = qx.quiz_grade_feedback(9001)
    assert r.get("status") == "ok", r
    assert r["has_feedback"] is True
    assert r["feedback"] == "Well done & keep going"
    assert r["quiz"] == 501
    assert r["grade"] == 17.0


def test_grade_feedback_with_no_feedback_is_not_an_error(use):
    """'No feedback configured' is a normal result, not a failure."""
    c = use()
    c.feedback = {}
    r = qx.quiz_grade_feedback(9001)
    assert r.get("status") == "ok", r
    assert r["has_feedback"] is False
    assert r["feedback"] == ""
    assert r["notes"], "the absence of feedback must be explained"


def test_grade_feedback_reports_a_refused_review_as_an_error(use):
    c = use()
    r = qx.quiz_grade_feedback(9003)
    assert r.get("status") == "error", r
    assert "noreview" in r["reason"]


def test_grade_feedback_of_an_unknown_attempt_is_an_error(use):
    c = use()
    r = qx.quiz_grade_feedback(424242)
    assert r.get("status") == "error", r
    assert "invalidrecord" in r["reason"]


# ---------------------------------------------------------------------------
# quiz_attempt_view
# ---------------------------------------------------------------------------


def test_attempt_view_returns_the_review_and_the_questions(use):
    c = use()
    r = qx.quiz_attempt_view(9001)
    assert r.get("status") == "ok", r
    assert r["attempt_id"] == 9001
    assert r["review"]["grade"] == 17.0
    assert r["review"]["state"] == "finished"
    assert r["review"]["feedback"] == "Feedback: Well done"
    assert r["summary"]["totalunanswered"] == 1
    assert r["summary"]["questions_total"] == 2


def test_attempt_view_questions_carry_the_contract_keys(use):
    c = use()
    r = qx.quiz_attempt_view(9001)
    for q in r["questions"]:
        assert set(q) == {"slot", "stateclass", "status", "mark", "max_mark"}, q


def test_attempt_view_reports_the_mark_and_not_the_stateclass(use):
    """`stateclass` is not a correctness signal — the mark is."""
    c = use()
    by_slot = {q["slot"]: q for q in qx.quiz_attempt_view(9001)["questions"]}
    assert by_slot[1]["mark"] == 4.0
    assert by_slot[2]["mark"] is None       # not answered
    assert by_slot[3]["mark"] == 2.5       # stateclass "complete", but the mark is the truth


def test_attempt_view_reports_a_closed_window_as_a_note_not_an_error(use):
    c = use()
    r = qx.quiz_attempt_view(9003)
    assert r.get("status") == "ok", r
    assert r["summary"] == {}
    assert r["review"] == {}
    assert any("window has closed" in n for n in r["notes"]), r["notes"]


def test_attempt_view_survives_a_malformed_payload(use):
    c = use()
    c.reviews[9001] = ["not", "a", "dict"]
    r = qx.quiz_attempt_view(9001)
    assert r.get("status") == "ok", r
    assert r["review"] == {}
    assert r["questions"] == []
    assert r["notes"]


def test_attempt_view_of_an_unknown_attempt_is_reported_not_raised(use):
    c = use()
    r = qx.quiz_attempt_view(424242)
    assert r.get("status") == "ok", r
    assert r["questions"] == []
    assert r["notes"]


# ---------------------------------------------------------------------------
# quiz_overview
# ---------------------------------------------------------------------------


def test_overview_aggregates_every_quiz(use):
    c = use()
    r = qx.quiz_overview(101)
    assert r.get("status") == "ok", r
    assert r["course_id"] == 101
    assert {q["instance"] for q in r["quizzes"]} == {501, 502, 503}


def test_overview_reports_attempts_best_grade_and_openness(use):
    c = use()
    by = {q["instance"]: q for q in qx.quiz_overview(101)["quizzes"]}
    assert by[501]["attempts_used"] == 1
    assert by[501]["best_grade"] == 17.0
    assert by[501]["open"] is True
    assert by[503]["open"] is False
    assert by[503]["access_summary"] == "Closed — the quiz window has passed"


def test_overview_surfaces_noreview_as_a_per_quiz_note(use):
    """A refused review is a note on that quiz, never a top-level failure."""
    c = use()
    r = qx.quiz_overview(101)
    assert r.get("status") == "ok", r
    by = {q["instance"]: q for q in r["quizzes"]}
    assert by[503]["review_allowed"] is False
    assert any("noreview" in n for n in by[503]["notes"]), by[503]["notes"]
    # The other quizzes are unaffected.
    assert by[501]["review_allowed"] is True
    assert by[501]["notes"] == []


def test_overview_says_unknown_when_there_is_no_finished_attempt(use):
    c = use()
    by = {q["instance"]: q for q in qx.quiz_overview(101)["quizzes"]}
    assert by[502]["review_allowed"] is None
    assert any("No finished attempt" in n for n in by[502]["notes"])


def test_overview_never_fails_on_one_inaccessible_quiz(use):
    c = use()
    c.fail_quizzes = {501}
    r = qx.quiz_overview(101)
    assert r.get("status") == "ok", r
    assert {q["instance"] for q in r["quizzes"]} == {501, 502, 503}
    by = {q["instance"]: q for q in r["quizzes"]}
    assert by[501]["best_grade"] is None


def test_overview_of_an_unknown_course_is_an_error(use):
    c = use()
    r = qx.quiz_overview(4242)
    assert r.get("status") == "error", r
    assert r["quizzes"] == []


# ---------------------------------------------------------------------------
# per-instance isolation
# ---------------------------------------------------------------------------


def test_the_instance_argument_reaches_the_client(use):
    c = use(instance="college")
    qx.quiz_best_grades(101, instance="college")
    assert "college" in c.requested_instances


def test_one_instance_never_sees_the_other_instances_data(monkeypatch):
    """school's quizzes must not leak into the college answer."""
    ems = FakeMoodle("college", quizzes=[
        {"id": 901, "coursemodule": 2901, "course": 101,
         "name": "College Quiz", "grade": 10, "timeopen": 0, "timeclose": 0},
    ])
    clients = {"college": ems}
    monkeypatch.setattr(qx, "get_instance", lambda name: clients[name])
    monkeypatch.setattr(qx, "course_names", lambda c: c.course_names())
    monkeypatch.setattr(qx, "resolve_course", _resolve_course)

    r = qx.quiz_best_grades(101, instance="college")
    assert r["status"] == "ok", r
    assert [e["instance"] for e in r["quizzes"]] == [901]
    assert [e["name"] for e in r["quizzes"]] == ["College Quiz"]
    # No school quiz id shows up anywhere in the answer.
    assert "501" not in {str(e["instance"]) for e in r["quizzes"]}


def test_an_unknown_instance_is_an_error_not_a_crash(monkeypatch):
    """A mis-configured instance must be reported, not raised."""

    def _boom(name):
        raise ValueError(f"Unknown or unconfigured instance '{name}'.")

    monkeypatch.setattr(qx, "get_instance", _boom)
    r = qx.quiz_best_grades(101, instance="nope")
    assert r.get("status") == "error", r
    assert "nope" in r["reason"]
