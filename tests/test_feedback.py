"""Tests for the read-only `feedback` (survey/questionnaire) services:

  * feedback_activities(course_id)  -> {"feedbacks": [...]}
  * feedback_items(feedback_id)      -> {"items": [...]}
  * feedback_responses(feedback_id)  -> {"completed": ..., "unfinished": [...]}
  * feedback_analysis(feedback_id)   -> {"analysis": ...}
  * feedback_overview(course_id)     -> {"feedbacks": [...]}

These tests pin the CONTRACT (the shape of the returned dicts, how the
Moodle-specific field names are mapped, and the fail-soft behaviour) rather
than the internals, so they stay valid however the implementation resolves
each Moodle call.

Everything here is hermetic: a fake Moodle client answers the wsfunctions
and records every call. No network, no token, no .env. The patching pattern
mirrors tests/test_dashboard_reads.py:

    monkeypatch.setattr(fb, "get_instance", lambda name: client)
    monkeypatch.setattr(fb, "resolve_course", ...)
    monkeypatch.setattr(fb, "course_sections", ...)
"""
from __future__ import annotations

import copy
import inspect

import pytest

from lectern.modules import feedback as fb
from lectern.moodle_client import MoodleError

USER_ID = 7


# ---------------------------------------------------------------------------
# fixture data — two consistent Moodles, one per instance
# ---------------------------------------------------------------------------


def _module(cmid, name, modname, instance, course):
    return {
        "id": cmid, "name": name, "modname": modname, "instance": instance,
        "course": course, "visible": 1,
    }


def _item(item_id, name, typ, required, position, presentation="", options=""):
    """One row of `mod_feedback_get_items`.

    Moodle names the question type `typ` (not `type`) and returns `options` as
    a PARAM_ALPHA string — both of which the implementation has to map.
    """
    return {
        "id": item_id, "feedback": 501, "template": 0, "name": name,
        "nameformat": 1, "label": "", "presentation": presentation,
        "presentationformat": 1, "typ": typ, "hasvalue": 1,
        "position": position, "required": required, "dependitem": 0,
        "dependvalue": "", "options": options, "itemnumber": position + 1,
        "otherdata": None,
    }


SCHOOL = {
    "courses": [{"id": 101, "shortname": "CS101", "fullname": "Intro to CS"}],
    "sections": {
        101: [{
            "id": 1, "name": "Section 1",
            "modules": [
                _module(900, "Course survey", "feedback", 501, 101),
                _module(901, "Week 1 quiz", "quiz", 77, 101),
            ],
        }],
    },
    # `mod_feedback_get_feedbacks_by_courses` answers with the collection
    # under "feedbacks" and carries the cmid under "coursemodule".
    "feedbacks": {
        101: [{"id": 501, "coursemodule": 900, "course": 101,
               "name": "Course survey", "anonymous": 0, "intro": "<p>Hi</p>",
               "multiple_submit": 1, "publish_stats": 0,
               "completionsubmit": 1}],
    },
    # `mod_feedback_get_feedback_access_information` — the only student-visible
    # source for "is it open" and "have I submitted it".
    "access": {
        501: {
            "canviewanalysis": False, "cancomplete": True, "cansubmit": True,
            "candeletesubmissions": False, "canviewreports": False,
            "canedititems": False, "isempty": False, "isopen": True,
            "isalreadysubmitted": True, "isanonymous": False, "warnings": [],
        },
    },
    "items": {
        501: [
            _item(1, "How do you rate the course?", "radiogroup", True, 0,
                  "Excellent\nGood\nPoor"),
            _item(2, "Anything else?", "text", False, 1, ""),
        ],
    },
    "last_completed": {
        501: {"id": 700, "feedback": 501, "userid": USER_ID,
              "timemodified": 1750000000, "random_response": 0,
              "anonymous_response": 0, "courseid": 101},
    },
    "finished": {
        501: {"responses": [
            {"id": 1, "course_id": 101, "item": 1, "value": "Excellent"},
            {"id": 2, "course_id": 101, "item": 2, "value": "Keep it up"},
        ]},
    },
    "unfinished": {501: {"responses": []}},
    "analysis": {
        "completedcount": 12, "itemscount": 2,
        "itemsdata": [{"item": {"id": 1}, "data": ["Excellent: 5"]}],
        "warnings": [],
    },
    "responses_analysis": {
        "attempts": [{"id": 1, "courseid": 101, "userid": 3,
                      "timemodified": 1750000000, "fullname": "A Student",
                      "responses": [{"id": 1, "name": "value_1",
                                     "printval": "Excellent", "rawval": "Excellent"}]}],
        "totalattempts": 12, "anonattempts": [], "totalanonattempts": 12,
        "warnings": [],
    },
}

COLLEGE = {
    "courses": [{"id": 202, "shortname": "MATH202", "fullname": "Calculus"}],
    "sections": {
        202: [{
            "id": 5, "name": "Section 1",
            "modules": [
                _module(950, "Mid-term survey", "feedback", 601, 202),
            ],
        }],
    },
    "feedbacks": {
        202: [{"id": 601, "coursemodule": 950, "course": 202,
               "name": "Mid-term survey", "anonymous": 1, "intro": "",
               "multiple_submit": 0, "publish_stats": 0,
               "completionsubmit": 0}],
    },
    "access": {
        601: {
            "canviewanalysis": False, "cancomplete": True, "cansubmit": True,
            "candeletesubmissions": False, "canviewreports": False,
            "canedititems": False, "isempty": False, "isopen": False,
            "isalreadysubmitted": False, "isanonymous": True, "warnings": [],
        },
    },
    "items": {
        601: [
            _item(11, "Rate the module", "dropdown", True, 0,
                  "Excellent\nGood\nPoor"),
        ],
    },
    # The student has not completed this one, and it is anonymous.
    "last_completed": {},
    "finished": {601: {"responses": []}},
    "unfinished": {
        601: {"responses": [
            {"id": 9, "course_id": 202, "item": 11, "completed": 3,
             "tmp_completed": 3, "value": "Good"},
        ]},
    },
    "analysis": {},
    "responses_analysis": {},
}

DATASETS = {"school": SCHOOL, "college": COLLEGE}


# ---------------------------------------------------------------------------
# the fake Moodle
# ---------------------------------------------------------------------------


class FakeMoodle:
    """A canned Moodle.

    Answers the wsfunctions the feedback services read and records every
    call, so a test can assert both the returned data and the call that
    produced it. Unknown wsfunctions answer with an empty dict rather than
    blowing up — a caller asking for something the fixture does not model
    should see "no data", not a crash.
    """

    def __init__(self, instance="school"):
        self.name = instance
        self.base_url = "https://moodle.test"
        self.userid = USER_ID
        self.calls = []
        self.requested_instances = []
        self.data = copy.deepcopy(DATASETS.get(instance, SCHOOL))

        # failure injection
        self.fail_all = False
        self.fail_functions = set()
        # wsfunction -> (errorcode, message) for a refusal with a specific code
        self.fail_codes: dict[str, tuple[str, str]] = {}
        # payload injection: wsfunction -> payload to answer with instead
        self.overrides: dict[str, object] = {}
        # courses the caller has no access to (Moodle warns, it does not fail)
        self.no_access: set[int] = set()

    # -- helpers ---------------------------------------------------------
    def course_names(self):
        return {int(c["id"]): c.get("fullname") or c.get("shortname")
                for c in self.data["courses"]}

    def sections_for(self, course_id):
        cid = int(course_id)
        if (self.fail_all or "core_course_get_contents" in self.fail_functions):
            raise MoodleError("boom", "boom: fake moodle failure")
        return list(self.data["sections"].get(cid, []))

    # -- the ws dispatch -------------------------------------------------
    def call(self, fn, **params):
        self.calls.append((fn, dict(params)))
        if self.fail_all:
            raise MoodleError("boom", "boom: fake moodle failure")
        if fn in self.fail_codes:
            code, message = self.fail_codes[fn]
            raise MoodleError(code, message)
        if fn in self.fail_functions:
            raise MoodleError("boom", "boom: fake moodle failure")
        if fn in self.overrides:
            return self.overrides[fn]
        handler = getattr(self, f"_ws_{fn}", None)
        if handler is None:
            return {}
        return handler(params)

    def _ws_core_course_get_contents(self, p):
        return self.sections_for(p.get("courseid") or 0)

    def _ws_mod_feedback_get_feedbacks_by_courses(self, p):
        ids = p.get("courseids")
        if isinstance(ids, (int, str)):
            ids = [ids]
        feedbacks = []
        warnings = []
        for cid in ids or []:
            cid = int(cid)
            if cid in self.no_access:
                warnings.append({"item": "course", "itemid": cid,
                                 "warningcode": "1",
                                 "message": "No access rights in course context"})
                continue
            feedbacks.extend(self.data["feedbacks"].get(cid, []))
        return {"feedbacks": feedbacks, "warnings": warnings}

    def _ws_mod_feedback_get_feedback_access_information(self, p):
        fid = int(p.get("feedbackid") or 0)
        if fid not in self.data["access"]:
            raise MoodleError("invalidrecord",
                              "Can't find data record in database table feedback.")
        return dict(self.data["access"][fid])

    def _ws_mod_feedback_get_items(self, p):
        fid = int(p.get("feedbackid") or 0)
        if fid not in self.data["items"]:
            raise MoodleError("invalidrecord",
                              "Can't find data record in database table feedback.")
        return {"items": list(self.data["items"][fid]), "warnings": []}

    def _ws_mod_feedback_get_last_completed(self, p):
        fid = int(p.get("feedbackid") or 0)
        if fid not in self.data["last_completed"]:
            raise MoodleError("not_completed_yet", "You have not completed this feedback yet.")
        return {"completed": dict(self.data["last_completed"][fid]), "warnings": []}

    def _ws_mod_feedback_get_finished_responses(self, p):
        fid = int(p.get("feedbackid") or 0)
        return dict(self.data["finished"].get(fid, {"responses": []}))

    def _ws_mod_feedback_get_unfinished_responses(self, p):
        fid = int(p.get("feedbackid") or 0)
        return dict(self.data["unfinished"].get(fid, {"responses": []}))

    def _ws_mod_feedback_get_analysis(self, p):
        fid = int(p.get("feedbackid") or 0)
        if not self.data["analysis"]:
            raise MoodleError("nopermission", "Sorry, but you do not currently have "
                                             "permissions to do this action")
        return dict(self.data["analysis"])

    def _ws_mod_feedback_get_responses_analysis(self, p):
        fid = int(p.get("feedbackid") or 0)
        if not self.data["responses_analysis"]:
            raise MoodleError("nopermission", "Sorry, but you do not currently have "
                                             "permissions to do this action")
        return dict(self.data["responses_analysis"])


@pytest.fixture
def use(monkeypatch):
    """Point the module at a fake Moodle.

    Returns the registry of fake clients, keyed by instance name, so a test
    can assert that each instance is served its own data.
    """
    made: dict[str, FakeMoodle] = {}
    # Both instances exist from the start so a test can arrange a Moodle
    # before the service under test asks for it.
    for known in DATASETS:
        made[known] = FakeMoodle(known)

    def _get_instance(name):
        key = name.lower()
        client = made.setdefault(key, FakeMoodle(key))
        client.requested_instances.append(name)
        return client

    def _resolve_course(ref, instance):
        client = made.get(instance.lower())
        courses = client.data["courses"] if client else []
        if isinstance(ref, int):
            if any(int(c["id"]) == ref for c in courses):
                return ref
            raise ValueError(f"No enrolled course has id {ref}.")
        if isinstance(ref, str) and ref.isdigit() and any(
                int(c["id"]) == int(ref) for c in courses):
            return int(ref)
        needle = str(ref).lower()
        matches = [c for c in courses
                   if needle in str(c.get("shortname", "")).lower()
                   or needle in str(c.get("fullname", "")).lower()]
        if len(matches) == 1:
            return int(matches[0]["id"])
        raise ValueError(f"No enrolled course matches {ref!r}.")

    def _course_sections(cid, instance):
        client = made.get(instance.lower())
        return client.sections_for(cid) if client else []

    monkeypatch.setattr(fb, "get_instance", _get_instance)
    monkeypatch.setattr(fb, "resolve_course", _resolve_course)
    monkeypatch.setattr(fb, "course_sections", _course_sections)

    def _use():
        """The registry of fake clients, keyed by instance name."""
        return made

    return _use


def _fn(name):
    """Fetch a service function.

    Fails loudly (rather than skipping) when the implementation has not
    provided it.
    """
    fn = getattr(fb, name, None)
    assert fn is not None, f"{name} is missing from lectern.modules.feedback"
    return fn


# ---------------------------------------------------------------------------
# feedback_activities
# ---------------------------------------------------------------------------


def test_feedback_activities_lists_the_course_feedbacks(use):
    made = use()
    r = _fn("feedback_activities")(101)
    assert r.get("status") == "ok", r
    assert r["course_id"] == 101
    assert len(r["feedbacks"]) == 1
    assert r["feedbacks"][0]["instance"] == 501
    assert "school" in made


def test_feedback_activities_entries_carry_every_contract_key(use):
    use()
    r = _fn("feedback_activities")(101)
    entry = r["feedbacks"][0]
    for key in ("cmid", "instance", "name", "anonymous",
                "completion_status", "open", "closed"):
        assert key in entry, entry


def test_feedback_activities_reports_the_cm_id_and_the_name(use):
    use()
    r = _fn("feedback_activities")(101)
    entry = r["feedbacks"][0]
    assert entry["cmid"] == 900
    assert entry["name"] == "Course survey"


def test_feedback_activities_joins_the_contents_when_moodle_omits_the_cmid(use):
    """Moodle's record carries the cmid under `coursemodule`; if it is
    missing, the course contents are what fills it in."""
    made = use()
    client = made["school"]
    client.overrides["mod_feedback_get_feedbacks_by_courses"] = {
        "feedbacks": [{"id": 501, "course": 101, "name": "Course survey",
                       "anonymous": 0}],
        "warnings": [],
    }
    r = _fn("feedback_activities")(101)
    assert r["feedbacks"][0]["cmid"] == 900
    assert r["feedbacks"][0]["name"] == "Course survey"


def test_feedback_activities_reports_the_student_completion_state(use):
    use()
    r = _fn("feedback_activities")(101)
    entry = r["feedbacks"][0]
    assert entry["completion_status"] is True
    assert entry["open"] is True
    assert entry["closed"] is False


def test_feedback_activities_reports_a_closed_activity(use):
    made = use()
    made["school"].data["access"][501]["isopen"] = False
    r = _fn("feedback_activities")(101)
    entry = r["feedbacks"][0]
    assert entry["open"] is False
    assert entry["closed"] is True


def test_feedback_activities_reports_an_anonymous_activity(use):
    made = use()
    made["school"].data["feedbacks"][101][0]["anonymous"] = 1
    r = _fn("feedback_activities")(101)
    assert r["feedbacks"][0]["anonymous"] is True


def test_feedback_activities_with_no_feedbacks_returns_an_empty_list(use):
    made = use()
    made["school"].data["feedbacks"][101] = []
    r = _fn("feedback_activities")(101)
    assert r["status"] == "ok"
    assert r["feedbacks"] == []


def test_feedback_activities_turns_a_course_warning_into_a_note(use):
    """Moodle reports a course the caller cannot see as a WARNING, not an
    error — the call still succeeds."""
    made = use()
    made["school"].no_access.add(101)
    r = _fn("feedback_activities")(101)
    assert r["status"] == "ok"
    assert r["feedbacks"] == []
    assert any("No access rights" in note for note in r["notes"]), r["notes"]


def test_feedback_activities_reports_a_moodle_refusal_as_an_error(use):
    made = use()
    made["school"].fail_functions = {"mod_feedback_get_feedbacks_by_courses"}
    r = _fn("feedback_activities")(101)
    assert r["status"] == "error"
    assert "boom" in r["reason"]


def test_feedback_activities_rejects_an_unresolvable_course(use):
    use()
    r = _fn("feedback_activities")("no such course")
    assert r["status"] == "error"
    assert r["reason"]


# ---------------------------------------------------------------------------
# feedback_items
# ---------------------------------------------------------------------------


def test_feedback_items_returns_the_questions_in_order(use):
    use()
    r = _fn("feedback_items")(501)
    assert r["status"] == "ok"
    assert r["feedback_id"] == 501
    assert [i["id"] for i in r["items"]] == [1, 2]
    assert [i["position"] for i in r["items"]] == [0, 1]


def test_feedback_items_maps_moodles_typ_field_onto_type(use):
    use()
    r = _fn("feedback_items")(501)
    assert r["items"][0]["type"] == "radiogroup"
    assert r["items"][1]["type"] == "text"


def test_feedback_items_reports_the_required_flag(use):
    use()
    r = _fn("feedback_items")(501)
    assert r["items"][0]["required"] is True
    assert r["items"][1]["required"] is False


def test_feedback_items_splits_the_choices_of_a_choice_question(use):
    """Moodle keeps a choice item's options as newline-separated text."""
    use()
    r = _fn("feedback_items")(501)
    assert r["items"][0]["options"] == ["Excellent", "Good", "Poor"]


def test_feedback_items_gives_a_free_text_question_no_options(use):
    use()
    r = _fn("feedback_items")(501)
    assert r["items"][1]["options"] == []


def test_feedback_items_with_no_items_returns_an_empty_list(use):
    made = use()
    made["school"].data["items"][501] = []
    r = _fn("feedback_items")(501)
    assert r["status"] == "ok"
    assert r["items"] == []


def test_feedback_items_survives_a_malformed_payload(use):
    made = use()
    made["school"].overrides["mod_feedback_get_items"] = {"items": "not-a-list"}
    r = _fn("feedback_items")(501)
    assert r["status"] == "ok"
    assert r["items"] == []
    assert r["notes"], "a malformed payload must be reported as a note"


def test_feedback_items_survives_a_payload_that_is_not_an_object(use):
    made = use()
    made["school"].overrides["mod_feedback_get_items"] = ["nonsense"]
    r = _fn("feedback_items")(501)
    assert r["status"] == "ok"
    assert r["items"] == []
    assert r["notes"]


def test_feedback_items_reports_a_moodle_refusal_as_an_error(use):
    made = use()
    made["school"].fail_functions = {"mod_feedback_get_items"}
    r = _fn("feedback_items")(501)
    assert r["status"] == "error"
    assert "boom" in r["reason"]


# ---------------------------------------------------------------------------
# feedback_responses
# ---------------------------------------------------------------------------


def test_feedback_responses_returns_the_completed_response(use):
    use()
    r = _fn("feedback_responses")(501)
    assert r["status"] == "ok"
    assert r["feedback_id"] == 501
    assert r["completed"]["completed_at"] == 1750000000
    assert r["completed"]["items"] == {"1": "Excellent", "2": "Keep it up"}


def test_feedback_responses_reports_not_completed_yet_as_a_state(use):
    """`not_completed_yet` is a normal state, not a Moodle failure."""
    made = use()
    made["school"].data["last_completed"] = {}
    r = _fn("feedback_responses")(501)
    assert r["status"] == "ok"
    assert r["completed"] is None
    assert any("not completed" in note for note in r["notes"]), r["notes"]


def test_feedback_responses_returns_the_unfinished_answers(use):
    made = use()
    made["school"].data["last_completed"] = {}
    r = _fn("feedback_responses")(501)
    # the school fixture has no unfinished response...
    assert r["unfinished"] == []

    r2 = _fn("feedback_responses")(601, instance="college")
    assert r2["unfinished"] == [
        {"id": 9, "item": 11, "value": "Good"}
    ], r2


def test_feedback_responses_never_raises_on_a_moodle_refusal(use):
    made = use()
    made["school"].fail_functions = {"mod_feedback_get_last_completed"}
    r = _fn("feedback_responses")(501)
    assert isinstance(r, dict)
    assert r["status"] == "error"
    assert r["completed"] is None
    assert "boom" in r["reason"]
    assert r["notes"]


def test_feedback_responses_survives_a_malformed_payload(use):
    made = use()
    made["school"].overrides["mod_feedback_get_last_completed"] = {"completed": "nope"}
    r = _fn("feedback_responses")(501)
    assert r["status"] == "ok"
    assert r["completed"] is None
    assert r["notes"]


# ---------------------------------------------------------------------------
# feedback_analysis
# ---------------------------------------------------------------------------


def test_feedback_analysis_returns_the_aggregate_when_moodle_allows_it(use):
    use()
    r = _fn("feedback_analysis")(501)
    assert r["status"] == "ok"
    assert r["feedback_id"] == 501
    assert r["analysis"]["completedcount"] == 12
    assert r["analysis"]["itemscount"] == 2
    assert r["analysis"]["totalattempts"] == 12


def test_feedback_analysis_reports_a_permission_refusal_as_a_normal_refusal(use):
    """The analysis views are teacher-only. A student's refusal is the
    expected outcome and must be reported, not raised."""
    made = use()
    refusal = ("nopermission", "Sorry, but you do not currently have "
                               "permissions to do this action")
    made["school"].fail_codes = {
        "mod_feedback_get_analysis": refusal,
        "mod_feedback_get_responses_analysis": refusal,
    }
    r = _fn("feedback_analysis")(501)
    assert r["status"] == "error"
    assert r["analysis"] is None
    assert "nopermission" in r["reason"]
    assert r["notes"], "the refusal must be explained in the notes"


def test_feedback_analysis_keeps_what_it_read_when_only_one_call_is_refused(use):
    made = use()
    made["school"].fail_codes = {
        "mod_feedback_get_analysis": ("nopermission", "no permission"),
    }
    r = _fn("feedback_analysis")(501)
    assert r["status"] == "ok"
    assert r["analysis"]["totalattempts"] == 12
    assert any("refused" in note for note in r["notes"]), r["notes"]


def test_feedback_analysis_reports_a_missing_record_as_an_error(use):
    made = use()
    missing = ("invalidrecord",
               "Can't find data record in database table feedback.")
    made["school"].fail_codes = {
        "mod_feedback_get_analysis": missing,
        "mod_feedback_get_responses_analysis": missing,
    }
    r = _fn("feedback_analysis")(501)
    assert r["status"] == "error"
    assert r["analysis"] is None
    assert "invalidrecord" in r["reason"]


# ---------------------------------------------------------------------------
# feedback_overview
# ---------------------------------------------------------------------------


def test_feedback_overview_counts_the_answered_items(use):
    use()
    r = _fn("feedback_overview")(101)
    assert r["status"] == "ok"
    assert r["course_id"] == 101
    row = r["feedbacks"][0]
    assert row["cmid"] == 900
    assert row["name"] == "Course survey"
    assert row["completed"] is True
    assert row["completed_at"] == 1750000000
    assert row["answered"] == 2
    assert row["total"] == 2


def test_feedback_overview_reports_an_unanswered_activity(use):
    made = use()
    made["school"].data["last_completed"] = {}
    made["school"].data["finished"] = {501: {"responses": []}}
    made["school"].data["access"][501]["isalreadysubmitted"] = False
    r = _fn("feedback_overview")(101)
    row = r["feedbacks"][0]
    assert row["completed"] is False
    assert row["answered"] == 0
    assert row["total"] == 2


def test_feedback_overview_trusts_the_access_flag_when_the_response_is_unreadable(use):
    """Moodle's access information says the student submitted the feedback
    even when the stored response cannot be read — that is still a completed
    activity, just one whose answers we cannot see."""
    made = use()
    made["school"].fail_functions = {"mod_feedback_get_finished_responses"}
    r = _fn("feedback_overview")(101)
    row = r["feedbacks"][0]
    assert row["completed"] is True
    assert row["answered"] == 0
    assert row["total"] == 2


def test_feedback_overview_with_no_feedbacks_returns_an_empty_list(use):
    made = use()
    made["school"].data["feedbacks"][101] = []
    r = _fn("feedback_overview")(101)
    assert r["status"] == "ok"
    assert r["feedbacks"] == []


def test_feedback_overview_survives_one_broken_activity(use):
    """One activity that cannot be read must not empty the whole list."""
    made = use()
    client = made["school"]
    client.fail_functions = {"mod_feedback_get_items",
                              "mod_feedback_get_last_completed",
                              "mod_feedback_get_finished_responses"}
    r = _fn("feedback_overview")(101)
    assert r["status"] == "ok"
    assert len(r["feedbacks"]) == 1
    assert r["notes"]


def test_feedback_overview_reports_a_moodle_refusal_as_an_error(use):
    made = use()
    made["school"].fail_functions = {"mod_feedback_get_feedbacks_by_courses"}
    r = _fn("feedback_overview")(101)
    assert r["status"] == "error"
    assert "boom" in r["reason"]


# ---------------------------------------------------------------------------
# cross-cutting: instances, never raising, no credentials
# ---------------------------------------------------------------------------


SERVICE_CALLS = [
    ("feedback_activities", (101,)),
    ("feedback_items", (501,)),
    ("feedback_responses", (501,)),
    ("feedback_analysis", (501,)),
    ("feedback_overview", (101,)),
]


@pytest.mark.parametrize("name,args", SERVICE_CALLS)
def test_service_returns_a_dict_and_never_raises(use, name, args):
    made = use()
    made["school"].fail_all = True
    r = _fn(name)(*args)
    assert isinstance(r, dict), r


@pytest.mark.parametrize("name,args", SERVICE_CALLS)
def test_service_reports_a_moodle_failure_as_an_error_dict(use, name, args):
    made = use()
    made["school"].fail_all = True
    r = _fn(name)(*args)
    assert r.get("status") == "error", r
    assert isinstance(r.get("reason"), str) and r["reason"]


@pytest.mark.parametrize("name,args", SERVICE_CALLS)
def test_service_passes_the_instance_to_the_client(use, name, args):
    made = use()
    _fn(name)(*args, instance="college")
    assert "college" in made, "the client factory was never asked for an instance"
    assert made["college"].calls, "the college client was never called"


def test_each_instance_is_served_its_own_data(use):
    """The two Moodles must not bleed into each other."""
    made = use()
    stem = _fn("feedback_activities")(101, instance="school")
    ems = _fn("feedback_activities")(202, instance="college")
    assert stem["feedbacks"][0]["instance"] == 501
    assert ems["feedbacks"][0]["instance"] == 601
    assert ems["feedbacks"][0]["name"] == "Mid-term survey"


def test_every_service_takes_an_instance_with_a_default(use):
    """The integration point calls these as `fn(..., instance=...)`, so the
    instance keyword must exist and must default to the standard instance."""
    from lectern.moodle_service import DEFAULT_INSTANCE

    for name, _args in SERVICE_CALLS:
        fn = _fn(name)
        params = inspect.signature(fn).parameters
        assert "instance" in params, name
        assert params["instance"].default == DEFAULT_INSTANCE, name


def test_the_module_does_not_import_the_web_package():
    """`lectern.modules` must not import `..web` (or `..server`) — the web
    package imports the services, so the other way round is an import cycle."""
    source = inspect.getsource(fb)
    assert "from ..web" not in source
    assert "from ..server" not in source
    assert "import web" not in source
