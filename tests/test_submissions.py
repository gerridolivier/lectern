"""Tests for the read-only `submissions` (per-activity contribution) services:

  * workshop_submission(course_id)   -> {"workshops": [...]}
  * data_entries(course_id)          -> {"databases": [...]}
  * journal_entries(course_id)       -> {"journals": [...]}
  * glossary_entries(course_id)      -> {"glossaries": [...]}
  * wiki_pages(course_id)            -> {"wikis": [...]}
  * submissions_overview(course_id)  -> {"activities": [...]}

These tests pin the CONTRACT (the shape of the returned dicts, how Moodle's
odd parameter names are handled, and the fail-soft behaviour) rather than the
internals, so they stay valid however the implementation resolves each
Moodle call.

Everything here is hermetic: a fake Moodle client answers the wsfunctions
and records every call. No network, no token, no .env. The patching pattern
mirrors tests/test_feedback.py and tests/test_dashboard_reads.py:

    monkeypatch.setattr(sub, "get_instance", lambda name: client)
    monkeypatch.setattr(sub, "resolve_course", ...)
    monkeypatch.setattr(svc, "get_instance", ...)   # get_activity_content's own
"""
from __future__ import annotations

import copy

import pytest

from lectern import moodle_service as svc
from lectern.modules import submissions as sub
from lectern.moodle_client import MoodleError

USER_ID = 7
PEER_ID = 99


# ---------------------------------------------------------------------------
# fixture data — two consistent Moodles, one per instance
# ---------------------------------------------------------------------------


def _module(cmid, name, modname, instance, course):
    return {
        "id": cmid, "name": name, "modname": modname, "instance": instance,
        "course": course, "visible": 1, "uservisible": 1,
    }


SCHOOL = {
    "courses": [{"id": 101, "shortname": "CS101", "fullname": "Intro to CS"}],
    "sections": {
        101: [{
            "id": 1, "name": "Section 1",
            "modules": [
                _module(900, "Practice peer review", "workshop", 501, 101),
                _module(901, "Lab data", "data", 601, 101),
                _module(902, "A4 reflection", "journal", 701, 101),
                _module(903, "Key terms", "glossary", 801, 101),
                _module(904, "Group notes", "wiki", 901, 101),
                # A module of another type: it must never show up.
                _module(905, "Read this", "label", 991, 101),
            ],
        }],
    },
    # --- workshop ---------------------------------------------------------
    "workshop_submissions": {
        501: [{
            "id": 7001, "workshopid": 501, "example": 0, "authorid": USER_ID,
            "timecreated": 1749999000, "timemodified": 1750000000,
            "title": "My essay", "content": "<p>My essay</p>",
        }],
    },
    "workshop_submission_detail": {
        7001: {
            "id": 7001, "workshopid": 501, "authorid": USER_ID,
            "timecreated": 1749999000, "timemodified": 1750000000,
            "title": "My essay", "content": "<p>My essay</p>", "files": [],
        },
    },
    "workshop_assessments": {
        7001: [{
            "id": 1, "submissionid": 7001, "reviewerid": 0, "weight": 1,
            "grade": 80.0, "gradinggrade": 80.0,
            "feedbackauthor": "<p>Nice work</p>",
        }],
    },
    "workshop_grades": {501: {"submissionrawgrade": 80.0, "assessmentrawgrade": 80.0}},
    "workshop_plan": {
        501: {"userplan": {"phases": [
            {"code": 10, "title": "Submission phase", "active": False,
             "tasks": [{"code": "submit", "title": "Submit your work",
                        "completed": "1"}]},
            {"code": 20, "title": "Peer assessment", "active": True,
             "tasks": [{"code": "assess", "title": "Assess two peers",
                        "completed": ""}]},
        ]}},
    },
    "workshop_access": {
        501: {"cansubmit": True, "modifyingsubmissionallowed": False,
              "canviewreviewernames": False, "canview": True, "warnings": []},
    },
    # --- database ---------------------------------------------------------
    "databases": {
        101: [{"id": 601, "coursemodule": 901, "course": 101,
                "name": "Lab data", "approval": 0, "intro": ""}],
    },
    "data_fields": {
        601: [
            {"id": 1, "name": "Experiment", "type": "text", "required": 1},
            {"id": 2, "name": "Result", "type": "textarea", "required": 0},
        ],
    },
    "data_entries": {
        601: [
            {"id": 8001, "dataid": 601, "userid": USER_ID, "groupid": 0,
             "timecreated": 1750001000, "timemodified": 1750001000,
             "approved": 0, "contents": [
                 {"id": 1, "fieldid": 1, "recordid": 8001, "content": "Trial 3"},
                 {"id": 2, "fieldid": 2, "recordid": 8001,
                  "content": "<p>42 mg</p>"},
             ]},
            # Somebody else's row: it must not be reported.
            {"id": 8002, "dataid": 601, "userid": PEER_ID, "groupid": 0,
             "timecreated": 1750002000, "timemodified": 1750002000,
             "approved": 1, "contents": []},
        ],
    },
    "data_access": {601: {"canaddentry": True, "caneditentry": True,
                          "candeleteentry": True, "warnings": []}},
    # --- journal ----------------------------------------------------------
    # The journal plugin's `journalid` parameter is the COURSE MODULE id.
    # Passing the journal's own instance id is what Moodle refuses.
    "journal_entries": {
        902: {"text": "<p>My reflection</p>", "modified": 1750003000},
    },
    # The journal is readable, so nothing is refused here.
    "journal_refusals": set(),
    # --- glossary ---------------------------------------------------------
    "glossaries": {
        101: [{"id": 801, "coursemodule": 903, "course": 101,
               "name": "Key terms"}],
    },
    "glossary_authors": {
        801: [{"id": USER_ID, "fullname": "Test Student"},
              {"id": PEER_ID, "fullname": "Peer Student"}],
    },
    "glossary_entries": {
        801: [
            {"id": 9001, "glossaryid": 801, "userid": USER_ID,
             "userfullname": "Test Student", "concept": "Vector",
             "definition": "<p>A direction</p>"},
            {"id": 9002, "glossaryid": 801, "userid": PEER_ID,
             "userfullname": "Peer Student", "concept": "Matrix",
             "definition": "<p>A grid</p>"},
        ],
    },
    # --- wiki -------------------------------------------------------------
    "wikis": {
        101: [{"id": 901, "coursemodule": 904, "course": 101,
                "name": "Group notes"}],
    },
    "subwikis": {
        901: [{"id": 1, "wikiid": 901, "groupid": 0, "userid": 0}],
    },
    "wiki_pages": {
        901: [{"id": 5010, "subwikiid": 1, "title": "Week 1",
               "userid": PEER_ID, "timecreated": 1750004000,
               "timemodified": 1750004500}],
    },
    "wiki_page_detail": {
        5010: {"pagesection": {"content": "<p>Notes</p>", "contentformat": 1,
                               "version": 3}},
    },
    "wiki_files": {901: [{"filename": "notes.pdf", "filepath": "/notes.pdf"}]},
    # --- user names -------------------------------------------------------
    "users": {
        USER_ID: {"id": USER_ID, "fullname": "Test Student"},
        PEER_ID: {"id": PEER_ID, "fullname": "Peer Student"},
    },
}

COLLEGE = {
    "courses": [{"id": 202, "shortname": "MATH202", "fullname": "Calculus"}],
    "sections": {
        202: [{
            "id": 5, "name": "Section 1",
            "modules": [
                _module(950, "Empty workshop", "workshop", 551, 202),
                _module(951, "Closed journal", "journal", 751, 202),
            ],
        }],
    },
    # The workshop exists but the student never handed anything in.
    "workshop_submissions": {551: []},
    "workshop_submission_detail": {},
    "workshop_assessments": {},
    "workshop_grades": {551: {}},
    "workshop_plan": {551: {"userplan": {"phases": []}}},
    "workshop_access": {551: {"cansubmit": False, "canview": True}},
    "databases": {},
    "data_fields": {},
    "data_entries": {},
    "data_access": {},
    "journal_entries": {},
    # This journal is closed to the student.
    "journal_refusals": {951},
    "glossaries": {},
    "glossary_authors": {},
    "glossary_entries": {},
    "wikis": {},
    "subwikis": {},
    "wiki_pages": {},
    "wiki_page_detail": {},
    "wiki_files": {},
    "users": {USER_ID: {"id": USER_ID, "fullname": "Test Student"}},
}

DATASETS = {"school": SCHOOL, "college": COLLEGE}


# ---------------------------------------------------------------------------
# the fake Moodle
# ---------------------------------------------------------------------------


class FakeMoodle:
    """A canned Moodle.

    Answers the wsfunctions the submissions services read and records every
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

    # -- helpers ---------------------------------------------------------
    def course_names(self):
        return {int(c["id"]): c.get("fullname") or c.get("shortname")
                for c in self.data["courses"]}

    def sections_for(self, course_id):
        cid = int(course_id)
        if self.fail_all or "core_course_get_contents" in self.fail_functions:
            raise MoodleError("boom", "boom: fake moodle failure")
        return list(self.data["sections"].get(cid, []))

    def _modnames(self):
        """cmid -> (modname, instance) for every module in every course."""
        out = {}
        for sections in self.data["sections"].values():
            for section in sections:
                for module in section.get("modules", []):
                    out[int(module["id"])] = (module.get("modname"),
                                              module.get("instance"))
        return out

    def _journal_instances(self):
        """The instance ids of every journal - the wrong `journalid` value."""
        return {int(instance)
                for modname, instance in self._modnames().values()
                if modname == "journal" and instance is not None}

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

    def _ws_core_enrol_get_users_courses(self, p):
        return list(self.data["courses"])

    def _ws_core_course_get_contents(self, p):
        return self.sections_for(p.get("courseid") or 0)

    def _ws_core_course_get_course_module(self, p):
        """The authoritative cmid -> activity mapping."""
        cmid = int(p.get("cmid") or 0)
        for sections in self.data["sections"].values():
            for section in sections:
                for module in section.get("modules", []):
                    if int(module.get("id") or 0) == cmid:
                        return {"cm": {
                            "id": cmid, "name": module.get("name"),
                            "modname": module.get("modname"),
                            "instance": module.get("instance"),
                            "course": module.get("course"),
                            "visible": 1, "completion": 0,
                        }}
        return {}

    # -- workshop ---------------------------------------------------------
    def _ws_mod_workshop_get_submissions(self, p):
        wid = int(p.get("workshopid") or 0)
        rows = list(self.data["workshop_submissions"].get(wid, []))
        # The student id is always sent: Moodle then answers with that
        # student's own submissions only.
        wanted = p.get("userid")
        if wanted:
            rows = [r for r in rows if r.get("authorid") == int(wanted)]
        return {"submissions": rows, "totalcount": len(rows), "warnings": []}

    def _ws_mod_workshop_get_submission(self, p):
        sid = int(p.get("submissionid") or 0)
        detail = self.data["workshop_submission_detail"].get(sid)
        if detail is None:
            raise MoodleError("invalidrecord", "Can't find data record.")
        return {"submission": dict(detail), "warnings": []}

    def _ws_mod_workshop_get_submission_assessments(self, p):
        sid = int(p.get("submissionid") or 0)
        return {"assessments": list(self.data["workshop_assessments"].get(sid, [])),
                "warnings": []}

    def _ws_mod_workshop_get_grades(self, p):
        wid = int(p.get("workshopid") or 0)
        return dict(self.data["workshop_grades"].get(wid, {}))

    def _ws_mod_workshop_get_user_plan(self, p):
        wid = int(p.get("workshopid") or 0)
        return copy.deepcopy(self.data["workshop_plan"].get(wid, {"userplan": {"phases": []}}))

    def _ws_mod_workshop_get_workshop_access_information(self, p):
        wid = int(p.get("workshopid") or 0)
        return dict(self.data["workshop_access"].get(wid, {}))

    # -- database ---------------------------------------------------------
    def _ws_mod_data_get_databases_by_courses(self, p):
        ids = p.get("courseids") or []
        if isinstance(ids, (int, str)):
            ids = [ids]
        rows: list[dict] = []
        for cid in ids:
            rows.extend(self.data["databases"].get(int(cid), []))
        return {"databases": rows, "warnings": []}

    def _ws_mod_data_get_fields(self, p):
        did = int(p.get("databaseid") or 0)
        return {"fields": list(self.data["data_fields"].get(did, [])), "warnings": []}

    def _ws_mod_data_search_entries(self, p):
        did = int(p.get("databaseid") or 0)
        return {"entries": list(self.data["data_entries"].get(did, [])),
                "totalcount": len(self.data["data_entries"].get(did, [])),
                "warnings": []}

    def _ws_mod_data_get_entry(self, p):
        eid = int(p.get("entryid") or 0)
        for rows in self.data["data_entries"].values():
            for row in rows:
                if int(row.get("id") or 0) == eid:
                    return {"entry": copy.deepcopy(row), "warnings": []}
        raise MoodleError("invalidrecord", "Can't find data record.")

    def _ws_mod_data_get_data_access_information(self, p):
        did = int(p.get("databaseid") or 0)
        return dict(self.data["data_access"].get(did, {}))

    # -- journal ----------------------------------------------------------
    def _ws_mod_journal_get_entry(self, p):
        jid = int(p.get("journalid") or 0)
        # The plugin wants the COURSE MODULE id. Passing the journal's own
        # instance id is refused with exactly the live Moodle error.
        if jid in self._journal_instances():
            raise MoodleError("invalidparameter", "Invalid parameter value detected")
        if jid in self.data["journal_refusals"]:
            raise MoodleError("requireloginerror",
                              "Course or activity not accessible.")
        entry = self.data["journal_entries"].get(jid)
        if entry is None:
            raise MoodleError("invalidrecord", "Can't find data record.")
        return dict(entry)

    # -- glossary ---------------------------------------------------------
    def _ws_mod_glossary_get_glossaries_by_courses(self, p):
        ids = p.get("courseids") or []
        if isinstance(ids, (int, str)):
            ids = [ids]
        rows: list[dict] = []
        for cid in ids:
            rows.extend(self.data["glossaries"].get(int(cid), []))
        return {"glossaries": rows, "warnings": []}

    def _ws_mod_glossary_get_authors(self, p):
        gid = int(p.get("id") or 0)
        return {"authors": list(self.data["glossary_authors"].get(gid, [])),
                "count": len(self.data["glossary_authors"].get(gid, [])),
                "warnings": []}

    def _ws_mod_glossary_get_entries_by_author(self, p):
        gid = int(p.get("id") or 0)
        return {"entries": list(self.data["glossary_entries"].get(gid, [])),
                "count": len(self.data["glossary_entries"].get(gid, [])),
                "warnings": []}

    def _ws_mod_glossary_get_entries_by_category(self, p):
        gid = int(p.get("id") or 0)
        return {"entries": list(self.data["glossary_entries"].get(gid, [])),
                "count": len(self.data["glossary_entries"].get(gid, [])),
                "warnings": []}

    # -- wiki -------------------------------------------------------------
    def _ws_mod_wiki_get_wikis_by_courses(self, p):
        ids = p.get("courseids") or []
        if isinstance(ids, (int, str)):
            ids = [ids]
        rows: list[dict] = []
        for cid in ids:
            rows.extend(self.data["wikis"].get(int(cid), []))
        return {"wikis": rows, "warnings": []}

    def _ws_mod_wiki_get_subwikis(self, p):
        wid = int(p.get("wikiid") or 0)
        return {"subwikis": list(self.data["subwikis"].get(wid, [])), "warnings": []}

    def _ws_mod_wiki_get_subwiki_pages(self, p):
        wid = int(p.get("wikiid") or 0)
        return {"pages": list(self.data["wiki_pages"].get(wid, [])),
                "totalcount": len(self.data["wiki_pages"].get(wid, [])),
                "warnings": []}

    def _ws_mod_wiki_get_page_for_editing(self, p):
        pid = int(p.get("pageid") or 0)
        detail = self.data["wiki_page_detail"].get(pid)
        if detail is None:
            raise MoodleError("cannoteditpage", "You do not have permission to edit this page.")
        return copy.deepcopy(detail)

    def _ws_mod_wiki_get_subwiki_files(self, p):
        wid = int(p.get("wikiid") or 0)
        return {"files": list(self.data["wiki_files"].get(wid, [])), "warnings": []}

    # -- users ------------------------------------------------------------
    def _ws_core_user_get_users_by_field(self, p):
        wanted = p.get("values") or []
        if isinstance(wanted, (int, str)):
            wanted = [wanted]
        rows = [self.data["users"][int(uid)] for uid in wanted
                if int(uid) in self.data["users"]]
        return rows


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

    def _course_sections(cid, instance):
        client = made.get(instance.lower())
        return client.sections_for(cid) if client else []

    monkeypatch.setattr(sub, "get_instance", _get_instance)
    monkeypatch.setattr(sub, "resolve_course", _resolve_course)
    # `get_activity_content` lives in moodle_service and looks its own
    # client up there, so the patch has to land in both places.
    monkeypatch.setattr(svc, "get_instance", _get_instance)
    monkeypatch.setattr(svc, "course_sections", _course_sections)

    def _use():
        """The registry of fake clients, keyed by instance name."""
        return made

    return _use


def _fn(name):
    """Fetch a service function.

    Fails loudly (rather than skipping) when the implementation has not
    provided it.
    """
    fn = getattr(sub, name, None)
    assert fn is not None, f"{name} is missing from lectern.modules.submissions"
    return fn


# ---------------------------------------------------------------------------
# workshop_submission
# ---------------------------------------------------------------------------


def test_workshop_submission_reports_the_students_submission(use):
    use()
    r = _fn("workshop_submission")(101)
    assert r.get("status") == "ok", r
    assert r["course_id"] == 101
    assert len(r["workshops"]) == 1
    workshop = r["workshops"][0]
    assert workshop["cmid"] == 900
    assert workshop["instance"] == 501
    assert workshop["name"] == "Practice peer review"
    assert workshop["submitted"] is True
    assert workshop["submitted_at"] == 1750000000
    assert workshop["grade"] == 80.0


def test_workshop_submission_carries_the_assessments_the_student_received(use):
    use()
    r = _fn("workshop_submission")(101)
    assessments = r["workshops"][0]["assessments"]
    assert len(assessments) == 1
    assert set(assessments[0]) == {"assessor", "grade", "feedback"}
    assert assessments[0]["grade"] == 80.0
    # The reviewer's feedback arrives as Moodle's own HTML.
    assert assessments[0]["feedback"] == "Nice work"
    # This workshop hides reviewer names, so Moodle answers reviewerid: 0.
    assert assessments[0]["assessor"] is None


def test_workshop_submission_reports_the_task_plan(use):
    use()
    r = _fn("workshop_submission")(101)
    plan = r["workshops"][0]["plan"]
    assert [phase["code"] for phase in plan] == [10, 20]
    assert plan[1]["active"] is True
    assert plan[0]["tasks"][0]["code"] == "submit"
    assert plan[0]["tasks"][0]["completed"] == "1"


def test_workshop_submission_reports_an_empty_workshop_as_not_submitted(use):
    use()
    r = _fn("workshop_submission")(202, instance="college")
    assert r.get("status") == "ok", r
    assert len(r["workshops"]) == 1
    assert r["workshops"][0]["submitted"] is False
    assert r["workshops"][0]["submitted_at"] is None


def test_workshop_submission_reports_a_moodle_refusal_instead_of_raising(use):
    made = use()
    made["school"].fail_functions.add("mod_workshop_get_submissions")
    r = _fn("workshop_submission")(101)
    assert r.get("status") == "ok", r
    # The workshop is still listed - one refusal must not empty the list.
    assert len(r["workshops"]) == 1
    assert r["workshops"][0]["submitted"] is False
    assert any("boom" in note for note in r["notes"]), r["notes"]


# ---------------------------------------------------------------------------
# data_entries
# ---------------------------------------------------------------------------


def test_data_entries_returns_the_field_definitions(use):
    use()
    r = _fn("data_entries")(101)
    assert r.get("status") == "ok", r
    assert len(r["databases"]) == 1
    database = r["databases"][0]
    assert database["cmid"] == 901
    assert database["instance"] == 601
    assert database["fields"] == [
        {"id": 1, "name": "Experiment", "type": "text"},
        {"id": 2, "name": "Result", "type": "textarea"},
    ]


def test_data_entries_reports_only_the_students_own_entries(use):
    use()
    r = _fn("data_entries")(101)
    entries = r["databases"][0]["entries"]
    assert len(entries) == 1, entries
    assert entries[0]["id"] == 8001
    assert entries[0]["created"] == 1750001000
    # The values are keyed by FIELD NAME, not by field id.
    assert entries[0]["fields"] == {"Experiment": "Trial 3", "Result": "<p>42 mg</p>"}
    assert entries[0]["entry_status"] == "published"


def test_data_entries_reports_a_moodle_refusal_instead_of_raising(use):
    made = use()
    made["school"].fail_functions.add("mod_data_search_entries")
    r = _fn("data_entries")(101)
    assert r.get("status") == "ok", r
    assert len(r["databases"]) == 1
    assert r["databases"][0]["entries"] == []
    assert any("boom" in note for note in r["notes"]), r["notes"]


# ---------------------------------------------------------------------------
# journal_entries
# ---------------------------------------------------------------------------


def test_journal_entries_reads_the_entry_with_the_course_module_id(use):
    made = use()
    r = _fn("journal_entries")(101)
    assert r.get("status") == "ok", r
    assert len(r["journals"]) == 1
    journal = r["journals"][0]
    assert journal["cmid"] == 902
    assert journal["instance"] == 701
    assert len(journal["entries"]) == 1
    assert journal["entries"][0]["text"] == "My reflection"
    assert journal["entries"][0]["created"] == 1750003000
    # The plugin's `journalid` parameter is the COURSE MODULE id - passing
    # the journal's own instance id is what Moodle refuses.
    client = made["school"]
    asked = [params for fn, params in client.calls if fn == "mod_journal_get_entry"]
    assert {"journalid": 902} in asked, asked


def test_journal_entries_reports_an_inaccessible_journal(use):
    use()
    r = _fn("journal_entries")(202, instance="college")
    assert r.get("status") == "ok", r
    assert len(r["journals"]) == 1
    assert r["journals"][0]["entries"] == []
    assert any("requireloginerror" in note for note in r["journals"][0]["notes"])


def test_journal_entries_survives_a_malformed_entry(use):
    made = use()
    made["school"].overrides["mod_journal_get_entry"] = "not a dict"
    r = _fn("journal_entries")(101)
    assert r.get("status") == "ok", r
    assert r["journals"][0]["entries"] == []


# ---------------------------------------------------------------------------
# glossary_entries
# ---------------------------------------------------------------------------


def test_glossary_entries_marks_the_students_own_entries(use):
    use()
    r = _fn("glossary_entries")(101)
    assert r.get("status") == "ok", r
    assert len(r["glossaries"]) == 1
    glossary = r["glossaries"][0]
    assert glossary["cmid"] == 903
    assert glossary["instance"] == 801
    entries = {entry["id"]: entry for entry in glossary["entries"]}
    assert set(entries) == {9001, 9002}
    assert entries[9001]["mine"] is True
    assert entries[9002]["mine"] is False
    assert entries[9001]["term"] == "Vector"
    assert entries[9001]["definition"] == "A direction"
    assert entries[9002]["author"] == "Peer Student"


def test_glossary_entries_reports_a_moodle_refusal_instead_of_raising(use):
    made = use()
    made["school"].fail_functions.add("mod_glossary_get_entries_by_category")
    r = _fn("glossary_entries")(101)
    assert r.get("status") == "ok", r
    assert len(r["glossaries"]) == 1
    assert r["glossaries"][0]["entries"] == []
    assert any("boom" in note for note in r["notes"]), r["notes"]


# ---------------------------------------------------------------------------
# wiki_pages
# ---------------------------------------------------------------------------


def test_wiki_pages_lists_the_pages_with_their_version(use):
    use()
    r = _fn("wiki_pages")(101)
    assert r.get("status") == "ok", r
    assert len(r["wikis"]) == 1
    wiki = r["wikis"][0]
    assert wiki["cmid"] == 904
    assert wiki["instance"] == 901
    assert len(wiki["pages"]) == 1
    page = wiki["pages"][0]
    assert page["title"] == "Week 1"
    assert page["version"] == 3
    assert page["modified"] == 1750004500
    # The author is a user id until Moodle's own name is resolved.
    assert page["author"] == "Peer Student"


def test_wiki_pages_keeps_the_page_when_the_version_is_refused(use):
    made = use()
    made["school"].fail_functions.add("mod_wiki_get_page_for_editing")
    r = _fn("wiki_pages")(101)
    assert r.get("status") == "ok", r
    pages = r["wikis"][0]["pages"]
    assert len(pages) == 1
    assert pages[0]["version"] is None
    assert pages[0]["title"] == "Week 1"


# ---------------------------------------------------------------------------
# submissions_overview
# ---------------------------------------------------------------------------


def test_submissions_overview_reports_a_state_per_activity(use):
    use()
    r = _fn("submissions_overview")(101)
    assert r.get("status") == "ok", r
    assert r["course_id"] == 101
    by_cmid = {activity["cmid"]: activity for activity in r["activities"]}
    # The label must not be in there.
    assert 905 not in by_cmid
    assert set(by_cmid) == {900, 901, 902, 903, 904}
    assert by_cmid[900]["modname"] == "workshop"
    assert by_cmid[900]["state"] == "submitted"
    assert by_cmid[901]["modname"] == "data"
    assert by_cmid[901]["state"] == "submitted"
    assert by_cmid[902]["modname"] == "journal"
    assert by_cmid[902]["state"] == "submitted"
    assert by_cmid[903]["modname"] == "glossary"
    assert by_cmid[903]["state"] == "submitted"
    assert by_cmid[904]["modname"] == "wiki"
    assert by_cmid[904]["state"] == "submitted"
    for activity in r["activities"]:
        assert activity["detail"], activity


def test_submissions_overview_marks_an_unreadable_activity_as_unknown(use):
    made = use()
    made["school"].fail_functions.add("mod_workshop_get_submissions")
    r = _fn("submissions_overview")(101)
    assert r.get("status") == "ok", r
    by_cmid = {activity["cmid"]: activity for activity in r["activities"]}
    # "Moodle would not tell us" is not the same as "nothing was handed in".
    assert by_cmid[900]["state"] == "unknown"
    # The other activities are unaffected.
    assert by_cmid[901]["state"] == "submitted"


def test_submissions_overview_reports_an_empty_activity_as_not_submitted(use):
    use()
    r = _fn("submissions_overview")(202, instance="college")
    assert r.get("status") == "ok", r
    by_cmid = {activity["cmid"]: activity for activity in r["activities"]}
    assert by_cmid[950]["state"] == "not_submitted"
    assert by_cmid[951]["state"] == "unknown"


# ---------------------------------------------------------------------------
# the fail-soft contract, for every function
# ---------------------------------------------------------------------------

FAMILY_FUNCTIONS = [
    ("workshop_submission", 101),
    ("data_entries", 101),
    ("journal_entries", 101),
    ("glossary_entries", 101),
    ("wiki_pages", 101),
]

ALL_FUNCTIONS = FAMILY_FUNCTIONS + [("submissions_overview", 101)]


@pytest.mark.parametrize("name,course", FAMILY_FUNCTIONS)
def test_every_function_returns_an_error_dict_when_moodle_refuses(use, name, course):
    made = use()
    for client in made.values():
        client.fail_all = True
    r = _fn(name)(course)
    assert r.get("status") == "error", r
    assert r.get("reason"), r


def test_the_overview_survives_every_family_failing(use):
    """One family must not sink the rest, so the overview reports notes."""
    made = use()
    for client in made.values():
        client.fail_all = True
    r = _fn("submissions_overview")(101)
    assert r.get("status") == "ok", r
    assert r["activities"] == []
    assert len(r["notes"]) == 5, r["notes"]


@pytest.mark.parametrize("name,course", ALL_FUNCTIONS)
def test_every_function_survives_a_malformed_payload(use, name, course):
    made = use()
    for client in made.values():
        for fn in ("core_course_get_contents", "mod_workshop_get_submissions",
                   "mod_workshop_get_grades", "mod_workshop_get_user_plan",
                   "mod_data_get_fields", "mod_data_search_entries",
                   "mod_data_get_entry", "mod_journal_get_entry",
                   "mod_glossary_get_entries_by_category", "mod_glossary_get_authors",
                   "mod_wiki_get_subwikis", "mod_wiki_get_subwiki_pages",
                   "mod_wiki_get_page_for_editing", "mod_wiki_get_subwiki_files"):
            client.overrides[fn] = "not what Moodle promised"
    r = _fn(name)(course)
    assert r.get("status") == "ok", r


@pytest.mark.parametrize("name,course", ALL_FUNCTIONS)
def test_every_function_reports_an_unenrolled_course_as_an_error(use, name, course):
    use()
    r = _fn(name)(303)
    assert r.get("status") == "error", r  # course 303 is not enrolled


def test_the_instances_do_not_see_each_other(use):
    made = use()
    stem = _fn("workshop_submission")(101, instance="school")
    ems = _fn("workshop_submission")(202, instance="college")
    assert stem["workshops"][0]["instance"] == 501
    assert ems["workshops"][0]["instance"] == 551
    assert "college" in made["college"].requested_instances
    assert "school" not in made["college"].requested_instances
    assert "school" in made["school"].requested_instances
    assert "college" not in made["school"].requested_instances
