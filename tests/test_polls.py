"""Tests for the `polls` services (Moodle's `choice` activity):

  * poll_choices(cmid)          -> {"options": [...], "selected": ...}
  * submit_vote(cmid, option_id)-> {"selected": ...}          (THE WRITE)
  * polls_overview(course_id)   -> {"polls": [...]}

These tests pin the CONTRACT (the shape of the returned dicts, how Moodle's
own field names are mapped, and the fail-soft behaviour) rather than the
internals, so they stay valid however the implementation resolves each
Moodle call. The one thing that IS pinned to the internals is the parameter
shape Moodle demands, because that is the thing that breaks silently.

Everything here is hermetic: a fake Moodle client answers the wsfunctions and
records every call. No network, no token, no .env. The patching pattern
mirrors tests/test_social.py:

    monkeypatch.setattr(pol, "get_instance", lambda name: client)
    monkeypatch.setattr(pol, "resolve_course", ...)

The module is loaded straight from its file so that this test file does not
depend on `lectern.modules.__init__` — that imports every sibling family,
and the siblings are landing in parallel.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from lectern.moodle_client import MoodleError

USER_ID = 7

_SRC = Path(__file__).resolve().parents[1] / "src"
_MODULE_PATH = _SRC / "lectern" / "modules" / "polls.py"




from lectern.modules import polls as pol


# ---------------------------------------------------------------------------
# fixture data — a course with two polls, a group choice and an assignment
# ---------------------------------------------------------------------------


def _module(cmid, name, modname, instance, course, uservisible=True):
    return {
        "id": cmid, "name": name, "modname": modname, "instance": instance,
        "course": course, "visible": 1, "uservisible": uservisible,
        "contextid": 500000 + cmid,
    }


def _option(option_id, text, votes, checked=False, disabled=False):
    """One option of `mod_choice_get_choice_options`.

    `checked` is the student's own answer; `countanswers` is the vote count.
    Moodle declares `checked` as a boolean, so it arrives as true/false.
    """
    return {
        "id": option_id, "text": text, "maxanswers": 0, "displaylayout": False,
        "countanswers": votes, "checked": checked, "disabled": disabled,
    }


def _choice(choice_id, cmid, name, course=8301, allowmultiple=False, allowupdate=False):
    """One row of `mod_choice_get_choices_by_courses`.

    `id` is the choice's OWN instance id (small numbers);
    `coursemodule` is its cmid (841419-841426). The two id spaces never
    overlap, which is exactly why the cmid must not be sent to Moodle.
    """
    return {
        "id": choice_id, "coursemodule": cmid, "course": course, "name": name,
        "allowmultiple": allowmultiple, "allowupdate": allowupdate,
        "timeopen": 0, "timeclose": 0, "showresults": 1, "includeinactive": False,
        "intro": "",
    }


SCHOOL = {
    "courses": [{"id": 8301, "shortname": "POLL101", "fullname": "Polling practice"}],
    "sections": {
        8301: [{
            "id": 1, "name": "Section 1",
            "modules": [
                _module(841419, "Poll 1: Which lab slot suits you?", "choice", 3622, 8301),
                _module(841420, "Poll 2: Which topic should we revise first?",
                        "choice", 3623, 8301),
                # `mod_choicegroup` is a DIFFERENT plugin, not a poll.
                _module(841430, "Group sign-up", "choicegroup", 900, 8301),
                _module(841431, "Essay", "assign", 501, 8301),
            ],
        }],
    },
    # `core_course_get_course_module` is the authoritative cmid -> activity
    # mapping that `resolve_activity_module` uses.
    "course_modules": {
        841419: {"id": 841419, "course": 8301, "modname": "choice", "instance": 3622,
                 "name": "Poll 1: Which lab slot suits you?", "visible": 1},
        841420: {"id": 841420, "course": 8301, "modname": "choice", "instance": 3623,
                 "name": "Poll 2: Which topic should we revise first?", "visible": 1},
        841430: {"id": 841430, "course": 8301, "modname": "choicegroup", "instance": 900,
                 "name": "Group sign-up", "visible": 1},
        841431: {"id": 841431, "course": 8301, "modname": "assign", "instance": 501,
                 "name": "Essay", "visible": 1},
    },
    "choices": [
        _choice(3622, 841419, "Poll 1: Which lab slot suits you?"),
        _choice(3623, 841420, "Poll 2: Which topic should we revise first?"),
    ],
    # Option ids live in ONE global `choice_options` sequence across every
    # poll on the site.
    "options": {
        3622: [_option(4757, "Yes", 12), _option(4758, "No", 7)],
        # The student HAS voted in this one.
        3623: [_option(4759, "Yes", 87, checked=True, disabled=True),
              _option(4760, "No", 98)],
    },
}

# college has no choice activities at all.
COLLEGE = {
    "courses": [{"id": 202, "shortname": "MATH202", "fullname": "Calculus"}],
    "sections": {202: []},
    "course_modules": {},
    "choices": [],
    "options": {},
}

DATASETS = {"school": SCHOOL, "college": COLLEGE}

# The functions this module must never call.
FORBIDDEN_CALLS = {
    "mod_choice_view_choice",
    "mod_choice_delete_choice_responses",
    "mod_choicegroup_get_choicegroup_options",
    "mod_choicegroup_submit_choicegroup_response",
    "mod_choicegroup_view_choicegroup",
    "mod_choicegroup_delete_choicegroup_responses",
}

# The one write this module is allowed to make, and only from `submit_vote`.
WRITE_CALL = "mod_choice_submit_choice_response"


# ---------------------------------------------------------------------------
# the fake Moodle client
# ---------------------------------------------------------------------------


class FakeMoodle:
    """A canned Moodle.

    Answers the wsfunctions the poll services use and records every call, so
    a test can assert both the returned data and the call that produced it.
    Unknown wsfunctions answer with an empty dict rather than blowing up —
    a caller asking for something the fixture does not model should see
    "no data", not a crash.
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
        # wsfunction -> payload to answer with instead
        self.overrides: dict[str, object] = {}
        # wsfunction -> a refusal for ONE argument only
        self.fail_when: dict[str, object] = {}

    # -- helpers ---------------------------------------------------------
    def called(self, fn):
        return [params for name, params in self.calls if name == fn]

    def names(self):
        return [name for name, _ in self.calls]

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
        condition = self.fail_when.get(fn)
        if condition is not None:
            key, value = condition
            if params.get(key) == value:
                raise MoodleError("boom", f"boom: fake moodle failure for {key}={value}")
        handler = getattr(self, f"_ws_{fn}", None)
        if handler is None:
            return {}
        return handler(params)

    def _ws_core_enrol_get_users_courses(self, p):
        return list(self.data["courses"])

    def _ws_core_course_get_contents(self, p):
        cid = int(p.get("courseid") or 0)
        return list(self.data["sections"].get(cid, []))

    def _ws_core_course_get_course_module(self, p):
        cmid = int(p.get("cmid") or 0)
        cm = self.data["course_modules"].get(cmid)
        if cm is None:
            raise MoodleError("invalidrecord",
                              "Can't find data record in database table course_modules.")
        return {"cm": dict(cm)}

    def _ws_mod_choice_get_choice_options(self, p):
        choiceid = int(p.get("choiceid") or 0)
        if choiceid not in self.data["options"]:
            raise MoodleError("invalidcoursemodule", "Invalid course module ID")
        return {"options": list(self.data["options"][choiceid]), "warnings": []}

    def _ws_mod_choice_get_choices_by_courses(self, p):
        return {"choices": list(self.data["choices"]), "warnings": []}

    def _ws_mod_choice_submit_choice_response(self, p):
        choiceid = int(p.get("choiceid") or 0)
        responses = p.get("responses") or []
        if choiceid not in self.data["options"]:
            raise MoodleError("invalidcoursemodule", "Invalid course module ID")
        if not isinstance(responses, list) or not responses:
            raise MoodleError("invalidparameter", "Invalid parameter value detected")
        known = {o["id"] for o in self.data["options"][choiceid]}
        for option_id in responses:
            if int(option_id) not in known:
                raise MoodleError("cannotsubmit", "You cannot submit your response.")
        return {
            "answers": [{"id": 9000 + choiceid, "choiceid": choiceid, "userid": USER_ID,
                         "optionid": int(responses[0]), "timemodified": 1750000000}],
            "warnings": [],
        }


@pytest.fixture
def use(monkeypatch):
    """Point the module at a fake Moodle.

    Returns the registry of fake clients, keyed by instance name, so a test
    can assert that each instance is served its own data.
    """
    made: dict[str, FakeMoodle] = {}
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

    monkeypatch.setattr(pol, "get_instance", _get_instance)
    monkeypatch.setattr(pol, "resolve_course", _resolve_course)
    # `resolve_activity_module` lives in moodle_service and falls back to the
    # enrolled courses' contents; patch that too so a fallback can never
    # reach the network.
    monkeypatch.setattr("lectern.moodle_service.get_instance", _get_instance)

    def _use():
        """The registry of fake clients, keyed by instance name."""
        return made

    return _use


def _fn(name):
    """Fetch a service function.

    Fails loudly (rather than skipping) when the implementation has not
    provided it.
    """
    fn = getattr(pol, name, None)
    assert fn is not None, f"{name} is missing from lectern.modules.polls"
    return fn


# ---------------------------------------------------------------------------
# poll_choices
# ---------------------------------------------------------------------------


def test_poll_choices_returns_the_options_and_the_selection(use):
    use()
    r = _fn("poll_choices")(841419)
    assert r.get("status") == "ok", r
    assert r["cmid"] == 841419
    assert r["name"] == "Poll 1: Which lab slot suits you?"
    assert len(r["options"]) == 2
    for option in r["options"]:
        for key in ("id", "text", "votes", "selected"):
            assert key in option, option
    first = r["options"][0]
    assert first["id"] == 4757
    assert first["text"] == "Yes"
    assert first["votes"] == 12
    assert first["selected"] is False
    # the student has not voted in this poll
    assert r["selected"] is None


def test_poll_choices_sends_the_choice_instance_id_not_the_cmid(use):
    made = use()
    _fn("poll_choices")(841419)
    call = made["school"].called("mod_choice_get_choice_options")
    assert len(call) == 1
    # Moodle wants the choice's OWN instance id (3622). The cmid (841419)
    # belongs to a different id space and answers
    # `[invalidcoursemodule] Invalid course module ID` — the same error a
    # non-existent poll gives.
    assert call[0]["choiceid"] == 3622
    assert call[0]["choiceid"] != 841419


def test_poll_choices_reports_the_student_vote(use):
    use()
    r = _fn("poll_choices")(841420)
    assert r["status"] == "ok", r
    # Moodle marks the chosen option with `checked`.
    assert r["selected"] == 4759
    assert [o["selected"] for o in r["options"]] == [True, False]


def test_poll_choices_refusal_is_reported_not_raised(use):
    made = use()
    made["school"].fail_codes["mod_choice_get_choice_options"] = (
        "nopermission", "Sorry, but you do not currently have permissions to do that.")
    r = _fn("poll_choices")(841419)
    assert r["status"] == "error"
    assert "nopermission" in r["reason"]
    assert r["cmid"] == 841419


def test_poll_choices_survives_a_malformed_payload(use):
    made = use()
    made["school"].overrides["mod_choice_get_choice_options"] = "not a payload"
    r = _fn("poll_choices")(841419)
    assert r["status"] == "ok"
    assert r["options"] == []
    assert r["selected"] is None
    assert r["notes"], r["notes"]


def test_poll_choices_refuses_an_activity_that_is_not_a_poll(use):
    use()
    r = _fn("poll_choices")(841430)  # a `choicegroup` activity
    assert r["status"] == "error"
    assert "not a poll" in r["reason"]


def test_poll_choices_refuses_an_activity_that_is_not_an_activity_at_all(use):
    use()
    r = _fn("poll_choices")(841431)  # an assignment
    assert r["status"] == "error"
    assert "not a poll" in r["reason"]


def test_poll_choices_reports_an_unknown_activity(use):
    use()
    r = _fn("poll_choices")(999999)
    assert r["status"] == "error"
    assert r["reason"]
    assert r["cmid"] == 999999


def test_poll_choices_never_votes(use):
    made = use()
    _fn("poll_choices")(841419)
    _fn("poll_choices")(841420)
    assert WRITE_CALL not in made["school"].names()


# ---------------------------------------------------------------------------
# submit_vote — the write
# ---------------------------------------------------------------------------


def test_submit_vote_records_the_vote(use):
    made = use()
    r = _fn("submit_vote")(841419, 4757)
    assert r.get("status") == "ok", r
    assert r["cmid"] == 841419
    assert r["option_id"] == 4757
    # Moodle's own answer carries the row it stored, so it IS the read-back.
    assert r["selected"] == 4757
    call = made["school"].called(WRITE_CALL)
    assert len(call) == 1
    # `responses` is a LIST of option ids and `choiceid` is the INSTANCE id.
    assert call[0]["choiceid"] == 3622
    assert call[0]["responses"] == [4757]


def test_submit_vote_refuses_an_option_from_another_poll_without_calling_moodle(use):
    made = use()
    r = _fn("submit_vote")(841419, 4759)  # 4759 belongs to poll 3623
    assert r["status"] == "error"
    assert "4759" in r["reason"]
    assert made["school"].called(WRITE_CALL) == [], "Moodle was asked to write"


def test_submit_vote_refuses_an_option_that_does_not_exist_at_all(use):
    made = use()
    r = _fn("submit_vote")(841419, 424242)
    assert r["status"] == "error"
    assert made["school"].called(WRITE_CALL) == []


def test_submit_vote_refuses_an_option_id_that_is_not_a_number(use):
    made = use()
    r = _fn("submit_vote")(841419, "abc")
    assert r["status"] == "error"
    assert made["school"].called(WRITE_CALL) == []


def test_submit_vote_accepts_a_numeric_option_id_as_a_string(use):
    made = use()
    r = _fn("submit_vote")(841419, "4757")
    assert r.get("status") == "ok", r
    assert r["option_id"] == 4757
    assert made["school"].called(WRITE_CALL)[0]["responses"] == [4757]


def test_submit_vote_reports_a_moodle_refusal(use):
    made = use()
    made["school"].fail_codes[WRITE_CALL] = (
        "missingrequiredcapability",
        "Sorry, but you do not currently have permissions to do that (allowupdate).")
    r = _fn("submit_vote")(841419, 4757)
    assert r["status"] == "error"
    assert "missingrequiredcapability" in r["reason"]
    assert "allowupdate" in r["reason"]


def test_submit_vote_reports_an_empty_answer_from_moodle(use):
    made = use()
    made["school"].overrides[WRITE_CALL] = {"answers": [], "warnings": []}
    r = _fn("submit_vote")(841419, 4757)
    assert r["status"] == "ok"
    assert r["selected"] is None
    assert r["notes"], r["notes"]


def test_submit_vote_refuses_an_activity_that_is_not_a_poll(use):
    made = use()
    r = _fn("submit_vote")(841430, 4757)
    assert r["status"] == "error"
    assert made["school"].called(WRITE_CALL) == []


def test_submit_vote_reads_the_options_before_it_writes(use):
    made = use()
    _fn("submit_vote")(841419, 4757)
    names = made["school"].names()
    assert names.index("mod_choice_get_choice_options") < names.index(WRITE_CALL)


# ---------------------------------------------------------------------------
# polls_overview
# ---------------------------------------------------------------------------


def test_polls_overview_lists_every_poll_with_its_options(use):
    use()
    r = _fn("polls_overview")(8301)
    assert r.get("status") == "ok", r
    assert r["course_id"] == 8301
    assert len(r["polls"]) == 2
    by_cmid = {p["cmid"]: p for p in r["polls"]}
    assert set(by_cmid) == {841419, 841420}
    for poll in r["polls"]:
        for key in ("cmid", "instance", "name", "options", "selected"):
            assert key in poll, poll
    assert by_cmid[841419]["instance"] == 3622
    assert by_cmid[841420]["instance"] == 3623
    assert len(by_cmid[841419]["options"]) == 2
    assert by_cmid[841419]["selected"] is None
    assert by_cmid[841420]["selected"] == 4759


def test_polls_overview_sends_the_course_ids_as_a_list(use):
    made = use()
    _fn("polls_overview")(8301)
    call = made["school"].called("mod_choice_get_choices_by_courses")
    assert len(call) == 1
    assert call[0]["courseids"] == [8301]


def test_polls_overview_with_no_polls_is_an_empty_list(use):
    r = _fn("polls_overview")(202, instance="college")
    assert r["status"] == "ok"
    assert r["polls"] == []


def test_polls_overview_keeps_the_other_polls_when_one_fails(use):
    made = use()
    made["school"].fail_when["mod_choice_get_choice_options"] = ("choiceid", 3623)
    r = _fn("polls_overview")(8301)
    assert r["status"] == "ok"
    assert len(r["polls"]) == 2
    by_cmid = {p["cmid"]: p for p in r["polls"]}
    assert by_cmid[841420]["options"] == []
    assert by_cmid[841419]["options"], "the readable poll must survive"
    assert any("3623" in note for note in r["notes"]), r["notes"]


def test_polls_overview_refusal_is_reported_not_raised(use):
    made = use()
    made["school"].fail_codes["mod_choice_get_choices_by_courses"] = (
        "nopermissions", "Sorry, but you do not currently have permissions to do that")
    r = _fn("polls_overview")(8301)
    assert r["status"] == "error"
    assert "nopermissions" in r["reason"]
    assert r["polls"] == []


def test_polls_overview_survives_a_malformed_payload(use):
    made = use()
    made["school"].overrides["mod_choice_get_choices_by_courses"] = {"choices": "nope"}
    r = _fn("polls_overview")(8301)
    assert r["status"] == "ok"
    assert r["polls"] == []
    assert r["notes"], r["notes"]


def test_polls_overview_never_votes(use):
    made = use()
    _fn("polls_overview")(8301)
    assert WRITE_CALL not in made["school"].names()


# ---------------------------------------------------------------------------
# cross-cutting
# ---------------------------------------------------------------------------


def test_two_failures_do_not_share_one_options_list(use):
    """A failure must not hand out the same list to every caller."""
    use()
    first = _fn("poll_choices")(999999)
    second = _fn("poll_choices")(999998)
    assert first["status"] == "error" and second["status"] == "error"
    first["options"].append("mutated")
    assert second["options"] == []


def test_instances_are_served_their_own_data(use):
    made = use()
    stem = _fn("poll_choices")(841419)
    ems = _fn("poll_choices")(841419, instance="college")
    assert stem["status"] == "ok"
    assert ems["status"] == "error"  # college has no such activity
    assert made["school"].requested_instances == ["school"]
    assert made["college"].requested_instances == ["college"]


def test_the_read_functions_never_call_a_write(use):
    made = use()
    _fn("poll_choices")(841419)
    _fn("poll_choices")(841420)
    _fn("polls_overview")(8301)
    called = {name for name, _ in made["school"].calls}
    assert called & FORBIDDEN_CALLS == set(), called & FORBIDDEN_CALLS
    assert WRITE_CALL not in called, called


def test_no_service_raises_on_a_moodle_refusal(use):
    made = use()
    made["school"].fail_all = True
    for name, args in (("poll_choices", (841419,)),
                       ("submit_vote", (841419, 4757)),
                       ("polls_overview", (8301,))):
        r = _fn(name)(*args)
        assert r.get("status") == "error", (name, r)
        assert r.get("reason"), (name, r)


def test_the_token_never_leaves_the_module(use):
    made = use()
    made["school"].base_url = "https://moodle.test"
    r = _fn("poll_choices")(841419)
    blob = repr(r)
    assert "wstoken" not in blob
    assert "token" not in blob.lower()
