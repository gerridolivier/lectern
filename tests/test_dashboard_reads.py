"""Tests for the three lectern-web dashboard read services:

  * list_assignments_detailed(instance) -> {"assignments": [...]}
  * get_activity_content(cmid, instance) -> {cmid, modname, name, url, ...}
  * get_course_navigation(instance) -> {categories, recent, timeline}

These tests pin the CONTRACT (the shape of the returned dicts, how a
submission state is derived, and the fail-soft behaviour) rather than the
internals, so they stay valid however the implementation resolves each
Moodle call. Where the contract says "None" they assert None.

Everything here is hermetic: a fake Moodle client answers the wsfunctions
and records every call. No network, no token, no .env. The patching pattern
mirrors tests/test_quiz_attempts.py and tests/test_quiz_attempt_tools.py:

    monkeypatch.setattr(svc, "get_instance", lambda name: client)
    monkeypatch.setattr(svc, "course_names", lambda c: {...})
    monkeypatch.setattr(svc, "enrolled_courses", lambda i: [...])
"""
import pytest

from lectern import moodle_service as svc
from lectern.moodle_client import MoodleError


# ---------------------------------------------------------------------------
# fixture data — one consistent Moodle
# ---------------------------------------------------------------------------
#
# The same fact is deliberately stored in EVERY shape Moodle exposes it in
# (the submission block, the deprecated `lastattempt` block, the gradebook
# items, the assignment record), and always with the same value. That way the
# tests do not depend on WHICH call the implementation happens to use — only
# on the contract it must honour.

USER_ID = 7
BASE_URL = "https://moodle.test"

COURSES = [
    {"id": 101, "shortname": "CS101", "fullname": "Intro to CS",
     "categoryid": 1, "visible": 1, "summary": "", "isfavourite": 0},
    {"id": 202, "shortname": "MATH202", "fullname": "Calculus",
     "categoryid": 2, "visible": 1, "summary": "", "isfavourite": 0},
    {"id": 303, "shortname": "DS303", "fullname": "Data Science",
     "categoryid": 1, "visible": 1, "summary": "", "isfavourite": 0},
]

CATEGORIES = [
    {"id": 1, "name": "Computer Science", "parentid": 0, "sortorder": 1,
     "coursenumber": "CS", "visible": 1, "path": "/1", "depth": 1},
    {"id": 2, "name": "Mathematics", "parentid": 0, "sortorder": 2,
     "coursenumber": "MATH", "visible": 1, "path": "/2", "depth": 1},
    {"id": 3, "name": "Archived 2023", "parentid": 0, "sortorder": 3,
     "coursenumber": "", "visible": 0, "path": "/3", "depth": 1},
]

PAGE_HTML = "<p>Welcome to <b>Week 1</b>.</p>"
LABEL_HTML = "<p>Read the handbook before the first class.</p>"
FORUM_HTML = "<p>Ask questions here.</p>"

FEEDBACK_TEXT = "Nice work, well argued."


def _assignment(aid, cmid, course, name, duedate, maxgrade):
    """One row of `mod_assign_get_assignments`."""
    return {
        "id": aid, "cmid": cmid, "course": course, "name": name,
        "intro": f"<p>Brief for {name}.</p>",
        "duedate": duedate, "cutoffdate": duedate, "maxgrade": maxgrade,
        "grademethod": 1, "attemptnum": 0, "allowattempts": 0,
        "files": [], "feedback": "",
    }


ASSIGNMENTS_BY_COURSE = {
    101: [
        _assignment(1001, 2001, 101, "Essay One", 1750000000, 100.0),
        _assignment(1002, 2002, 101, "Essay Two", 1750086400, 50.0),
    ],
    # Course 202 is the "bad course" used by the isolation test.
    202: [
        _assignment(1003, 2003, 202, "Broken Assignment", 1750172800, 10.0),
    ],
    303: [
        _assignment(1004, 2004, 303, "Draft Assignment", 1750259200, 20.0),
        _assignment(1005, 2005, 303, "Untouched Assignment", 1750345600, 20.0),
        _assignment(1006, 2006, 303, "Undated Assignment", 0, 20.0),
    ],
}


def _submission(assignid, *, status, submitted, modified, maxgrade=None,
                grade=None, feedback=None, gradingstatus="notgraded"):
    """The `submission` block of a `mod_assign_get_submission_status` answer.

    A grade is only ever present on a graded submission: an ungraded
    submission has NO `grade` key at all (Moodle sends an empty string, which
    is indistinguishable from a zero mark once it has been cast to a float),
    so "absent" is modelled as absent.
    """
    sub = {
        "id": 9000 + assignid,
        "userid": USER_ID,
        "assignmentid": assignid,
        "timemodified": modified,
        "timecreated": modified,
        "status": status,
        "workflow_state": status,
        "submitted": submitted,
        "gradingstatus": gradingstatus,
        "attemptnumber": 1 if submitted else 0,
    }
    if maxgrade is not None:
        sub["grademax"] = maxgrade
    if grade is not None:
        sub["grade"] = grade
        sub["gradedate"] = modified
    if feedback is not None:
        sub["feedback"] = feedback
    return sub


def _status_payload(sub, grades=None, plugins=None):
    """`mod_assign_get_submission_status` answers with the submission twice:
    under `lastattempt` (what this codebase reads) and under
    `assignments[0].submission`. Both carry the same block."""
    block = dict(sub)
    block["user"] = {"id": USER_ID, "fullname": "Test Student"}
    return {
        "assignments": [
            {
                "id": sub["assignmentid"],
                "grades": list(grades or []),
                "submission": block,
                "gradingstatus": sub["gradingstatus"],
                "user": {"id": USER_ID, "fullname": "Test Student"},
            }
        ],
        "lastattempt": {
            "submission": block,
            "gradingstatus": sub["gradingstatus"],
            "user": {"id": USER_ID, "fullname": "Test Student"},
        },
        "feedback": {
            "grade": {"grade": sub["grade"]} if "grade" in sub else {},
            "plugins": list(plugins or []),
        },
        "warnings": [],
        "locked": False,
    }


_COMMENTS_PLUGIN = [{
    "type": "comments",
    "editorfields": [{"text": FEEDBACK_TEXT}],
    "fileareas": [],
}]

SUBMISSION_STATUS = {
    # graded: a mark AND feedback came back.
    1001: _status_payload(
        _submission(1001, status="graded", submitted=True, modified=1750000500,
                    maxgrade=100.0, grade=75.0, feedback=FEEDBACK_TEXT,
                    gradingstatus="graded"),
        grades=[{"id": 1, "userid": USER_ID, "assignmentid": 1001, "grade": 75.0,
                 "grademethod": 1, "timemodified": 1750000500,
                 "feedback": FEEDBACK_TEXT, "feedbackformat": 1}],
        plugins=_COMMENTS_PLUGIN,
    ),
    # submitted, but not marked yet: no grade key anywhere.
    1002: _status_payload(
        _submission(1002, status="submitted", submitted=True, modified=1750086600,
                    maxgrade=50.0, gradingstatus="submitted"),
    ),
    1003: _status_payload(
        _submission(1003, status="submitted", submitted=True, modified=1750173000,
                    maxgrade=10.0, gradingstatus="submitted"),
    ),
    # a Moodle-reported draft.
    1004: _status_payload(
        _submission(1004, status="draft", submitted=False, modified=1750259300,
                    maxgrade=20.0, gradingstatus="draft"),
    ),
    # never touched.
    1005: _status_payload(
        _submission(1005, status="new", submitted=False, modified=0,
                    maxgrade=20.0, gradingstatus="notgraded"),
    ),
    1006: _status_payload(
        _submission(1006, status="new", submitted=False, modified=0,
                    maxgrade=20.0, gradingstatus="notgraded"),
    ),
}


def _grade_item(itemid, cmid, name, assignment_id, grade, maxgrade, feedback=None):
    """One gradebook row (`gradereport_user_get_grade_items` / `core_grades_get_grades`)."""
    item = {
        "id": itemid, "userid": USER_ID, "cmid": cmid, "modname": "assign",
        "itemname": name, "itemtype": "assignment", "itemmodule": "assign",
        "iteminstance": assignment_id, "graderaw": grade,
        "grademax": maxgrade, "grademin": 0.0, "gradedate": 0, "hidden": 0,
        "scaleid": 0, "hidden": 0,
    }
    if feedback is not None:
        item["feedback"] = feedback
    return item


GRADE_ITEMS = {
    101: [
        _grade_item(1, 2001, "Essay One", 1001, 75.0, 100.0, FEEDBACK_TEXT),
        _grade_item(2, 2002, "Essay Two", 1002, None, 50.0),
    ],
    202: [
        _grade_item(3, 2003, "Broken Assignment", 1003, None, 10.0),
    ],
    303: [
        _grade_item(4, 2004, "Draft Assignment", 1004, None, 20.0),
        _grade_item(5, 2005, "Untouched Assignment", 1005, None, 20.0),
        _grade_item(6, 2006, "Undated Assignment", 1006, None, 20.0),
    ],
}


def _module(cmid, name, modname, modinstance, url, course=101, description="", contents=None):
    return {
        "id": cmid, "name": name, "modname": modname, "modinstance": modinstance,
        "course": course,
        # Moodle spells the activity's own id `instance` in the course
        # contents; `modinstance` is the older alias for the same thing.
        "instance": modinstance,
        "modplural": modname.capitalize(), "visible": 1, "uservisible": 1,
        "indent": 0, "groupmode": 0, "url": url, "description": description,
        "contents": list(contents or []),
        "completion": {"completion": 1, "tracked": 1, "type": "manual"},
    }


SECTIONS = {
    101: [
        {
            "id": 9001, "name": "Week 1", "summary": "", "visible": 1,
            "uservisible": 1, "section": 0, "modules": [
                _module(2001, "Essay One", "assign", 4001,
                        f"{BASE_URL}/mod/assign/view.php?id=2001"),
                _module(2002, "Essay Two", "assign", 4002,
                        f"{BASE_URL}/mod/assign/view.php?id=2002"),
                _module(2010, "Week 1 Notes", "page", 3010,
                        f"{BASE_URL}/mod/page/view.php?id=2010", 101, PAGE_HTML,
                        [{"type": "content", "text": PAGE_HTML}]),
                _module(2011, "Read this", "label", 3011,
                        f"{BASE_URL}/mod/label/view.php?id=2011", 101, LABEL_HTML,
                        [{"type": "content", "text": LABEL_HTML}]),
                _module(2012, "Course forum", "forum", 3012,
                        f"{BASE_URL}/mod/forum/view.php?id=2012", 101, FORUM_HTML,
                        [{"type": "content", "text": FORUM_HTML}]),
                # A module type the dashboard cannot render.
                _module(2099, "Unsupported", "notamodule", 3099,
                        f"{BASE_URL}/mod/notamodule/view.php?id=2099"),
            ],
        },
    ],
    202: [
        {
            "id": 9101, "name": "Week 1", "summary": "", "visible": 1,
            "uservisible": 1, "section": 0, "modules": [
                _module(2003, "Broken Assignment", "assign", 4003,
                        f"{BASE_URL}/mod/assign/view.php?id=2003", 202),
            ],
        },
    ],
    303: [
        {
            "id": 9301, "name": "Week 1", "summary": "", "visible": 1,
            "uservisible": 1, "section": 0, "modules": [
                _module(2004, "Draft Assignment", "assign", 4004,
                        f"{BASE_URL}/mod/assign/view.php?id=2004", 303),
                _module(2005, "Untouched Assignment", "assign", 4005,
                        f"{BASE_URL}/mod/assign/view.php?id=2005", 303),
                _module(2006, "Undated Assignment", "assign", 4006,
                        f"{BASE_URL}/mod/assign/view.php?id=2006", 303),
            ],
        },
    ],
}


# ---------------------------------------------------------------------------
# the fake Moodle client
# ---------------------------------------------------------------------------


class FakeMoodle:
    """A canned Moodle.

    Answers the wsfunctions the dashboard reads and records every call, so a
    test can assert both the returned data and the call that produced it.
    Unknown wsfunctions answer with an empty dict rather than blowing up —
    a caller asking for something the fixture does not model should see
    "no data", not a crash.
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
        self.fail_assignments = set()
        self.fail_courses = set()

        # data (mutable so a test can trim it)
        self.courses = list(COURSES)
        # Moodle's "recently accessed" list is a subset of the enrolled ones.
        self.recent = list(COURSES[:2])
        self.assignments = {cid: list(rows) for cid, rows in ASSIGNMENTS_BY_COURSE.items()}
        self.status = dict(SUBMISSION_STATUS)
        self.grade_items = {cid: list(rows) for cid, rows in GRADE_ITEMS.items()}
        self.sections = {cid: list(rows) for cid, rows in SECTIONS.items()}
        self.categories = list(CATEGORIES)

    # -- helpers ---------------------------------------------------------
    def course_names(self):
        return {int(c["id"]): c.get("fullname") or c.get("shortname") for c in self.courses}

    def sections_for(self, course_id):
        # Mirrors the client's `core_course_get_contents` handler, failure
        # injection included: the patched `course_sections` helper must fail
        # exactly when the wsfunction would, or a failure-injection test
        # would silently pass on the patched route.
        cid = int(course_id)
        if (self.fail_all or cid in self.fail_courses
                or "core_course_get_contents" in self.fail_functions):
            raise MoodleError("boom", "boom: fake moodle failure")
        return list(self.sections.get(cid, []))

    def items_for(self, course_id):
        cid = int(course_id)
        if (self.fail_all or cid in self.fail_courses
                or "gradereport_user_get_grade_items" in self.fail_functions
                or "core_grades_get_grades" in self.fail_functions):
            raise MoodleError("boom", "boom: fake moodle failure")
        return list(self.grade_items.get(cid, []))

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
        """The authoritative cmid -> activity mapping."""
        cmid = int(p.get("cmid") or 0)
        for sections in self.sections.values():
            for section in sections:
                for module in section.get("modules", []):
                    if int(module.get("id") or 0) == cmid:
                        return {"cm": {
                            "id": cmid, "name": module.get("name"),
                            "modname": module.get("modname"),
                            "instance": module.get("instance", module.get("modinstance")),
                            "course": module.get("course", 101),
                            "visible": module.get("visible", 1),
                            "completion": module.get("completion"),
                        }}
        return {}

    def _ws_core_course_get_recent_courses(self, p):
        return {"courses": list(self.recent), "warnings": []}

    def _ws_mod_page_get_pages_by_courses(self, p):
        return {"pages": [{
            "id": 3010, "name": "Week 1 Notes", "courseid": 101,
            "content": PAGE_HTML, "intro": PAGE_HTML,
            "revision": 3, "timemodified": 1750000000,
        }], "warnings": []}

    def _ws_mod_label_get_labels_by_courses(self, p):
        return {"labels": [{
            "id": 3011, "name": "Read this", "courseid": 101,
            "intro": LABEL_HTML, "description": LABEL_HTML,
            "timemodified": 1750000000,
        }], "warnings": []}

    def _ws_mod_forum_get_forums_by_courses(self, p):
        # Moodle answers this one with a bare list.
        return [{
            "id": 3012, "name": "Course forum", "courseid": 101,
            "intro": FORUM_HTML, "type": "general", "numdiscussions": 3,
        }]

    def _ws_mod_assign_get_assignments(self, p):
        ids = p.get("courseids")
        if ids is None:
            ids = [p.get("courseid")]
        if isinstance(ids, (int, str)):
            ids = [ids]
        return {
            "courses": [
                {
                    "id": int(cid),
                    "name": self.course_names().get(int(cid), str(cid)),
                    "shortname": next((c["shortname"] for c in self.courses
                                       if int(c["id"]) == int(cid)), str(cid)),
                    "assignments": list(self.assignments.get(int(cid), [])),
                }
                for cid in ids
            ],
            "warnings": [],
        }

    def _ws_mod_assign_get_submission_status(self, p):
        aid = int(p.get("assignid") or p.get("assignmentid") or 0)
        if aid in self.fail_assignments:
            raise MoodleError("boom", "boom: fake moodle failure")
        return self.status.get(aid) or {"assignments": [], "lastattempt": {},
                                        "warnings": []}

    def _ws_core_assign_get_assignment(self, p):
        aid = int(p.get("assignmentid") or 0)
        for rows in self.assignments.values():
            for a in rows:
                if int(a["id"]) == aid:
                    return dict(a)
        return {}

    def _ws_core_grades_get_grades(self, p):
        items = self.items_for(p.get("courseid") or 0)
        return {"items": items, "gradedates": {}, "gradingstatuses": {},
                "warnings": []}

    def _ws_gradereport_user_get_grade_items(self, p):
        items = self.items_for(p.get("courseid") or 0)
        return {"usergrades": [{"userid": USER_ID, "gradeitems": items}],
                "warnings": []}

    def _ws_core_course_get_categories(self, p):
        return {"categories": list(self.categories), "warnings": []}

    def _ws_core_course_get_enrolled_courses_by_timeline_classification(self, p):
        return {"courses": list(self.courses), "warnings": []}

    def _ws_core_course_get_courses_by_field(self, p):
        return {"courses": list(self.courses), "warnings": []}

    def _ws_mod_page_get_page_content(self, p):
        pid = int(p.get("pageid") or p.get("id") or 0)
        return {"page": {"id": pid, "name": "Week 1 Notes", "courseid": 101,
                         "content": PAGE_HTML, "format": "1", "revision": 1,
                         "timemodified": 1750000000, "visible": 1}}

    def _ws_mod_label_get_label(self, p):
        lid = int(p.get("labelid") or p.get("id") or 0)
        return {"label": {"id": lid, "name": "Read this", "courseid": 101,
                          "content": LABEL_HTML, "format": 1, "visible": 1}}

    def _ws_mod_forum_get_forum(self, p):
        fid = int(p.get("forumid") or p.get("id") or 0)
        return {"forum": {"id": fid, "name": "Course forum", "courseid": 101,
                          "intro": FORUM_HTML, "visible": 1}}


@pytest.fixture
def use(monkeypatch):
    """Point the service at a fake Moodle.

    Returns a callable that takes (optionally) a client and returns it, so a
    test can then tweak `client.fail_*` before calling the service.
    """
    def _use(client=None, instance="school"):
        client = client or FakeMoodle(instance)
        requested = client.requested_instances

        def _get_instance(name):
            requested.append(name)
            return client

        monkeypatch.setattr(svc, "get_instance", _get_instance)
        # Both of these are @ttl_cache'd in the service; patching them keeps
        # the tests hermetic AND stops one test's Moodle leaking into the
        # next one through the cache.
        monkeypatch.setattr(svc, "enrolled_courses", lambda i: list(client.courses))
        monkeypatch.setattr(svc, "course_names", lambda c: client.course_names())
        monkeypatch.setattr(svc, "course_sections",
                            lambda cid, i: client.sections_for(cid))
        monkeypatch.setattr(svc, "_cached_grade_items",
                            lambda i, cid: client.items_for(cid))
        return client
    return _use


def _fn(name):
    """Fetch a service function.

    Fails loudly (rather than skipping) when the implementation has not
    landed yet: a missing function is a real gap, not a reason to hide.
    """
    fn = getattr(svc, name, None)
    assert callable(fn), f"moodle_service.{name} is not implemented yet"
    return fn


# cmid -> the assignment's own id (Moodle's own id for the assignment).
ASSIGNMENT_ID_BY_CMID = {
    a["cmid"]: a["id"] for rows in ASSIGNMENTS_BY_COURSE.values() for a in rows
}

ASSIGNMENT_KEYS = {
    "cmid", "instance", "name", "course", "courseid", "due", "submitted",
    "submitted_at", "grade", "maxgrade", "feedback", "state", "url",
}
STATES = {"graded", "submitted", "draft", "not_submitted"}


def _by_cmid(result):
    return {entry["cmid"]: entry for entry in result["assignments"]}


def _int_params(params):
    """Every integer hiding in a call's parameters (including inside lists)."""
    out = []
    for value in params.values():
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            out.append(value)
        elif isinstance(value, (list, tuple)):
            out.extend(v for v in value if isinstance(v, int) and not isinstance(v, bool))
    return out


# ---------------------------------------------------------------------------
# list_assignments_detailed
# ---------------------------------------------------------------------------


def test_assignments_detailed_returns_one_entry_per_assignment(use):
    c = use()
    r = _fn("list_assignments_detailed")()
    assert r.get("status") != "error", r
    entries = r["assignments"]
    assert len(entries) == 6, [e["cmid"] for e in entries]
    assert {e["cmid"] for e in entries} == {2001, 2002, 2003, 2004, 2005, 2006}


def test_assignments_detailed_entries_carry_every_contract_key(use):
    c = use()
    r = _fn("list_assignments_detailed")()
    for entry in r["assignments"]:
        missing = ASSIGNMENT_KEYS - set(entry)
        assert not missing, f"cmid {entry.get('cmid')} is missing {sorted(missing)}"
        assert entry["state"] in STATES, entry


def test_assignments_detailed_derives_the_submission_state(use):
    c = use()
    r = _fn("list_assignments_detailed")()
    by = _by_cmid(r)
    assert by[2001]["state"] == "graded"      # marked
    assert by[2002]["state"] == "submitted"   # handed in, not marked
    assert by[2004]["state"] == "draft"       # Moodle says draft
    assert by[2005]["state"] == "not_submitted"


def test_assignments_detailed_reports_the_submitted_flag(use):
    c = use()
    r = _fn("list_assignments_detailed")()
    by = _by_cmid(r)
    assert by[2001]["submitted"]
    assert by[2002]["submitted"]
    assert not by[2004]["submitted"]
    assert not by[2005]["submitted"]


def test_assignments_detailed_carries_the_grade_through(use):
    c = use()
    r = _fn("list_assignments_detailed")()
    by = _by_cmid(r)
    assert by[2001]["grade"] == 75.0
    assert by[2001]["maxgrade"] == 100.0
    assert by[2001]["feedback"] == FEEDBACK_TEXT


def test_assignments_detailed_grade_and_feedback_are_none_when_absent(use):
    c = use()
    r = _fn("list_assignments_detailed")()
    by = _by_cmid(r)
    # Submitted but not marked: no mark, no feedback — and the contract says
    # "None", not an empty string.
    assert by[2002]["grade"] is None
    assert by[2002]["feedback"] is None
    assert by[2005]["grade"] is None
    assert by[2005]["feedback"] is None
    # maxgrade is set on the assignment itself, so it survives without a mark.
    assert by[2002]["maxgrade"] == 50.0


def test_assignments_detailed_due_is_epoch_seconds(use):
    c = use()
    r = _fn("list_assignments_detailed")()
    by = _by_cmid(r)
    assert by[2001]["due"] == 1750000000
    assert isinstance(by[2001]["due"], int)
    assert by[2002]["due"] == 1750086400


def test_assignments_detailed_undated_assignment_has_no_due_date(use):
    c = use()
    r = _fn("list_assignments_detailed")()
    by = _by_cmid(r)
    # Moodle sends duedate=0 for "no deadline"; the contract says the
    # dashboard reports None (or at least nothing that looks like a date).
    assert not by[2006]["due"]


def test_assignments_detailed_sorts_undated_assignments_last(use):
    c = use()
    r = _fn("list_assignments_detailed")()
    order = [entry["cmid"] for entry in r["assignments"]]
    dated = [2001, 2002, 2004, 2005]
    assert 2006 in order
    assert order.index(2006) > max(order.index(cmid) for cmid in dated), order


def test_assignments_detailed_one_broken_assignment_does_not_empty_the_list(use):
    """A single assignment whose state cannot be resolved must not take the
    rest of the page down with it."""
    c = use()
    c.fail_assignments = {1003}
    c.fail_courses = {202}
    r = _fn("list_assignments_detailed")()
    assert r.get("status") != "error", r
    cmids = {entry["cmid"] for entry in r["assignments"]}
    assert {2001, 2002, 2004, 2005, 2006} <= cmids, cmids
    # The broken one is skipped; if an implementation keeps it as a
    # placeholder, it must not carry a fabricated mark.
    if 2003 in cmids:
        broken = _by_cmid(r)[2003]
        assert broken["grade"] is None
        assert broken["state"] != "graded"


def test_assignments_detailed_with_no_assignments_returns_an_empty_list(use):
    c = use()
    c.courses = []
    c.assignments = {}
    r = _fn("list_assignments_detailed")()
    assert r.get("status") != "error", r
    assert r["assignments"] == []


def test_assignments_detailed_threads_the_instance_through(use):
    c = use(instance="college")
    r = _fn("list_assignments_detailed")(instance="college")
    # The instance ARGUMENT must reach the client.
    assert "college" in c.requested_instances
    # The contract does not pin down what the entry's own `instance` key
    # holds: the service documents it as the assignment's own id (the Moodle
    # site's name would collide with the parameter's name). Either way it
    # has to identify THIS assignment.
    for entry in r["assignments"]:
        assert entry["instance"] in {"college", ASSIGNMENT_ID_BY_CMID[entry["cmid"]]}


def test_assignments_detailed_reports_the_course_it_belongs_to(use):
    c = use()
    r = _fn("list_assignments_detailed")()
    by = _by_cmid(r)
    assert by[2001]["courseid"] == 101
    assert by[2003]["courseid"] == 202
    assert by[2004]["courseid"] == 303
    assert by[2001]["course"] in {"Intro to CS", "CS101"}


def test_assignments_detailed_coerces_a_numeric_grade(use):
    """Moodle sends grades as strings ("85.50000"); the contract says the
    dashboard reports a number."""
    c = use()
    raw = c.status[1001]
    for block in (raw["assignments"][0]["submission"], raw["lastattempt"]["submission"]):
        block["grade"] = "85.50000"
    raw["feedback"]["grade"] = {"grade": "85.50000"}
    raw["assignments"][0]["grades"][0]["grade"] = "85.50000"
    for item in c.grade_items[101]:
        if item["cmid"] == 2001:
            item["graderaw"] = "85.50000"
    r = _fn("list_assignments_detailed")()
    grade = _by_cmid(r)[2001]["grade"]
    assert isinstance(grade, (int, float)), f"grade is not a number: {grade!r}"
    assert float(grade) == 85.5


# ---------------------------------------------------------------------------
# get_activity_content
# ---------------------------------------------------------------------------


def test_activity_content_returns_the_contract_keys(use):
    c = use()
    r = _fn("get_activity_content")(2010)
    assert r.get("status") != "error", r
    for key in ("cmid", "modname", "name", "url", "instance", "content_html",
                "text", "meta"):
        assert key in r, f"missing {key} in {sorted(r)}"
    assert r["cmid"] == 2010
    assert r["modname"] == "page"
    assert r["name"] == "Week 1 Notes"


def test_activity_content_resolves_the_cmid_through_moodle(use):
    c = use()
    r = _fn("get_activity_content")(2010)
    assert c.calls, "the cmid was never resolved through Moodle"
    # The cmid may travel to Moodle as a parameter OR only come back inside
    # a response, so what has to hold is that Moodle was consulted about the
    # course that owns the activity (course 101) or about the activity
    # itself (cmid 2010 / its module instance 3010).
    consulted = [params for _fn, params in c.calls]
    assert any(p.get("courseid") == 101 for p in consulted) or any(
        2010 in _int_params(p) or 3010 in _int_params(p) for p in consulted
    ), c.calls


def test_activity_content_passes_the_html_through_and_flattens_the_text(use):
    c = use()
    r = _fn("get_activity_content")(2010)
    assert r["content_html"] == PAGE_HTML
    # `text` is the plain-text fallback: no markup, but the words survive.
    assert isinstance(r["text"], str)
    assert "Week 1" in r["text"]
    assert "<" not in r["text"]


def test_activity_content_reads_a_label_module(use):
    c = use()
    r = _fn("get_activity_content")(2011)
    assert r.get("status") != "error", r
    assert r["modname"] == "label"
    assert r["content_html"] == LABEL_HTML
    assert "handbook" in r["text"]


def test_activity_content_rejects_an_unsupported_modname(use):
    """A module type the dashboard cannot render is an error, not a crash."""
    c = use()
    r = _fn("get_activity_content")(2099)
    assert r.get("status") == "error", r
    assert isinstance(r.get("reason"), str) and r["reason"]


def test_activity_content_surfaces_a_moodle_failure_as_an_error(use):
    c = use()
    # Both ways of resolving the cmid fail, so Moodle cannot answer at all.
    c.fail_functions = {"core_course_get_course_module", "core_course_get_contents"}
    r = _fn("get_activity_content")(2010)
    assert r.get("status") == "error", r
    assert isinstance(r.get("reason"), str) and r["reason"]
    assert "boom" in r["reason"]


def test_activity_content_threads_the_instance_through(use):
    c = use(instance="college")
    r = _fn("get_activity_content")(2010, instance="college")
    # The instance ARGUMENT must reach the client.
    assert "college" in c.requested_instances
    # The contract does not pin down the entry's own `instance` key: the
    # service documents it as the activity's instance id (3010 for the page
    # at cmid 2010), and the Moodle site's name is the other possible
    # reading. Either identifies this activity.
    assert r["instance"] in {"college", 3010}


# ---------------------------------------------------------------------------
# get_course_navigation
# ---------------------------------------------------------------------------


def test_course_navigation_returns_the_three_sections(use):
    c = use()
    r = _fn("get_course_navigation")()
    assert r.get("status") != "error", r
    assert "categories" in r and "recent" in r and "timeline" in r
    assert isinstance(r["categories"], list)
    assert isinstance(r["recent"], list)
    assert isinstance(r["timeline"], dict)
    assert isinstance(r["timeline"].get("all"), list)


def test_course_navigation_keeps_the_category_metadata(use):
    c = use()
    r = _fn("get_course_navigation")()
    cats = {cat["id"]: cat for cat in r["categories"]}
    assert {1, 2} <= set(cats), sorted(cats)
    for cat in cats.values():
        for key in ("id", "name", "parentid", "sortorder", "coursenumber", "visible"):
            assert key in cat, f"category {cat.get('id')} is missing {key}"
    assert cats[1]["name"] == "Computer Science"
    assert cats[1]["parentid"] == 0
    assert cats[1]["sortorder"] == 1
    assert cats[1]["coursenumber"] == "CS"
    assert cats[1]["visible"] == 1
    assert cats[2]["parentid"] == 0
    assert cats[2]["sortorder"] == 2
    assert cats[2]["coursenumber"] == "MATH"


def test_course_navigation_recent_and_timeline_entries_are_courses(use):
    c = use()
    r = _fn("get_course_navigation")()
    known = {int(course["id"]) for course in COURSES}
    assert r["recent"], "no recent courses"
    for entry in r["recent"]:
        assert {"id", "fullname", "shortname"} <= set(entry), sorted(entry)
        assert entry["id"] in known
    assert r["timeline"]["all"], "no timeline courses"
    for entry in r["timeline"]["all"]:
        assert {"id", "fullname", "shortname"} <= set(entry), sorted(entry)
    assert {101, 202, 303} <= {entry["id"] for entry in r["timeline"]["all"]}


def test_course_navigation_threads_the_instance_through(use):
    c = use(instance="college")
    r = _fn("get_course_navigation")(instance="college")
    assert "college" in c.requested_instances


# ---------------------------------------------------------------------------
# cross-cutting
# ---------------------------------------------------------------------------

SERVICE_CALLS = [
    ("list_assignments_detailed", ()),
    ("get_activity_content", (2010,)),
    ("get_course_navigation", ()),
]


@pytest.mark.parametrize("name,args", SERVICE_CALLS)
def test_service_returns_a_dict_and_never_raises(use, name, args):
    c = use()
    c.fail_all = True
    r = _fn(name)(*args)
    assert isinstance(r, dict), r


@pytest.mark.parametrize("name,args", SERVICE_CALLS)
def test_service_reports_a_moodle_failure_as_an_error_dict(use, name, args):
    c = use()
    c.fail_all = True
    r = _fn(name)(*args)
    assert r.get("status") == "error", r
    assert isinstance(r.get("reason"), str) and r["reason"]
    assert "boom" in r["reason"]


@pytest.mark.parametrize("name,args", SERVICE_CALLS)
def test_service_passes_the_instance_to_the_client(use, name, args):
    c = use(instance="college")
    _fn(name)(*args, instance="college")
    assert c.requested_instances, "the client factory was never asked for an instance"
    assert "college" in c.requested_instances
    assert "school" not in c.requested_instances
