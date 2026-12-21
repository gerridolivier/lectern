"""Tests for the per-activity progress services:

  * lesson_progress(course_id, instance) -> {"lessons": [...]}
  * h5p_attempts(course_id, instance)    -> {"activities": [...]}
  * scorm_progress(course_id, instance)  -> {"scorms": [...]}
  * xapi_state(course_id, instance)      -> {"states": [...]}
  * action_events(instance)              -> {"courses": [...]}
  * activity_progress(cmid, instance)    -> {"activity": {...}}

These tests pin the CONTRACT (the shape of the returned dicts, how a refusal
is reported, and the fail-soft behaviour) rather than the internals, so they
stay valid however the implementation resolves each Moodle call.

Everything here is hermetic: a fake Moodle client answers the wsfunctions and
records every call. No network, no token, no .env. The patching pattern
mirrors tests/test_dashboard_reads.py:

    monkeypatch.setattr(progress, "get_instance", lambda name: client)
    monkeypatch.setattr(svc, "course_sections", lambda cid, i: sections)

Both namespaces are patched on purpose: `progress` calls
`course_sections` directly, while `resolve_course` and
`resolve_activity_module` reach the same helper through `moodle_service`.
"""
import copy
import importlib
import json
import pathlib
import sys
import types

import pytest

from lectern import moodle_service as svc
from lectern.moodle_client import MoodleError


def _import_progress():
    """Import `lectern.modules.progress`, whatever the package looks like.

    The package __init__ imports every module in the family, so a sibling
    module that is still being written would stop this file from being
    COLLECTED. This module itself only needs its package to exist, not to be
    fully initialised — so when the package cannot be imported, it is stubbed
    with just its __path__ and the module is loaded from there.
    """
    try:
        return importlib.import_module("lectern.modules.progress")
    except ImportError:
        pass
    import lectern

    modules_dir = pathlib.Path(__file__).resolve().parents[1] / "src" / "lectern" / "modules"
    package = types.ModuleType("lectern.modules")
    package.__path__ = [str(modules_dir)]
    package.__package__ = "lectern.modules"
    sys.modules["lectern.modules"] = package
    lectern.modules = package
    return importlib.import_module("lectern.modules.progress")


progress = _import_progress()


# ---------------------------------------------------------------------------
# fixture data — one consistent Moodle
# ---------------------------------------------------------------------------

USER_ID = 7
BASE_URL = "https://moodle.test"

COURSES = [
    {"id": 101, "shortname": "CS101", "fullname": "Intro to CS", "categoryid": 1,
     "visible": 1, "summary": "", "isfavourite": 0},
    {"id": 202, "shortname": "MATH202", "fullname": "Calculus", "categoryid": 2,
     "visible": 1, "summary": "", "isfavourite": 0},
]


def _module(cmid, name, modname, instance, contextid, course=101):
    """One module of the course contents, in Moodle's own shape.

    `instance` is the ACTIVITY's own id; `contextid` is the module context
    id, which is what an xAPI activity id is built from.
    """
    return {
        "id": cmid, "name": name, "modname": modname, "instance": instance,
        "contextid": contextid, "course": course, "visible": 1, "uservisible": True,
        "url": f"{BASE_URL}/mod/{modname}/view.php?id={cmid}", "description": "",
        "completion": {"completion": 1, "tracked": 1, "type": "manual"},
        "completiondata": {"state": 0, "isoverallcomplete": False},
    }


SECTIONS = {
    101: [
        {
            "id": 900, "name": "Week 1", "summary": "", "visible": 1,
            "uservisible": True, "section": 0, "modules": [
                _module(2001, "Lesson One", "lesson", 4001, 9001),
                _module(2002, "H5P One", "h5pactivity", 4002, 9002),
                _module(2003, "SCORM One", "scorm", 4003, 9003),
                # A module type with no per-activity progress API.
                _module(2004, "Quiz One", "quiz", 4004, 9004),
            ],
        },
    ],
    202: [
        {
            "id": 910, "name": "Week 1", "summary": "", "visible": 1,
            "uservisible": True, "section": 0, "modules": [
                _module(2010, "Broken Lesson", "lesson", 4010, 9010, course=202),
            ],
        },
    ],
}

# -- lesson 4001 -------------------------------------------------------------

LESSON = {
    "id": 4001, "course": 101, "name": "Lesson One", "intro": "<p>Go.</p>",
    "grade": 100, "maxattempts": 0, "timelimit": 0,
}

LESSON_PAGES = [
    {"page": {"id": 1, "lessonid": 4001, "title": "Page one", "typestring": "Content"},
     "answerids": [], "jumps": [], "filescount": 0, "filessizetotal": 0},
    {"page": {"id": 2, "lessonid": 4001, "title": "Page two", "typestring": "Content"},
     "answerids": [], "jumps": [], "filescount": 0, "filessizetotal": 0},
    {"page": {"id": 3, "lessonid": 4001, "title": "Page three", "typestring": "Question"},
     "answerids": [10], "jumps": [], "filescount": 0, "filessizetotal": 0},
]

LESSON_ATTEMPT = {
    "answerpages": [],
    "userstats": {
        "grade": 80.0, "completed": 1750000500, "timetotake": 90,
        "gradeinfo": {"nquestions": 3, "attempts": 1, "total": 100.0,
                      "earned": 80.0, "grade": 80.0, "nmanual": 0, "manualpoints": 0.0},
    },
    "warnings": [],
}

LESSON_PAGES_VIEWED = {
    "pages": [
        {"id": 1, "lessonid": 4001, "pageid": 1, "userid": USER_ID, "retry": 1,
         "flag": 0, "timeseen": 1749999900, "nextpageid": 2},
        {"id": 2, "lessonid": 4001, "pageid": 2, "userid": USER_ID, "retry": 1,
         "flag": 0, "timeseen": 1750000000, "nextpageid": 3},
    ],
    "warnings": [],
}

LESSON_GRADE = {
    "grade": {"nquestions": 3, "attempts": 1, "total": 100.0, "earned": 80.0,
              "grade": 80.0, "nmanual": 0, "manualpoints": 0.0},
    "warnings": [],
}

# -- H5P 4002 ----------------------------------------------------------------

H5P_ATTEMPTS = {
    "activityid": 2002,
    "usersattempts": [
        {
            "userid": USER_ID,
            "attempts": [
                {"id": 7001, "h5pactivityid": 4002, "userid": USER_ID,
                 "timecreated": 1750000000, "timemodified": 1750000100,
                 "attempt": 1, "rawscore": 7, "maxscore": 10, "duration": 120,
                 "completion": 0, "success": 0, "scaled": 0.7},
                {"id": 7002, "h5pactivityid": 4002, "userid": USER_ID,
                 "timecreated": 1750000200, "timemodified": 1750000300,
                 "attempt": 2, "rawscore": 9, "maxscore": 10, "duration": 60,
                 "completion": 1, "success": 1, "scaled": 0.9},
            ],
            "scored": {"title": "Scored", "grademethod": "best", "attempts": []},
        },
        {
            "userid": 99,
            "attempts": [
                {"id": 7010, "h5pactivityid": 4002, "userid": 99,
                 "timecreated": 1750000000, "timemodified": 1750000100,
                 "attempt": 1, "rawscore": 3, "maxscore": 10, "duration": 30,
                 "completion": 0, "success": 0, "scaled": 0.3},
            ],
            "scored": {"title": "Scored", "grademethod": "best", "attempts": []},
        },
    ],
    "warnings": [],
}

H5P_RESULTS = {
    "activityid": 2002,
    "attempts": [
        {"id": 8001, "attemptid": 7001, "subcontent": "", "timecreated": 1750000100,
         "interactiontype": "choice", "description": "Q1", "content": "",
         "rawscore": 7, "maxscore": 10, "duration": 120, "completion": 0,
         "success": 0, "optionslabel": "", "correctlabel": "", "answerlabel": "",
         "track": False},
    ],
    "warnings": [],
}

# -- SCORM 4003 --------------------------------------------------------------

SCORM_SCOES = {
    "scoes": [
        {"id": 500, "scorm": 4003, "manifest": "M1", "organization": "",
         "parent": "/", "identifier": "org", "launch": "", "scormtype": "",
         "title": "SCO One", "sortorder": 1, "extradata": []},
        {"id": 501, "scorm": 4003, "manifest": "M1", "organization": "org",
         "parent": "org", "identifier": "sco1", "launch": "res/index.html",
         "scormtype": "sco", "title": "SCO Two", "sortorder": 2, "extradata": []},
    ],
    "warnings": [],
}

SCORM_USER_DATA = {
    "data": [
        {
            "scoid": 500,
            "userdata": [{"element": "status", "value": "completed"}],
            "defaultdata": [
                {"element": "cmi.core.lesson_status", "value": "incomplete"},
                {"element": "cmi.core.score.raw", "value": ""},
                {"element": "cmi.core.max_score", "value": "100"},
            ],
        },
        {
            "scoid": 501,
            "userdata": [],
            "defaultdata": [
                {"element": "cmi.core.lesson_status", "value": "not attempted"},
            ],
        },
    ],
    "warnings": [],
}

SCORM_TRACKS = {
    500: {
        "data": {"attempt": 2, "tracks": [
            {"element": "cmi.core.lesson_status", "value": "completed"},
            {"element": "cmi.core.score.raw", "value": "85"},
            {"element": "cmi.core.max_score", "value": "100"},
        ]},
        "warnings": [],
    },
    501: {
        "data": {"attempt": 2, "tracks": []},
        "warnings": [{"item": "attempt", "itemid": 2, "warningcode": "notattempted",
                      "message": "Not attempted"}],
    },
}

# -- action events -----------------------------------------------------------

ACTION_COURSES = {
    "future": [],
    "inprogress": [
        {"id": 101, "fullname": "Intro to CS", "shortname": "CS101",
         "idnumber": "", "summary": "", "visible": True},
    ],
    "past": [],
}

ACTION_EVENTS = {
    "groupedbycourse": [
        {
            "courseid": 101, "firstid": 1, "lastid": 2,
            "events": [
                {"id": 1, "name": "Essay One closes", "eventtype": "closesubmission",
                 "component": "mod_assign", "activityname": "Essay One",
                 "timestart": 1750086400, "timeduration": 0, "overdue": False,
                 "isactionevent": True},
                {"id": 2, "name": "A note in my calendar", "eventtype": "user",
                 "component": "core", "activityname": "",
                 "timestart": 1750086400, "timeduration": 0, "overdue": False,
                 "isactionevent": False},
            ],
        },
    ],
}


# ---------------------------------------------------------------------------
# the fake Moodle client
# ---------------------------------------------------------------------------


class FakeMoodle:
    """A canned Moodle.

    Answers the wsfunctions the progress module reads and records every
    call, so a test can assert both the returned data and the call that
    produced it. Unknown wsfunctions answer with an empty dict rather than
    blowing up.
    """

    def __init__(self, instance="school"):
        self.name = instance
        self.base_url = BASE_URL
        self.userid = USER_ID
        self.calls = []
        self.requested_instances = []

        # failure injection
        self.fail_all = False
        self.fail_functions = set()
        self.fail_lesson_ids = set()
        self.fail_h5p_ids = set()
        self.fail_scorm_ids = set()
        self.fail_timelines = set()

        # data (mutable so a test can trim it). Every client gets its OWN
        # deep copy: the module-level fixtures are shared, and a test that
        # trims a course must not trim the next test's Moodle too.
        self.courses = copy.deepcopy(COURSES)
        self.sections = copy.deepcopy(SECTIONS)
        self.lesson = copy.deepcopy(LESSON)
        self.lesson_pages = copy.deepcopy(LESSON_PAGES)
        self.lesson_attempt = copy.deepcopy(LESSON_ATTEMPT)
        self.lesson_pages_viewed = copy.deepcopy(LESSON_PAGES_VIEWED)
        self.lesson_grade = copy.deepcopy(LESSON_GRADE)
        self.h5p_attempts = copy.deepcopy(H5P_ATTEMPTS)
        self.h5p_results = copy.deepcopy(H5P_RESULTS)
        self.scorm_scoes = copy.deepcopy(SCORM_SCOES)
        self.scorm_user_data = copy.deepcopy(SCORM_USER_DATA)
        self.scorm_tracks = copy.deepcopy(SCORM_TRACKS)
        self.action_courses = copy.deepcopy(ACTION_COURSES)
        self.action_events = copy.deepcopy(ACTION_EVENTS)
        self.xapi_states = ["state_one"]
        self.xapi_state_value = {"progress": 42}

    # -- helpers ---------------------------------------------------------
    def course_names(self):
        return {int(c["id"]): c.get("fullname") or c.get("shortname") for c in self.courses}

    def sections_for(self, course_id):
        cid = int(course_id)
        if (self.fail_all or cid not in self.sections
                or "core_course_get_contents" in self.fail_functions):
            raise MoodleError("boom", "boom: fake moodle failure")
        return list(self.sections[cid])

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
        return list(self.courses)

    def _ws_core_course_get_contents(self, p):
        return self.sections_for(p.get("courseid") or 0)

    def _ws_core_course_get_course_module(self, p):
        cmid = int(p.get("cmid") or 0)
        for sections in self.sections.values():
            for section in sections:
                for module in section.get("modules", []):
                    if int(module.get("id") or 0) == cmid:
                        return {"cm": {
                            "id": cmid, "name": module.get("name"),
                            "modname": module.get("modname"),
                            "instance": module.get("instance"),
                            "course": module.get("course", 101),
                        }}
        return {}

    # -- lesson ----------------------------------------------------------
    def _ws_mod_lesson_get_lesson(self, p):
        lid = int(p.get("lessonid") or 0)
        if lid in self.fail_lesson_ids:
            raise MoodleError("nopermissions", "boom: fake moodle failure")
        return {"lesson": dict(self.lesson), "warnings": []}

    def _ws_mod_lesson_get_pages(self, p):
        return {"pages": list(self.lesson_pages), "warnings": []}

    def _ws_mod_lesson_get_user_attempt(self, p):
        lid = int(p.get("lessonid") or 0)
        attempt = int(p.get("lessonattempt") or 0)
        if lid in self.fail_lesson_ids:
            raise MoodleError("nopermissions", "boom: fake moodle failure")
        if attempt != 1:
            raise MoodleError("invalidattempt", "Invalid attempt number")
        return dict(self.lesson_attempt)

    def _ws_mod_lesson_get_content_pages_viewed(self, p):
        return dict(self.lesson_pages_viewed)

    def _ws_mod_lesson_get_user_attempt_grade(self, p):
        return dict(self.lesson_grade)

    def _ws_mod_lesson_get_attempts_overview(self, p):
        # Teacher-only: a student is refused.
        raise MoodleError("nopermissions", "boom: fake moodle failure")

    # -- H5P -------------------------------------------------------------
    def _ws_mod_h5pactivity_get_attempts(self, p):
        hid = int(p.get("h5pactivityid") or 0)
        if hid in self.fail_h5p_ids:
            raise MoodleError("nopermissions", "boom: fake moodle failure")
        return dict(self.h5p_attempts)

    def _ws_mod_h5pactivity_get_user_attempts(self, p):
        # Teacher-only: a student is refused.
        raise MoodleError("nopermissions", "boom: fake moodle failure")

    def _ws_mod_h5pactivity_get_results(self, p):
        hid = int(p.get("h5pactivityid") or 0)
        if hid in self.fail_h5p_ids:
            raise MoodleError("nopermissions", "boom: fake moodle failure")
        return dict(self.h5p_results)

    # -- SCORM -----------------------------------------------------------
    def _ws_mod_scorm_get_scorm_attempt_count(self, p):
        sid = int(p.get("scormid") or 0)
        if sid in self.fail_scorm_ids:
            raise MoodleError("nopermissions", "boom: fake moodle failure")
        return {"attemptscount": 2, "warnings": []}

    def _ws_mod_scorm_get_scorm_scoes(self, p):
        sid = int(p.get("scormid") or 0)
        if sid in self.fail_scorm_ids:
            raise MoodleError("nopermissions", "boom: fake moodle failure")
        return dict(self.scorm_scoes)

    def _ws_mod_scorm_get_scorm_user_data(self, p):
        sid = int(p.get("scormid") or 0)
        if sid in self.fail_scorm_ids:
            raise MoodleError("nopermissions", "boom: fake moodle failure")
        return dict(self.scorm_user_data)

    def _ws_mod_scorm_get_scorm_sco_tracks(self, p):
        scoid = int(p.get("scoid") or 0)
        if scoid in self.fail_scorm_ids:
            raise MoodleError("nopermissions", "boom: fake moodle failure")
        return dict(self.scorm_tracks.get(scoid) or {"data": {"attempt": 1, "tracks": []},
                                                       "warnings": []})

    # -- xAPI ------------------------------------------------------------
    def _ws_core_xapi_get_states(self, p):
        component = p.get("component")
        if component == "mod_scorm":
            # Moodle 4.5 core ships no xAPI handler for SCORM.
            raise MoodleError("Unknown handler", "error/Unknown handler")
        return list(self.xapi_states)

    def _ws_core_xapi_get_state(self, p):
        return self.xapi_state_value

    # -- action events ---------------------------------------------------
    def _ws_core_course_get_enrolled_courses_with_action_events_by_timeline_classification(self, p):
        timeline = p.get("classification")
        if timeline in self.fail_timelines:
            raise MoodleError("boom", "boom: fake moodle failure")
        return {
            "courses": list(self.action_courses.get(timeline, [])),
            "nextoffset": 5, "morecoursesavailable": False,
        }

    def _ws_core_calendar_get_action_events_by_courses(self, p):
        return dict(self.action_events)


@pytest.fixture
def use(monkeypatch):
    """Point the progress module at a fake Moodle.

    Returns a callable that takes (optionally) a client and returns it, so a
    test can then tweak `client.fail_*` before calling the service.
    """
    def _use(client=None, instance="school", extra=None):
        client = client or FakeMoodle(instance)
        clients = {instance.lower(): client}
        for name, other in (extra or {}).items():
            clients[name.lower()] = other
        requested: list[str] = []
        client.requested_instances = requested

        def _get_instance(name):
            requested.append(name)
            return clients.get(str(name).lower(), client)

        def _sections_for(course_id, inst):
            return clients.get(str(inst).lower(), client).sections_for(course_id)

        monkeypatch.setattr(progress, "get_instance", _get_instance)
        monkeypatch.setattr(svc, "get_instance", _get_instance)
        # Both namespaces are patched: `progress` calls course_sections
        # directly, while resolve_course / resolve_activity_module reach it
        # through moodle_service.
        monkeypatch.setattr(progress, "course_sections", _sections_for)
        monkeypatch.setattr(svc, "course_sections", _sections_for)
        monkeypatch.setattr(
            svc, "enrolled_courses",
            lambda inst: list(clients.get(str(inst).lower(), client).courses),
        )
        return client
    return _use


# ---------------------------------------------------------------------------
# lesson_progress
# ---------------------------------------------------------------------------


def test_lesson_progress_reports_pages_and_grade(use):
    c = use()
    r = progress.lesson_progress(101)
    assert r.get("status") == "ok", r
    assert r["course_id"] == 101
    assert len(r["lessons"]) == 1
    lesson = r["lessons"][0]
    assert lesson["cmid"] == 2001
    # The lesson's OWN id, not the site name.
    assert lesson["instance"] == 4001
    assert lesson["name"] == "Lesson One"
    assert lesson["pages_total"] == 3
    assert lesson["pages_viewed"] == 2
    assert lesson["attempt_status"] == "completed"
    assert lesson["completed"] is True
    assert lesson["grade"] == 80.0
    assert lesson["max_grade"] == 100
    assert lesson["last_seen"] == 1750000000


def test_lesson_progress_reports_a_moodle_refusal_without_raising(use):
    c = use()
    c.fail_lesson_ids = {4001}
    r = progress.lesson_progress(101)
    # A refusal must never raise, and must never empty the list.
    assert r.get("status") == "ok", r
    assert len(r["lessons"]) == 1
    assert r["lessons"][0]["pages_total"] is None
    assert any("boom" in n for n in r["notes"]), r["notes"]


def test_lesson_progress_keeps_the_lesson_entry_when_moodle_refuses(use):
    """A lesson Moodle will not open is still listed — with empty values."""
    c = use()
    c.fail_lesson_ids = {4010}
    r = progress.lesson_progress(202)
    assert r.get("status") == "ok", r
    assert len(r["lessons"]) == 1
    assert r["lessons"][0]["cmid"] == 2010
    assert r["lessons"][0]["pages_total"] is None
    assert r["lessons"][0]["attempt_status"] == "unknown"
    assert any("boom" in n for n in r["notes"]), r["notes"]


def test_lesson_progress_with_no_lessons_returns_an_empty_list(use):
    c = use()
    c.sections[101][0]["modules"] = [
        m for m in c.sections[101][0]["modules"] if m["modname"] != "lesson"
    ]
    r = progress.lesson_progress(101)
    assert r.get("status") == "ok", r
    assert r["lessons"] == []


def test_lesson_progress_accepts_a_course_name_fragment(use):
    c = use()
    r = progress.lesson_progress("CS101")
    assert r.get("status") == "ok", r
    assert r["course_id"] == 101


def test_lesson_progress_reports_an_unresolvable_course_without_raising(use):
    c = use()
    r = progress.lesson_progress(9999)
    assert r["status"] == "error"
    assert "9999" in r["reason"]


# ---------------------------------------------------------------------------
# h5p_attempts
# ---------------------------------------------------------------------------


def test_h5p_attempts_reports_this_students_attempts_only(use):
    c = use()
    r = progress.h5p_attempts(101)
    assert r.get("status") == "ok", r
    assert len(r["activities"]) == 1
    activity = r["activities"][0]
    assert activity["cmid"] == 2002
    assert activity["instance"] == 4002
    assert activity["name"] == "H5P One"
    # The other user's attempt must not leak in.
    assert [a["id"] for a in activity["attempts"]] == [7001, 7002]
    assert activity["best_result"] == 9
    assert activity["completed"] is True


def test_h5p_attempts_attaches_the_results_to_the_matching_attempt(use):
    c = use()
    r = progress.h5p_attempts(101)
    attempts = r["activities"][0]["attempts"]
    assert attempts[0]["results"][0]["attemptid"] == 7001
    assert attempts[0]["results"][0]["rawscore"] == 7
    assert attempts[1]["results"] == []


def test_h5p_attempts_reports_a_moodle_refusal_without_raising(use):
    c = use()
    c.fail_h5p_ids = {4002}
    r = progress.h5p_attempts(101)
    assert r.get("status") == "ok", r
    assert len(r["activities"]) == 1
    assert r["activities"][0]["attempts"] == []
    assert any("boom" in n for n in r["notes"]), r["notes"]


# ---------------------------------------------------------------------------
# scorm_progress
# ---------------------------------------------------------------------------


def test_scorm_progress_reports_scoes_and_committed_data(use):
    c = use()
    r = progress.scorm_progress(101)
    assert r.get("status") == "ok", r
    assert len(r["scorms"]) == 1
    scorm = r["scorms"][0]
    assert scorm["cmid"] == 2003
    assert scorm["instance"] == 4003
    assert scorm["name"] == "SCORM One"
    assert scorm["attempt_count"] == 2
    assert scorm["completed"] is True
    assert len(scorm["scoes"]) == 2

    first = scorm["scoes"][0]
    assert first["sco_id"] == 500
    # The committed track beats the default the package shipped with.
    assert first["status"] == "completed"
    assert first["scored"] is True
    assert first["raw_score"] == 85
    assert first["max_score"] == 100
    assert first["data"]["cmi.core.lesson_status"] == "completed"

    second = scorm["scoes"][1]
    assert second["sco_id"] == 501
    assert second["status"] == "not attempted"
    assert second["scored"] is False
    assert second["raw_score"] is None


def test_scorm_progress_reports_a_moodle_refusal_without_raising(use):
    c = use()
    c.fail_scorm_ids = {4003}
    r = progress.scorm_progress(101)
    assert r.get("status") == "ok", r
    assert len(r["scorms"]) == 1
    assert r["scorms"][0]["scoes"] == []
    assert r["scorms"][0]["attempt_count"] is None
    assert any("boom" in n for n in r["notes"]), r["notes"]


# ---------------------------------------------------------------------------
# xapi_state
# ---------------------------------------------------------------------------


def test_xapi_state_reads_back_every_state(use):
    c = use()
    r = progress.xapi_state(101)
    assert r.get("status") == "ok", r
    assert len(r["states"]) == 1
    state = r["states"][0]
    assert state["cmid"] == 2002
    assert state["component"] == "mod_h5pactivity"
    # The xAPI activity id is the activity's CONTEXT id, not the cmid.
    assert state["activity_id"] == 9002
    assert state["state_id"] == "state_one"
    assert state["value"] == {"progress": 42}


def test_xapi_state_notes_a_module_type_with_no_xapi_handler(use):
    c = use()
    r = progress.xapi_state(101)
    assert r.get("status") == "ok", r
    assert any("no xAPI handler for mod_scorm" in n for n in r["notes"]), r["notes"]


def test_xapi_state_sends_the_agent_moodle_can_resolve(use):
    c = use()
    progress.xapi_state(101)
    calls = [params for fn, params in c.calls if fn == "core_xapi_get_states"]
    assert calls, c.calls
    agent = calls[0]["agent"]
    assert '"objectType": "Agent"' in agent
    assert str(USER_ID) in agent


# ---------------------------------------------------------------------------
# action_events
# ---------------------------------------------------------------------------


def test_action_events_lists_the_courses_with_actionable_events(use):
    c = use()
    r = progress.action_events()
    assert r.get("status") == "ok", r
    assert len(r["courses"]) == 1
    course = r["courses"][0]
    assert course["course_id"] == 101
    assert course["name"] == "Intro to CS"
    assert course["shortname"] == "CS101"
    assert course["timeline"] == "inprogress"
    # Only the genuine action event, not the student's own calendar entry.
    assert len(course["action_events"]) == 1
    assert course["action_events"][0]["eventtype"] == "closesubmission"


def test_action_events_reports_a_moodle_refusal_without_raising(use):
    c = use()
    c.fail_timelines = {"inprogress"}
    r = progress.action_events()
    assert r.get("status") == "ok", r
    assert r["courses"] == []
    assert any("boom" in n for n in r["notes"]), r["notes"]


def test_action_events_with_no_actionable_courses_returns_an_empty_list(use):
    c = use()
    c.action_courses = {}
    r = progress.action_events()
    assert r.get("status") == "ok", r
    assert r["courses"] == []


# ---------------------------------------------------------------------------
# activity_progress — the entry point
# ---------------------------------------------------------------------------


def test_activity_progress_dispatches_on_the_module_type(use):
    c = use()
    r = progress.activity_progress(2001)
    assert r.get("status") == "ok", r
    assert r["cmid"] == 2001
    assert r["modname"] == "lesson"
    assert r["course_id"] == 101
    assert r["activity"]["name"] == "Lesson One"
    assert r["activity"]["pages_viewed"] == 2


def test_activity_progress_dispatches_to_scorm(use):
    c = use()
    r = progress.activity_progress(2003)
    assert r.get("status") == "ok", r
    assert r["modname"] == "scorm"
    assert r["activity"]["scoes"][0]["status"] == "completed"


def test_activity_progress_refuses_a_module_type_it_has_no_api_for(use):
    c = use()
    r = progress.activity_progress(2004)
    assert r["status"] == "error"
    assert r["reason"] == "No per-activity progress API for 'quiz'"


def test_activity_progress_reports_an_unresolvable_activity_without_raising(use):
    c = use()
    r = progress.activity_progress(9999)
    assert r["status"] == "error"
    assert r["reason"]


def test_activity_progress_reports_a_moodle_refusal_without_raising(use):
    c = use()
    c.fail_functions = {"core_course_get_course_module"}
    r = progress.activity_progress(2001)
    assert r["status"] == "error"
    assert r["reason"]


# ---------------------------------------------------------------------------
# robustness
# ---------------------------------------------------------------------------


def test_a_malformed_payload_does_not_crash_the_module(use):
    """Moodle answering with the wrong shape must not raise."""
    c = use()
    c.sections[101] = ["not a section", {"modules": [None, {"no id": True}]}]
    r = progress.lesson_progress(101)
    assert r.get("status") == "ok", r
    assert r["lessons"] == []


def test_a_malformed_scorm_payload_does_not_crash_the_module(use):
    c = use()
    c.scorm_scoes = {"scoes": "not a list"}
    c.scorm_user_data = {"data": [{"scoid": 500}]}
    r = progress.scorm_progress(101)
    assert r.get("status") == "ok", r
    assert r["scorms"][0]["scoes"] == []


def test_progress_is_per_instance(use):
    """The instance argument must reach the client, and pick its own data."""
    stem = FakeMoodle("school")
    ems = FakeMoodle("college")
    ems.courses = [{"id": 101, "shortname": "CS101", "fullname": "Intro to CS",
                    "categoryid": 1, "visible": 1, "summary": "", "isfavourite": 0}]
    ems.sections[101] = [
        {"id": 900, "name": "Week 1", "summary": "", "visible": 1,
         "uservisible": True, "section": 0,
         "modules": [_module(2001, "Other Lesson", "lesson", 9999, 9001)]},
    ]
    c = use(stem, instance="school", extra={"college": ems})

    r = progress.lesson_progress(101, instance="college")
    assert r.get("status") == "ok", r
    assert "college" in c.requested_instances
    # The college Moodle answered, so its lesson id is the one reported.
    assert r["lessons"][0]["instance"] == 9999

    r2 = progress.lesson_progress(101, instance="school")
    assert r2["lessons"][0]["instance"] == 4001


def test_a_moodle_refusal_never_leaks_a_credential(use):
    """The refusal text must not carry the token."""
    c = use()
    c.fail_all = True
    r = progress.lesson_progress(101)
    assert r["status"] == "error"
    assert "boom" in r["reason"]
    assert "token" not in json.dumps(r).lower()
