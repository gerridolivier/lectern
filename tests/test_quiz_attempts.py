"""Tests for the quiz-attempt flow (start / save / submit / resume).
All Moodle WS calls are monkeypatched;
no network."""
import pytest

from lectern import moodle_service as svc
from lectern.moodle_client import MoodleError


_UNSET = object()


class FakeClient:
    def __init__(self, fail=None, start_result=_UNSET, save_warnings=None,
                 submit_state="finished", summary_questions=None):
        # Default: every question looks saved, so the "would this submit
        # clear the page?" guard fires unless a test says otherwise.
        self.summary_questions = summary_questions if summary_questions is not None else [
            {"slot": 1, "stateclass": "answersaved"},
        ]
        self.calls = []
        self.fail = fail
        # Moodle's REAL shape: {attempt: {...}, warnings: [...]}. There is
        # no top-level `attemptid` (it lives at attempt.id) and no
        # `questions` — see mod/quiz/classes/external.php.
        if start_result is _UNSET:
            start_result = {
                "attempt": {"id": 99, "state": "inprogress", "quiz": 5, "userid": 9},
                "warnings": [],
            }
        self.start_result = start_result
        self.save_warnings = save_warnings or []
        self.submit_state = submit_state

    def call(self, fn, **params):
        self.calls.append((fn, params))
        if fn == self.fail:
            raise MoodleError("boom", "nope")
        if fn == "mod_quiz_start_attempt":
            return self.start_result
        if fn == "mod_quiz_save_attempt":
            return {"warnings": self.save_warnings}
        if fn == "mod_quiz_process_attempt":
            return {"state": self.submit_state, "grade": 8.5, "warnings": []}
        if fn == "mod_quiz_get_attempt_summary":
            return {"questions": self.summary_questions, "totalunanswered": 0,
                    "warnings": []}
        if fn == "mod_quiz_get_attempt_data":
            questions = (self.start_result or {}).get("questions") or [
                {"slot": 1, "type": "multichoice", "name": "Q1"}
            ]
            return {"attemptid": 99, "attempt": {"state": "inprogress"},
                    "questions": questions, "nextpage": 0}
        raise AssertionError(fn)


@pytest.fixture
def use(monkeypatch):
    def _use(client):
        monkeypatch.setattr(svc, "get_instance", lambda name: client)
        return client
    return _use


# ---- _coerce_attempt_answers (the shape normaliser) --------------------


def test_coerce_slot_form():
    out = svc._coerce_attempt_answers([{"slot": 1, "value": "42"}, {"slot": 2, "value": "abc"}])
    assert out == [{"name": "q1", "value": "42"}, {"name": "q2", "value": "abc"}]


def test_coerce_passes_through_name_form():
    out = svc._coerce_attempt_answers([{"name": "q1", "value": "42"}])
    assert out == [{"name": "q1", "value": "42"}]


def test_coerce_coerces_value_to_string():
    # Moodle's save_attempt expects string values. If the UI sends a
    # number (e.g. from a numeric input that came back as Number), we
    # stringify rather than rejecting.
    out = svc._coerce_attempt_answers([{"slot": 1, "value": 42}])
    assert out == [{"name": "q1", "value": "42"}]


def test_coerce_rejects_non_list():
    with pytest.raises(ValueError):
        svc._coerce_attempt_answers({"slot": 1, "value": "x"})


def test_coerce_rejects_entry_without_value():
    with pytest.raises(ValueError):
        svc._coerce_attempt_answers([{"slot": 1}])


def test_coerce_rejects_entry_without_slot_or_name():
    with pytest.raises(ValueError):
        svc._coerce_attempt_answers([{"value": "x"}])


# ---- start_quiz_attempt ------------------------------------------------


def test_start_returns_attempt_data(use):
    c = use(FakeClient())
    r = svc.start_quiz_attempt(7)
    assert r["status"] != "error", r
    assert r["attemptid"] == 99 and r["state"] == "inprogress"
    assert len(r["questions"]) == 1
    assert c.calls[0] == ("mod_quiz_start_attempt", {"quizid": 7})


def test_start_reads_attemptid_from_the_attempt_block(use):
    # Moodle returns {attempt: {...}, warnings: [...]} — there is NO
    # top-level `attemptid` (it lives at attempt.id) and NO questions.
    # Reading `attemptid` off the top level made EVERY start report
    # "Moodle did not return an attempt" even on success, while Moodle
    # had already created the attempt.
    c = use(FakeClient(start_result={"attempt": {"id": 77, "state": "inprogress"}, "warnings": [],
                                    "questions": []}))
    r = svc.start_quiz_attempt(2)
    assert r["status"] != "error", r
    assert r["attemptid"] == 77
    assert r["state"] == "inprogress"


def test_start_fetches_questions_via_a_follow_up_attempt_read(use):
    # start_attempt returns no questions at all, so the service follows
    # up with get_attempt_data to hand the UI something to render.
    c = use(FakeClient(start_result={"attempt": {"id": 77, "state": "inprogress"},
                                    "warnings": [], "questions": [{"slot": 1, "type": "numerical"}]}))
    svc.start_quiz_attempt(2)
    assert [fn for fn, _ in c.calls] == ["mod_quiz_start_attempt", "mod_quiz_get_attempt_data"]


def test_start_translates_no_attempts_warning(use):
    """Moodle returns a warnings array when the user has no remaining
    attempts; the service should surface that as a friendly 'No
    remaining attempts' reason rather than the raw Moodle code."""
    class _NoAttemptsClient(FakeClient):
        def call(self, fn, **params):
            if fn == "mod_quiz_start_attempt":
                return {"warnings": [{"warningcode": "noattemptsallowed", "message": "No more attempts are allowed"}]}
            return super().call(fn, **params)
    c = use(_NoAttemptsClient())
    r = svc.start_quiz_attempt(2)
    assert r["status"] == "error"
    assert "no remaining attempts" in r["reason"].lower()


def test_start_translates_closed_quiz_warning(use):
    class _ClosedClient(FakeClient):
        def call(self, fn, **params):
            if fn == "mod_quiz_start_attempt":
                return {"warnings": [{"warningcode": "notopen", "message": "Quiz is closed"}]}
            return super().call(fn, **params)
    c = use(_ClosedClient())
    r = svc.start_quiz_attempt(2)
    assert r["status"] == "error"
    assert "closed" in r["reason"].lower()


def test_start_translates_requirelogin_warning(use):
    class _RequireLoginClient(FakeClient):
        def call(self, fn, **params):
            if fn == "mod_quiz_start_attempt":
                return {"warnings": [{"warningcode": "requireloginerror", "message": "Login required"}]}
            return super().call(fn, **params)
    c = use(_RequireLoginClient())
    r = svc.start_quiz_attempt(2)
    assert r["status"] == "error"
    assert "login" in r["reason"].lower()


def test_start_surfaces_unknown_warning_code(use):
    """Warnings with codes we don't have a translation for should still
    surface as an error, with the Moodle message included so the user
    at least sees something actionable."""
    class _UnknownClient(FakeClient):
        def call(self, fn, **params):
            if fn == "mod_quiz_start_attempt":
                return {"warnings": [{"warningcode": "someweirdcode", "message": "Weird Moodle condition"}]}
            return super().call(fn, **params)
    c = use(_UnknownClient())
    r = svc.start_quiz_attempt(2)
    assert r["status"] == "error"
    assert "weird moodle condition" in r["reason"].lower()


def test_start_returns_error_when_moodle_returns_none(use):
    """Empty / None response should surface as an explicit error rather
    than a silent empty-attempt fallback (the dashboard UX was reading
    'null attempt' as 'attempt failed' — see the PR fix)."""
    class _EmptyStartClient(FakeClient):
        def call(self, fn, **params):
            if fn == "mod_quiz_start_attempt":
                return None
            return super().call(fn, **params)
    c = use(_EmptyStartClient())
    r = svc.start_quiz_attempt(2)
    assert r["status"] == "error"
    assert "remaining attempts" in r["reason"].lower() or "no remaining" in r["reason"].lower()


def test_start_error_returns_status_error(use):
    c = use(FakeClient(fail="mod_quiz_start_attempt"))
    r = svc.start_quiz_attempt(7)
    assert r["status"] == "error"


# ---- save_quiz_answers -------------------------------------------------


def test_save_passes_normalised_answers(use):
    c = use(FakeClient())
    r = svc.save_quiz_answers(99, [{"slot": 1, "value": "A"}, {"slot": 2, "value": "B"}], finish=False)
    assert r["status"] == "saved" and r["attempt_id"] == 99
    # The save is no longer the first call: the service reads the
    # attempt's answered slots BEFORE writing, so it can report any
    # collateral clearing afterwards.
    sent = next(params for fn, params in c.calls if fn == "mod_quiz_save_attempt")
    assert sent["attemptid"] == 99
    # `data` is a real external_multiple_structure, so it goes over as an
    # indexed array. The JSON-string form this used to send was rejected
    # by Moodle's validator with [invalidparameter].
    assert sent["data"] == [{"name": "q1", "value": "A"}, {"name": "q2", "value": "B"}]
    assert sent["preflightdata"] == []
    # No `finish` parameter exists on mod_quiz_save_attempt; sending one
    # is an "unexpected parameter" and returns the same [invalidparameter].
    assert "finish" not in sent


def test_save_prefers_explicit_name_over_slot(use):
    """When the iframe path sends {slot, name, value}, the explicit
    name (e.g. 'q100002:1_answer') must win — the slot-derived
    'q<slot>' is only a fallback for callers that don't know the
    Moodle field name."""
    c = use(FakeClient())
    svc.save_quiz_answers(99, [
        {"slot": 1, "name": "q100002:1_answer", "value": "42"},
    ])
    sent = next(params for fn, params in c.calls if fn == "mod_quiz_save_attempt")
    assert sent["data"] == [{"name": "q100002:1_answer", "value": "42"}]


def test_save_finish_true_finalises_via_process_attempt(use):
    # finish is not a save_attempt parameter — finalising is a separate
    # call to mod_quiz_process_attempt, which is where finish lives.
    c = use(FakeClient())
    r = svc.save_quiz_answers(99, [{"slot": 1, "value": "A"}], finish=True)
    assert r["status"] == "submitted"
    assert r["state"] == "finished" and r["grade"] == 8.5
    fns = [fn for fn, _ in c.calls]
    # One call does save + finalise, exactly like Moodle's own submit.
    assert fns == ["mod_quiz_process_attempt"]
    # The param is `finishattempt` — sending `finish` is an unexpected
    # param and Moodle answers [invalidparameter] with no detail. The bool
    # itself is encoded to "1" by _flatten, not here.
    assert c.calls[0][1]["finishattempt"] is True
    assert "finish" not in c.calls[0][1]
    # The answers ride along on the same call so Moodle's $_POST has
    # them — otherwise it re-runs the current page blank and finalises.
    assert c.calls[0][1]["data"] == [{"name": "q1", "value": "A"}]


def test_save_finish_true_without_answers_still_submits(use):
    # Nothing pending is a normal case (user opens, changes nothing,
    # submits). It must still finalise rather than silently no-op.
    c = use(FakeClient())
    # With nothing saved on Moodle there is nothing at risk, so the guard
    # must NOT fire and the submit proceeds.
    c = use(FakeClient(summary_questions=[{"slot": 1, "stateclass": "notyetanswered"}]))
    r = svc.save_quiz_answers(99, [], finish=True)
    assert r["status"] == "submitted"
    assert "mod_quiz_process_attempt" in [fn for fn, _ in c.calls]


def test_save_bad_shape_returns_error(use):
    c = use(FakeClient())
    r = svc.save_quiz_answers(99, "not-a-list")
    assert r["status"] == "error" and "list" in r["reason"]


def test_save_propagates_warnings(use):
    c = use(FakeClient(save_warnings=[{"warningcode": "foo"}]))
    r = svc.save_quiz_answers(99, [{"slot": 1, "value": "x"}])
    assert r["warnings"] == [{"warningcode": "foo"}]


# ---- submit_quiz_attempt ----------------------------------------------


def test_submit_calls_process_with_finish_true(use):
    c = use(FakeClient(summary_questions=[{"slot": 1, "stateclass": "notyetanswered"}]))
    r = svc.submit_quiz_attempt(99)
    assert r["attempt_id"] == 99 and r["state"] == "finished" and r["grade"] == 8.5
    assert next((fn, params) for fn, params in c.calls
                if fn == "mod_quiz_process_attempt") == (
        "mod_quiz_process_attempt",
        {"attemptid": 99, "finishattempt": True, "preflightdata": []},
    )


def test_submit_handles_missing_grade_gracefully(use):
    c = use(FakeClient(summary_questions=[{"slot": 1, "stateclass": "notyetanswered"}]))
    c2 = FakeClient(submit_state="finished")
    # Strip the grade from the response — Moodle sometimes returns None
    # when the grade hasn't been computed yet (e.g. deferred grading).
    class _NoGradeClient(FakeClient):
        def call(self, fn, **params):
            if fn == "mod_quiz_process_attempt":
                return {"state": "finished", "warnings": []}
            return super().call(fn, **params)
    c2 = _NoGradeClient(summary_questions=[{"slot": 1, "stateclass": "notyetanswered"}])
    monkeypatch = __import__("pytest").MonkeyPatch()
    monkeypatch.setattr(svc, "get_instance", lambda name: c2)
    r = svc.submit_quiz_attempt(99)
    assert r["grade"] is None
    monkeypatch.undo()


def test_submit_error_returns_status_error(use):
    c = use(FakeClient(fail="mod_quiz_process_attempt"))
    r = svc.submit_quiz_attempt(99)
    assert r["status"] == "error"


# ---- get_quiz_attempt --------------------------------------------------


def test_resume_returns_attempt_data(use):
    c = use(FakeClient())
    r = svc.get_quiz_attempt(99)
    assert r["attemptid"] == 99
    # Moodle's get_attempt_data requires `page=0` explicitly (passing
    # nothing gets "Invalid parameter value detected" back).
    assert c.calls[0] == ("mod_quiz_get_attempt_data", {"attemptid": 99, "page": 0})


def test_resume_empty_response_returns_safe_shape(use):
    # When Moodle returns no data (or doesn't expose this attempt to the
    # current user), the service should still hand back a shape the UI
    # can render — at minimum an attemptid so the resume banner can
    # show "resumed · attempt 99" and an empty questions list so the
    # form renders without a JS error. The new multi-page fetcher adds
    # state + page_count to that shape; both default to safe values
    # when the upstream call returns nothing.
    class _EmptyClient(FakeClient):
        def call(self, fn, **params):
            if fn == "mod_quiz_get_attempt_data":
                return None
            return super().call(fn, **params)
    c = _EmptyClient()
    monkeypatch = __import__("pytest").MonkeyPatch()
    monkeypatch.setattr(svc, "get_instance", lambda name: c)
    r = svc.get_quiz_attempt(99)
    assert r["attemptid"] == 99
    assert r["questions"] == []
    # page_count falls back to 1 (the first page that returned nothing)
    # so the UI doesn't have to special-case "missing page_count" for
    # the empty-attempt path.
    assert r["page_count"] == 1
    monkeypatch.undo()


def test_resume_loops_through_all_pages(use):
    # Multi-page quizzes: mod_quiz_get_attempt_data returns at most one
    # page at a time. When nextpage is set, the service must keep
    # fetching until the WS stops returning a nextpage marker. Each
    # question gets a `_page` tag so the UI can group / paginate them.
    # This is the regression behind the user's "There are also multiple
    # questions" complaint — the previous single-page fetch only ever
    # returned page 0's questions, so a quiz split over 2+ pages looked
    # truncated.
    class _PagedClient(FakeClient):
        def __init__(self):
            super().__init__()
            self.pages = {
                0: {
                    "attempt": {"id": 99, "state": "inprogress"},
                    "questions": [
                        {"slot": 1, "type": "shortanswer", "name": "Q1"},
                        {"slot": 2, "type": "shortanswer", "name": "Q2"},
                    ],
                    "nextpage": 1,
                },
                1: {
                    "attempt": {"id": 99, "state": "inprogress"},
                    "questions": [
                        {"slot": 3, "type": "shortanswer", "name": "Q3"},
                    ],
                    "nextpage": False,
                },
            }

        def call(self, fn, **params):
            self.calls.append((fn, params))
            if fn == "mod_quiz_get_attempt_data":
                page = params.get("page", 0)
                return self.pages.get(page, {"questions": []})
            return super().call(fn, **params)

    c = use(_PagedClient())
    r = svc.get_quiz_attempt(99)
    # All 3 questions from both pages, in order, with _page tags.
    assert [q["slot"] for q in r["questions"]] == [1, 2, 3]
    assert [q["_page"] for q in r["questions"]] == [0, 0, 1]
    assert r["state"] == "inprogress"
    assert r["page_count"] == 2
    # Two calls were made — one per page. (A third call for a missing
    # page would be a bug; the loop terminates when nextpage is falsy.)
    page_calls = [p for fn, p in c.calls if fn == "mod_quiz_get_attempt_data"]
    assert page_calls == [{"attemptid": 99, "page": 0}, {"attemptid": 99, "page": 1}]


def test_resume_stops_when_nextpage_equals_minus_one(use):
    # The school Moodle sends nextpage=-1 on the LAST page to mean
    # "you have all the questions, no more to fetch". Treating
    # nextpage=-1 as "advance to -1" would hit a "Invalid page number"
    # error from the WS on the next call. The service must recognise
    # any non-advancing nextpage (notably <= current page) and stop
    # without the next call. This is the regression behind the
    # "Resume attempt just spins" symptom on the live site.
    class _MinusOneClient(FakeClient):
        def __init__(self):
            super().__init__()
            self.pages = {
                0: {"attempt": {"id": 99, "state": "inprogress"},
                    "questions": [{"slot": 1, "type": "shortanswer"}],
                    "nextpage": 1},
                1: {"attempt": {"id": 99, "state": "inprogress"},
                    "questions": [{"slot": 2, "type": "shortanswer"}],
                    "nextpage": 2},
                2: {"attempt": {"id": 99, "state": "inprogress"},
                    "questions": [{"slot": 3, "type": "shortanswer"}],
                    "nextpage": 3},
                3: {"attempt": {"id": 99, "state": "inprogress"},
                    "questions": [{"slot": 4, "type": "shortanswer"}],
                    "nextpage": -1},
            }

        def call(self, fn, **params):
            self.calls.append((fn, params))
            if fn == "mod_quiz_get_attempt_data":
                page = params.get("page", 0)
                if page < 0:
                    # Mirrors the live WS: negative pages error out.
                    raise MoodleError("[Invalid page number] quiz/Invalid page number")
                return self.pages.get(page, {"questions": []})
            return super().call(fn, **params)

    c = use(_MinusOneClient())
    r = svc.get_quiz_attempt(99)
    # All 4 questions from pages 0..3, in order, with _page tags.
    assert [q["slot"] for q in r["questions"]] == [1, 2, 3, 4]
    assert [q["_page"] for q in r["questions"]] == [0, 1, 2, 3]
    # page_count is whatever page we landed on, +1 (the cap is the
    # page-after-last, so 3 + 1 = 4 — matches the 4 questions).
    assert r["page_count"] == 4
    # Crucially: no fifth call for page -1. The loop must stop on
    # nextpage=-1 BEFORE issuing that call.
    page_calls = [p for fn, p in c.calls if fn == "mod_quiz_get_attempt_data"]
    assert [call["page"] for call in page_calls] == [0, 1, 2, 3]


def test_resume_stops_after_20_pages_to_avoid_runaway(use):
    # Defensive cap: if Moodle keeps returning nextpage values that
    # keep advancing (e.g. a backend bug where the WS returns nextpage=N
    # for page N-1 forever, never settling to 0 or the current page),
    # the service must give up after a bounded number of pages rather
    # than looping forever. The cap is 20. The natural terminator
    # (`nextpage == page` or falsy) covers the more common bug shapes;
    # this test exercises the cap path.
    class _InfiniteClient(FakeClient):
        def call(self, fn, **params):
            self.calls.append((fn, params))
            if fn == "mod_quiz_get_attempt_data":
                # Always promise nextpage = current_page + 1 so the
                # equality check (`nextpage == page`) never fires and
                # only the cap can stop the loop.
                page = params.get("page", 0)
                return {
                    "attempt": {"id": 99, "state": "inprogress"},
                    "questions": [{"slot": page + 1, "type": "shortanswer"}],
                    "nextpage": page + 1,
                }
            return super().call(fn, **params)

    c = use(_InfiniteClient())
    r = svc.get_quiz_attempt(99)
    page_calls = [p for fn, p in c.calls if fn == "mod_quiz_get_attempt_data"]
    # 20 calls total — the cap. Without the cap this would loop forever.
    assert len(page_calls) == 20
    # Each call still passes attemptid + a page number.
    assert all(call["attemptid"] == 99 for call in page_calls)
    # Pages 0..19 requested; the loop ran the full 20 iterations.
    assert [call["page"] for call in page_calls] == list(range(20))


# ---- data-integrity guards (added 2026-10-15) ---------------------------
#
# Moodle's save_attempt answers {status: true} even when the question
# engine DISCARDED the submission (missing hidden sequence field). A save
# that reports success while keeping nothing is the worst failure this
# codebase can have, so these assert the read-back rather than the call.


def test_save_reports_failure_when_moodle_discarded_the_answer(use):
    # Moodle claims success, but the slot is still unanswered.
    c = use(FakeClient(summary_questions=[{"slot": 1, "stateclass": "notyetanswered"}]))
    r = svc.save_quiz_answers(99, [{"name": "q100001:1_answer", "value": "0"}])
    assert r["status"] == "error", r
    assert r["lost_slots"] == [1]
    assert "did not keep the answer" in r["reason"]


def test_save_reports_success_only_when_the_answer_is_there(use):
    c = use(FakeClient(summary_questions=[{"slot": 1, "stateclass": "answersaved"}]))
    r = svc.save_quiz_answers(99, [{"name": "q100001:1_answer", "value": "0"}])
    assert r["status"] == "saved"
    assert ("mod_quiz_save_attempt", {"attemptid": 99, "data": [
        {"name": "q100001:1_answer", "value": "0"}], "preflightdata": []}) in c.calls


def test_cleared_input_is_not_treated_as_a_lost_answer(use):
    # The user deliberately clearing a box leaves the slot unanswered. That
    # is a legitimate outcome, not a discarded save.
    c = use(FakeClient(summary_questions=[{"slot": 1, "stateclass": "notyetanswered"}]))
    r = svc.save_quiz_answers(99, [{"name": "q100001:1_answer", "value": ""}])
    assert r["status"] == "saved"


def test_sequencecheck_alone_is_not_verified_as_an_answer(use):
    c = use(FakeClient(summary_questions=[{"slot": 1, "stateclass": "notyetanswered"}]))
    r = svc.save_quiz_answers(99, [{"name": "q100001:1_:sequencecheck", "value": "1"}])
    assert r["status"] == "saved", r


def test_finish_refuses_to_clear_saved_answers(use):
    # The corruption that destroyed a real attempt: submit with no answers
    # while Moodle still holds some for the current page.
    c = use(FakeClient(summary_questions=[{"slot": 1, "stateclass": "answersaved"}]))
    r = svc.save_quiz_answers(99, [{"name": "q100001:1_:sequencecheck", "value": "1"}],
                              finish=True)
    assert r["status"] == "error", r
    assert "Refusing to submit" in r["reason"]
    assert not any(fn == "mod_quiz_process_attempt" for fn, _ in c.calls)


def test_finish_proceeds_when_answers_accompany_it(use):
    c = use(FakeClient(summary_questions=[{"slot": 1, "stateclass": "answersaved"}]))
    r = svc.save_quiz_answers(99, [{"name": "q100001:1_answer", "value": "3"}], finish=True)
    assert r["status"] == "submitted"
    assert any(fn == "mod_quiz_process_attempt" for fn, _ in c.calls)


def test_submit_route_refuses_when_answers_exist(use):
    c = use(FakeClient(summary_questions=[{"slot": 1, "stateclass": "answersaved"}]))
    r = svc.submit_quiz_attempt(99)
    assert r["status"] == "error", r
    assert "already has saved answers" in r["reason"]
    assert not any(fn == "mod_quiz_process_attempt" for fn, _ in c.calls)


def test_submit_route_allowed_on_a_blank_attempt(use):
    c = use(FakeClient(summary_questions=[{"slot": 1, "stateclass": "notyetanswered"}]))
    r = svc.submit_quiz_attempt(99)
    assert r.get("status") != "error", r
    assert r["state"] == "finished"


def test_verification_failure_does_not_fake_a_save_error(use):
    # If the read-back itself cannot run (quiz just closed), we must not
    # turn that into "your answer was lost" — a false alarm on a good save
    # is its own kind of data loss in trust.
    class _BrokenSummary(FakeClient):
        def call(self, fn, **params):
            if fn == "mod_quiz_get_attempt_summary":
                raise AssertionError("closed")
            return super().call(fn, **params)

    c = use(_BrokenSummary())
    r = svc.save_quiz_answers(99, [{"name": "q100001:1_answer", "value": "0"}])
    assert r["status"] == "saved", r


# ---- collateral-damage guard (2026-10-19) --------------------------------
#
# Found by a subagent driving the real UI: the dashboard renders ALL pages
# of a multi-page quiz at once, but each autosave shipped only the field
# just edited. Moodle rebuilds $_POST from that payload and re-runs the
# engine across every page, so every OTHER answered question was blanked
# while the API still answered {"status":"saved"}.
#
# The previous verifier only looked at the slots it had just sent, so it
# was blind by construction to exactly this damage.


class _AnsweredThenWipedClient(FakeClient):
    """One slot stays answered; another that was answered before the call
    comes back unanswered — the collateral-damage signature."""

    def __init__(self, before, after):
        super().__init__(summary_questions=after)
        self._seq = [before, after]

    def call(self, fn, **params):
        self.calls.append((fn, params))
        if fn == self.fail:
            raise MoodleError("boom", "nope")
        if fn == "mod_quiz_save_attempt":
            return {"warnings": []}
        if fn == "mod_quiz_process_attempt":
            return {"state": "finished", "grade": 8.5, "warnings": []}
        if fn == "mod_quiz_get_attempt_summary":
            return {"questions": self._seq.pop(0) if self._seq else [],
                    "totalunanswered": 0, "warnings": []}
        raise AssertionError(fn)


def test_save_reports_cleared_answers_it_did_not_intend_to_touch(use):
    # slot 4 was answered before and is blank after; we only sent slot 1.
    c = use(_AnsweredThenWipedClient(
        before=[{"slot": 1, "stateclass": "answersaved"},
                {"slot": 4, "stateclass": "answersaved"}],
        after=[{"slot": 1, "stateclass": "answersaved"},
               {"slot": 4, "stateclass": "notyetanswered"}],
    ))
    r = svc.save_quiz_answers(99, [{"name": "q100001:1_answer", "value": "7"}])
    assert r["status"] == "error", r
    assert r["cleared_slots"] == [4]
    assert "would have cleared answers" in r["reason"]


def test_save_is_clean_when_nothing_collateral_is_lost(use):
    c = use(_AnsweredThenWipedClient(
        before=[{"slot": 1, "stateclass": "notyetanswered"}],
        after=[{"slot": 1, "stateclass": "answersaved"}],
    ))
    r = svc.save_quiz_answers(99, [{"name": "q100001:1_answer", "value": "7"}])
    assert r["status"] == "saved", r


def test_save_does_not_flag_the_slot_being_answered_as_cleared(use):
    # The slot in the payload legitimately goes unanswered -> answered.
    c = use(_AnsweredThenWipedClient(
        before=[{"slot": 1, "stateclass": "notyetanswered"}],
        after=[{"slot": 1, "stateclass": "answersaved"}],
    ))
    r = svc.save_quiz_answers(99, [{"name": "q100001:1_answer", "value": "7"}])
    assert "cleared_slots" not in r


def test_answered_slots_reads_every_slot_not_just_the_payload():
    c = _AnsweredThenWipedClient(
        before=[{"slot": 9, "stateclass": "answersaved"}], after=[])
    got = svc._answered_slots(c, 99)
    assert got == {9}


def test_answered_slots_tolerates_a_failing_read():
    class _Broken(FakeClient):
        def call(self, fn, **params):
            if fn == "mod_quiz_get_attempt_summary":
                raise AssertionError("boom")
            return super().call(fn, **params)
    assert svc._answered_slots(_Broken(), 99) == set()
