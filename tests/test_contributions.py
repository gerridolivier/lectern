"""Tests for the WRITE side of the dashboard: `lectern.modules.contributions`.

  * submit_workshop(cmid, title, text)      -> workshop submission (create/update)
  * set_journal_entry(cmid, text)            -> journal entry
  * add_database_entry(cmid, fields)         -> database row
  * add_glossary_entry(cmid, term, defn)     -> glossary term
  * create_wiki_page(cmid, title, text)      -> wiki page
  * withdraw_assignment(cmid)                -> destroys the submission
  * submit_questionnaire(cmid, responses)    -> questionnaire answer
  * contribution_status(cmid)                -> what the student contributed (READ)

These tests pin the CONTRACT (the shape of the returned dicts, the Moodle
parameter names that go over the wire, and the fail-soft behaviour) rather
than the internals.

Everything here is hermetic: a fake Moodle client answers the wsfunctions and
records every call. No network, no token, no .env. The patching pattern
mirrors tests/test_social.py:

    monkeypatch.setattr(con, "get_instance", lambda name: client)

The module is loaded straight from its file so that this test file does not
depend on `lectern.modules.__init__` — that imports every sibling family, and
the siblings are landing in parallel.
"""
from __future__ import annotations

import copy
import importlib.util
import inspect
import json
import sys
from pathlib import Path

import pytest

from lectern.moodle_client import MoodleError
from lectern.moodle_service import DEFAULT_INSTANCE

USER_ID = 7
SECRET = "s3cr3t-moodle-token-value"

_SRC = Path(__file__).resolve().parents[1] / "src"
_MODULE_PATH = _SRC / "lectern" / "modules" / "contributions.py"


def _load_contributions():
    """Load the module without importing `lectern.modules.__init__`.

    The module is registered under a name of its own, with `__package__`
    pointing at `lectern.modules`, so its relative imports (`..instances`,
    `..moodle_service`, `..moodle_client`) still resolve — while
    `lectern/modules/__init__.py`, which imports every sibling family, is
    never executed.

    Nothing in `sys.modules` is replaced: a stand-in for the `lectern.modules`
    package would shadow the real one for every later test file, and this
    file sorts before them.
    """
    import lectern  # noqa: F401  (the parent package, whose __init__ is empty)

    name = "lectern.modules._contributions_under_test"
    if name in sys.modules:
        return sys.modules[name]

    spec = importlib.util.spec_from_file_location(name, _MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # The name sits under `lectern.modules`, so the module's `__package__` is
    # `lectern.modules` and `..instances` resolves to `lectern.instances` —
    # while `lectern/modules/__init__.py`, which imports every sibling
    # family, is never executed and the real package is never replaced.
    assert module.__package__ == "lectern.modules", module.__package__
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


con = _load_contributions()


# ---------------------------------------------------------------------------
# fixture data — two consistent Moodles, one per instance
# ---------------------------------------------------------------------------

SCHOOL = {
    "course_modules": {
        900: {"id": 900, "course": 101, "modname": "workshop", "instance": 501,
              "name": "Practice peer review", "visible": 1},
        901: {"id": 901, "course": 101, "modname": "journal", "instance": 601,
              "name": "Week 3 reflections", "visible": 1},
        902: {"id": 902, "course": 101, "modname": "data", "instance": 701,
              "name": "Reading list database", "visible": 1},
        903: {"id": 903, "course": 101, "modname": "glossary", "instance": 801,
              "name": "Key terms", "visible": 1},
        904: {"id": 904, "course": 101, "modname": "wiki", "instance": 901,
              "name": "Course wiki", "visible": 1},
        905: {"id": 905, "course": 101, "modname": "assign", "instance": 1001,
              "name": "Term paper", "visible": 1},
        906: {"id": 906, "course": 101, "modname": "questionnaire", "instance": 1101,
              "name": "Course survey", "visible": 1},
        907: {"id": 907, "course": 101, "modname": "forum", "instance": 1201,
              "name": "Week 1 forum", "visible": 1},
    },
    # The student ALREADY has a submission on workshop 501 — so the write
    # has to update it rather than create a second one.
    "workshop_submissions": {
        501: [
            {"id": 4242, "workshopid": 501, "authorid": USER_ID,
             "author": "Test Student", "title": "My Practice Essay",
             "timemodified": 1750000000},
        ],
    },
    "journal_entry": {"text": "My first entry", "id": 6001, "userid": USER_ID},
    "data_entries": [
        {"id": 7001, "userid": USER_ID, "name": "Row one"},
        {"id": 7002, "userid": 42, "name": "Somebody else's row"},
    ],
    "glossary_entries": [
        {"id": 8001, "userid": USER_ID, "concept": "Hypothesis", "definition": "..."},
        {"id": 8002, "userid": 42, "concept": "Heuristics", "definition": "..."},
    ],
    "subwikis": [{"id": 9100, "wikiid": 901, "groupid": 0, "userid": USER_ID}],
    "wiki_pages": {
        9100: [{"id": 9200, "title": "My page", "userid": USER_ID, "version": 1}],
    },
    "assignment_status": {
        "lastattempt": {"id": 1, "attemptnumber": 1,
                        "submission": {"id": 9300, "status": "submitted"}},
        "submissions": [{"id": 9300, "status": "submitted"}],
    },
}

COLLEGE = {
    "course_modules": {
        # A workshop the student has NOT submitted to yet.
        940: {"id": 940, "course": 202, "modname": "workshop", "instance": 502,
              "name": "Practice workshop", "visible": 1},
        941: {"id": 941, "course": 202, "modname": "journal", "instance": 602,
              "name": "Practice journal", "visible": 1},
        950: {"id": 950, "course": 202, "modname": "assign", "instance": 601,
              "name": "Problem set", "visible": 1},
    },
    "workshop_submissions": {502: []},
    "journal_entry": {"text": "", "id": None, "userid": USER_ID},
    "data_entries": [],
    "glossary_entries": [],
    "subwikis": [],
    "wiki_pages": {},
    "assignment_status": {
        "lastattempt": {"id": 0, "attemptnumber": 0,
                        "submission": {"id": 0, "status": "new"}},
        "submissions": [],
    },
}

# What an instance nobody has data for looks like.
EMPTY = {
    "course_modules": {},
    "workshop_submissions": {},
    "journal_entry": {"text": "", "id": None, "userid": USER_ID},
    "data_entries": [],
    "glossary_entries": [],
    "subwikis": [],
    "wiki_pages": {},
    "assignment_status": {
        "lastattempt": {"id": 0, "attemptnumber": 0,
                        "submission": {"id": 0, "status": "new"}},
        "submissions": [],
    },
}

DATASETS = {"school": SCHOOL, "college": COLLEGE}

# The write wsfunctions. `contribution_status` must never call one of these.
WRITE_CALLS = {
    "mod_workshop_add_submission",
    "mod_workshop_update_submission",
    "mod_journal_set_text",
    "mod_data_add_entry",
    "mod_glossary_add_entry",
    "mod_wiki_new_page",
    "mod_assign_remove_submission",
    "mod_questionnaire_submit_questionnaire_response",
}


# ---------------------------------------------------------------------------
# the fake Moodle
# ---------------------------------------------------------------------------


class FakeMoodle:
    """A canned Moodle.

    Answers the wsfunctions the contribution services use and records every
    call, so a test can assert both the returned data and the call that
    produced it. Unknown wsfunctions answer with an empty dict rather than
    blowing up.
    """

    def __init__(self, instance="school"):
        self.name = instance
        self.base_url = "https://moodle.test"
        self.token = SECRET
        self.userid = USER_ID
        self.calls: list[tuple[str, dict]] = []
        self.requested_instances: list[str] = []
        self.data = copy.deepcopy(DATASETS.get(instance, EMPTY))
        self.next_id = 9001

        # failure injection
        self.fail_all = False
        self.fail_functions: set[str] = set()
        # wsfunction -> (errorcode, message)
        self.fail_codes: dict[str, tuple[str, str]] = {}
        # wsfunction -> payload to answer with instead
        self.overrides: dict[str, object] = {}
        # wsfunction -> a refusal for ONE argument only
        self.fail_when: dict[str, tuple[str, object]] = {}

    # -- helpers ---------------------------------------------------------
    def called(self, fn):
        """Every call to `fn`, as a list of parameter dicts."""
        return [params for name, params in self.calls if name == fn]

    def names_called(self):
        return [name for name, _ in self.calls]

    def _new_id(self):
        self.next_id += 1
        return self.next_id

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

    # -- reads -----------------------------------------------------------
    def _ws_core_course_get_course_module(self, p):
        cmid = int(p.get("cmid") or 0)
        cm = self.data["course_modules"].get(cmid)
        if cm is None:
            raise MoodleError("invalidrecord",
                              "Can't find data record in database table course_modules.")
        return {"cm": dict(cm)}

    def _ws_mod_workshop_get_submissions(self, p):
        workshopid = int(p.get("workshopid") or 0)
        rows = self.data["workshop_submissions"].get(workshopid, [])
        return {"submissions": [dict(r) for r in rows], "totalcount": len(rows),
                "warnings": []}

    def _ws_mod_journal_get_entry(self, p):
        return dict(self.data["journal_entry"])

    def _ws_mod_data_search_entries(self, p):
        return {"entries": [dict(r) for r in self.data["data_entries"]],
                "totalcount": len(self.data["data_entries"]), "warnings": []}

    def _ws_mod_glossary_get_entries_by_category(self, p):
        return {"entries": [dict(r) for r in self.data["glossary_entries"]],
                "totalcount": len(self.data["glossary_entries"]), "warnings": [],
                "categories": []}

    def _ws_mod_wiki_get_subwikis(self, p):
        return {"subwikis": [dict(r) for r in self.data["subwikis"]], "warnings": []}

    def _ws_mod_wiki_get_subwiki_pages(self, p):
        wikiid = int(p.get("wikiid") or 0)
        return {"pages": [dict(r) for r in self.data["wiki_pages"].get(wikiid, [])],
                "warnings": []}

    def _ws_mod_assign_get_submission_status(self, p):
        return copy.deepcopy(self.data["assignment_status"])

    # -- writes ----------------------------------------------------------
    def _ws_mod_workshop_add_submission(self, p):
        workshopid = int(p.get("workshopid") or 0)
        submissionid = self._new_id()
        self.data["workshop_submissions"].setdefault(workshopid, []).append(
            {"id": submissionid, "workshopid": workshopid, "authorid": USER_ID,
             "author": "Test Student", "title": p.get("title"),
             "timemodified": 1750000999}
        )
        return {"status": True, "submissionid": submissionid, "warnings": []}

    def _ws_mod_workshop_update_submission(self, p):
        return {"status": True, "warnings": []}

    def _ws_mod_journal_set_text(self, p):
        self.data["journal_entry"] = {"text": p.get("text"), "id": 6001,
                                      "userid": USER_ID}
        return {"status": "ok", "text": p.get("text")}

    def _ws_mod_data_add_entry(self, p):
        return {"newentryid": self._new_id(), "generalnotifications": [],
                "fieldnotifications": [], "warnings": []}

    def _ws_mod_glossary_add_entry(self, p):
        return {"entryid": self._new_id(), "warnings": []}

    def _ws_mod_wiki_new_page(self, p):
        return {"pageid": self._new_id(), "warnings": []}

    def _ws_mod_assign_remove_submission(self, p):
        return {"status": True, "warnings": []}

    def _ws_mod_questionnaire_submit_questionnaire_response(self, p):
        return {"submitted": True, "warnings": []}


@pytest.fixture
def use(monkeypatch):
    """Point the module at a fake Moodle.

    Returns the registry of fake clients, keyed by instance name, so a test
    can assert that each instance is served its own data.
    """
    made: dict[str, FakeMoodle] = {known: FakeMoodle(known) for known in DATASETS}

    def _get_instance(name):
        key = name.lower()
        client = made.setdefault(key, FakeMoodle(key))
        client.requested_instances.append(name)
        return client

    monkeypatch.setattr(con, "get_instance", _get_instance)
    # `resolve_activity_module` lives in moodle_service and falls back to
    # the enrolled courses; patch that too so a fallback can never reach the
    # network.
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
    fn = getattr(con, name, None)
    assert fn is not None, f"{name} is missing from lectern.modules.contributions"
    return fn


# ---------------------------------------------------------------------------
# the workshop
# ---------------------------------------------------------------------------


def test_submit_workshop_updates_the_existing_submission_and_never_duplicates(use):
    """The student already has a submission — it is updated, not duplicated."""
    use()
    client = use()["school"]
    r = _fn("submit_workshop")(900, "My Practice Essay", "My paragraph.")

    assert r["status"] == "ok", r
    assert r["cmid"] == 900
    assert r["updated"] is True
    assert r["submission_id"] == 4242
    assert isinstance(r["notes"], list)

    # The UPDATE call went out, with the existing submission's id.
    update = client.called("mod_workshop_update_submission")
    assert len(update) == 1, client.names_called()
    assert update[0]["submissionid"] == 4242
    assert update[0]["title"] == "My Practice Essay"
    assert update[0]["content"] == "My paragraph."

    # And NO second submission was created.
    assert client.called("mod_workshop_add_submission") == []
    assert len(client.data["workshop_submissions"][501]) == 1


def test_submit_workshop_creates_a_submission_when_the_student_has_none(use):
    use()
    client = use()["college"]
    r = _fn("submit_workshop")(940, "My title", "My paragraph.", instance="college")

    assert r["status"] == "ok", r
    assert r["updated"] is False
    assert r["submission_id"] is not None

    add = client.called("mod_workshop_add_submission")
    assert len(add) == 1, client.names_called()
    # The workshop's OWN id, not the cmid.
    assert add[0]["workshopid"] == 502
    assert add[0]["title"] == "My title"
    assert client.called("mod_workshop_update_submission") == []


def test_submit_workshop_refuses_an_empty_title_without_calling_moodle(use):
    use()
    client = use()["school"]
    r = _fn("submit_workshop")(900, "   ", "My paragraph.")

    assert r["status"] == "error"
    assert "title" in r["reason"]
    assert client.calls == []


def test_submit_workshop_refuses_empty_content_without_calling_moodle(use):
    use()
    client = use()["school"]
    r = _fn("submit_workshop")(900, "A title", "")

    assert r["status"] == "error"
    assert "content" in r["reason"]
    assert client.calls == []


def test_submit_workshop_reports_a_moodle_refusal_as_an_error(use):
    use()
    client = use()["school"]
    client.fail_codes["mod_workshop_update_submission"] = (
        "nopermissions", "Sorry, but you cannot do that.")
    r = _fn("submit_workshop")(900, "A title", "Some text.")

    assert r["status"] == "error"
    assert "nopermissions" in r["reason"]
    assert "Sorry, but you cannot do that." in r["reason"]


def test_submit_workshop_reports_moodles_own_validation_refusal(use):
    """Moodle answers `status: false` (not an exception) when it refuses."""
    use()
    client = use()["school"]
    client.overrides["mod_workshop_update_submission"] = {
        "status": False,
        "warnings": [{"item": "content", "itemid": 0, "warningcode": "fielderror",
                      "message": "This submission is too long."}],
    }
    r = _fn("submit_workshop")(900, "A title", "Some text.")

    assert r["status"] == "error"
    assert "too long" in r["reason"]


def test_submit_workshop_refuses_a_cmid_that_is_not_a_workshop(use):
    use()
    client = use()["school"]
    r = _fn("submit_workshop")(907, "A title", "Some text.")

    assert r["status"] == "error"
    assert "forum" in r["reason"]
    assert client.called("mod_workshop_add_submission") == []
    assert client.called("mod_workshop_update_submission") == []


# ---------------------------------------------------------------------------
# the journal
# ---------------------------------------------------------------------------


def test_set_journal_entry_sends_the_cmid_as_the_journalid(use):
    """`journalid` is the COURSE MODULE id — the trap the old helper fell into."""
    use()
    client = use()["school"]
    r = _fn("set_journal_entry")(901, "My journal entry.")

    assert r["status"] == "ok", r
    assert r["cmid"] == 901
    assert r["text"] == "My journal entry."

    call = client.called("mod_journal_set_text")
    assert len(call) == 1
    # The cmid (901), NOT the journal's instance id (601).
    assert call[0]["journalid"] == 901
    assert call[0]["text"] == "My journal entry."
    assert "format" in call[0]


def test_set_journal_entry_refuses_empty_text_without_calling_moodle(use):
    use()
    client = use()["school"]
    r = _fn("set_journal_entry")(901, "   ")

    assert r["status"] == "error"
    assert "text" in r["reason"]
    assert client.calls == []


def test_set_journal_entry_reports_a_moodle_refusal(use):
    use()
    client = use()["school"]
    client.fail_codes["mod_journal_set_text"] = (
        "requireloginerror", "Course or activity not accessible.")
    r = _fn("set_journal_entry")(901, "My journal entry.")

    assert r["status"] == "error"
    assert "requireloginerror" in r["reason"]


# ---------------------------------------------------------------------------
# the database
# ---------------------------------------------------------------------------


def test_add_database_entry_json_encodes_every_value(use):
    """Moodle runs json_decode() on the value — it has to arrive encoded."""
    use()
    client = use()["school"]
    r = _fn("add_database_entry")(902, [{"fieldid": 11, "value": "A book"},
                                        {"fieldid": 12, "value": ["a", "b"]}])

    assert r["status"] == "ok", r
    assert r["cmid"] == 902
    assert r["entry_id"] is not None

    call = client.called("mod_data_add_entry")
    assert len(call) == 1
    assert call[0]["databaseid"] == 701
    values = {row["fieldid"]: row["value"] for row in call[0]["data"]}
    assert values[11] == json.dumps("A book")
    assert values[12] == json.dumps(["a", "b"])
    # And they really do decode back to what the caller asked for.
    assert json.loads(values[11]) == "A book"
    assert json.loads(values[12]) == ["a", "b"]


def test_add_database_entry_refuses_a_field_without_a_fieldid_without_calling_moodle(use):
    use()
    client = use()["school"]
    r = _fn("add_database_entry")(902, [{"value": "orphan"}])

    assert r["status"] == "error"
    assert "fieldid" in r["reason"]
    assert client.calls == []


def test_add_database_entry_refuses_an_empty_field_list_without_calling_moodle(use):
    use()
    client = use()["school"]
    r = _fn("add_database_entry")(902, [])

    assert r["status"] == "error"
    assert client.calls == []


def test_add_database_entry_refuses_a_malformed_field_list_without_calling_moodle(use):
    use()
    client = use()["school"]
    r = _fn("add_database_entry")(902, ["not a dict"])

    assert r["status"] == "error"
    assert client.calls == []


def test_a_malformed_moodle_payload_does_not_crash(use):
    """Moodle answering with something that is not a payload is still a refusal."""
    use()
    client = use()["school"]
    client.overrides["mod_data_add_entry"] = "not a payload at all"
    r = _fn("add_database_entry")(902, [{"fieldid": 11, "value": "A book"}])

    assert r["status"] == "error"
    assert r["reason"]
    assert "notes" not in r


def test_add_database_entry_reports_a_zero_entry_id_as_a_refusal(use):
    """Moodle answers newentryid 0 when it refused the entry."""
    use()
    client = use()["school"]
    client.overrides["mod_data_add_entry"] = {
        "newentryid": 0, "generalnotifications": [],
        "fieldnotifications": [{"fieldname": "field_11", "notification": "This field is required."}],
        "warnings": [],
    }
    r = _fn("add_database_entry")(902, [{"fieldid": 11, "value": "A book"}])

    assert r["status"] == "error"
    assert "required" in r["reason"]


# ---------------------------------------------------------------------------
# the glossary
# ---------------------------------------------------------------------------


def test_add_glossary_entry_creates_an_entry(use):
    use()
    client = use()["school"]
    r = _fn("add_glossary_entry")(903, "Hypothesis", "A testable prediction.")

    assert r["status"] == "ok", r
    assert r["cmid"] == 903
    assert r["entry_id"] is not None

    call = client.called("mod_glossary_add_entry")
    assert len(call) == 1
    assert call[0]["glossaryid"] == 801
    assert call[0]["concept"] == "Hypothesis"
    assert call[0]["definition"] == "A testable prediction."
    assert "definitionformat" in call[0]


def test_add_glossary_entry_refuses_an_empty_term_without_calling_moodle(use):
    use()
    client = use()["school"]
    r = _fn("add_glossary_entry")(903, "  ", "A testable prediction.")

    assert r["status"] == "error"
    assert "term" in r["reason"]
    assert client.calls == []


def test_add_glossary_entry_refuses_an_empty_definition_without_calling_moodle(use):
    use()
    client = use()["school"]
    r = _fn("add_glossary_entry")(903, "Hypothesis", "")

    assert r["status"] == "error"
    assert "definition" in r["reason"]
    assert client.calls == []


# ---------------------------------------------------------------------------
# the wiki
# ---------------------------------------------------------------------------


def test_create_wiki_page_creates_a_page(use):
    use()
    client = use()["school"]
    r = _fn("create_wiki_page")(904, "My page", "Some wiki text.")

    assert r["status"] == "ok", r
    assert r["cmid"] == 904
    assert r["page_id"] is not None

    call = client.called("mod_wiki_new_page")
    assert len(call) == 1
    assert call[0]["title"] == "My page"
    assert call[0]["content"] == "Some wiki text."
    assert call[0]["wikiid"] == 901
    assert call[0]["userid"] == USER_ID


def test_create_wiki_page_refuses_an_empty_title_without_calling_moodle(use):
    use()
    client = use()["school"]
    r = _fn("create_wiki_page")(904, "", "Some wiki text.")

    assert r["status"] == "error"
    assert "title" in r["reason"]
    assert client.calls == []


def test_create_wiki_page_reports_a_moodle_refusal(use):
    use()
    client = use()["school"]
    client.fail_codes["mod_wiki_new_page"] = ("pageexists", "This page already exists.")
    r = _fn("create_wiki_page")(904, "My page", "Some wiki text.")

    assert r["status"] == "error"
    assert "pageexists" in r["reason"]


# ---------------------------------------------------------------------------
# the assignment withdrawal
# ---------------------------------------------------------------------------


def test_withdraw_assignment_sends_the_assignment_id_not_the_cmid(use):
    use()
    client = use()["school"]
    r = _fn("withdraw_assignment")(905)

    assert r["status"] == "ok", r
    assert r["cmid"] == 905
    # The assignment's OWN id (1001), not the cmid (905).
    assert r["assignment_id"] == 1001

    call = client.called("mod_assign_remove_submission")
    assert len(call) == 1
    assert call[0]["assignid"] == 1001
    assert call[0]["userid"] == USER_ID


def test_withdraw_assignment_reports_moodles_own_refusal(use):
    """Moodle answers `status: false` when there was nothing to remove."""
    use()
    client = use()["college"]
    client.overrides["mod_assign_remove_submission"] = {
        "status": False,
        "warnings": [{"item": "submission", "warningcode": "submissionnotfoundtoremove",
                      "message": "There is no submission to remove."}],
    }
    r = _fn("withdraw_assignment")(950, instance="college")

    assert r["status"] == "error"
    assert "no submission to remove" in r["reason"]


def test_withdraw_assignment_docstring_says_the_work_is_destroyed():
    doc = inspect.getdoc(_fn("withdraw_assignment")) or ""
    lowered = doc.lower()
    assert "destroy" in lowered or "discard" in lowered
    assert "permanent" in lowered


def test_withdraw_assignment_refuses_a_cmid_that_is_not_an_assignment(use):
    use()
    client = use()["school"]
    r = _fn("withdraw_assignment")(900)

    assert r["status"] == "error"
    assert "workshop" in r["reason"]
    assert client.called("mod_assign_remove_submission") == []


# ---------------------------------------------------------------------------
# the questionnaire
# ---------------------------------------------------------------------------


def test_submit_questionnaire_sends_the_answers_with_their_names(use):
    use()
    client = use()["school"]
    r = _fn("submit_questionnaire")(906, [{"name": "response_1101_12", "value": "Yes"}])

    assert r["status"] == "ok", r
    assert r["cmid"] == 906

    call = client.called("mod_questionnaire_submit_questionnaire_response")
    assert len(call) == 1
    assert call[0]["questionnaireid"] == 1101
    assert call[0]["cmid"] == 906
    assert call[0]["responses"] == [{"name": "response_1101_12", "value": "Yes"}]
    assert call[0]["action"] == "submit"
    assert call[0]["submit"] == 1


def test_submit_questionnaire_refuses_a_malformed_answer_without_calling_moodle(use):
    use()
    client = use()["school"]
    r = _fn("submit_questionnaire")(906, [{"value": "Yes"}])

    assert r["status"] == "error"
    assert "name" in r["reason"]
    assert client.calls == []


def test_submit_questionnaire_refuses_an_empty_response_list_without_calling_moodle(use):
    use()
    client = use()["school"]
    r = _fn("submit_questionnaire")(906, [])

    assert r["status"] == "error"
    assert client.calls == []


def test_submit_questionnaire_reports_a_moodle_refusal(use):
    use()
    client = use()["school"]
    client.overrides["mod_questionnaire_submit_questionnaire_response"] = {
        "submitted": False,
        "warnings": [{"item": "q1", "warningcode": "missingquestion",
                      "message": "This question needs an answer."}],
    }
    r = _fn("submit_questionnaire")(906, [{"name": "response_1101_12", "value": "Yes"}])

    assert r["status"] == "error"
    assert "needs an answer" in r["reason"]


# ---------------------------------------------------------------------------
# the read: contribution_status
# ---------------------------------------------------------------------------


def test_contribution_status_reports_a_workshop_submission(use):
    use()
    r = _fn("contribution_status")(900)

    assert r["status"] == "ok", r
    assert r["cmid"] == 900
    assert r["modname"] == "workshop"
    assert r["contributed"] is True
    assert "My Practice Essay" in r["detail"]
    assert isinstance(r["notes"], list)


def test_contribution_status_reports_no_workshop_submission(use):
    use()
    r = _fn("contribution_status")(940, instance="college")

    assert r["status"] == "ok", r
    assert r["contributed"] is False
    assert "no workshop submission" in r["detail"]


def test_contribution_status_reports_a_journal_entry(use):
    use()
    r = _fn("contribution_status")(901)

    assert r["status"] == "ok", r
    assert r["modname"] == "journal"
    assert r["contributed"] is True


def test_contribution_status_reports_no_journal_entry(use):
    use()
    r = _fn("contribution_status")(941, instance="college")

    assert r["status"] == "ok", r
    assert r["contributed"] is False


def test_contribution_status_reports_a_database_entry(use):
    use()
    r = _fn("contribution_status")(902)

    assert r["status"] == "ok", r
    assert r["modname"] == "data"
    assert r["contributed"] is True


def test_contribution_status_reports_a_glossary_entry(use):
    use()
    r = _fn("contribution_status")(903)

    assert r["status"] == "ok", r
    assert r["modname"] == "glossary"
    assert r["contributed"] is True


def test_contribution_status_reports_a_wiki_page(use):
    use()
    r = _fn("contribution_status")(904)

    assert r["status"] == "ok", r
    assert r["modname"] == "wiki"
    assert r["contributed"] is True


def test_contribution_status_reports_a_submitted_assignment(use):
    use()
    r = _fn("contribution_status")(905)

    assert r["status"] == "ok", r
    assert r["modname"] == "assign"
    assert r["contributed"] is True
    assert "submitted" in r["detail"]


def test_contribution_status_reports_an_unsubmitted_assignment(use):
    use()
    r = _fn("contribution_status")(950, instance="college")

    assert r["status"] == "ok", r
    assert r["contributed"] is False


def test_contribution_status_says_a_questionnaire_cannot_be_read_back(use):
    """The questionnaire read functions are not registered on these sites."""
    use()
    r = _fn("contribution_status")(906)

    assert r["status"] == "ok", r
    assert r["modname"] == "questionnaire"
    assert r["contributed"] is False
    assert r["notes"], r


def test_contribution_status_says_an_unrelated_activity_is_not_a_contribution(use):
    use()
    r = _fn("contribution_status")(907)

    assert r["status"] == "ok", r
    assert r["modname"] == "forum"
    assert r["contributed"] is False
    assert "not a contribution surface" in r["detail"]


def test_contribution_status_keeps_a_refusal_in_a_note(use):
    """One unreadable thing must not empty the answer."""
    use()
    client = use()["school"]
    client.fail_codes["mod_workshop_get_submissions"] = (
        "nopermissions", "Sorry, but you cannot do that.")
    r = _fn("contribution_status")(900)

    assert r["status"] == "ok", r
    assert r["contributed"] is False
    assert r["notes"], r
    assert "nopermissions" in " ".join(r["notes"])


def test_contribution_status_never_calls_a_write_function(use, monkeypatch):
    """A read must never reach a write."""
    use()
    for name in ("submit_workshop", "set_journal_entry", "add_database_entry",
                 "add_glossary_entry", "create_wiki_page", "withdraw_assignment",
                 "submit_questionnaire"):
        def _boom(*args, _name=name, **kwargs):
            raise AssertionError(f"contribution_status called the write function {_name}")

        monkeypatch.setattr(con, name, _boom)

    for cmid in (900, 901, 902, 903, 904, 905, 906, 907):
        r = _fn("contribution_status")(cmid)
        assert r["status"] == "ok", r


def test_no_write_function_is_ever_reached_by_the_read_function(use):
    """The same promise, checked at the Moodle boundary."""
    use()
    client = use()["school"]
    _fn("contribution_status")(900)
    assert client.names_called() == ["core_course_get_course_module",
                                     "mod_workshop_get_submissions"]
    for name in client.names_called():
        assert name not in WRITE_CALLS, name


# ---------------------------------------------------------------------------
# cross-cutting
# ---------------------------------------------------------------------------


def test_each_instance_is_served_its_own_moodle(use):
    """The same call on two instances must not bleed into each other."""
    use()
    clients = use()
    stem = clients["school"]
    ems = clients["college"]

    r_stem = _fn("submit_workshop")(900, "A title", "Some text.")
    r_ems = _fn("submit_workshop")(940, "A title", "Some text.", instance="college")

    assert r_stem["updated"] is True
    assert r_ems["updated"] is False

    assert stem.called("mod_workshop_update_submission")
    assert stem.called("mod_workshop_add_submission") == []
    assert ems.called("mod_workshop_add_submission")
    assert ems.called("mod_workshop_update_submission") == []

    assert stem.requested_instances == ["school"]
    assert ems.requested_instances == ["college"]


def test_an_unknown_instance_is_served_its_own_empty_moodle(use):
    """An instance nobody has data for is its own Moodle, not school's."""
    use()
    clients = use()
    r = _fn("contribution_status")(900, instance="nosuchmoodle")

    assert r["status"] == "error", r
    assert "nosuchmoodle" in clients
    assert clients["nosuchmoodle"] is not clients["school"]
    assert clients["school"].calls == []


def test_no_credential_appears_in_any_return_value(use):
    """The token must never leak into a return value."""
    use()
    clients = use()
    calls = [
        _fn("submit_workshop")(900, "A title", "Some text."),
        _fn("set_journal_entry")(901, "An entry."),
        _fn("add_database_entry")(902, [{"fieldid": 11, "value": "A book"}]),
        _fn("add_glossary_entry")(903, "A term", "A definition."),
        _fn("create_wiki_page")(904, "A page", "Some text."),
        _fn("withdraw_assignment")(905),
        _fn("submit_questionnaire")(906, [{"name": "response_1101_12", "value": "Yes"}]),
        _fn("contribution_status")(900),
    ]
    for payload in calls:
        assert SECRET not in json.dumps(payload, default=str), payload
    for client in clients.values():
        for _name, params in client.calls:
            assert SECRET not in json.dumps(params, default=str), params


def test_every_public_function_takes_an_instance_with_the_default():
    for name in ("submit_workshop", "set_journal_entry", "add_database_entry",
                 "add_glossary_entry", "create_wiki_page", "withdraw_assignment",
                 "submit_questionnaire", "contribution_status"):
        params = inspect.signature(getattr(con, name)).parameters
        assert "instance" in params, name
        assert params["instance"].default == DEFAULT_INSTANCE, name


def test_every_public_function_documents_its_return_shape():
    for name in ("submit_workshop", "set_journal_entry", "add_database_entry",
                 "add_glossary_entry", "create_wiki_page", "withdraw_assignment",
                 "submit_questionnaire", "contribution_status"):
        doc = inspect.getdoc(getattr(con, name)) or ""
        assert "RETURN SHAPE" in doc, name


def test_the_return_shapes_are_exactly_as_documented(use):
    """The keys of an "ok" answer, pinned."""
    use()
    shapes = {
        "submit_workshop": (lambda: _fn("submit_workshop")(900, "T", "X"),
                             {"status", "cmid", "submission_id", "updated", "notes"}),
        "set_journal_entry": (lambda: _fn("set_journal_entry")(901, "X"),
                              {"status", "cmid", "text", "notes"}),
        "add_database_entry": (lambda: _fn("add_database_entry")(902, [{"fieldid": 1, "value": "v"}]),
                                {"status", "cmid", "entry_id", "notes"}),
        "add_glossary_entry": (lambda: _fn("add_glossary_entry")(903, "T", "D"),
                                {"status", "cmid", "entry_id", "notes"}),
        "create_wiki_page": (lambda: _fn("create_wiki_page")(904, "T", "X"),
                             {"status", "cmid", "page_id", "notes"}),
        "withdraw_assignment": (lambda: _fn("withdraw_assignment")(905),
                                {"status", "cmid", "assignment_id", "notes"}),
        "submit_questionnaire": (lambda: _fn("submit_questionnaire")(906, [{"name": "response_1101_12", "value": "Yes"}]),
                                 {"status", "cmid", "notes"}),
        "contribution_status": (lambda: _fn("contribution_status")(900),
                                 {"status", "cmid", "modname", "contributed", "detail", "notes"}),
    }
    for name, (call, keys) in shapes.items():
        r = call()
        assert r["status"] == "ok", (name, r)
        assert set(r) == keys, (name, sorted(r))


def test_a_refusal_is_always_status_and_reason(use):
    """A refusal has one shape everywhere: status + reason."""
    use()
    client = use()["school"]
    client.fail_all = True
    refusals = [
        _fn("submit_workshop")(900, "T", "X"),
        _fn("set_journal_entry")(901, "X"),
        _fn("add_database_entry")(902, [{"fieldid": 1, "value": "v"}]),
        _fn("add_glossary_entry")(903, "T", "D"),
        _fn("create_wiki_page")(904, "T", "X"),
        _fn("withdraw_assignment")(905),
        _fn("submit_questionnaire")(906, [{"name": "response_1101_12", "value": "Yes"}]),
    ]
    for r in refusals:
        assert r["status"] == "error", r
        assert set(r) == {"status", "reason"}, r
        assert r["reason"], r


def test_the_module_does_not_import_the_web_package():
    """`lectern.modules` must not import `..web` (or `..server`) — the web
    package imports the services, so the other way round is an import cycle."""
    source = inspect.getsource(con)
    assert "from ..web" not in source
    assert "from ..server" not in source
    assert "import web" not in source


def test_the_module_never_prints():
    """No `print()` — the module logs, and logs no credential."""
    source = inspect.getsource(con)
    assert "print(" not in source
