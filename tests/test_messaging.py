"""Messaging tools with a mocked client (messaging is disabled on the real sites)."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from lectern import moodle_service as svc
from lectern.moodle_client import MoodleError


class Fake:
    userid = 1

    def __init__(self):
        self.calls = []

    def call(self, fn, **p):
        self.calls.append((fn, p))
        if fn == "core_message_get_conversations":
            return {"conversations": [{
                "id": 5, "unreadcount": 2,
                "members": [{"id": 1, "fullname": "Me"}, {"id": 2, "fullname": "Ann"}],
                "messages": [{"text": "<p>hi</p>", "timecreated": 100}],
            }]}
        if fn == "core_message_get_conversation_messages":
            return {"members": [{"id": 1, "fullname": "Me"}, {"id": 2, "fullname": "Ann"}],
                    "messages": [{"id": 9, "useridfrom": 2, "text": "<b>yo</b>", "timecreated": 200},
                                 {"id": 8, "useridfrom": 1, "text": "hey", "timecreated": 100}]}
        return []


def test_conversations_and_messages(monkeypatch):
    c = Fake()
    monkeypatch.setattr(svc, "get_instance", lambda n: c)
    conv = svc.list_conversations()[0]
    assert (conv["id"], conv["user_id"], conv["user_fullname"], conv["unread_count"]) == (5, 2, "Ann", 2)
    assert conv["last_message"] == "hi"
    msgs = svc.get_messages(5)
    assert [m["id"] for m in msgs] == [8, 9]  # oldest first
    assert msgs[1]["user_id_to"] == 1 and msgs[1]["text"] == "yo" and not msgs[1]["sent_by_me"]


def test_mark_read(monkeypatch):
    c = Fake()
    monkeypatch.setattr(svc, "get_instance", lambda n: c)
    assert svc.mark_message_read(9) is True
    assert c.calls[-1][0] == "core_message_mark_message_read"


# ===========================================================================
# The WRITE side: `lectern.modules.messaging`
# ===========================================================================
#
# These tests pin the CONTRACT of the new module: the shape of the returned
# dicts, the parameter shape sent to Moodle, the fail-soft behaviour, and
# the rule that a write is never attempted with empty text or a silly id.
#
# Everything here is hermetic: a fake Moodle client answers the wsfunctions
# and records every call. No network, no token, no .env.
#
# The module is loaded straight from its file, so this test file does not
# depend on `lectern.modules.__init__` — that imports every sibling family,
# and the siblings are landing in parallel. The patching pattern mirrors
# tests/test_social.py.

USER_ID = 7
COURSE_ID = 101

_SRC = Path(__file__).resolve().parents[1] / "src"
_MODULE_PATH = _SRC / "lectern" / "modules" / "messaging.py"

# Moodle's messaging plugin is switched off at site level on both instances.
DISABLED = ("disabled", "Messaging is disabled on this site")

# The wsfunctions this module must never call from a READ function.
WRITE_CALLS = {
    "core_message_send_messages_to_conversation",
    "core_message_send_instant_messages",
    "core_message_create_contact_request",
    "core_message_set_favourite_conversations",
    "core_message_unset_favourite_conversations",
    "mod_forum_add_discussion_post",
    "mod_forum_add_discussion",
}

COURSES = [
    {"id": COURSE_ID, "shortname": "CS101", "fullname": "Intro to CS"},
    {"id": 202, "shortname": "CS202", "fullname": "Next CS"},
]




from lectern.modules import messaging as msg


class FakeMoodle:
    """A canned Moodle that records every call.

    Unknown wsfunctions answer with an empty dict rather than blowing up —
    a caller asking for something the fixture does not model should see
    "no data", not a crash.
    """

    def __init__(self, instance="school", userid=USER_ID):
        self.name = instance
        self.base_url = "https://moodle.test"
        self.token = "SECRET-TOKEN-MUST-NEVER-APPEAR"
        self.userid = userid
        self.calls = []
        # wsfunction -> (errorcode, message) for a refusal
        self.fail_codes: dict[str, tuple[str, str]] = {}
        # wsfunction -> a refusal for ONE argument value only
        self.fail_when: dict[str, tuple[str, object]] = {}
        # wsfunction -> the payload to answer with instead
        self.overrides: dict[str, object] = {}
        self.enrol_users = {
            COURSE_ID: [
                {"id": 42, "fullname": "Sam Rivera",
                 "profileimageurlsmall": "", "profileimageurl": ""},
                {"id": USER_ID, "fullname": "Test Student",
                 "profileimageurlsmall": "", "profileimageurl": ""},
            ],
            202: [
                {"id": 99, "fullname": "Dr Lee",
                 "profileimageurlsmall": "", "profileimageurl": ""},
            ],
        }
        self.posts = {
            6001: [
                {"id": 9001, "parentid": None, "discussionid": 6001,
                 "subject": "Question one", "replysubject": "Re: Question one",
                 "message": "<p>Hi</p>", "author": {"fullname": "Test Student"}},
                {"id": 9002, "parentid": 9001, "discussionid": 6001,
                 "subject": "Re: Question one", "replysubject": "Re: Question one",
                 "message": "<p>Answer</p>", "author": {"fullname": "Sam"}},
            ],
        }

    # -- helpers ---------------------------------------------------------
    def called(self, fn):
        return [params for name, params in self.calls if name == fn]

    def names(self):
        return [name for name, _ in self.calls]

    # -- the ws dispatch -------------------------------------------------
    def call(self, fn, **params):
        self.calls.append((fn, dict(params)))
        if fn in self.fail_codes:
            code, message = self.fail_codes[fn]
            raise MoodleError(code, message)
        condition = self.fail_when.get(fn)
        if condition is not None:
            key, value = condition
            if params.get(key) == value:
                raise MoodleError("nopermissions", "Sorry, but you do not currently have permissions to do that")
        if fn in self.overrides:
            return self.overrides[fn]
        handler = getattr(self, f"_ws_{fn}", None)
        if handler is None:
            return {}
        return handler(params)

    def _ws_core_message_send_messages_to_conversation(self, p):
        return [{"id": 501, "useridfrom": USER_ID, "text": "hello", "timecreated": 1700000000}]

    def _ws_core_message_send_instant_messages(self, p):
        return [{"msgid": 502, "conversationid": 77, "text": "hello", "timecreated": 1700000000,
                 "useridfrom": USER_ID, "candeletemessagesforallusers": False}]

    def _ws_core_message_create_contact_request(self, p):
        return {"request": {"id": 9, "userid": USER_ID, "requesteduserid": 42,
                            "timecreated": 1700000000}, "warnings": []}

    def _ws_core_message_set_favourite_conversations(self, p):
        return []

    def _ws_core_message_unset_favourite_conversations(self, p):
        return []

    def _ws_core_message_get_conversations(self, p):
        return {"conversations": [{"id": 5, "unreadcount": 1, "name": "Ann",
                                   "members": [{"id": USER_ID, "fullname": "Me"},
                                               {"id": 42, "fullname": "Ann"}],
                                   "messages": [{"text": "<p>hi</p>", "timecreated": 100}]}]}

    def _ws_core_message_get_conversation_counts(self, p):
        return {"favourites": 2, "types": {"1": 3, "2": 1, "3": 0}}

    def _ws_core_enrol_search_users(self, p):
        # Moodle answers a BARE LIST here, with no e-mail and no roles.
        return list(self.enrol_users.get(int(p.get("courseid") or 0), []))

    def _ws_mod_forum_get_discussion_posts(self, p):
        discussionid = int(p.get("discussionid") or 0)
        return {"posts": copy.deepcopy(self.posts.get(discussionid, [])),
                "forumid": 801, "courseid": COURSE_ID, "warnings": []}

    def _ws_mod_forum_get_discussion_post(self, p):
        postid = int(p.get("postid") or 0)
        for rows in self.posts.values():
            for row in rows:
                if row["id"] == postid:
                    return {"post": copy.deepcopy(row), "warnings": []}
        raise MoodleError("invalidrecord", "Can't find data record in database table forum_posts.")

    def _ws_mod_forum_add_discussion_post(self, p):
        return {"postid": 9021, "warnings": [], "post": {}, "messages": []}


@pytest.fixture
def use(monkeypatch):
    """Install fake Moodles and return them, keyed by instance name.

    `use(school={...})` builds one fake per named instance; each fake
    takes the keyword arguments of `FakeMoodle.__init__`.
    """
    def _use(**instances):
        clients = {
            name: FakeMoodle(name, **attrs) for name, attrs in instances.items()
        }
        monkeypatch.setattr(msg, "get_instance", lambda name: clients[name])
        monkeypatch.setattr(msg, "enrolled_courses", lambda inst: copy.deepcopy(COURSES))
        return clients
    return _use


# ---------------------------------------------------------------------------
# 1. send_to_conversation
# ---------------------------------------------------------------------------


def test_send_to_conversation_happy_path(use):
    made = use(school={})
    result = msg.send_to_conversation(5, "hello there")
    assert result["status"] == "ok", result
    assert result["conversation_id"] == 5
    assert result["message_id"] == 501
    assert result["notes"] == []

    params, = made["school"].called("core_message_send_messages_to_conversation")
    # Moodle's shape: conversationid + a messages list of {text, textformat}
    assert params["conversationid"] == 5
    assert params["messages"] == [{"text": "hello there", "textformat": 1}]


def test_send_to_conversation_disabled_is_a_state_not_an_exception(use):
    made = use(school={})
    made["school"].fail_codes["core_message_send_messages_to_conversation"] = DISABLED
    result = msg.send_to_conversation(5, "hello there")
    # A refusal is a dict, never an exception.
    assert result["status"] == "error"
    assert result["reason"] == "[disabled] Messaging is disabled on this site"
    assert result["message_id"] is None
    assert result["conversation_id"] == 5
    assert any("disabled" in note.lower() for note in result["notes"])


def test_send_to_conversation_refuses_empty_text_without_calling_moodle(use):
    made = use(school={})
    result = msg.send_to_conversation(5, "   ")
    assert result["status"] == "error"
    assert "empty" in result["reason"].lower()
    assert made["school"].calls == []


def test_send_to_conversation_refuses_a_non_positive_id_without_calling_moodle(use):
    made = use(school={})
    for bad in (0, -1, "abc", None):
        result = msg.send_to_conversation(bad, "hello")
        assert result["status"] == "error", bad
    assert made["school"].calls == []


def test_send_to_conversation_reports_a_moodle_refusal(use):
    made = use(school={})
    made["school"].fail_codes["core_message_send_messages_to_conversation"] = (
        "nopermissions", "Sorry, but you do not currently have permissions to do that")
    result = msg.send_to_conversation(5, "hello")
    assert result["status"] == "error"
    assert "nopermissions" in result["reason"]


def test_send_to_conversation_survives_a_malformed_payload(use):
    made = use(school={})
    made["school"].overrides["core_message_send_messages_to_conversation"] = {"nonsense": True}
    result = msg.send_to_conversation(5, "hello")
    # Moodle answered with something unexpected: a state, not a crash.
    assert result["status"] == "ok"
    assert result["message_id"] is None


# ---------------------------------------------------------------------------
# 2. send_instant_message
# ---------------------------------------------------------------------------


def test_send_instant_message_happy_path(use):
    made = use(school={})
    result = msg.send_instant_message(42, "hello there")
    assert result["status"] == "ok", result
    assert result["user_id"] == 42
    assert result["conversation_id"] == 77

    params, = made["school"].called("core_message_send_instant_messages")
    # Moodle's shape: only a messages list of {touserid, text, textformat}.
    assert params["messages"][0]["touserid"] == 42
    assert params["messages"][0]["text"] == "hello there"
    assert "subject" not in params


def test_send_instant_message_puts_the_subject_in_front_of_the_text(use):
    made = use(school={})
    msg.send_instant_message(42, "hello there", subject="About the assignment")
    params, = made["school"].called("core_message_send_instant_messages")
    # Moodle's instant message has NO subject parameter, so the subject
    # becomes the first line of the text.
    assert params["messages"][0]["text"] == "About the assignment\n\nhello there"


def test_send_instant_message_undelivered_is_an_error_not_an_exception(use):
    made = use(school={})
    made["school"].overrides["core_message_send_instant_messages"] = [
        {"msgid": -1, "errormessage": "User 42 does not exist"}
    ]
    result = msg.send_instant_message(42, "hello")
    assert result["status"] == "error"
    assert "does not exist" in result["reason"]
    assert result["conversation_id"] is None


def test_send_instant_message_disabled_is_a_state(use):
    made = use(school={})
    made["school"].fail_codes["core_message_send_instant_messages"] = DISABLED
    result = msg.send_instant_message(42, "hello")
    assert result["status"] == "error"
    assert result["reason"] == "[disabled] Messaging is disabled on this site"
    assert result["user_id"] == 42


def test_send_instant_message_refuses_empty_text_without_calling_moodle(use):
    made = use(school={})
    result = msg.send_instant_message(42, "")
    assert result["status"] == "error"
    assert made["school"].calls == []


# ---------------------------------------------------------------------------
# 3. request_contact
# ---------------------------------------------------------------------------


def test_request_contact_happy_path(use):
    made = use(school={})
    result = msg.request_contact(42)
    assert result["status"] == "ok", result
    assert result["user_id"] == 42

    params, = made["school"].called("core_message_create_contact_request")
    # Moodle's shape: userid is the person ASKING, requesteduserid the other.
    assert params["userid"] == USER_ID
    assert params["requesteduserid"] == 42


def test_request_contact_refusal_warning_is_an_error(use):
    made = use(school={})
    made["school"].overrides["core_message_create_contact_request"] = {
        "warnings": [{"item": "user", "itemid": 42,
                      "warningcode": "cannotcreatecontactrequest",
                      "message": "You are unable to create a contact request for this user"}],
    }
    result = msg.request_contact(42)
    assert result["status"] == "error"
    assert "unable to create a contact request" in result["reason"]


def test_request_contact_disabled_is_a_state(use):
    made = use(school={})
    made["school"].fail_codes["core_message_create_contact_request"] = DISABLED
    result = msg.request_contact(42)
    assert result["status"] == "error"
    assert result["reason"] == "[disabled] Messaging is disabled on this site"


def test_request_contact_refuses_a_non_positive_id_without_calling_moodle(use):
    made = use(school={})
    result = msg.request_contact(0)
    assert result["status"] == "error"
    assert made["school"].calls == []


# ---------------------------------------------------------------------------
# 4. favourite_conversation
# ---------------------------------------------------------------------------


def test_favourite_conversation_uses_the_right_function_each_way(use):
    made = use(school={})
    result = msg.favourite_conversation(5, True)
    assert result["status"] == "ok", result
    assert result["conversation_id"] == 5
    assert result["favourite"] is True

    result = msg.favourite_conversation(5, False)
    assert result["status"] == "ok"
    assert result["favourite"] is False

    # Starring and unstarring are two different Moodle functions, not one
    # function with a flag.
    assert made["school"].called("core_message_set_favourite_conversations")
    assert made["school"].called("core_message_unset_favourite_conversations")
    assert "core_message_set_favourite_conversations" not in made["school"].names()[1:]

    params, = made["school"].called("core_message_set_favourite_conversations")
    # userid 0 means "the current user"; conversations is a list.
    assert params["userid"] == 0
    assert params["conversations"] == [5]


def test_favourite_conversation_disabled_is_a_state(use):
    made = use(school={})
    made["school"].fail_codes["core_message_set_favourite_conversations"] = DISABLED
    result = msg.favourite_conversation(5, True)
    assert result["status"] == "error"
    assert result["reason"] == "[disabled] Messaging is disabled on this site"
    assert result["favourite"] is True


def test_favourite_conversation_refuses_a_non_positive_id_without_calling_moodle(use):
    made = use(school={})
    result = msg.favourite_conversation(-3, True)
    assert result["status"] == "error"
    assert made["school"].calls == []


# ---------------------------------------------------------------------------
# 5. find_recipient (read-only)
# ---------------------------------------------------------------------------


def test_find_recipient_returns_people_without_an_address(use):
    use(school={})
    result = msg.find_recipient("Sam")
    assert result["status"] == "ok", result
    assert result["query"] == "Sam"
    ids = [u["id"] for u in result["users"]]
    assert 42 in ids and 99 in ids
    for user in result["users"]:
        # The enrolment search carries no e-mail and no roles, and this
        # Moodle's user.address holds a student number, never an address.
        assert set(user) == {"id", "fullname"}, user
    assert any("address" in note.lower() for note in result["notes"])


def test_find_recipient_leaves_the_student_out(use):
    use(school={})
    result = msg.find_recipient("Test Student")
    assert result["status"] == "ok"
    assert USER_ID not in [u["id"] for u in result["users"]]


def test_find_recipient_keeps_the_others_when_one_course_refuses(use):
    made = use(school={})
    made["school"].fail_when["core_enrol_search_users"] = ("courseid", COURSE_ID)
    result = msg.find_recipient("Lee")
    # One unreadable course must not empty the list.
    assert result["status"] == "ok", result
    assert [u["id"] for u in result["users"]] == [99]
    assert any("refused" in note.lower() for note in result["notes"])


def test_find_recipient_refuses_an_empty_query_without_calling_moodle(use):
    made = use(school={})
    result = msg.find_recipient("  ")
    assert result["status"] == "error"
    assert made["school"].calls == []


# ---------------------------------------------------------------------------
# 6. reply_to_discussion
# ---------------------------------------------------------------------------


def test_reply_to_discussion_replies_to_the_first_post(use):
    made = use(school={})
    result = msg.reply_to_discussion(6001, "Here is my answer")
    assert result["status"] == "ok", result
    assert result["discussion_id"] == 6001
    assert result["post_id"] == 9021

    params, = made["school"].called("mod_forum_add_discussion_post")
    # Moodle 4.5's shape: the PARENT POST id, not a discussion id.
    assert params["postid"] == 9001
    assert params["message"] == "Here is my answer"
    assert params["messageformat"] == 1
    assert params["subject"] == "Re: Question one"


def test_reply_to_discussion_never_sends_a_discussion_id(use):
    made = use(school={})
    msg.reply_to_discussion(6001, "Here is my answer")
    params, = made["school"].called("mod_forum_add_discussion_post")
    # `mod_forum_add_post` sent a discussionid, which Moodle 4.5's
    # add_discussion_post refuses with [invalidparameter].
    assert "discussionid" not in params


def test_reply_to_discussion_uses_the_named_parent_post(use):
    made = use(school={})
    result = msg.reply_to_discussion(6001, "Answering you", parent_post_id=9002)
    assert result["status"] == "ok", result
    params, = made["school"].called("mod_forum_add_discussion_post")
    assert params["postid"] == 9002


def test_reply_to_discussion_refuses_empty_text_without_calling_moodle(use):
    made = use(school={})
    result = msg.reply_to_discussion(6001, "  ")
    assert result["status"] == "error"
    assert made["school"].calls == []


def test_reply_to_discussion_refuses_a_non_positive_id_without_calling_moodle(use):
    made = use(school={})
    result = msg.reply_to_discussion(0, "hello")
    assert result["status"] == "error"
    assert made["school"].calls == []


def test_reply_to_discussion_reports_a_moodle_refusal(use):
    made = use(school={})
    made["school"].fail_codes["mod_forum_add_discussion_post"] = (
        "nopostforum", "Sorry, you are not allowed to post in this forum")
    result = msg.reply_to_discussion(6001, "hello")
    assert result["status"] == "error"
    assert "nopostforum" in result["reason"]
    assert result["post_id"] is None


def test_reply_to_discussion_reports_an_empty_discussion(use):
    made = use(school={})
    made["school"].overrides["mod_forum_get_discussion_posts"] = {"posts": [], "warnings": []}
    result = msg.reply_to_discussion(6001, "hello")
    assert result["status"] == "error"
    assert "no posts" in result["reason"].lower()


# ---------------------------------------------------------------------------
# 7. messaging_overview
# ---------------------------------------------------------------------------


def test_messaging_overview_reports_the_plugin_as_disabled(use):
    made = use(school={})
    made["school"].fail_codes["core_message_get_conversations"] = DISABLED
    result = msg.messaging_overview()
    assert result["status"] == "ok", result
    # A disabled plugin is a STATE, not a failure.
    assert result["enabled"] is False
    assert result["conversations"] == 0
    assert result["reason"] == "[disabled] Messaging is disabled on this site"


def test_messaging_overview_counts_conversations_when_messaging_is_on(use):
    made = use(school={})
    result = msg.messaging_overview()
    assert result["status"] == "ok", result
    assert result["enabled"] is True
    # types: 3 individual + 1 group + 0 self
    assert result["conversations"] == 4
    assert made["school"].called("core_message_get_conversation_counts")


def test_messaging_overview_never_writes(use):
    made = use(school={})
    msg.messaging_overview()
    assert not (set(made["school"].names()) & WRITE_CALLS)


# ---------------------------------------------------------------------------
# cross-cutting rules
# ---------------------------------------------------------------------------


def test_read_functions_never_call_a_write_function(use):
    made = use(school={})
    msg.find_recipient("Sam")
    msg.messaging_overview()
    assert not (set(made["school"].names()) & WRITE_CALLS)


def test_write_functions_never_raise_on_a_moodle_refusal(use):
    made = use(school={})
    for fn in (
        "core_message_send_messages_to_conversation",
        "core_message_send_instant_messages",
        "core_message_create_contact_request",
        "core_message_set_favourite_conversations",
        "mod_forum_add_discussion_post",
    ):
        made["school"].fail_codes[fn] = DISABLED
    results = [
        msg.send_to_conversation(5, "hello"),
        msg.send_instant_message(42, "hello"),
        msg.request_contact(42),
        msg.favourite_conversation(5, True),
        msg.reply_to_discussion(6001, "hello"),
    ]
    for result in results:
        assert result["status"] == "error", result
        assert "[disabled]" in result["reason"], result


def test_instances_are_kept_apart(use):
    made = use(school={}, college={})
    msg.send_to_conversation(5, "hello", instance="college")
    msg.find_recipient("Sam", instance="college")
    assert made["college"].calls, "college should have been used"
    assert made["school"].calls == [], "school must not be touched"


def test_no_credential_appears_in_a_returned_value(use):
    made = use(school={})
    secret = made["school"].token
    results = [
        msg.send_to_conversation(5, "hello"),
        msg.send_instant_message(42, "hello"),
        msg.request_contact(42),
        msg.favourite_conversation(5, True),
        msg.find_recipient("Sam"),
        msg.reply_to_discussion(6001, "hello"),
        msg.messaging_overview(),
    ]
    for result in results:
        assert secret not in repr(result), result
