"""Tests for the read-only `social` services:

  * course_comments(cmid)     -> {"comments": [...]}
  * activity_ratings(cmid)    -> {"ratings": [...]}
  * course_notes(course_id)   -> {"notes": [...], "meta": {...}}
  * user_profile(userid)      -> {"profile": {...}}
  * find_users(query)         -> {"users": [...]}
  * chat_sessions(course_id)  -> {"chats": [...]}
  * social_overview(course_id)-> {"activities": [...]}

These tests pin the CONTRACT (the shape of the returned dicts, how the
Moodle-specific field names are mapped, and the fail-soft behaviour) rather
than the internals, so they stay valid however the implementation resolves
each Moodle call.

Everything here is hermetic: a fake Moodle client answers the wsfunctions and
records every call. No network, no token, no .env. The patching pattern
mirrors tests/test_dashboard_reads.py:

    monkeypatch.setattr(soc, "get_instance", lambda name: client)
    monkeypatch.setattr(soc, "resolve_course", ...)
    monkeypatch.setattr(soc, "course_sections", ...)

The module is loaded straight from its file so that this test file does not
depend on `lectern.modules.__init__` — that imports every sibling family, and
the siblings are landing in parallel.
"""
from __future__ import annotations

import copy
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from lectern.moodle_client import MoodleError

USER_ID = 7

_SRC = Path(__file__).resolve().parents[1] / "src"
_MODULE_PATH = _SRC / "lectern" / "modules" / "social.py"


def _load_social():
    """Load `lectern.modules.social` without importing its sibling families.

    A stand-in for the package carries the right `__path__`, so the module's
    relative imports (`..moodle_service`, `..instances`, `..util`) still
    resolve while `lectern/modules/__init__.py` — which imports every sibling
    — is never executed.
    """
    import lectern

    package = sys.modules.get("lectern.modules")
    if package is None:
        package = types.ModuleType("lectern.modules")
        package.__path__ = [str(_MODULE_PATH.parent)]  # type: ignore[attr-defined]
        package.__package__ = "lectern.modules"
        sys.modules["lectern.modules"] = package
        lectern.modules = package  # type: ignore[attr-defined]

    spec = importlib.util.spec_from_file_location("lectern.modules.social", _MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["lectern.modules.social"] = module
    spec.loader.exec_module(module)
    return module


soc = _load_social()


# ---------------------------------------------------------------------------
# fixture data — two consistent Moodles, one per instance
# ---------------------------------------------------------------------------


def _module(cmid, name, modname, instance, course, uservisible=True):
    return {
        "id": cmid, "name": name, "modname": modname, "instance": instance,
        "course": course, "visible": 1, "uservisible": uservisible,
        "contextid": 500000 + cmid,
    }


def _comment(comment_id, author, author_id, text, created, reply_to=None):
    """One row of `core_comment_get_comments`.

    Moodle names the author of a comment `author` and its id `author_id`;
    `reply_to` is 0 (not None) for a top-level comment.
    """
    return {
        "id": comment_id, "author": author, "author_id": author_id,
        "text": text, "created": created, "reply_to": reply_to,
        "component": "mod_assign", "itemid": 700, "contextid": 500900,
        "canpost": True,
    }


def _rating(rating_id, userid, fullname, value):
    """One row of `core_rating_get_item_ratings`.

    Moodle returns the rating as the LABEL of the scale item, not as a
    number — "3" on the default scale, "Good" on a named one.
    """
    return {
        "id": rating_id, "userid": userid, "userfullname": fullname,
        "rating": value, "timemodified": 1750000000 + rating_id,
        "userpictureurl": "",
    }


def _chat_message(message_id, userid, fullname, text, timestamp):
    return {
        "id": message_id, "chatid": 300, "fromuserid": userid,
        "fromuser": fullname, "text": text, "timestamp": timestamp,
        "message_type": "message", "system": False,
    }


SCHOOL = {
    "courses": [{"id": 101, "shortname": "CS101", "fullname": "Intro to CS"}],
    "sections": {
        101: [{
            "id": 1, "name": "Section 1",
            "modules": [
                _module(900, "Essay 1", "assign", 501, 101),
                _module(901, "Week 1 forum", "forum", 801, 101),
                _module(902, "Syllabus", "page", 601, 101),
            ],
        }],
    },
    # `core_course_get_course_module` is the authoritative cmid -> activity
    # mapping that `resolve_activity_module` uses.
    "course_modules": {
        900: {"id": 900, "course": 101, "modname": "assign", "instance": 501,
              "name": "Essay 1", "visible": 1},
        901: {"id": 901, "course": 101, "modname": "forum", "instance": 801,
              "name": "Week 1 forum", "visible": 1},
        902: {"id": 902, "course": 101, "modname": "page", "instance": 601,
              "name": "Syllabus", "visible": 1},
    },
    # The assignment's comments live on the student's own submission.
    "submissions": {501: {"submission": {"id": 700, "assignment": 501,
                                         "userid": USER_ID, "status": "submitted"}}},
    "comments": {
        700: [
            _comment(1, "Sam Rivera", 42, "<p>Nice start</p>", 1750000000),
            _comment(2, "Test Student", USER_ID, "<p>Thanks!</p>", 1750000100, 1),
        ],
    },
    # `mod_forum_get_forums_by_courses` answers a BARE LIST and carries the
    # rating scale id under `scale`.
    "forums": [
        {"id": 801, "coursemodule": 901, "cmid": 901, "course": 101,
         "name": "Week 1 forum", "scale": 100, "assessed": 1, "type": "general"},
    ],
    "discussions": {801: [{"id": 6001, "forumid": 801, "name": "Q1",
                           "subject": "Question one", "numreplies": 1}]},
    "posts": {6001: [{"id": 9001, "discussionid": 6001, "subject": "Question one",
                      "author": {"fullname": "Test Student"}, "message": "<p>Hi</p>"}]},
    "ratings": {
        9001: [_rating(1, 5, "A Student", "4"), _rating(2, USER_ID, "Test Student", "2")],
    },
    "notes": {
        "sitenotes": [],
        "coursenotes": [{"id": 11, "userid": 42, "publishstate": "course",
                         "courseid": 101, "text": "<p>Office hours</p>",
                         "format": 1, "created": 1750000000,
                         "lastmodified": 1750000000, "usermodified": 42}],
        "personalnotes": [{"id": 12, "userid": USER_ID, "publishstate": "personal",
                           "courseid": 101, "text": "remember to ask",
                           "format": 1, "created": 1750000200,
                           "lastmodified": 1750000200, "usermodified": USER_ID}],
    },
    "note_caps": {"canmanagesystemnotes": False, "canmanagecoursenotes": False},
    "profiles": {
        42: {"id": 42, "fullname": "Sam Rivera", "email": "sam@example.edu",
             "description": "<p>Lecturer</p>", "city": "Springfield",
             "country": "GB", "department": "SciInCtx",
             "institution": "Example University",
             "roles": [{"id": 1, "name": "Teacher"}]},
        43: {"id": 43, "fullname": "No Email Person"},
    },
    # `core_enrol_search_users` answers a BARE LIST and carries no email and
    # no roles.
    "enrol_users": {
        101: [{"id": 42, "fullname": "Sam Rivera",
               "profileimageurlsmall": "", "profileimageurl": ""},
              {"id": USER_ID, "fullname": "Test Student",
               "profileimageurlsmall": "", "profileimageurl": ""}],
    },
    "users_by_field": [],
    # `core_user_get_users_by_field(field="id", ...)` is the only source of
    # `user.address` — and on this Moodle that field holds a student/office
    # number, NOT an e-mail address. The service must not publish it as one.
    "users_by_id": [
        {"id": 42, "fullname": "Sam Rivera", "address": "ROOM 101"},
        {"id": USER_ID, "fullname": "Test Student", "address": "OFFICE UNKNOWN"},
    ],
    "chats": {
        "chats": [{"id": 300, "coursemodule": 903, "instance": 300,
                    "course": 101, "name": "Course chat", "type": "general"}],
        "sessions": {300: [{"sessionstart": 1000, "sessionend": 1100,
                            "sessionusers": [{"userid": USER_ID, "messagecount": 2}],
                            "iscomplete": True}]},
        "messages": {300: [_chat_message(1, USER_ID, "Test Student", "<p>hi</p>", 1005)]},
    },
}

COLLEGE = {
    "courses": [{"id": 202, "shortname": "MATH202", "fullname": "Calculus"}],
    "sections": {
        202: [{
            "id": 5, "name": "Section 1",
            "modules": [
                _module(950, "Problem set", "assign", 601, 202),
                _module(951, "Chat", "chat", 301, 202),
            ],
        }],
    },
    "course_modules": {
        950: {"id": 950, "course": 202, "modname": "assign", "instance": 601,
              "name": "Problem set", "visible": 1},
        951: {"id": 951, "course": 202, "modname": "chat", "instance": 301,
              "name": "Chat", "visible": 1},
    },
    "submissions": {601: {"submission": {"id": 800, "assignment": 601,
                                         "userid": USER_ID, "status": "submitted"}}},
    "comments": {800: [_comment(3, "Dr Lee", 99, "<p>See me</p>", 1750000000)]},
    "forums": [],
    "discussions": {},
    "posts": {},
    "ratings": {},
    "notes": {
        "sitenotes": [],
        "coursenotes": [],
        "personalnotes": [{"id": 21, "userid": USER_ID, "publishstate": "personal",
                           "courseid": 202, "text": "study harder",
                           "format": 1, "created": 1750000300,
                           "lastmodified": 1750000300, "usermodified": USER_ID}],
    },
    "note_caps": {"canmanagesystemnotes": False, "canmanagecoursenotes": False},
    "profiles": {99: {"id": 99, "fullname": "Dr Lee", "email": None}},
    "enrol_users": {
        202: [{"id": 99, "fullname": "Dr Lee",
               "profileimageurlsmall": "", "profileimageurl": ""}],
    },
    "users_by_field": [],
    "users_by_id": [
        {"id": 99, "fullname": "Dr Lee", "address": "LAB 2002"},
    ],
    "chats": {"chats": [], "sessions": {}, "messages": {}},
}

DATASETS = {"school": SCHOOL, "college": COLLEGE}

# The functions this module must never call: they all write.
FORBIDDEN_CALLS = {
    "core_comment_add_comments",
    "core_rating_add_rating",
    "core_notes_create_notes",
    "core_notes_delete_notes",
    "core_message_send_instant_messages",
    "core_message_create_contact_request",
    "mod_chat_send_chat_message",
    "mod_chat_login_user",
}


# ---------------------------------------------------------------------------
# the fake Moodle
# ---------------------------------------------------------------------------


class FakeMoodle:
    """A canned Moodle.

    Answers the wsfunctions the social services read and records every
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
        # wsfunction -> a refusal for ONE argument only
        self.fail_when: dict[str, object] = {}

    # -- helpers ---------------------------------------------------------
    def course_names(self):
        return {int(c["id"]): c.get("fullname") or c.get("shortname")
                for c in self.data["courses"]}

    def sections_for(self, course_id):
        cid = int(course_id)
        if self.fail_all or "core_course_get_contents" in self.fail_functions:
            raise MoodleError("boom", "boom: fake moodle failure")
        return list(self.data["sections"].get(cid, []))

    def called(self, fn):
        return [params for name, params in self.calls if name == fn]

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

    def _ws_core_course_get_contents(self, p):
        return self.sections_for(p.get("courseid") or 0)

    def _ws_core_course_get_course_module(self, p):
        cmid = int(p.get("cmid") or 0)
        cm = self.data["course_modules"].get(cmid)
        if cm is None:
            raise MoodleError("invalidrecord",
                              "Can't find data record in database table course_modules.")
        return {"cm": dict(cm)}

    def _ws_mod_assign_get_submission_status(self, p):
        assignid = int(p.get("assignid") or 0)
        if assignid not in self.data["submissions"]:
            raise MoodleError("invalidrecord",
                              "Can't find data record in database table assign.")
        return dict(self.data["submissions"][assignid])

    def _ws_core_comment_get_comments(self, p):
        itemid = int(p.get("itemid") or 0)
        rows = self.data["comments"].get(itemid)
        if rows is None:
            raise MoodleError("invalidcommentparam", "Invalid comment parameters")
        return {"comments": list(rows), "count": len(rows), "canpost": True,
                "warnings": []}

    def _ws_mod_forum_get_forums_by_courses(self, p):
        # Moodle answers a BARE LIST here, not {"forums": [...]}.
        return list(self.data["forums"])

    def _ws_mod_forum_get_forum_discussions(self, p):
        forumid = int(p.get("forumid") or 0)
        return {"discussions": list(self.data["discussions"].get(forumid, []))}

    def _ws_mod_forum_get_discussion_posts(self, p):
        discussionid = int(p.get("discussionid") or 0)
        return {"posts": list(self.data["posts"].get(discussionid, []))}

    def _ws_core_rating_get_item_ratings(self, p):
        itemid = int(p.get("itemid") or 0)
        rows = self.data["ratings"].get(itemid)
        if rows is None:
            raise MoodleError("invalidrecord",
                              "Can't find data record in database table forum_posts.")
        return {"ratings": list(rows), "warnings": []}

    def _ws_core_notes_get_course_notes(self, p):
        data = dict(self.data["note_caps"])
        data.update({
            "sitenotes": list(self.data["notes"]["sitenotes"]),
            "coursenotes": list(self.data["notes"]["coursenotes"]),
            "personalnotes": list(self.data["notes"]["personalnotes"]),
            "warnings": [],
        })
        return data

    def _ws_core_user_view_user_profile(self, p):
        userid = int(p.get("userid") or 0)
        profile = self.data["profiles"].get(userid)
        if profile is None:
            raise MoodleError("cannotviewprofile",
                              "You cannot view the profile of this user")
        return {"profile": dict(profile), "warnings": []}

    def _ws_core_enrol_search_users(self, p):
        courseid = int(p.get("courseid") or 0)
        return list(self.data["enrol_users"].get(courseid, []))

    def _ws_core_user_get_users_by_field(self, p):
        field = p.get("field")
        if field == "id":
            wanted = {int(v) for v in (p.get("values") or [])}
            return [dict(r) for r in self.data["users_by_id"]
                    if int(r.get("id", 0)) in wanted]
        return list(self.data["users_by_field"])

    def _ws_mod_chat_get_chats_by_courses(self, p):
        return {"chats": list(self.data["chats"]["chats"]), "warnings": []}

    def _ws_mod_chat_get_sessions(self, p):
        chatid = int(p.get("chatid") or 0)
        return {"sessions": list(self.data["chats"]["sessions"].get(chatid, [])),
                "warnings": []}

    def _ws_mod_chat_get_session_messages(self, p):
        chatid = int(p.get("chatid") or 0)
        return {"messages": list(self.data["chats"]["messages"].get(chatid, [])),
                "warnings": []}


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

    def _enrolled_courses(instance):
        client = made.get(instance.lower())
        return list(client.data["courses"]) if client else []

    monkeypatch.setattr(soc, "get_instance", _get_instance)
    monkeypatch.setattr(soc, "resolve_course", _resolve_course)
    monkeypatch.setattr(soc, "course_sections", _course_sections)
    monkeypatch.setattr(soc, "enrolled_courses", _enrolled_courses)
    # `resolve_activity_module` lives in moodle_service and falls back to
    # `course_sections` there; patch that too so a fallback can never reach
    # the network.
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
    fn = getattr(soc, name, None)
    assert fn is not None, f"{name} is missing from lectern.modules.social"
    return fn


# ---------------------------------------------------------------------------
# course_comments
# ---------------------------------------------------------------------------


def test_course_comments_lists_the_comments(use):
    use()
    r = _fn("course_comments")(900)
    assert r.get("status") == "ok", r
    assert r["cmid"] == 900
    assert len(r["comments"]) == 2
    first = r["comments"][0]
    for key in ("id", "author", "author_id", "text", "created", "reply_to"):
        assert key in first, first
    assert first["author"] == "Sam Rivera"
    assert first["author_id"] == 42
    assert first["text"] == "Nice start"
    assert first["reply_to"] is None
    assert r["comments"][1]["reply_to"] == 1


def test_course_comments_sends_the_moodle_parameter_shape(use):
    made = use()
    _fn("course_comments")(900)
    call = made["school"].called("core_comment_get_comments")
    assert len(call) == 1
    params = call[0]
    # Moodle 4.5 takes contextlevel + instanceid, NOT a contextid.
    assert params["contextlevel"] == "module"
    assert params["instanceid"] == 900
    assert params["component"] == "mod_assign"
    assert params["itemid"] == 700
    assert params["area"] == "assignment_comments"
    assert "contextid" not in params


def test_course_comments_refusal_is_reported_not_raised(use):
    made = use()
    made["school"].fail_codes["core_comment_get_comments"] = (
        "nopermissions", "Sorry, but you do not currently have permissions to do that")
    r = _fn("course_comments")(900)
    assert r["status"] == "error"
    assert "nopermissions" in r["reason"]
    assert r["comments"] == []
    assert r["notes"]


def test_course_comments_without_a_comment_area_is_empty_with_a_note(use):
    made = use()
    r = _fn("course_comments")(902)  # a page: Moodle has no comment area for it
    assert r["status"] == "ok"
    assert r["comments"] == []
    assert any("comment area" in note for note in r["notes"]), r["notes"]
    # and no call was wasted on it
    assert made["school"].called("core_comment_get_comments") == []


def test_course_comments_survives_a_malformed_payload(use):
    made = use()
    made["school"].overrides["core_comment_get_comments"] = {"comments": "nope"}
    r = _fn("course_comments")(900)
    assert r["status"] == "ok"
    assert r["comments"] == []
    assert any("unexpected" in note for note in r["notes"]), r["notes"]


def test_course_comments_reports_an_unknown_activity(use):
    use()
    r = _fn("course_comments")(999999)
    assert r["status"] == "error"
    assert r["cmid"] == 999999
    assert "999999" in r["reason"]


# ---------------------------------------------------------------------------
# activity_ratings
# ---------------------------------------------------------------------------


def test_activity_ratings_aggregates_the_ratings_of_a_forum_post(use):
    use()
    r = _fn("activity_ratings")(901)
    assert r.get("status") == "ok", r
    assert r["cmid"] == 901
    assert len(r["ratings"]) == 1
    entry = r["ratings"][0]
    for key in ("id", "item_name", "count", "sum", "average", "your_rating"):
        assert key in entry, entry
    assert entry["id"] == 9001
    assert entry["item_name"] == "Week 1 forum"
    assert entry["count"] == 2
    assert entry["sum"] == 6.0
    assert entry["average"] == 3.0
    assert entry["your_rating"] == "2"


def test_activity_ratings_sends_the_moodle_parameter_shape(use):
    made = use()
    _fn("activity_ratings")(901)
    call = made["school"].called("core_rating_get_item_ratings")
    assert len(call) == 1
    params = call[0]
    # All seven parameters are required by Moodle, and the area of a forum is
    # "post" — never "rating".
    assert params["contextlevel"] == "module"
    assert params["instanceid"] == 901
    assert params["component"] == "mod_forum"
    assert params["ratingarea"] == "post"
    assert params["itemid"] == 9001
    assert params["scaleid"] == 100
    assert params["sort"] == "timemodified"


def test_activity_ratings_refusal_is_reported_not_raised(use):
    made = use()
    made["school"].fail_codes["core_rating_get_item_ratings"] = (
        "noviewrate", "You do not have the capability to view item ratings")
    r = _fn("activity_ratings")(901)
    assert r["status"] == "error"
    assert "noviewrate" in r["reason"]
    assert r["ratings"] == []


def test_activity_ratings_on_an_unratable_activity_is_empty_with_a_note(use):
    use()
    r = _fn("activity_ratings")(902)  # a page cannot be rated
    assert r["status"] == "ok"
    assert r["ratings"] == []
    assert any("cannot rate" in note for note in r["notes"]), r["notes"]


def test_activity_ratings_average_is_none_when_the_labels_are_not_numbers(use):
    made = use()
    made["school"].data["ratings"][9001] = [
        _rating(1, 5, "A Student", "Good"), _rating(2, USER_ID, "Test Student", "Bad")
    ]
    r = _fn("activity_ratings")(901)
    entry = r["ratings"][0]
    assert entry["count"] == 2
    assert entry["sum"] is None
    assert entry["average"] is None
    assert entry["your_rating"] == "Bad"


def test_activity_ratings_stops_at_the_first_access_refusal(use):
    made = use()
    made["school"].fail_codes["mod_forum_get_discussion_posts"] = (
        "requireloginerror", "Course or activity not accessible.")
    r = _fn("activity_ratings")(901)
    assert r["status"] == "ok"
    assert r["ratings"] == []
    # one refused post call is enough to know the forum is not readable
    assert len(made["school"].called("mod_forum_get_discussion_posts")) == 1
    assert any("not readable" in note for note in r["notes"]), r["notes"]


def test_activity_ratings_caps_the_number_of_rated_items(use):
    made = use()
    posts = [{"id": 9000 + n, "discussionid": 6001, "subject": "s"}
             for n in range(40)]
    made["school"].data["posts"][6001] = posts
    made["school"].data["ratings"] = {
        p["id"]: [_rating(1, 5, "A Student", "4")] for p in posts
    }
    r = _fn("activity_ratings")(901)
    assert r["status"] == "ok"
    assert len(r["ratings"]) == 10
    assert any("only the first" in note.lower() for note in r["notes"]), r["notes"]


# ---------------------------------------------------------------------------
# course_notes
# ---------------------------------------------------------------------------


def test_course_notes_returns_the_collection_and_the_meta(use):
    use()
    r = _fn("course_notes")(101)
    assert r.get("status") == "ok", r
    assert r["course_id"] == 101
    assert len(r["notes"]) == 2
    first = r["notes"][0]
    for key in ("id", "scope", "userid", "publishstate", "courseid", "text",
                "format", "created", "lastmodified", "usermodified"):
        assert key in first, first
    by_scope = {n["scope"]: n for n in r["notes"]}
    assert set(by_scope) == {"course", "personal"}
    assert by_scope["course"]["text"] == "Office hours"
    assert by_scope["course"]["userid"] == 42
    assert by_scope["personal"]["userid"] == USER_ID
    assert r["meta"]["count"] == 2
    assert r["meta"]["by_scope"] == {"personal": 1, "course": 1, "site": 0}
    assert r["meta"]["can_manage_course_notes"] is False
    # the collection is "notes" — it is never used twice
    assert isinstance(r["notes"], list)


def test_course_notes_refusal_is_reported_not_raised(use):
    made = use()
    made["school"].fail_codes["core_notes_get_course_notes"] = (
        "nopermissions",
        "Sorry, but you do not currently have permissions to do that (View notes).")
    r = _fn("course_notes")(101)
    assert r["status"] == "error"
    assert "nopermissions" in r["reason"]
    assert "View notes" in r["reason"]


def test_course_notes_with_no_notes_is_an_empty_collection(use):
    made = use()
    made["school"].data["notes"] = {"sitenotes": [], "coursenotes": [],
                                       "personalnotes": []}
    r = _fn("course_notes")(101)
    assert r["status"] == "ok"
    assert r["notes"] == []
    assert r["meta"]["count"] == 0


# ---------------------------------------------------------------------------
# user_profile
# ---------------------------------------------------------------------------


def test_user_profile_maps_the_fields(use):
    use()
    r = _fn("user_profile")(42)
    assert r.get("status") == "ok", r
    assert r["userid"] == 42
    profile = r["profile"]
    for key in ("fullname", "email", "description", "city", "country",
                "department", "institution", "roles"):
        assert key in profile, profile
    assert profile["fullname"] == "Sam Rivera"
    assert profile["email"] == "sam@example.edu"
    assert profile["roles"] == ["Teacher"]


def test_user_profile_does_not_invent_an_email(use):
    use()
    r = _fn("user_profile")(43)
    assert r["status"] == "ok"
    # Moodle did not return an address: null, not an empty string.
    assert r["profile"]["email"] is None
    assert r["profile"]["fullname"] == "No Email Person"


def test_user_profile_refusal_is_reported_not_raised(use):
    made = use()
    made["school"].fail_codes["core_user_view_user_profile"] = (
        "cannotviewprofile", "You cannot view the profile of this user")
    r = _fn("user_profile")(42)
    assert r["status"] == "error"
    assert "cannotviewprofile" in r["reason"]


# ---------------------------------------------------------------------------
# find_users
# ---------------------------------------------------------------------------


def test_find_users_merges_the_results_of_every_course(use):
    use()
    r = _fn("find_users")("a")
    assert r.get("status") == "ok", r
    assert r["query"] == "a"
    assert [u["id"] for u in r["users"]] == [42, USER_ID]
    for user in r["users"]:
        for key in ("id", "fullname", "email", "roles"):
            assert key in user, user


def test_find_users_never_invents_an_email_or_a_role(use):
    use()
    r = _fn("find_users")("a")
    for user in r["users"]:
        # `user.address` on these instances is a student/office number, so it
        # is never reported as an e-mail address.
        assert user["email"] is None
        assert user["roles"] == []


def test_find_users_refusal_is_reported_not_worked_around(use):
    made = use()
    made["school"].fail_codes["core_enrol_search_users"] = (
        "nopermissions", "Sorry, but you do not currently have permissions to do that")
    r = _fn("find_users")("a")
    assert r["status"] == "error"
    assert "nopermissions" in r["reason"]
    assert r["users"] == []


def test_find_users_with_no_match_is_an_empty_list(use):
    made = use()
    made["school"].data["enrol_users"] = {101: []}
    r = _fn("find_users")("zzzz")
    assert r["status"] == "ok"
    assert r["users"] == []


def test_find_users_falls_back_to_an_exact_username(use):
    made = use()
    made["school"].data["enrol_users"] = {101: []}
    made["school"].data["users_by_field"] = [
        {"id": 77, "fullname": "Someone Else", "address": "someone@example.edu"}
    ]
    r = _fn("find_users")("someone")
    assert r["status"] == "ok"
    assert [u["id"] for u in r["users"]] == [77]
    # the address Moodle hands back is a student/office number here, so it is
    # not published as an e-mail address
    assert r["users"][0]["email"] is None


# ---------------------------------------------------------------------------
# chat_sessions
# ---------------------------------------------------------------------------


def test_chat_sessions_returns_sessions_messages_and_users(use):
    use()
    r = _fn("chat_sessions")(101)
    assert r.get("status") == "ok", r
    assert r["course_id"] == 101
    assert len(r["chats"]) == 1
    chat = r["chats"][0]
    for key in ("cmid", "instance", "name", "sessions", "latest"):
        assert key in chat, chat
    assert chat["name"] == "Course chat"
    assert chat["cmid"] == 903
    session = chat["sessions"][0]
    for key in ("id", "started", "ended", "messages", "users"):
        assert key in session, session
    assert session["started"] == 1000
    assert session["ended"] == 1100
    assert session["messages"][0]["text"] == "hi"
    assert session["messages"][0]["from_user"] == "Test Student"
    assert session["users"] == [{"id": USER_ID, "message_count": 2}]
    assert chat["latest"] == session["messages"]


def test_chat_sessions_sends_the_moodle_parameter_shape(use):
    made = use()
    _fn("chat_sessions")(101)
    call = made["school"].called("mod_chat_get_session_messages")
    assert len(call) == 1
    assert call[0]["chatid"] == 300
    assert call[0]["sessionstart"] == 1000
    assert call[0]["sessionend"] == 1100


def test_chat_sessions_keeps_the_other_chats_when_one_fails(use):
    made = use()
    made["school"].fail_when["mod_chat_get_sessions"] = ("chatid", 300)
    r = _fn("chat_sessions")(101)
    assert r["status"] == "ok"
    assert len(r["chats"]) == 1
    assert r["chats"][0]["sessions"] == []
    assert any("300" in note for note in r["notes"]), r["notes"]


def test_chat_sessions_with_no_chats_is_an_empty_list(use):
    r = _fn("chat_sessions")(202, instance="college")
    assert r["status"] == "ok"
    assert r["chats"] == []


# ---------------------------------------------------------------------------
# social_overview
# ---------------------------------------------------------------------------


def test_social_overview_rolls_the_course_up(use):
    use()
    r = _fn("social_overview")(101)
    assert r.get("status") == "ok", r
    assert r["course_id"] == 101
    by_cmid = {a["cmid"]: a for a in r["activities"]}
    assert set(by_cmid) == {900, 901, 902}
    for activity in r["activities"]:
        for key in ("cmid", "name", "comment_count", "rating_average", "has_note"):
            assert key in activity, activity
    assert by_cmid[900]["comment_count"] == 2
    assert by_cmid[900]["rating_average"] is None
    assert by_cmid[901]["rating_average"] == 3.0
    assert by_cmid[902]["comment_count"] == 0
    # the course carries a note, so every activity says so
    assert all(a["has_note"] is True for a in r["activities"])


def test_social_overview_reports_an_unreadable_activity_without_emptying_the_list(use):
    made = use()
    made["school"].fail_when["core_comment_get_comments"] = ("instanceid", 900)
    r = _fn("social_overview")(101)
    assert r["status"] == "ok"
    by_cmid = {a["cmid"]: a for a in r["activities"]}
    assert len(by_cmid) == 3
    assert by_cmid[900]["comment_count"] == 0
    assert any("900" in note for note in r["notes"]), r["notes"]


# ---------------------------------------------------------------------------
# cross-cutting
# ---------------------------------------------------------------------------


def test_instances_are_served_their_own_data(use):
    made = use()
    stem = _fn("course_comments")(900)
    ems = _fn("course_comments")(950, instance="college")
    assert stem["status"] == "ok" and ems["status"] == "ok"
    assert [c["author"] for c in stem["comments"]] == ["Sam Rivera", "Test Student"]
    assert [c["author"] for c in ems["comments"]] == ["Dr Lee"]
    assert made["school"].requested_instances == ["school"]
    assert made["college"].requested_instances == ["college"]


def test_no_service_raises_on_a_moodle_refusal(use):
    made = use()
    made["school"].fail_all = True
    calls = [
        ("course_comments", (900,)),
        ("activity_ratings", (901,)),
        ("course_notes", (101,)),
        ("user_profile", (42,)),
        ("find_users", ("a",)),
        ("chat_sessions", (101,)),
        ("social_overview", (101,)),
    ]
    for name, args in calls:
        r = _fn(name)(*args)
        assert r.get("status") == "error", (name, r)
        assert r.get("reason"), (name, r)


def test_nothing_ever_calls_a_write(use):
    made = use()
    _fn("course_comments")(900)
    _fn("activity_ratings")(901)
    _fn("course_notes")(101)
    _fn("user_profile")(42)
    _fn("find_users")("a")
    _fn("chat_sessions")(101)
    _fn("social_overview")(101)
    called = {name for name, _ in made["school"].calls}
    assert called & FORBIDDEN_CALLS == set(), called & FORBIDDEN_CALLS


def test_the_token_never_leaves_the_module(use):
    made = use()
    made["school"].base_url = "https://moodle.test"
    r = _fn("user_profile")(42)
    blob = repr(r)
    assert "wstoken" not in blob
    assert "token" not in blob.lower().replace("tokens", "")
