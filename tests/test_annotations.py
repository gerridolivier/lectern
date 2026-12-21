"""Tests for the annotation services — `lectern.modules.annotations`:

  * mark_complete(cmid, completed)   -> {"cmid": ..., "completed": ...}
  * add_comment(cmid, text)           -> {"cmid": ..., "comment_id": ...}
  * add_rating(cmid, rating)          -> {"cmid": ..., "rating": ...}
  * create_note(course_id, text, ...) -> {"course_id": ..., "note_id": ...}
  * toggle_forum_favourite(post_id)   -> {"post_id": ..., "favourite": ...}
  * annotation_overview(cmid)         -> {"completed": ..., "comment": ...,
                                          "rating": ..., "has_note": ...}

These tests pin the CONTRACT (the shape of the returned dicts, the Moodle
parameter names that go over the wire, and the fail-soft behaviour) rather
than the internals, so they stay valid however the implementation resolves
each Moodle call.

Everything here is hermetic: a fake Moodle client answers the wsfunctions and
records every call. No network, no token, no .env. The patching pattern
mirrors tests/test_social.py:

    monkeypatch.setattr(ann, "get_instance", lambda name: client)
    monkeypatch.setattr(ann, "resolve_activity_module", ...)
    monkeypatch.setattr(ann, "resolve_course", ...)

The module is loaded straight from its file so that this test file does not
depend on `lectern.modules.__init__` — that imports every sibling family, and
the siblings are landing in parallel.
"""
from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path

import pytest

from lectern.moodle_client import MoodleError
from lectern.moodle_service import DEFAULT_INSTANCE

USER_ID = 7
SECRET = "s3cr3t-moodle-token-value"

_SRC = Path(__file__).resolve().parents[1] / "src"
_MODULE_PATH = _SRC / "lectern" / "modules" / "annotations.py"

# The write wsfunctions. A READ function must never call one of these.
WRITE_CALLS = {
    "core_completion_update_activity_completion_status_manually",
    "core_comment_add_comments",
    "core_rating_add_rating",
    "core_notes_create_notes",
    "mod_forum_toggle_favourite_state",
}




from lectern.modules import annotations as ann


# ---------------------------------------------------------------------------
# fixture data — two consistent Moodles, one per instance
# ---------------------------------------------------------------------------


def _cm(cmid, modname, instance, course, name="Activity"):
    return {
        "id": cmid, "modname": modname, "instance": instance, "course": course,
        "name": name, "visible": 1, "uservisible": True, "contextid": 500000 + cmid,
    }


SCHOOL = {
    "courses": [{"id": 101, "shortname": "CS101", "fullname": "Intro to CS"}],
    "course_modules": {
        900: _cm(900, "assign", 501, 101, "Essay 1"),
        901: _cm(901, "forum", 801, 101, "Week 1 forum"),
        902: _cm(902, "page", 601, 101, "Syllabus"),
        903: _cm(903, "data", 701, 101, "Data collection"),
    },
    # `core_completion_get_activities_completion_status` reports the state
    # per course. 1 = complete, 0 = not complete.
    "completion": {
        101: [
            {"cmid": 900, "modname": "assign", "state": 0, "tracking": 1},
            {"cmid": 901, "modname": "forum", "state": 0, "tracking": 1},
            {"cmid": 902, "modname": "page", "state": 1, "tracking": 1},
        ]
    },
    "comments": {
        701: [{"id": 11, "author_id": USER_ID, "text": "<p>My answer</p>", "created": 1750000000}],
    },
    "ratings": {
        9001: [{"id": 1, "userid": USER_ID, "rating": "4", "timemodified": 1750000000}],
    },
    "notes": {
        "sitenotes": [],
        "coursenotes": [],
        "personalnotes": [{"id": 21, "userid": USER_ID, "usermodified": USER_ID,
                           "courseid": 101, "text": "remember to ask",
                           "publishstate": "personal"}],
    },
    "forums": [
        {"id": 801, "cmid": 901, "course": 101, "name": "Week 1 forum",
         "scale": 100, "assessed": 1, "type": "general"},
    ],
    # `mod_forum_get_forum_discussions` answers an `id` that is the id of the
    # discussion's FIRST POST and a `discussion` that is the id every forum
    # call wants. The two are deliberately different here.
    "discussions": {
        801: [{"id": 9001, "discussion": 6001, "name": "Q1", "subject": "Question one"}]
    },
    "posts": {
        6001: [{"id": 9001, "discussionid": 6001, "subject": "Question one",
                "author": {"id": 42, "fullname": "Sam Rivera"}}]
    },
    "post_details": {
        9001: {"id": 9001, "discussionid": 6001, "subject": "Question one",
               "author": {"id": 42, "fullname": "Sam Rivera"}}
    },
}

COLLEGE = {
    "courses": [{"id": 202, "shortname": "MATH202", "fullname": "Calculus"}],
    "course_modules": {
        950: _cm(950, "label", 1001, 202, "Orientation"),
        951: _cm(951, "forum", 1002, 202, "Discussion Forum"),
    },
    "completion": {
        202: [{"cmid": 950, "modname": "label", "state": 0, "tracking": 1}]
    },
    "comments": {},
    "ratings": {},
    "notes": {"sitenotes": [], "coursenotes": [], "personalnotes": []},
    "forums": [
        # A forum that is NOT rated: Moodle reports a scale of 0 for it.
        {"id": 1002, "cmid": 951, "course": 202, "name": "Discussion Forum",
         "scale": 0, "assessed": 0, "type": "general"},
    ],
    "discussions": {},
    "posts": {},
    "post_details": {},
}

DATASETS = {"school": SCHOOL, "college": COLLEGE}


# ---------------------------------------------------------------------------
# the fake Moodle
# ---------------------------------------------------------------------------


class FakeMoodle:
    """A canned Moodle.

    Answers the wsfunctions the annotation services call and records every
    call, so a test can assert both the returned data and the call that
    produced it. Unknown wsfunctions answer with an empty dict rather than
    blowing up — a caller asking for something the fixture does not model
    should see "no data", not a crash.
    """

    def __init__(self, instance="school"):
        self.name = instance
        self.base_url = "https://moodle.test"
        self.userid = USER_ID
        self.token = SECRET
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
        # wsfunction -> a refusal for ONE argument only
        self.fail_when: dict[str, object] = {}

    # -- helpers ---------------------------------------------------------

    def called(self, fn):
        """Every call to one wsfunction, as a list of parameter dicts."""
        return [params for name, params in self.calls if name == fn]

    def names(self):
        """Every wsfunction that was called, in order."""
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

    def _ws_core_completion_update_activity_completion_status_manually(self, p):
        # A real Moodle records the change, so the fake does too — the
        # read-back after the write has to see it.
        cmid = int(p.get("cmid") or 0)
        for course, rows in self.data["completion"].items():
            for row in rows:
                if row.get("cmid") == cmid:
                    row["state"] = 1 if p.get("completed") else 0
        return {"status": True, "warnings": []}

    def _ws_core_completion_get_activities_completion_status(self, p):
        cid = int(p.get("courseid") or 0)
        return {
            "statuses": copy.deepcopy(self.data["completion"].get(cid, [])),
            "activities": {},
        }

    def _ws_core_comment_add_comments(self, p):
        comments = p.get("comments") or []
        return [
            {
                "id": 500 + index,
                "author_id": USER_ID,
                "text": comment.get("content", ""),
                "created": 1750000000,
            }
            for index, comment in enumerate(comments)
        ]

    def _ws_core_comment_get_comments(self, p):
        itemid = int(p.get("itemid") or 0)
        rows = self.data["comments"].get(itemid)
        if rows is None:
            raise MoodleError("invalidcommentparam", "Invalid comment parameters")
        return {"comments": copy.deepcopy(rows), "count": len(rows), "canpost": True,
                "warnings": []}

    def _ws_core_rating_add_rating(self, p):
        return {"success": True, "count": 1, "itemid": int(p.get("itemid") or 0),
                "aggregate": 4, "warnings": []}

    def _ws_core_rating_get_item_ratings(self, p):
        itemid = int(p.get("itemid") or 0)
        rows = self.data["ratings"].get(itemid)
        if rows is None:
            raise MoodleError("noviewrate", "You do not have the capability to view item ratings")
        return {"ratings": copy.deepcopy(rows), "warnings": []}

    def _ws_core_notes_create_notes(self, p):
        notes = p.get("notes") or []
        return [
            {"noteid": 700 + index, "errormessage": ""}
            for index, _note in enumerate(notes)
        ]

    def _ws_core_notes_get_course_notes(self, p):
        cid = int(p.get("courseid") or 0)
        data = dict(self.data["notes"])
        data["warnings"] = []
        return data

    def _ws_mod_forum_get_forums_by_courses(self, p):
        # Moodle answers a BARE LIST here, not {"forums": [...]}.
        return copy.deepcopy(self.data["forums"])

    def _ws_mod_forum_get_forum_discussions(self, p):
        fid = int(p.get("forumid") or 0)
        return {"discussions": copy.deepcopy(self.data["discussions"].get(fid, []))}

    def _ws_mod_forum_get_discussion_posts(self, p):
        did = int(p.get("discussionid") or 0)
        return {"posts": copy.deepcopy(self.data["posts"].get(did, []))}

    def _ws_mod_forum_get_discussion_post(self, p):
        pid = int(p.get("postid") or 0)
        post = self.data["post_details"].get(pid)
        if post is None:
            raise MoodleError("invalidpostid", "Invalid post ID - {$a}")
        return {"post": copy.deepcopy(post), "warnings": []}

    def _ws_mod_forum_toggle_favourite_state(self, p):
        return {"id": int(p.get("discussionid") or 0), "favourited": bool(p.get("targetstate"))}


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
        if key not in DATASETS:
            # Mirrors lectern.instances.get_instance: an unconfigured
            # instance is an error, not a new client.
            raise ValueError(f"Unknown or unconfigured instance '{name}'.")
        client = made.setdefault(key, FakeMoodle(key))
        client.requested_instances.append(name)
        return client

    def _resolve_activity_module(client, cmid):
        cm = client.data["course_modules"].get(int(cmid))
        if cm is None:
            raise ValueError(f"Activity {cmid} not found")
        return dict(cm)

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
            return matches[0]["id"]
        raise ValueError(f"No enrolled course matches {ref!r}.")

    monkeypatch.setattr(ann, "get_instance", _get_instance)
    monkeypatch.setattr(ann, "resolve_activity_module", _resolve_activity_module)
    monkeypatch.setattr(ann, "resolve_course", _resolve_course)
    # `resolve_activity_module` and `resolve_course` live in moodle_service
    # and are reached from there too — patch that namespace as well so a
    # fallback can never reach the network.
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
    fn = getattr(ann, name, None)
    assert fn is not None, f"{name} is missing from lectern.modules.annotations"
    return fn


# ---------------------------------------------------------------------------
# mark_complete
# ---------------------------------------------------------------------------


def test_mark_complete_writes_and_reports_the_new_state(use):
    made = use()
    client = made["school"]
    r = _fn("mark_complete")(902)
    assert r.get("status") == "ok", r
    assert r["cmid"] == 902
    assert r["completed"] is True
    assert isinstance(r["notes"], list)

    calls = client.called("core_completion_update_activity_completion_status_manually")
    assert len(calls) == 1
    assert calls[0]["cmid"] == 902
    assert calls[0]["completed"] is True


def test_mark_complete_clears_the_mark_when_completed_is_false(use):
    made = use()
    client = made["school"]
    r = _fn("mark_complete")(902, completed=False)
    assert r.get("status") == "ok", r
    assert r["completed"] is False
    calls = client.called("core_completion_update_activity_completion_status_manually")
    assert calls[0]["completed"] is False


def test_mark_complete_refusal_is_reported_as_an_error(use):
    made = use()
    client = made["school"]
    client.fail_codes["core_completion_update_activity_completion_status_manually"] = (
        "cannotmanualctrack", "Activity does not provide manual completion tracking")
    r = _fn("mark_complete")(900)
    assert r.get("status") == "error", r
    assert "cannotmanualctrack" in r["reason"]
    assert r["cmid"] == 900


def test_mark_complete_refuses_a_bad_cmid_without_asking_moodle(use):
    made = use()
    client = made["school"]
    r = _fn("mark_complete")(0)
    assert r.get("status") == "error", r
    assert client.calls == [], client.calls


def test_mark_complete_survives_a_missing_read_back(use):
    """Moodle accepting the write is not proof: the state is read back."""
    made = use()
    client = made["school"]
    client.fail_functions.add("core_completion_get_activities_completion_status")
    r = _fn("mark_complete")(902)
    assert r.get("status") == "ok", r
    assert r["completed"] is True
    assert any("completion state" in note for note in r["notes"]), r["notes"]


# ---------------------------------------------------------------------------
# add_comment
# ---------------------------------------------------------------------------


def test_add_comment_sends_the_documented_parameter_shape(use):
    made = use()
    client = made["school"]
    r = _fn("add_comment")(903, "my answer")
    assert r.get("status") == "ok", r
    assert r["cmid"] == 903
    assert r["comment_id"] == 500

    calls = client.called("core_comment_add_comments")
    assert len(calls) == 1
    comments = calls[0]["comments"]
    assert isinstance(comments, list) and len(comments) == 1
    comment = comments[0]
    # contextlevel + instanceid, NOT contextid.
    assert comment["contextlevel"] == "module"
    assert comment["instanceid"] == 903
    assert "contextid" not in comment
    assert comment["component"] == "mod_data"
    assert comment["itemid"] == 701
    assert comment["area"] == "database_entry"
    assert comment["content"] == "my answer"


def test_add_comment_escapes_the_text(use):
    made = use()
    client = made["school"]
    _fn("add_comment")(903, "<script>alert(1)</script>")
    comment = client.called("core_comment_add_comments")[0]["comments"][0]
    assert "<script>" not in comment["content"]
    assert "&lt;script&gt;" in comment["content"]


def test_add_comment_refuses_an_empty_text_without_asking_moodle(use):
    made = use()
    client = made["school"]
    r = _fn("add_comment")(903, "   ")
    assert r.get("status") == "error", r
    assert client.calls == [], client.calls


def test_add_comment_refuses_a_module_type_with_no_comment_area(use):
    """A page has no comment area on Moodle 4.5 — no call is worth making."""
    made = use()
    client = made["school"]
    r = _fn("add_comment")(902, "hello")
    assert r.get("status") == "error", r
    assert "comment area" in r["reason"]
    assert client.called("core_comment_add_comments") == []


def test_add_comment_refusal_is_reported_as_an_error(use):
    made = use()
    client = made["school"]
    client.fail_codes["core_comment_add_comments"] = (
        "invalidcommentparam", "Invalid comment parameters")
    r = _fn("add_comment")(903, "hello")
    assert r.get("status") == "error", r
    assert "invalidcommentparam" in r["reason"]
    assert r["cmid"] == 903


def test_add_comment_survives_a_malformed_answer(use):
    made = use()
    client = made["school"]
    client.overrides["core_comment_add_comments"] = {"not": "a list"}
    r = _fn("add_comment")(903, "hello")
    assert r.get("status") == "ok", r
    assert r["comment_id"] is None
    assert r["notes"], r


# ---------------------------------------------------------------------------
# add_rating
# ---------------------------------------------------------------------------


def test_add_rating_sends_a_real_scale_id_and_a_post_id(use):
    made = use()
    client = made["school"]
    r = _fn("add_rating")(901, 4)
    assert r.get("status") == "ok", r
    assert r["cmid"] == 901
    assert r["rating"] == 4

    calls = client.called("core_rating_add_rating")
    assert len(calls) == 1
    params = calls[0]
    assert params["contextlevel"] == "module"
    assert params["instanceid"] == 901          # the CMID, not the forum id
    assert params["component"] == "mod_forum"
    assert params["ratingarea"] == "post"       # never "rating"
    assert params["itemid"] == 9001             # a post id
    assert params["scaleid"] == 100             # a REAL scale id, never 0
    assert params["rating"] == 4
    assert params["rateduserid"] == 42


def test_add_rating_uses_the_discussion_id_space_not_the_first_post_id(use):
    """`discussion` is the id every forum call wants; `id` is the first post."""
    made = use()
    client = made["school"]
    _fn("add_rating")(901, 4)
    # the posts were fetched with the `discussion` id, not the `id`.
    assert client.called("mod_forum_get_discussion_posts")[0]["discussionid"] == 6001


def test_add_rating_refuses_a_rating_outside_the_scale_without_asking_moodle(use):
    made = use()
    client = made["school"]
    for bad in (0, -1, 11):
        r = _fn("add_rating")(901, bad)
        assert r.get("status") == "error", r
    assert client.calls == [], client.calls


def test_add_rating_refuses_an_activity_moodle_cannot_rate(use):
    made = use()
    client = made["school"]
    r = _fn("add_rating")(902, 3)
    assert r.get("status") == "error", r
    assert "cannot rate" in r["reason"]
    assert client.called("core_rating_add_rating") == []


def test_add_rating_refuses_a_forum_without_a_scale(use):
    """scaleid=0 makes Moodle crash, so it is never sent."""
    made = use()
    client = made["college"]
    r = _fn("add_rating")(951, 3, instance="college")
    assert r.get("status") == "error", r
    assert "scale" in r["reason"].lower()
    assert client.called("core_rating_add_rating") == []


def test_add_rating_refusal_is_reported_as_an_error(use):
    made = use()
    client = made["school"]
    client.fail_codes["core_rating_add_rating"] = (
        "ratepermissiondenied", "You do not have permission to rate this item")
    r = _fn("add_rating")(901, 3)
    assert r.get("status") == "error", r
    assert "ratepermissiondenied" in r["reason"]


# ---------------------------------------------------------------------------
# create_note
# ---------------------------------------------------------------------------


def test_create_note_marks_the_note_personal_by_default(use):
    made = use()
    client = made["school"]
    r = _fn("create_note")(101, "remember this")
    assert r.get("status") == "ok", r
    assert r["course_id"] == 101
    assert r["note_id"] == 700

    notes = client.called("core_notes_create_notes")[0]["notes"]
    assert len(notes) == 1
    assert notes[0]["publishstate"] == "personal"
    assert notes[0]["courseid"] == 101
    assert notes[0]["text"] == "remember this"
    assert notes[0]["userid"] == USER_ID


def test_create_note_publishes_when_asked(use):
    made = use()
    client = made["school"]
    r = _fn("create_note")(101, "remember this", published=True)
    assert r.get("status") == "ok", r
    notes = client.called("core_notes_create_notes")[0]["notes"]
    assert notes[0]["publishstate"] == "course"


def test_create_note_reports_the_page_label_it_could_not_send(use):
    made = use()
    client = made["school"]
    r = _fn("create_note")(101, "remember this", page="Week 3")
    assert r.get("status") == "ok", r
    assert any("Week 3" in note for note in r["notes"]), r["notes"]
    # the label is not a Moodle parameter, so it is not sent.
    notes = client.called("core_notes_create_notes")[0]["notes"]
    assert "page" not in notes[0]


def test_create_note_refuses_an_empty_text_without_asking_moodle(use):
    made = use()
    client = made["school"]
    r = _fn("create_note")(101, "")
    assert r.get("status") == "error", r
    assert client.calls == [], client.calls


def test_create_note_refusal_is_reported_as_an_error(use):
    made = use()
    client = made["school"]
    client.fail_codes["core_notes_create_notes"] = (
        "nopermissions", "Sorry, but you do not currently have permissions to do that (Manage notes).")
    r = _fn("create_note")(101, "remember this")
    assert r.get("status") == "error", r
    assert "nopermissions" in r["reason"]


def test_create_note_reports_a_per_note_failure_as_an_error(use):
    """Moodle answers a per-note `errormessage` rather than an exception."""
    made = use()
    client = made["school"]
    client.overrides["core_notes_create_notes"] = [
        {"noteid": -1, "errormessage": "You are trying to use an invalid course ID"}
    ]
    r = _fn("create_note")(101, "remember this")
    assert r.get("status") == "error", r
    assert "invalid course ID" in r["reason"]


# ---------------------------------------------------------------------------
# toggle_forum_favourite
# ---------------------------------------------------------------------------


def test_toggle_forum_favourite_resolves_the_post_to_its_discussion(use):
    made = use()
    client = made["school"]
    r = _fn("toggle_forum_favourite")(9001)
    assert r.get("status") == "ok", r
    assert r["post_id"] == 9001
    assert r["favourite"] is True

    calls = client.called("mod_forum_toggle_favourite_state")
    assert len(calls) == 1
    assert calls[0]["discussionid"] == 6001
    assert calls[0]["targetstate"] is True
    # the post was resolved first
    assert client.called("mod_forum_get_discussion_post")[0]["postid"] == 9001


def test_toggle_forum_favourite_can_unfavourite(use):
    made = use()
    client = made["school"]
    r = _fn("toggle_forum_favourite")(9001, favourite=False)
    assert r.get("status") == "ok", r
    assert r["favourite"] is False
    assert client.called("mod_forum_toggle_favourite_state")[0]["targetstate"] is False


def test_toggle_forum_favourite_refusal_is_reported_as_an_error(use):
    made = use()
    client = made["school"]
    client.fail_codes["mod_forum_get_discussion_post"] = (
        "invalidpostid", "Invalid post ID - {$a}")
    r = _fn("toggle_forum_favourite")(4242)
    assert r.get("status") == "error", r
    assert "invalidpostid" in r["reason"]
    assert client.called("mod_forum_toggle_favourite_state") == []


# ---------------------------------------------------------------------------
# annotation_overview — the READ
# ---------------------------------------------------------------------------


def test_annotation_overview_reports_what_the_student_has_done(use):
    made = use()
    client = made["school"]
    r = _fn("annotation_overview")(901)
    assert r.get("status") == "ok", r
    for key in ("cmid", "completed", "comment", "rating", "has_note", "notes"):
        assert key in r, r
    assert r["cmid"] == 901
    assert r["completed"] is False
    assert r["rating"] == 4
    assert r["has_note"] is True
    assert isinstance(r["notes"], list)


def test_annotation_overview_never_calls_a_write_function(use):
    made = use()
    client = made["school"]
    _fn("annotation_overview")(901)
    for name in client.names():
        assert name not in WRITE_CALLS, name


def test_annotation_overview_survives_a_refusal_in_one_part(use):
    """One unreadable part never empties the others."""
    made = use()
    client = made["school"]
    client.fail_codes["core_rating_get_item_ratings"] = (
        "noviewrate", "You do not have the capability to view item ratings")
    r = _fn("annotation_overview")(901)
    assert r.get("status") == "ok", r
    assert r["rating"] is None
    assert r["completed"] is False
    assert any("noviewrate" in note for note in r["notes"]), r["notes"]


def test_annotation_overview_reports_an_unknown_activity_as_an_error(use):
    made = use()
    client = made["school"]
    r = _fn("annotation_overview")(9999)
    assert r.get("status") == "error", r
    assert "not found" in r["reason"]


# ---------------------------------------------------------------------------
# cross-cutting
# ---------------------------------------------------------------------------


def test_each_instance_is_served_its_own_data(use):
    made = use()
    _fn("mark_complete")(902, instance="school")
    _fn("mark_complete")(950, instance="college")
    assert made["school"].called(
        "core_completion_update_activity_completion_status_manually")[0]["cmid"] == 902
    assert made["college"].called(
        "core_completion_update_activity_completion_status_manually")[0]["cmid"] == 950
    assert made["college"].requested_instances == ["college"]


def test_an_unknown_instance_is_reported_not_raised(use):
    use()
    r = _fn("mark_complete")(902, instance="nowhere")
    assert r.get("status") == "error", r
    assert r["reason"]


def test_no_credential_ever_appears_in_a_result(use):
    made = use()
    client = made["school"]
    results = [
        _fn("mark_complete")(902),
        _fn("add_comment")(903, "hi"),
        _fn("add_rating")(901, 3),
        _fn("create_note")(101, "note"),
        _fn("toggle_forum_favourite")(9001),
        _fn("annotation_overview")(901),
    ]
    for result in results:
        assert SECRET not in json.dumps(result, default=str)


def test_every_public_function_takes_an_instance():
    for name in ("mark_complete", "add_comment", "add_rating", "create_note",
                 "toggle_forum_favourite", "annotation_overview"):
        params = inspect.signature(getattr(ann, name)).parameters
        assert "instance" in params, name
        assert params["instance"].default == DEFAULT_INSTANCE, name


def test_every_public_function_documents_its_return_shape():
    for name in ("mark_complete", "add_comment", "add_rating", "create_note",
                 "toggle_forum_favourite", "annotation_overview"):
        doc = inspect.getdoc(getattr(ann, name)) or ""
        assert "RETURN SHAPE" in doc, name


def test_the_module_does_not_import_the_web_package():
    """`lectern.modules` must not import `..web` (or `..server`) — the web
    package imports the services, so the other way round is an import cycle."""
    source = inspect.getsource(ann)
    assert "from ..web" not in source
    assert "from ..server" not in source
    assert "import web" not in source


def test_the_module_never_prints():
    """No `print()` — the module logs, and logs no credential."""
    source = inspect.getsource(ann)
    assert "print(" not in source
