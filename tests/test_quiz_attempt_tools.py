"""Tests for the four per-attempt quiz tools exposed to MCP
(get_quiz_attempt_data / view_quiz_attempt / get_quiz_attempt_review /
get_quiz_attempt_summary). All Moodle WS calls are faked; no network.

The response shapes below were captured live from School (Moodle 4.5.8)
on 2026-10-12 rather than guessed — in particular `get_attempt_data`
returns {attempt, messages, nextpage, questions, warnings},
`get_attempt_summary` returns {questions, totalunanswered, warnings} and
`get_attempt_review` returns {additionaldata, attempt, grade, questions,
warnings}.
"""
import pytest

from lectern import moodle_service as svc
from lectern.moodle_client import MoodleError


class AttemptClient:
    """Fake client for the attempt-level wsfunctions."""

    base_url = "https://fake.example.edu"
    name = "fake"

    def __init__(self, fail=None, summary=None, review=None, view=None):
        self.calls = []
        self.fail = fail
        self._summary = summary
        self._review = review
        self._view = view

    def call(self, fn, **params):
        self.calls.append((fn, params))
        if fn == self.fail:
            raise MoodleError("attempterror", "You are not allowed to attempt this quiz at this time")
        if fn == "mod_quiz_get_quiz_footers":
            return []
        if fn == "mod_quiz_get_quizzes_by_courses":
            return {"quizzes": [
                {"id": 900, "course": 900, "name": "Week 11 &amp; Review"},
                {"id": 901, "course": 900, "name": "Week 12"},
            ]}
        if fn == "mod_quiz_get_user_attempts":
            return {"attempts": [
                {"id": 501, "attempt": 1, "state": "finished"},
                {"id": 502, "attempt": 2, "state": "inprogress"},
            ]}
        if fn == "mod_quiz_get_attempt_data":
            page = params.get("page", 0)
            return {
                "attempt": {"id": 501, "quiz": 900, "userid": 7, "attempt": 1,
                            "state": "inprogress", "currentpage": 1, "timestart": 100,
                            "timefinish": 0, "timemodified": 150, "sumgrades": None},
                "questions": [{"slot": page + 1, "number": page + 1, "type": "numerical",
                               "status": "Not yet answered", "stateclass": "notyetanswered",
                               "maxmark": 5, "flagged": False, "page": page,
                               "html": f"<div>{'x' * 40} page {page}</div>"}],
                "messages": [],
                "nextpage": page + 1,
            }
        if fn == "mod_quiz_get_attempt_summary":
            return self._summary if self._summary is not None else {
                "questions": [
                    {"slot": 1, "number": 1, "type": "numerical", "status": "Answer saved",
                     "stateclass": "answersaved", "maxmark": 5, "flagged": False,
                     "page": 0, "html": "<div>" + "y" * 40 + "</div>"},
                    {"slot": 2, "number": 2, "type": "essay", "status": "Not yet answered",
                     "stateclass": "notyetanswered", "maxmark": 10, "flagged": True,
                     "page": 1, "html": "<div>" + "z" * 40 + "</div>"},
                ],
                "totalunanswered": 1,
                "warnings": [],
            }
        if fn == "mod_quiz_get_attempt_review":
            return self._review if self._review is not None else {
                "attempt": {"id": 501, "quiz": 900, "attempt": 1, "state": "finished"},
                "grade": 44,
                # Shaped like the live capture: Moodle puts "Complete" in
                # `status` and the actual mark in the question's HTML.
                "questions": [
                    {"slot": 1, "number": 1, "type": "multichoice", "stateclass": "complete",
                     "status": "Complete", "maxmark": 4, "flagged": False,
                     "html": '<div class="grade">Mark 4.00 out of 4.00</div>'},
                    {"slot": 2, "number": 2, "type": "numerical", "stateclass": "complete",
                     "status": "Complete", "maxmark": 5, "flagged": False,
                     "html": '<div class="grade">Mark 0.00 out of 5.00</div>'},
                    {"slot": 3, "number": 3, "type": "numerical", "stateclass": "complete",
                     "status": "Complete", "maxmark": 5, "flagged": False,
                     "html": '<div class="grade">Mark 2.00 out of 5.00</div>'},
                ],
                "additionaldata": [
                    {"id": "feedback", "title": "Feedback",
                     "content": "<p>Well done &amp; keep going</p>"},
                ],
                "warnings": [],
            }
        if fn == "mod_quiz_view_attempt":
            return self._view if self._view is not None else {
                "status": True, "warnings": [],
            }
        raise AssertionError(f"unexpected wsfunction {fn}")


@pytest.fixture
def use(monkeypatch):
    def _use(client=None):
        client = client or AttemptClient()
        monkeypatch.setattr(svc, "get_instance", lambda name: client)
        monkeypatch.setattr(svc, "course_names", lambda c: {900: "Test Course"})
        return client

    return _use


# ---- quiz matching / attempt resolution -----------------------------------


def test_match_quizzes_by_id():
    quizzes = [{"id": 1, "name": "Tutorial 1"}, {"id": 2, "name": "Tutorial 2"}]
    assert svc._match_quizzes(quizzes, 2) == [quizzes[1]]
    assert svc._match_quizzes(quizzes, "2") == [quizzes[1]]


def test_match_quizzes_by_name_fragment_is_case_insensitive():
    quizzes = [{"id": 1, "name": "Week 11 &amp; Review"}]
    assert svc._match_quizzes(quizzes, "week 11") == quizzes
    assert svc._match_quizzes(quizzes, "WEEK 11 &") == quizzes


def test_digit_string_is_treated_as_an_id_not_a_name():
    # A bare numeric string is an id, matching get_quiz_results' existing
    # rule — so "11" looks for quiz 11, never for a quiz *named* 11.
    quizzes = [{"id": 1, "name": "Week 11"}]
    assert svc._match_quizzes(quizzes, "11") == []


def test_resolve_attempt_defaults_to_latest(use):
    c = use()
    aid, meta = svc._resolve_attempt_target(c, 900)
    # attempt 2 (id 502) is the most recent
    assert aid == 502
    assert meta["attempt_number"] == 2
    assert meta["state"] == "inprogress"
    assert meta["quiz_id"] == 900
    assert meta["course"] == "Test Course"


def test_resolve_attempt_by_number(use):
    c = use()
    aid, meta = svc._resolve_attempt_target(c, 900, attempt=1)
    assert aid == 501
    assert meta["attempt_number"] == 1


def test_resolve_attempt_rejects_unknown_number(use):
    c = use()
    with pytest.raises(ValueError, match="No attempt 7"):
        svc._resolve_attempt_target(c, 900, attempt=7)


def test_resolve_attempt_rejects_ambiguous_quiz(use, monkeypatch):
    c = use()
    monkeypatch.setattr(svc, "course_names", lambda cl: {1: "A", 2: "B"})
    monkeypatch.setattr(c, "call", lambda fn, **p: {
        "mod_quiz_get_quizzes_by_courses": {"quizzes": [
            {"id": 900, "course": 1, "name": "Tutorial 1"},
            {"id": 901, "course": 2, "name": "Tutorial 10"},
        ]},
    }.get(fn))
    with pytest.raises(ValueError, match="2 quizzes match"):
        svc._resolve_attempt_target(c, "tutorial 1")


def test_attempt_id_from_requires_one_of_the_two(use):
    c = use()
    assert svc._attempt_id_from(c, 42, None, None) == (42, {})
    with pytest.raises(ValueError, match="Pass attempt_id"):
        svc._attempt_id_from(c, None, None, None)


def test_attempt_id_from_rejects_non_numeric(use):
    c = use()
    with pytest.raises(ValueError, match="whole number"):
        svc._attempt_id_from(c, "not-a-number", None, None)


def test_attempt_id_from_blank_string_falls_through_to_quiz(use):
    # "" must not be taken as attempt id 0
    c = use()
    aid, meta = svc._attempt_id_from(c, "", 900, None)
    assert aid == 502 and meta["attempt_number"] == 2


# ---- get_quiz_attempt_data ------------------------------------------------


def test_attempt_data_strips_html_by_default(use):
    c = use()
    r = svc.get_quiz_attempt_data(attempt_id=501)
    assert r.get("status") != "error", r
    assert r["attemptid"] == 501
    assert all("html" not in q for q in r["questions"])


def test_attempt_data_includes_html_on_request(use):
    use()
    r = svc.get_quiz_attempt_data(attempt_id=501, include_html=True)
    assert all("html" in q for q in r["questions"])


def test_attempt_data_resolves_via_quiz_name(use):
    use()
    r = svc.get_quiz_attempt_data(quiz=900)
    assert r["attemptid"] == 502
    assert r["quiz_id"] == 900


def test_attempt_data_passes_page_zero_explicitly(use):
    # Moodle's validator rejects a missing `page` (Invalid parameter value).
    c = use()
    svc.get_quiz_attempt_data(attempt_id=501)
    assert c.calls[0] == ("mod_quiz_get_attempt_data", {"attemptid": 501, "page": 0})


def test_attempt_data_walks_all_pages_and_tags_page(use):
    class _Paging(AttemptClient):
        def call(self, fn, **params):
            if fn != "mod_quiz_get_attempt_data":
                return super().call(fn, **params)
            self.calls.append((fn, params))
            page = params.get("page", 0)
            if page >= 3:
                return {"attempt": {"id": 501, "state": "inprogress"}, "questions": [],
                        "messages": [], "nextpage": 0}
            return {
                "attempt": {"id": 501, "state": "inprogress"},
                "questions": [{"slot": page, "number": page, "type": "numerical",
                               "html": "<div/>", "page": page}],
                "messages": [], "nextpage": page + 1,
            }

    c = use(_Paging())
    r = svc.get_quiz_attempt_data(attempt_id=501)
    pages = [fn for fn, _ in c.calls if fn == "mod_quiz_get_attempt_data"]
    assert pages == ["mod_quiz_get_attempt_data"] * 4  # 0,1,2 then the -1 terminator
    assert [q["page"] for q in r["questions"]] == [0, 1, 2]


def test_attempt_data_surfaces_closed_quiz_error_without_raising(use):
    # Moodle answers [attempterror] once the quiz window closes. That must
    # come back as the standard error envelope, never as an exception.
    use(AttemptClient(fail="mod_quiz_get_attempt_data"))
    r = svc.get_quiz_attempt_data(attempt_id=501)
    assert r["status"] == "error"
    assert "not allowed to attempt" in r["reason"]


# ---- view_quiz_attempt ----------------------------------------------------


def test_view_attempt_passes_page_and_returns_status(use):
    c = use()
    r = svc.view_quiz_attempt(attempt_id=501)
    # `page` is REQUIRED by Moodle's validator with no default — omitting
    # it gets [invalidparameter] back, same as mod_quiz_get_attempt_data.
    assert ("mod_quiz_view_attempt", {"attemptid": 501, "page": 0}) in c.calls
    assert r["marked_viewed"] is True
    assert r["warnings"] == []


def test_view_attempt_honours_page_argument(use):
    c = use()
    r = svc.view_quiz_attempt(attempt_id=501, page=3)
    assert ("mod_quiz_view_attempt", {"attemptid": 501, "page": 3}) in c.calls
    assert r["page"] == 3


def test_view_attempt_returns_no_attempt_block(use):
    # mod_quiz_view_attempt is an event trigger: Moodle answers
    # {status, warnings} and nothing else. It must not be presented as a
    # state read — get_quiz_attempt_data is the one that returns state.
    use()
    r = svc.view_quiz_attempt(attempt_id=501)
    assert set(r) == {"attemptid", "page", "marked_viewed", "warnings"}


def test_view_attempt_surfaces_warnings(use):
    use(AttemptClient(view={"status": True, "warnings": [{"warningcode": "x", "message": "m"}]}))
    r = svc.view_quiz_attempt(attempt_id=501)
    assert r["warnings"][0]["warningcode"] == "x"


def test_view_attempt_error_envelope(use):
    use(AttemptClient(fail="mod_quiz_view_attempt"))
    r = svc.view_quiz_attempt(attempt_id=501)
    assert r["status"] == "error"


# ---- get_quiz_attempt_review ---------------------------------------------


def test_review_returns_grade_and_tallies(use):
    use()
    r = svc.get_quiz_attempt_review(attempt_id=501)
    assert r["grade"] == 44
    assert r["state"] == "finished"
    # 4/4 correct, 0/5 incorrect, 2/5 partial — read off the marks in the HTML
    assert (r["correct"], r["partial"], r["incorrect"]) == (1, 1, 1)
    assert r["questions_total"] == 3


def test_review_counts_unanswered_separately(use):
    use(AttemptClient(review={
        "attempt": {"state": "finished"}, "grade": 5,
        "questions": [
            {"slot": 1, "number": 1, "status": "Correct", "stateclass": "correct", "html": ""},
            {"slot": 2, "number": 2, "status": "Not answered", "stateclass": "notanswered",
             "html": ""},
            {"slot": 3, "number": 3, "status": "Not answered", "stateclass": None, "html": ""},
        ],
        "additionaldata": [], "warnings": [],
    }))
    r = svc.get_quiz_attempt_review(attempt_id=501)
    assert r["correct"] == 1 and r["unanswered"] == 2
    assert r["incorrect"] == 0 and r["unclassified"] == 0


def test_review_reports_unclassified_instead_of_scoring_them_zero(use):
    # The live regression: a graded quiz whose questions come back with
    # stateclass "complete" and no mark in the HTML. Counting stateclass
    # alone reported "0 correct of 18"; the honest answer is that Moodle
    # did not classify them, not that the user got none right.
    use(AttemptClient(review={
        "attempt": {"state": "finished"}, "grade": 44,
        "questions": [
            {"slot": i, "number": i, "status": "Complete", "stateclass": "complete",
             "html": "<div>no mark here</div>"} for i in range(1, 4)
        ],
        "additionaldata": [], "warnings": [],
    }))
    r = svc.get_quiz_attempt_review(attempt_id=501)
    assert (r["correct"], r["partial"], r["incorrect"]) == (0, 0, 0)
    assert r["unclassified"] == 3
    assert r["questions_total"] == 3


def test_classify_prefers_mark_over_status():
    # A status saying "Complete" must not beat an explicit mark of 0.
    assert svc._classify_review_question(
        {"status": "Complete", "stateclass": "complete",
         "html": '<div class="grade">Mark 0.00 out of 5.00</div>'}) == "incorrect"


def test_classify_falls_back_to_status_when_no_mark():
    assert svc._classify_review_question({"status": "Correct", "html": ""}) == "correct"
    assert svc._classify_review_question({"status": "Partially correct", "html": ""}) == "partial"
    assert svc._classify_review_question({"status": "Incorrect", "html": ""}) == "incorrect"


def test_classify_ignores_a_zero_out_of_mark():
    # "Mark 0.00 out of 0.00" is not a zero score, it is an ungraded
    # question — comparing 0 >= 0 would call it correct.
    assert svc._classify_review_question(
        {"status": "Complete", "html": '<div class="grade">Mark 0.00 out of 0.00</div>'}
    ) == "unclassified"


def test_review_strips_html_by_default_and_keeps_status_fields(use):
    use()
    q = svc.get_quiz_attempt_review(attempt_id=501)["questions"][0]
    assert "html" not in q
    assert q["status"] == "Complete" and q["stateclass"] == "complete"
    assert "html" in svc.get_quiz_attempt_review(attempt_id=501, include_html=True)["questions"][0]


def test_review_flattens_feedback_to_text(use):
    use()
    fb = svc.get_quiz_attempt_review(attempt_id=501)["feedback"]
    assert "Feedback:" in fb
    assert "<p>" not in fb
    assert "&amp;" not in fb and "&" in fb


def test_review_can_skip_questions(use):
    use()
    r = svc.get_quiz_attempt_review(attempt_id=501, include_questions=False)
    assert "questions" not in r
    assert r["questions_total"] == 3


# ---- get_quiz_attempt_summary --------------------------------------------


def test_summary_reports_unanswered_and_state_tally(use):
    use()
    r = svc.get_quiz_attempt_summary(attempt_id=501)
    assert r["totalunanswered"] == 1
    assert r["questions_total"] == 2
    assert r["by_state"] == {"answersaved": 1, "notyetanswered": 1}


def test_summary_strips_html_and_keeps_flag(use):
    use()
    q = svc.get_quiz_attempt_summary(attempt_id=501)["questions"][1]
    assert "html" not in q
    assert q["flagged"] is True


def test_summary_missing_totalunanswered_is_none_not_an_error(use):
    use(AttemptClient(summary={"questions": [], "warnings": []}))
    r = svc.get_quiz_attempt_summary(attempt_id=501)
    assert r["totalunanswered"] is None
    assert r["questions_total"] == 0
    assert r.get("status") != "error"


def test_summary_error_envelope(use):
    use(AttemptClient(fail="mod_quiz_get_attempt_summary"))
    r = svc.get_quiz_attempt_summary(attempt_id=501)
    assert r["status"] == "error"