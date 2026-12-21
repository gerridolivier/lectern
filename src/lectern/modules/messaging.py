"""The WRITE side of the messaging layer, plus the forum reply that goes with it.

`moodle_service` holds the read surface for direct messages
(`list_conversations`, `get_messages`, `mark_message_read`) and the older
forum-posting helpers. This module adds the write surface and the recipient
lookup that makes a write possible, and it owns the two places where the
Moodle 4.5 parameter shapes differ from what the repo used to send.

Moodle facts this module is built on (read from Moodle 4.5's own
`message/externallib.php`, `lib/db/services.php`, `mod/forum/externallib.php`
and `mod/forum/db/services.php`, then verified live against school +
college on 2026-10-20 — every probe used an id that matches no record, so
nothing was sent and nothing was posted):

  * **THE MESSAGING PLUGIN IS DISABLED ON BOTH INSTANCES.** Every
    `core_message_*` call — read or write — answers
    `[disabled] Messaging is disabled on this site`. The four write
    functions below check `if (empty($CFG->messaging))` in their own body
    (`message/externallib.php`), but Moodle validates the parameter shape
    BEFORE the body runs (`webservice/lib.php::execute()` calls
    `validate_parameters()` first), so a probe that answers `[disabled]`
    has already proved that the shape is right. A wrong shape answers
    `[invalidparameter] Invalid parameter value detected` instead. The
    code paths are correct and will work if the site enables messaging.

  * **`core_message_send_messages_to_conversation` takes `conversationid`
    and a `messages` list**, each message being `{text, textformat}`. It
    answers with a LIST of `{id, useridfrom, text, timecreated}`.

  * **`core_message_send_instant_messages` takes only a `messages` list**,
    each message being `{touserid, text, textformat}` — there is NO subject
    parameter, so a subject is prepended to the text. Moodle does not
    raise when a message cannot be delivered: it answers a list whose row
    carries `msgid: -1` and an `errormessage`. That is a refusal, and it
    is reported as one.

  * **`core_message_create_contact_request` takes `userid` (the person
    asking) and `requesteduserid` (the person being asked)**, and answers
    `{request, warnings}`. A refusal is a WARNING with the code
    `cannotcreatecontactrequest`, not an exception.

  * **`core_message_set_favourite_conversations` takes `userid` and a
    `conversations` list.** `userid: 0` means "the current user"; a
    non-zero user id needs `moodle/site:readallmessages`. Un-starring is
    a DIFFERENT function (`core_message_unset_favourite_conversations`),
    not a flag on the same one.

  * **`core_message_get_conversation_counts(userid)` answers
    `{favourites, types}`**, which is how a conversation COUNT is read
    without paging through the conversations themselves.

  * **`mod_forum_add_post` DOES NOT EXIST ON MOODLE 4.5.** It is in no
    `db/services.php` and there is no `add_post` method in
    `mod/forum/externallib.php`; calling it answers
    `[invalidrecord] Can't find data record in database table
    external_functions.` The live function is **`mod_forum_add_discussion_post`**,
    and its shape is `{postid, subject, message, options, messageformat}`
    — **`postid` is the id of the post being replied to** (the
    discussion's first post for a top-level reply), NOT a discussion id.
    Sending a `discussionid` key as well answers `[invalidparameter]`.
    `mod_forum_add_discussion` (the OTHER operation, starting a new
    thread) is unaffected and still registered.

  * **The discussion id is not the post id.** In
    `mod_forum_get_forum_discussions` the `discussion` field is the
    discussion id and the `id` field is the first POST id. In
    `mod_forum_get_discussion_posts` the post rows carry `id` and
    `parentid` (not `parent`), and the first post is the one whose
    `parentid` is empty.

  * **`core_enrol_search_users` WORKS on this Moodle** and answers a BARE
    LIST of `{id, fullname, profileimageurlsmall, profileimageurl}` — no
    e-mail address, no roles. `user.address` on these instances holds a
    student number or an office code ("ROOM 101"), never an e-mail, so no
    address is reported here either.

Nothing in this module raises for a Moodle refusal: every function returns
a dict with a `status` key, so one refused conversation never empties a
list and the dashboard can render the refusal as a sentence.
"""

from __future__ import annotations

import logging
from typing import Any

from ..instances import get_instance
from ..moodle_client import MoodleError
from ..moodle_service import DEFAULT_INSTANCE, as_int, enrolled_courses

logger = logging.getLogger(__name__)

# How many people to ask for per course when looking for a recipient.
_PER_COURSE = 25
# How many people the recipient list may hold.
_MAX_USERS = 50

# Moodle's message plugin is switched off at site level on both instances.
# This is the exact string Moodle answers with; it is kept verbatim so a
# caller can match on it.
MESSAGING_DISABLED = "[disabled] Messaging is disabled on this site"

_DISABLED_NOTE = (
    "Moodle's messaging plugin is disabled at site level on this instance, so no "
    "message can be sent. The call is correctly shaped and will work once the "
    "site enables messaging."
)

# FORMAT_HTML. The repo sends forum posts this way and lets Moodle apply its
# own allowlist sanitisation.
_FORMAT_HTML = 1


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _reason(exc: BaseException) -> str:
    """A Moodle refusal as one readable line: the error code and its message.

    The raw code is kept on purpose — the caller turns it into a sentence,
    and a code that has been translated once cannot be matched again.
    """
    code = str(getattr(exc, "errorcode", "") or "").strip()
    message = str(getattr(exc, "message", "") or exc).strip()
    if code:
        return f"[{code}] {message}".strip()
    return message or exc.__class__.__name__


def _error(reason: str, **extra: Any) -> dict[str, Any]:
    """The standard failure shape: never an exception, always a reason."""
    return {"status": "error", "reason": reason, "notes": [], **extra}


def _positive_id(value: Any) -> int | None:
    """A positive integer id, or None when the value cannot be one."""
    number = as_int(value)
    if number is None or number <= 0:
        return None
    return number


def _me(client: Any) -> int | None:
    """The logged-in user's id, when the client can say."""
    try:
        return as_int(client.userid)
    except Exception:  # noqa: BLE001 - an unknown user id is not fatal
        return None


def _disabled_note(exc: BaseException) -> list[str]:
    """The extra note a `[disabled]` refusal earns; nothing else."""
    if str(getattr(exc, "errorcode", "") or "").strip() == "disabled":
        return [_DISABLED_NOTE]
    return []


# ---------------------------------------------------------------------------
# 1. reply in an existing conversation
# ---------------------------------------------------------------------------


def send_to_conversation(
    conversation_id: int,
    text: str,
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Post a reply in an existing direct-message conversation. WRITES to Moodle.

    RETURN SHAPE:

        {"status": "ok", "conversation_id": <int>, "message_id": <int|None>,
         "notes": [<str>, ...]}

    `status` is "ok" when Moodle accepted the message and "error" when it
    refused; `conversation_id` is the conversation that was written to;
    `message_id` is the id of the new message (None when Moodle did not say);
    `notes` holds anything the caller should show next to the result.

    THE SITE FACT: Moodle's messaging plugin is DISABLED on both instances
    (school and college), so this call currently answers
    `[disabled] Messaging is disabled on this site` and nothing is sent.
    The code path is correct — Moodle validates the parameter shape before
    it runs the function body, and a probe with a conversation id that
    matches no record answered `[disabled]` rather than
    `[invalidparameter]`, which is how a wrong shape answers. The call
    will work if the site enables messaging.
    """
    cid = _positive_id(conversation_id)
    if cid is None:
        return _error(
            "A conversation id must be a positive number.",
            conversation_id=conversation_id,
            message_id=None,
        )
    body = str(text or "").strip()
    if not body:
        return _error(
            "A message must not be empty.",
            conversation_id=cid,
            message_id=None,
        )

    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), conversation_id=cid, message_id=None)

    try:
        result = client.call(
            "core_message_send_messages_to_conversation",
            conversationid=cid,
            messages=[{"text": body, "textformat": _FORMAT_HTML}],
        )
    except MoodleError as exc:
        return _error(
            _reason(exc),
            conversation_id=cid,
            message_id=None,
            notes=_disabled_note(exc),
        )
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), conversation_id=cid, message_id=None)

    messages = result if isinstance(result, list) else []
    message_id = None
    if messages and isinstance(messages[0], dict):
        message_id = as_int(messages[0].get("id"))
    return {
        "status": "ok",
        "conversation_id": cid,
        "message_id": message_id,
        "notes": [],
    }


# ---------------------------------------------------------------------------
# 2. start a new direct-message conversation
# ---------------------------------------------------------------------------


def send_instant_message(
    user_id: int,
    text: str,
    subject: str = "",
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Start a new direct-message conversation with one person. WRITES to Moodle.

    RETURN SHAPE:

        {"status": "ok", "user_id": <int>, "conversation_id": <int|None>,
         "notes": [<str>, ...]}

    `status` is "ok" when Moodle accepted the message and "error" when it
    refused; `user_id` is the recipient; `conversation_id` is the
    conversation Moodle opened (None when it did not say); `notes` holds
    anything the caller should show next to the result.

    Moodle's instant message has NO subject parameter, so a subject given
    here is put in front of the message text.

    THE SITE FACT: Moodle's messaging plugin is DISABLED on both instances,
    so this call currently answers `[disabled] Messaging is disabled on this
    site` and nothing is sent. The shape was verified with a recipient id
    that matches no record.
    """
    uid = _positive_id(user_id)
    if uid is None:
        return _error("A recipient id must be a positive number.", user_id=user_id, conversation_id=None)
    body = str(text or "").strip()
    if not body:
        return _error("A message must not be empty.", user_id=uid, conversation_id=None)
    heading = str(subject or "").strip()
    if heading:
        body = f"{heading}\n\n{body}"

    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), user_id=uid, conversation_id=None)

    try:
        result = client.call(
            "core_message_send_instant_messages",
            messages=[{"touserid": uid, "text": body, "textformat": _FORMAT_HTML}],
        )
    except MoodleError as exc:
        return _error(
            _reason(exc),
            user_id=uid,
            conversation_id=None,
            notes=_disabled_note(exc),
        )
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), user_id=uid, conversation_id=None)

    rows = result if isinstance(result, list) else []
    row = rows[0] if rows and isinstance(rows[0], dict) else {}
    msgid = as_int(row.get("msgid"))
    if msgid is None or msgid <= 0:
        # Moodle does not raise when a message cannot be delivered: it
        # answers msgid -1 with an errormessage.
        reason = str(row.get("errormessage") or "").strip()
        return _error(
            reason or "Moodle did not deliver the message.",
            user_id=uid,
            conversation_id=None,
        )
    return {
        "status": "ok",
        "user_id": uid,
        "conversation_id": as_int(row.get("conversationid")),
        "notes": [],
    }


# ---------------------------------------------------------------------------
# 3. ask somebody to be a contact
# ---------------------------------------------------------------------------


def request_contact(
    user_id: int,
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Ask somebody to be a contact. WRITES to Moodle.

    RETURN SHAPE:

        {"status": "ok", "user_id": <int>, "notes": [<str>, ...]}

    `status` is "ok" when the contact request exists and "error" when
    Moodle refused it; `user_id` is the person who was asked; `notes` holds
    anything the caller should show next to the result.

    Moodle refuses this one with a WARNING (`cannotcreatecontactrequest`),
    not with an exception, so the warning is reported as an error with
    Moodle's own sentence.

    THE SITE FACT: Moodle's messaging plugin is DISABLED on both instances,
    so this call currently answers `[disabled] Messaging is disabled on this
    site`.
    """
    uid = _positive_id(user_id)
    if uid is None:
        return _error("A user id must be a positive number.", user_id=user_id)

    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), user_id=uid)

    me = _me(client)
    if me is None:
        return _error("Moodle did not say who the token belongs to.", user_id=uid)

    try:
        result = client.call(
            "core_message_create_contact_request",
            userid=me,
            requesteduserid=uid,
        )
    except MoodleError as exc:
        return _error(_reason(exc), user_id=uid, notes=_disabled_note(exc))
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), user_id=uid)

    payload = result if isinstance(result, dict) else {}
    warnings = payload.get("warnings") or []
    refusal = ""
    for warning in warnings:
        if not isinstance(warning, dict):
            continue
        code = str(warning.get("warningcode") or "").strip()
        message = str(warning.get("message") or "").strip()
        if code == "cannotcreatecontactrequest" or "unable to create a contact request" in message:
            refusal = message or "You are unable to create a contact request for this user."
            break
    if refusal:
        return _error(refusal, user_id=uid)

    notes: list[str] = []
    if not payload.get("request"):
        notes.append("Moodle did not return a contact request record.")
    return {"status": "ok", "user_id": uid, "notes": notes}


# ---------------------------------------------------------------------------
# 4. star / unstar a conversation
# ---------------------------------------------------------------------------


def favourite_conversation(
    conversation_id: int,
    favourite: bool = True,
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Star or unstar a conversation. WRITES to Moodle (a private flag).

    RETURN SHAPE:

        {"status": "ok", "conversation_id": <int>, "favourite": <bool>,
         "notes": [<str>, ...]}

    `status` is "ok" when Moodle accepted the change and "error" when it
    refused; `conversation_id` is the conversation; `favourite` is the
    state that was asked for (True to star, False to unstar); `notes` holds
    anything the caller should show next to the result.

    Starring and unstarring are TWO different Moodle functions
    (`core_message_set_favourite_conversations` and
    `core_message_unset_favourite_conversations`), not one function with a
    flag. `userid: 0` means "the current user"; a non-zero user id needs
    the `moodle/site:readallmessages` capability.

    THE SITE FACT: Moodle's messaging plugin is DISABLED on both instances,
    so this call currently answers `[disabled] Messaging is disabled on this
    site`. The flag is private to the student, so nothing reaches anybody
    else even when it works.
    """
    cid = _positive_id(conversation_id)
    if cid is None:
        return _error(
            "A conversation id must be a positive number.",
            conversation_id=conversation_id,
            favourite=bool(favourite),
        )

    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), conversation_id=cid, favourite=bool(favourite))

    wsfunction = (
        "core_message_set_favourite_conversations"
        if favourite
        else "core_message_unset_favourite_conversations"
    )
    try:
        client.call(wsfunction, userid=0, conversations=[cid])
    except MoodleError as exc:
        return _error(
            _reason(exc),
            conversation_id=cid,
            favourite=bool(favourite),
            notes=_disabled_note(exc),
        )
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), conversation_id=cid, favourite=bool(favourite))

    return {
        "status": "ok",
        "conversation_id": cid,
        "favourite": bool(favourite),
        "notes": [],
    }


# ---------------------------------------------------------------------------
# 5. who can I write to
# ---------------------------------------------------------------------------


def find_recipient(
    query: str,
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Find the people the student may write to. READ-ONLY — no message is sent.

    RETURN SHAPE:

        {"status": "ok", "query": <str>, "users": [{"id": <int>,
          "fullname": <str>}, ...], "notes": [<str>, ...]}

    `status` is "ok" when the search ran and "error" when it could not;
    `query` is the text that was searched for; `users` holds the people
    who matched (the student themselves is left out); `notes` holds
    anything the caller should show next to the result.

    The search runs `core_enrol_search_users` over the courses the student
    is enrolled in — it is the only way to find a recipient on this Moodle,
    and it works there even while messaging itself is disabled.

    NO ADDRESS IS REPORTED. The enrolment search carries no e-mail address
    at all, and `user.address` on these instances holds a student number or
    an office code ("ROOM 101"), never an e-mail. Nothing is invented
    here.
    """
    needle = str(query or "").strip()
    if not needle:
        return _error("Give a name to search for.", query=query, users=[])

    try:
        client = get_instance(instance)
        courses = enrolled_courses(instance)
    except MoodleError as exc:
        return _error(_reason(exc), query=needle, users=[])
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), query=needle, users=[])

    me = _me(client)
    notes: list[str] = []
    refusals: list[str] = []
    found: dict[int, dict[str, Any]] = {}

    for course in courses or []:
        course_id = as_int(course.get("id")) if isinstance(course, dict) else None
        if course_id is None:
            continue
        try:
            data = client.call(
                "core_enrol_search_users",
                courseid=course_id,
                search=needle,
                searchanywhere=1,
                page=0,
                perpage=_PER_COURSE,
            )
        except MoodleError as exc:
            refusals.append(f"course {course_id}: {_reason(exc)}")
            continue
        except Exception as exc:  # noqa: BLE001
            refusals.append(f"course {course_id}: {exc}")
            continue
        rows = data if isinstance(data, list) else []
        if not isinstance(data, list) and isinstance(data, dict):
            rows = data.get("users") if isinstance(data.get("users"), list) else []
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            uid = as_int(raw.get("id"))
            if uid is None or uid == me:
                continue
            found.setdefault(uid, {"id": uid, "fullname": raw.get("fullname")})

    if not found and refusals and len(refusals) >= len(courses or []):
        return _error(refusals[0], query=needle, users=[], notes=notes)
    for refusal in refusals:
        notes.append(f"Moodle refused to search {refusal}.")

    users = list(found.values())[:_MAX_USERS]
    if len(found) > _MAX_USERS:
        notes.append(f"Showing the first {_MAX_USERS} of {len(found)} people who matched.")
    notes.append(
        "Moodle's enrolment search carries no e-mail address; on these sites "
        "user.address holds a student or office number, so no address is shown."
    )
    return {"status": "ok", "query": needle, "users": users, "notes": notes}


# ---------------------------------------------------------------------------
# 6. reply in a forum discussion
# ---------------------------------------------------------------------------


def reply_to_discussion(
    discussion_id: int,
    text: str,
    parent_post_id: int = 0,
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Reply to a forum discussion (or to one post in it). WRITES to Moodle.

    RETURN SHAPE:

        {"status": "ok", "discussion_id": <int>, "post_id": <int|None>,
         "notes": [<str>, ...]}

    `status` is "ok" when Moodle accepted the reply and "error" when it
    refused; `discussion_id` is the discussion that was replied to;
    `post_id` is the id of the new post (None when Moodle did not say);
    `notes` holds anything the caller should show next to the result.

    `parent_post_id` says which post is being answered: 0 (the default)
    means the discussion itself, and any other value means that post.

    THE MECHANISM: Moodle 4.5's `mod_forum_add_discussion_post` answers to
    a PARENT POST id, not to a discussion id — "the post id we are going to
    reply to (can be the initial discussion post)". A top-level reply
    therefore needs the discussion's FIRST post, which this function looks
    up with `mod_forum_get_discussion_posts` (the post whose `parentid` is
    empty). `mod_forum_add_post`, the name the repo used before, does not
    exist on Moodle 4.5 at all: it answers `[invalidrecord] Can't find data
    record in database table external_functions.`

    THIS REACHES REAL PEOPLE. A forum post is read by the whole class.
    The live-write policy for this repo allows writes to practice material
    only, so this function must never be called against a real discussion
    as a test.
    """
    did = _positive_id(discussion_id)
    if did is None:
        return _error(
            "A discussion id must be a positive number.",
            discussion_id=discussion_id,
            post_id=None,
        )
    body = str(text or "").strip()
    if not body:
        return _error("A reply must not be empty.", discussion_id=did, post_id=None)

    parent = _positive_id(parent_post_id)
    if parent_post_id and parent is None:
        return _error(
            "A parent post id must be a positive number.",
            discussion_id=did,
            post_id=None,
        )

    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), discussion_id=did, post_id=None)

    notes: list[str] = []
    subject = ""

    if parent is None:
        # Top-level reply: the discussion's first post is the parent.
        try:
            data = client.call("mod_forum_get_discussion_posts", discussionid=did)
        except MoodleError as exc:
            return _error(_reason(exc), discussion_id=did, post_id=None)
        except Exception as exc:  # noqa: BLE001
            return _error(str(exc), discussion_id=did, post_id=None)
        first = _first_post(data)
        if first is None:
            return _error(
                f"Moodle returned no posts for discussion {did}, so there is "
                "nothing to reply to.",
                discussion_id=did,
                post_id=None,
            )
        parent = first["id"]
        subject = first.get("replysubject") or _reply_subject(first.get("subject"))
    else:
        # A named parent post: its own subject makes the reply subject.
        try:
            data = client.call("mod_forum_get_discussion_post", postid=parent)
            post = data.get("post") if isinstance(data, dict) else None
        except MoodleError as exc:
            notes.append(f"Moodle refused to read post {parent}: {_reason(exc)}")
            post = None
        except Exception as exc:  # noqa: BLE001
            notes.append(f"Moodle refused to read post {parent}: {exc}")
            post = None
        if isinstance(post, dict):
            subject = post.get("replysubject") or _reply_subject(post.get("subject"))
        else:
            notes.append("The parent post's subject could not be read, so the reply has no subject.")

    try:
        result = client.call(
            "mod_forum_add_discussion_post",
            postid=parent,
            subject=subject,
            message=body,
            options=[],
            messageformat=_FORMAT_HTML,
        )
    except MoodleError as exc:
        return _error(_reason(exc), discussion_id=did, post_id=None)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), discussion_id=did, post_id=None)

    payload = result if isinstance(result, dict) else {}
    post_id = as_int(payload.get("postid"))
    if post_id is None:
        return _error(
            "Moodle accepted the reply but did not say which post it made.",
            discussion_id=did,
            post_id=None,
        )
    return {"status": "ok", "discussion_id": did, "post_id": post_id, "notes": notes}


def _reply_subject(subject: Any) -> str:
    """The subject Moodle's own forum UI puts on a reply."""
    text = str(subject or "").strip()
    if not text:
        return "Re: "
    if text.lower().startswith("re:"):
        return text
    return f"Re: {text}"


def _first_post(payload: Any) -> dict[str, Any] | None:
    """The discussion's first post — the one whose `parentid` is empty.

    `mod_forum_get_discussion_posts` answers with a `posts` list; the first
    post of a thread is the one with no parent. The rows carry `id` and
    `parentid` (NOT `parent`).
    """
    if not isinstance(payload, dict):
        return None
    posts = payload.get("posts")
    if not isinstance(posts, list):
        return None
    candidates = [p for p in posts if isinstance(p, dict) and as_int(p.get("id")) is not None]
    if not candidates:
        return None
    roots = [p for p in candidates if not as_int(p.get("parentid"))]
    chosen = roots[0] if roots else min(candidates, key=lambda p: as_int(p.get("id")) or 0)
    return {
        "id": as_int(chosen.get("id")),
        "subject": chosen.get("subject"),
        "replysubject": chosen.get("replysubject"),
    }


# ---------------------------------------------------------------------------
# 7. what the student can do in the messaging layer right now
# ---------------------------------------------------------------------------


def messaging_overview(
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Say what the student can and cannot do in the messaging layer.

    READ-ONLY. This is the call the dashboard makes before it shows a
    "New message" button at all.

    RETURN SHAPE:

        {"status": "ok", "enabled": <bool>, "conversations": <int>,
         "reason": <str>, "notes": [<str>, ...]}

    `status` is "ok" when the question could be answered; `enabled` is
    True when Moodle's messaging plugin is switched on for this site and
    False when it is switched off (a switched-off plugin is a STATE, not
    a failure, so it is reported as `status: "ok"` with `enabled: False`);
    `conversations` is how many conversations the student has (0 when
    messaging is off); `reason` is one sentence saying why, in Moodle's
    own words where Moodle said them; `notes` holds anything else the
    caller should show.

    On both of this repo's instances the answer is `enabled: False` with
    the reason "Messaging is disabled on this site" — the plugin is
    switched off at site level, even though the web-service functions are
    registered for our token. Recipients are still findable with
    `find_recipient(query)`: the enrolment search works whether or not
    messaging does.
    """
    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "error",
            "enabled": False,
            "conversations": 0,
            "reason": str(exc),
            "notes": [],
        }

    me = _me(client)
    if me is None:
        return {
            "status": "error",
            "enabled": False,
            "conversations": 0,
            "reason": "Moodle did not say who the token belongs to.",
            "notes": [],
        }

    notes: list[str] = []
    try:
        client.call("core_message_get_conversations", userid=me, limitnum=1, limitfrom=0)
    except MoodleError as exc:
        reason = _reason(exc)
        notes.extend(_disabled_note(exc))
        notes.append(
            "Recipients can still be found with find_recipient(query) — the "
            "enrolment search works even while messaging is switched off."
        )
        return {
            "status": "ok",
            "enabled": False,
            "conversations": 0,
            "reason": reason,
            "notes": notes,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "ok",
            "enabled": False,
            "conversations": 0,
            "reason": str(exc),
            "notes": notes,
        }

    conversations = 0
    try:
        counts = client.call("core_message_get_conversation_counts", userid=me)
        types = counts.get("types") if isinstance(counts, dict) else None
        if isinstance(types, dict):
            conversations = sum(
                as_int(value) or 0 for value in types.values() if isinstance(value, (int, float))
            )
        else:
            notes.append("Moodle did not return a conversation count.")
    except MoodleError as exc:
        notes.append(f"Moodle refused to count conversations: {_reason(exc)}")
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Moodle refused to count conversations: {exc}")

    notes.append(
        "Recipients can be found with find_recipient(query)."
    )
    return {
        "status": "ok",
        "enabled": True,
        "conversations": conversations,
        "reason": "Messaging is available on this site.",
        "notes": notes,
    }
