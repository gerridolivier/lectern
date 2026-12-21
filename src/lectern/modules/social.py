"""Read-only Moodle services for the social / annotation layer.

This module answers the questions that sit *around* an activity rather than
inside it: what was said about it, how it was rated, what notes the student
pinned to the course, what is being said in the course chat, and who the
people in the course are.

Everything here is READ-ONLY. `core_comment_add_comments`,
`core_rating_add_rating`, `core_notes_create_notes`, `core_notes_delete_notes`,
`core_message_send_instant_messages` and `mod_chat_send_chat_message` are never
called — they are writes and belong to a different wave. `mod_chat_login_user`
is not called either: it is the only way to obtain the `chatsid` that
`mod_chat_get_chat_users` and `mod_chat_get_chat_latest_messages` demand, but
it writes a `chat_users` row and can post a "user joined" system message into
a chat log other students read. The chat users and the latest messages are
therefore derived from `mod_chat_get_sessions` and
`mod_chat_get_session_messages`, which are pure reads.

Moodle facts this module is built on (read from Moodle 4.5's own
`comment/classes/external.php`, `rating/classes/external.php`,
`notes/externallib.php`, `mod/chat/classes/external.php` and
`enrol/externallib.php`, then verified live against school + college,
Moodle 4.5.8, on 2026-10-20):

  * **The comment API does NOT take a `contextid`.** Moodle 4.5's
    `core_comment_get_comments` takes `contextlevel` ("module" / "course") and
    `instanceid` (the cmid, or the course id) and resolves the context itself.
    Passing a `contextid` is refused with
    `[invalidparameter] Invalid parameter value detected`, which is the same
    error Moodle gives for a missing required parameter — the parameter name
    is not echoed anywhere, so the failure looks like the call was malformed.
    The working shape is
    `core_comment_get_comments(contextlevel, instanceid, component, itemid, area)`.
  * **A comment area only exists for module types that declare
    `FEATURE_COMMENT`.** `comment::validate()` calls the module's
    `<module>_comment_validate` callback with a default of `false`, so a module
    without that callback fails with
    `[invalidcommentparam] Invalid comment parameters` — no matter what
    itemid or area is sent. Verified live: `mod_page` and `mod_forum` have no
    comment support at all in Moodle 4.5 (`page_supports()` and
    `forum_supports()` do not list `FEATURE_COMMENT`), so every one of them
    refuses. `mod_assign` does declare it.
  * **The rating API needs SEVEN parameters, all required:**
    `core_rating_get_item_ratings(contextlevel, instanceid, component,
    ratingarea, itemid, scaleid, sort)`. `ratingarea` is the module's own area
    — a forum rates its POSTS (`"post"`), not the forum, and anything else is
    refused with `[invalidratingarea] Invalid rating area`.
  * **`scaleid` must be a real scale id.** `scaleid=0` makes Moodle's
    `make_grades_menu()` return an empty menu and `max()` then raises a PHP
    `ValueError`, which surfaces as
    `[unknown] max(): Argument #1 ($value) must contain at least one element`.
    The scale id comes from the module's own record (a forum carries `scale`).
  * **Moodle returns a rating as a LABEL, not a number.** The `rating` field of
    a rating record is `$scalemenu[$value]` — "3" on the default scale, but
    "Good" on a named one. An average can therefore only be computed when the
    label parses as a number.
  * **`core_notes_get_course_notes` is refused for a student** with
    `[nopermissions] Sorry, but you do not currently have permissions to do
    that (View notes).` A note belongs to a course and a person, never to a
    single activity, and the API does not expose the course-module id that
    the legacy notes table keeps.
  * **`core_user_view_user_profile` refuses another user** with
    `[cannotviewprofile] You cannot view the profile of this user`. Asked for
    your own id it answers `{"status": true, "warnings": []}` — no profile
    payload at all.
  * **`core_enrol_search_users` works for a student** and answers a BARE LIST
    of `{id, fullname, profileimageurlsmall, profileimageurl}`. It carries
    **no email address and no roles** — `core_user_get_users_by_field` is the
    same. The obvious candidate for an address is `user.address`, which
    `core_user_get_users_by_field` does return — but on these instances that
    field holds a **student number or office code** ("ROOM 101", "LAB 2002",
    "OFFICE UNKNOWN"), not an e-mail, so it is never reported as one. The module
    does not invent an address.
  * **`core_course_get_contents` carries `visible` and `uservisible` per
    module**, which is exactly what predicts Moodle's
    `[requireloginerror] Course or activity not accessible.`
  * **Chat sessions have no id.** Moodle identifies a chat session by its
    `sessionstart` / `sessionend` pair, and its messages by
    `mod_chat_get_session_messages(chatid, sessionstart, sessionend)`.

Naming note: inside the returned dicts, `instance` is an ACTIVITY's own
instance id (an int) — the same thing `resolve_activity_module` calls
`instance`. It is NOT the `instance: str` parameter, which names the Moodle
site.
"""
from __future__ import annotations

import logging
from typing import Any

from ..instances import get_instance
from ..moodle_client import MoodleError
from ..moodle_service import (
    DEFAULT_INSTANCE,
    as_int,
    course_sections,
    enrolled_courses,
    resolve_activity_module,
    resolve_course,
)
from ..util import html_to_text

logger = logging.getLogger(__name__)

# The Moodle module types that declare FEATURE_COMMENT, with the comment area
# they use. A module type that is not in this table has no comment area at
# all, and Moodle answers `[invalidcommentparam]` — so there is no point
# spending a call on it.
_COMMENT_AREAS: dict[str, str] = {
    "assign": "assignment_comments",
    "data": "data_comments",
    "glossary": "glossary_comments",
    "workshop": "workshop_comments",
}

# The Moodle module types that can be rated, with the rating area they use.
# A forum rates its POSTS, so the area is "post" and the item id is a post id
# — not the forum's id and not the cmid.
_RATING_AREAS: dict[str, str] = {
    "forum": "post",
    "glossary": "entry",
    "data": "entry",
    "workshop": "post",
}

# How many people `find_users` returns in total, and how many it asks Moodle
# for per course.
_SEARCH_PER_COURSE = 25
_SEARCH_TOTAL = 100

# How far the rating walk goes into a forum. Moodle rates one POST at a time,
# so a forum with 165 replies would otherwise mean 165 round-trips. The
# limits are reported in the result's notes so a caller knows it is looking
# at a sample.
_MAX_DISCUSSIONS = 5
_MAX_RATED_ITEMS = 10

# Moodle's own answer when the caller may not read the thing at all. Once one
# of these arrives, the rest of the forum is not readable either and there is
# no point asking again.
_ACCESS_ERROR_CODES = frozenset(
    {"nopermission", "nopermissions", "requireloginerror", "accessexception",
     "cannotviewprofile", "notingroup", "nopermissiontoseethechatlog"}
)


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def _reason(exc: BaseException) -> str:
    """A Moodle refusal as one readable line: the error code and its message.

    The raw code is kept on purpose — the caller turns it into a sentence, and
    a code that has been translated once cannot be matched again.
    """
    code = str(getattr(exc, "errorcode", "") or "").strip()
    message = str(getattr(exc, "message", "") or exc).strip()
    if code:
        return f"[{code}] {message}".strip()
    return message or exc.__class__.__name__


def _warning_lines(warnings: Any) -> list[str]:
    """Moodle's `warnings` array as plain sentences."""
    if not isinstance(warnings, list):
        return []
    lines: list[str] = []
    for warning in warnings:
        if not isinstance(warning, dict):
            lines.append(str(warning))
            continue
        message = str(warning.get("message") or "").strip()
        code = str(warning.get("warningcode") or "").strip()
        if code and code != "1" and code not in message:
            message = f"{code}: {message}"
        item = warning.get("item")
        if item is not None:
            message = f"{message} (item {item})"
        lines.append(message or "Moodle returned a warning with no message.")
    return lines


def _error(reason: str, **extra: Any) -> dict[str, Any]:
    """The standard failure shape: never an exception, always a reason."""
    return {"status": "error", "reason": reason, "notes": [], **extra}


def _rows(payload: Any, key: str, notes: list[str]) -> list[Any]:
    """The list inside a Moodle answer, whichever shape it arrived in.

    Moodle is not consistent here: `core_enrol_search_users` and
    `core_user_get_users_by_field` answer with a BARE LIST, while
    `core_rating_get_item_ratings` answers `{"ratings": [...]}`. Both are
    accepted; anything else is reported as a note rather than guessed at.
    """
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        rows = payload.get(key)
        if isinstance(rows, list):
            return rows
        if rows is not None:
            notes.append(f"Moodle answered with an unexpected '{key}' payload.")
            return []
        # Some functions answer `{}` when there is simply nothing to report.
        return []
    notes.append("Moodle answered with an unexpected payload.")
    return []


def _resolve_course_id(course_id: Any, instance: str) -> int:
    """The numeric course id.

    A course name fragment is looked up among the enrolled courses. A number
    that is not one of them is still passed on to Moodle: the caller may have
    access to a course they are not enrolled in.
    """
    try:
        return resolve_course(course_id, instance)
    except ValueError:
        if isinstance(course_id, int) or (
            isinstance(course_id, str) and course_id.strip().isdigit()
        ):
            return int(course_id)
        raise


def _activity(client: Any, cmid: int, notes: list[str]) -> dict[str, Any] | None:
    """The activity behind a cmid, or None when Moodle cannot say.

    `resolve_activity_module` raises when the activity cannot be identified;
    that is turned into a note here so one unknown activity never empties a
    list.
    """
    try:
        return resolve_activity_module(client, cmid)
    except Exception as exc:  # noqa: BLE001 - an unreadable activity is a note
        notes.append(f"Could not identify activity {cmid}: {_reason(exc)}")
        return None


def _course_activities(course_id: int, instance: str) -> tuple[list[dict[str, Any]], str | None]:
    """The course's activities, from the course contents.

    `core_course_get_contents` is the one call that carries the cmid, the
    activity's own instance id, the module type, the activity's title and
    whether the student may see the activity at all.

    Returns the activities and, separately, the reason the listing could not
    be read (None when it could). A course whose contents cannot be read is
    NOT the same as a course with no activities.
    """
    try:
        sections = course_sections(course_id, instance)
    except Exception as exc:  # noqa: BLE001 - the listing is best-effort
        logger.info("social: course contents for %s unreadable: %s", course_id, exc)
        return [], _reason(exc)
    activities: list[dict[str, Any]] = []
    for section in sections or []:
        if not isinstance(section, dict):
            continue
        for module in section.get("modules", []) or []:
            if not isinstance(module, dict):
                continue
            activities.append(module)
    return activities, None


# ---------------------------------------------------------------------------
# 1. the comments left on one activity
# ---------------------------------------------------------------------------


def _comment_item_ids(
    client: Any, modname: str, activity_id: int, notes: list[str]
) -> list[int]:
    """The ids of the things that can be commented on inside an activity.

    For most modules the commented-on item is the activity itself. An
    assignment is the exception: the comments live on the student's own
    submission, whose id comes from the submission status.
    """
    if modname == "assign":
        try:
            data = client.call("mod_assign_get_submission_status", assignid=activity_id)
        except MoodleError as exc:
            notes.append(f"Could not read the submission for comments: {_reason(exc)}")
            return []
        submission = data.get("submission") if isinstance(data, dict) else None
        submission_id = as_int(submission.get("id")) if isinstance(submission, dict) else None
        if submission_id is None:
            notes.append("There is no submission of yours to comment on yet.")
            return []
        return [submission_id]
    return [activity_id]


def _comment(raw: dict[str, Any]) -> dict[str, Any]:
    """One comment, projected onto the keys the dashboard needs."""
    return {
        "id": as_int(raw.get("id")),
        "author": raw.get("author"),
        "author_id": as_int(raw.get("author_id")),
        "text": html_to_text(raw.get("text")),
        "created": as_int(raw.get("created")),
        "reply_to": as_int(raw.get("reply_to")),
    }


def course_comments(cmid: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The comments left on one activity.

    `cmid` is the course-module id — the activity's id on the course page,
    not the activity's own instance id.

    RETURN SHAPE:
        {
          "status": "ok",
          "cmid": <int>,
          "comments": [
            {
              "id": <int|None>,        # the comment's id
              "author": <str|None>,    # the commenter's display name
              "author_id": <int|None>, # the commenter's user id
              "text": <str>,           # the comment text, HTML stripped
              "created": <int|None>,   # when it was posted (Unix timestamp)
              "reply_to": <int|None>,  # the id of the comment it replies to,
                                       #   or None for a top-level comment
            }, ...
          ],
          "notes": [<str>, ...],      # what Moodle would not answer, in
                                      #   plain sentences
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`.

    An activity whose module type has no comment area in Moodle is NOT an
    error: it is an empty list with a note saying so.
    """
    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001 - a read service never raises
        return _error(str(exc), cmid=cmid)

    notes: list[str] = []
    activity = _activity(client, cmid, notes)
    if activity is None:
        return _error(notes[0] if notes else f"Activity {cmid} not found", cmid=cmid)

    modname = str(activity.get("modname") or "")
    area = _COMMENT_AREAS.get(modname)
    if area is None:
        notes.append(
            f"Moodle has no comment area for {modname or 'this'} activities, "
            "so there is nothing to read."
        )
        return {"status": "ok", "cmid": cmid, "comments": [], "notes": notes}

    activity_id = as_int(activity.get("instance"))
    if activity_id is None:
        return _error(
            f"Moodle did not report an instance id for activity {cmid}.",
            cmid=cmid,
            notes=notes,
        )

    component = f"mod_{modname}"
    comments: list[dict[str, Any]] = []
    refusals: list[str] = []
    for itemid in _comment_item_ids(client, modname, activity_id, notes):
        try:
            data = client.call(
                "core_comment_get_comments",
                contextlevel="module",
                instanceid=cmid,
                component=component,
                itemid=itemid,
                area=area,
            )
        except MoodleError as exc:
            refusals.append(_reason(exc))
            continue
        except Exception as exc:  # noqa: BLE001
            refusals.append(str(exc))
            continue
        notes.extend(_warning_lines(data.get("warnings") if isinstance(data, dict) else None))
        for raw in _rows(data, "comments", notes):
            if isinstance(raw, dict):
                comments.append(_comment(raw))

    if refusals and not comments:
        # Every item was refused: that is a refusal of the whole request.
        notes.append(f"Moodle refused to read the comments: {refusals[0]}")
        return _error(refusals[0], cmid=cmid, comments=[], notes=notes)
    for refusal in refusals:
        notes.append(f"Moodle refused to read some comments: {refusal}")

    return {"status": "ok", "cmid": cmid, "comments": comments, "notes": notes}


# ---------------------------------------------------------------------------
# 2. the ratings on one activity
# ---------------------------------------------------------------------------


def _forum_post_ids(
    client: Any, forum_id: int, notes: list[str]
) -> list[int]:
    """The ids of a forum's posts — a forum is rated per POST, not per forum.

    The post ids are the item ids the rating API wants. The walk is bounded:
    a forum with a hundred replies would otherwise mean a hundred round-trips,
    and a forum whose posts the student may not read answers
    `[requireloginerror] Course or activity not accessible.` for every one of
    them — so the walk stops at the first such refusal.
    """
    post_ids: list[int] = []
    try:
        data = client.call("mod_forum_get_forum_discussions", forumid=forum_id)
    except MoodleError as exc:
        notes.append(f"Could not list the forum discussions: {_reason(exc)}")
        return []
    discussions = _rows(data, "discussions", notes)
    if len(discussions) > _MAX_DISCUSSIONS:
        notes.append(
            f"Only the first {_MAX_DISCUSSIONS} of {len(discussions)} "
            "discussions were looked at."
        )
    for discussion in discussions[:_MAX_DISCUSSIONS]:
        if not isinstance(discussion, dict):
            continue
        discussion_id = as_int(discussion.get("id"))
        if discussion_id is None:
            continue
        try:
            posts = client.call(
                "mod_forum_get_discussion_posts", discussionid=discussion_id
            )
        except MoodleError as exc:
            notes.append(f"Could not read the posts of discussion {discussion_id}: {_reason(exc)}")
            if str(getattr(exc, "errorcode", "") or "") in _ACCESS_ERROR_CODES:
                notes.append("The posts of this forum are not readable by you.")
                break
            continue
        for post in _rows(posts, "posts", notes):
            post_id = as_int(post.get("id")) if isinstance(post, dict) else None
            if post_id is not None:
                post_ids.append(post_id)
    return post_ids


def _forum_scale(client: Any, forum_id: int, course_id: Any) -> int | None:
    """The rating scale id a forum uses, or None when it has no rating.

    Moodle's rating API needs a REAL scale id: `scaleid=0` makes
    `make_grades_menu()` return an empty menu and `max()` then dies with
    `[unknown] max(): Argument #1 ($value) must contain at least one element`.
    """
    try:
        data = client.call("mod_forum_get_forums_by_courses", courseids=[course_id])
    except MoodleError as exc:
        logger.info("social: forum list unreadable: %s", exc)
        return None
    forums = data if isinstance(data, list) else _rows(data, "forums", [])
    for forum in forums:
        if not isinstance(forum, dict):
            continue
        if as_int(forum.get("id")) == forum_id:
            return as_int(forum.get("scale"))
    return None


def _rating_number(value: Any) -> float | None:
    """A rating as a number, when Moodle's label for it is one.

    Moodle returns the rating as the LABEL of the scale item, so "3" on the
    default scale but "Good" on a named one. Only a numeric label can be
    averaged.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _rating_summary(
    raw_ratings: list[Any], item_name: str | None, your_userid: int | None
) -> dict[str, Any]:
    """One rated item, rolled up into the aggregate the dashboard shows."""
    values: list[float] = []
    your_rating: Any = None
    for rating in raw_ratings:
        if not isinstance(rating, dict):
            continue
        number = _rating_number(rating.get("rating"))
        if number is not None:
            values.append(number)
        if your_userid is not None and as_int(rating.get("userid")) == your_userid:
            your_rating = rating.get("rating")
    total = sum(values) if values else None
    average = round(total / len(values), 2) if values and total is not None else None
    return {
        "id": None,
        "item_name": item_name,
        "count": len(raw_ratings),
        "sum": total,
        "average": average,
        "your_rating": your_rating,
    }


def activity_ratings(cmid: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The star ratings on one activity.

    `cmid` is the course-module id. Moodle rates a forum's POSTS rather than
    the forum, so the ratings are reported per post.

    RETURN SHAPE:
        {
          "status": "ok",
          "cmid": <int>,
          "ratings": [
            {
              "id": <int|None>,         # the rated item's id (a forum post id)
              "item_name": <str|None>,  # the name of the rated item
              "count": <int>,           # how many ratings there are
              "sum": <float|None>,      # the ratings added up, or None when
                                       #   Moodle's labels are not numbers
              "average": <float|None>,  # the mean rating, or None
              "your_rating": <Any>,     # your own rating, or None when you
                                       #   have not rated the item
            }, ...
          ],
          "notes": [<str>, ...],
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`.

    An activity type that cannot be rated, or one whose ratings are switched
    off, is NOT an error: it is an empty list with a note saying so.
    """
    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), cmid=cmid)

    notes: list[str] = []
    activity = _activity(client, cmid, notes)
    if activity is None:
        return _error(notes[0] if notes else f"Activity {cmid} not found", cmid=cmid)

    modname = str(activity.get("modname") or "")
    area = _RATING_AREAS.get(modname)
    if area is None:
        notes.append(
            f"Moodle cannot rate {modname or 'this'} activities, so there is "
            "nothing to read."
        )
        return {"status": "ok", "cmid": cmid, "ratings": [], "notes": notes}

    activity_id = as_int(activity.get("instance"))
    if activity_id is None:
        return _error(
            f"Moodle did not report an instance id for activity {cmid}.",
            cmid=cmid,
            notes=notes,
        )

    course_id = activity.get("course")
    scale_id: int | None = None
    item_ids: list[int] = []
    if modname == "forum":
        scale_id = _forum_scale(client, activity_id, course_id)
        if not scale_id:
            notes.append("This forum is not rated, so it has no ratings to show.")
            return {"status": "ok", "cmid": cmid, "ratings": [], "notes": notes}
        item_ids = _forum_post_ids(client, activity_id, notes)
        if not item_ids:
            return {"status": "ok", "cmid": cmid, "ratings": [], "notes": notes}
        if len(item_ids) > _MAX_RATED_ITEMS:
            notes.append(
                f"Only the first {_MAX_RATED_ITEMS} of {len(item_ids)} rated "
                "items were looked at."
            )
            item_ids = item_ids[:_MAX_RATED_ITEMS]
    else:
        item_ids = [activity_id]
        notes.append(
            "Moodle did not report the rating scale for this activity, so no "
            "ratings were requested."
        )
        return {"status": "ok", "cmid": cmid, "ratings": [], "notes": notes}

    item_name = html_to_text(activity.get("name"))
    ratings: list[dict[str, Any]] = []
    refusals: list[str] = []
    for itemid in item_ids:
        try:
            data = client.call(
                "core_rating_get_item_ratings",
                contextlevel="module",
                instanceid=cmid,
                component=f"mod_{modname}",
                ratingarea=area,
                itemid=itemid,
                scaleid=scale_id,
                sort="timemodified",
            )
        except MoodleError as exc:
            refusals.append(_reason(exc))
            continue
        except Exception as exc:  # noqa: BLE001
            refusals.append(str(exc))
            continue
        notes.extend(_warning_lines(data.get("warnings") if isinstance(data, dict) else None))
        summary = _rating_summary(_rows(data, "ratings", notes), item_name, client.userid)
        summary["id"] = itemid
        ratings.append(summary)

    if refusals and not ratings:
        notes.append(f"Moodle refused to read the ratings: {refusals[0]}")
        return _error(refusals[0], cmid=cmid, ratings=[], notes=notes)
    for refusal in refusals:
        notes.append(f"Moodle refused to read some ratings: {refusal}")

    return {"status": "ok", "cmid": cmid, "ratings": ratings, "notes": notes}


# ---------------------------------------------------------------------------
# 3. the notes pinned to a course
# ---------------------------------------------------------------------------


def _note(raw: dict[str, Any], scope: str) -> dict[str, Any]:
    """One note, projected onto the keys the dashboard needs."""
    return {
        "id": as_int(raw.get("id")),
        "scope": scope,
        "userid": as_int(raw.get("userid")),
        "publishstate": raw.get("publishstate"),
        "courseid": as_int(raw.get("courseid")),
        "text": html_to_text(raw.get("text")),
        "format": raw.get("format"),
        "created": as_int(raw.get("created")),
        "lastmodified": as_int(raw.get("lastmodified")),
        "usermodified": as_int(raw.get("usermodified")),
    }


def course_notes(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The notes pinned in one course.

    A Moodle note belongs to a course and to a person, not to a single
    activity: `publishstate` says whether it is a private draft of yours
    ("personal"), a note about somebody in the course that others can read
    ("course"), or a site-wide note ("site").

    `course_id` accepts a numeric course id or part of a course code/name.

    RETURN SHAPE:
        {
          "status": "ok",
          "course_id": <int>,
          "notes": [
            {
              "id": <int|None>,           # the note's id
              "scope": <str>,             # "personal", "course" or "site"
              "userid": <int|None>,       # the person the note is about
              "publishstate": <str|None>, # Moodle's own scope name
              "courseid": <int|None>,     # the course the note lives in
              "text": <str>,              # the note text, HTML stripped
              "format": <str|None>,       # Moodle's text format id
              "created": <int|None>,      # when it was written
              "lastmodified": <int|None>, # when it was last changed
              "usermodified": <int|None>, # who last changed it
            }, ...
          ],
          "meta": {
            "count": <int>,                    # how many notes in total
            "by_scope": {"personal": <int>, "course": <int>, "site": <int>},
            "can_manage_system_notes": <bool>,
            "can_manage_course_notes": <bool>,
            "warnings": [<str>, ...],           # what Moodle would not answer
          },
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`.
    """
    try:
        client = get_instance(instance)
        cid = _resolve_course_id(course_id, instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), course_id=course_id)

    try:
        data = client.call("core_notes_get_course_notes", courseid=cid)
    except MoodleError as exc:
        return _error(_reason(exc), course_id=cid)
    except Exception as exc:  # noqa: BLE001
        logger.warning("course_notes: reading notes failed: %s", exc)
        return _error(f"Could not read the notes: {exc}", course_id=cid)

    notes: list[str] = []
    if not isinstance(data, dict):
        notes.append("Moodle answered with an unexpected payload.")
        data = {}

    notes.extend(_warning_lines(data.get("warnings")))
    collected: list[dict[str, Any]] = []
    by_scope = {"personal": 0, "course": 0, "site": 0}
    for scope, key in (
        ("personal", "personalnotes"),
        ("course", "coursenotes"),
        ("site", "sitenotes"),
    ):
        for raw in _rows(data.get(key), key, notes):
            if not isinstance(raw, dict):
                continue
            collected.append(_note(raw, scope))
            by_scope[scope] += 1

    # The collection is called "notes", so Moodle's own warnings cannot be a
    # second "notes" key — they live under "meta" with the rest of the
    # bookkeeping.
    meta = {
        "count": len(collected),
        "by_scope": by_scope,
        "can_manage_system_notes": bool(data.get("canmanagesystemnotes")),
        "can_manage_course_notes": bool(data.get("canmanagecoursenotes")),
        "warnings": notes,
    }
    return {
        "status": "ok",
        "course_id": cid,
        "notes": collected,
        "meta": meta,
    }


# ---------------------------------------------------------------------------
# 4. somebody's public profile
# ---------------------------------------------------------------------------


_PROFILE_KEYS = (
    "fullname",
    "email",
    "description",
    "city",
    "country",
    "department",
    "institution",
)


def user_profile(userid: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Another person's public profile.

    RETURN SHAPE:
        {
          "status": "ok",
          "userid": <int>,
          "profile": {
            "fullname": <str|None>,     # the person's display name
            "email": <str|None>,       # their e-mail address, or None when
                                       #   Moodle did not return one
            "description": <str|None>, # their "about me" text
            "city": <str|None>,
            "country": <str|None>,
            "department": <str|None>,
            "institution": <str|None>,
            "roles": [<str>, ...],      # their role names in this site
          },
          "notes": [<str>, ...],
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`.

    A field Moodle did not return is `None` — never an empty string, so
    "no address" and "an empty address" stay distinguishable.
    """
    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), userid=userid)

    uid = as_int(userid)
    if uid is None:
        return _error(f"{userid!r} is not a user id.", userid=userid)

    try:
        data = client.call("core_user_view_user_profile", userid=uid)
    except MoodleError as exc:
        return _error(_reason(exc), userid=uid)
    except Exception as exc:  # noqa: BLE001
        logger.warning("user_profile: reading profile failed: %s", exc)
        return _error(f"Could not read the profile: {exc}", userid=uid)

    notes: list[str] = []
    profile: dict[str, Any] = {key: None for key in _PROFILE_KEYS}
    profile["roles"] = []
    if isinstance(data, dict):
        notes.extend(_warning_lines(data.get("warnings")))
        raw = data.get("profile")
        if isinstance(raw, dict):
            for key in _PROFILE_KEYS:
                value = raw.get(key)
                if value is None:
                    continue
                profile[key] = html_to_text(value) if key == "description" else value
            roles = raw.get("roles")
            if isinstance(roles, list):
                names = [
                    str(role.get("name")) if isinstance(role, dict) else str(role)
                    for role in roles
                ]
                profile["roles"] = [name for name in names if name]
        elif raw is not None:
            notes.append("Moodle answered with an unexpected 'profile' payload.")
        elif not data.get("status"):
            notes.append("Moodle returned no profile for this user.")
    else:
        notes.append("Moodle answered with an unexpected payload.")

    return {"status": "ok", "userid": uid, "profile": profile, "notes": notes}


# ---------------------------------------------------------------------------
# 5. the people in the student's courses
# ---------------------------------------------------------------------------


def _user(raw: dict[str, Any]) -> dict[str, Any]:
    """One person, projected onto the keys the dashboard needs.

    `email` is always None and `roles` is always empty, because no web
    service enabled for this token exposes another person's e-mail address or
    role list.

    The obvious candidate is `user.address`, which
    `core_user_get_users_by_field` does return — but on these instances that
    field holds a STUDENT NUMBER OR OFFICE CODE ("ROOM 101", "LAB 2002",
    "OFFICE UNKNOWN"), not an e-mail address. Reporting it as one would put a
    number in front of somebody who wants to write to a lecturer, so it is
    not reported at all.
    """
    return {
        "id": as_int(raw.get("id")),
        "fullname": raw.get("fullname"),
        "email": None,
        "roles": [],
    }


def find_users(query: str, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Search for people in the courses this student is enrolled in.

    This is how a future "message a lecturer" feature finds a recipient:
    every enrolled course is searched and the answers are merged.

    RETURN SHAPE:
        {
          "status": "ok",
          "query": <str>,
          "users": [
            {
              "id": <int|None>,
              "fullname": <str|None>,
              "email": <str|None>,   # always None — no web service enabled
                                    #   for this token exposes another
                                    #   person's e-mail address
              "roles": [<str>, ...],  # empty — no enabled web service returns
                                    #   another person's roles
            }, ...
          ],
          "notes": [<str>, ...],
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`. When
    EVERY course refuses, that is what is reported — the refusal is not
    worked around.
    """
    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), query=query)

    needle = str(query or "").strip()
    if not needle:
        return _error("Give something to search for.", query=query)

    try:
        courses = enrolled_courses(instance)
    except MoodleError as exc:
        return _error(_reason(exc), query=needle)
    except Exception as exc:  # noqa: BLE001
        return _error(f"Could not list your courses: {exc}", query=needle)

    notes: list[str] = []
    found: dict[int, dict[str, Any]] = {}
    refusals: list[str] = []

    for course in courses:
        course_id = as_int(course.get("id"))
        if course_id is None:
            continue
        try:
            data = client.call(
                "core_enrol_search_users",
                courseid=course_id,
                search=needle,
                searchanywhere=1,
                page=0,
                perpage=_SEARCH_PER_COURSE,
            )
        except MoodleError as exc:
            refusals.append(f"course {course_id}: {_reason(exc)}")
            continue
        except Exception as exc:  # noqa: BLE001
            refusals.append(f"course {course_id}: {exc}")
            continue
        for raw in _rows(data, "users", notes):
            if not isinstance(raw, dict):
                continue
            user = _user(raw)
            if user["id"] is None:
                continue
            found.setdefault(user["id"], user)

    if not found:
        # An exact username is worth one more try: it can find somebody who
        # is not on any of the course participant lists.
        try:
            data = client.call(
                "core_user_get_users_by_field", field="username", values=[needle]
            )
            for raw in _rows(data, "users", notes):
                if not isinstance(raw, dict):
                    continue
                user = _user(raw)
                if user["id"] is None:
                    continue
                found.setdefault(user["id"], user)
        except MoodleError as exc:
            notes.append(f"Could not look the name up directly: {_reason(exc)}")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"Could not look the name up directly: {exc}")

    # The enrolment search carries no address at all, and `core_user_get_users_by_field`
    # only offers `user.address` — which on these instances holds a student
    # number, not an e-mail. There is nothing to fill in.
    if not found and refusals and len(refusals) >= len(courses):
        return _error(refusals[0], query=needle, users=[], notes=notes)
    for refusal in refusals:
        notes.append(f"Moodle refused to search {refusal}.")

    users = list(found.values())[:_SEARCH_TOTAL]
    if len(found) > _SEARCH_TOTAL:
        notes.append(
            f"Showing the first {_SEARCH_TOTAL} of {len(found)} people who matched."
        )
    return {"status": "ok", "query": needle, "users": users, "notes": notes}


# ---------------------------------------------------------------------------
# 6. the chat rooms in a course
# ---------------------------------------------------------------------------


def _chat_message(raw: dict[str, Any]) -> dict[str, Any]:
    """One chat message, projected onto the keys the dashboard needs."""
    from_user = raw.get("fromuser")
    if isinstance(from_user, dict):
        from_user = from_user.get("fullname") or from_user.get("name")
    return {
        "id": as_int(raw.get("id")),
        "from_user": from_user or raw.get("fromuserid"),
        "from_user_id": as_int(raw.get("fromuserid")),
        "text": html_to_text(raw.get("text")),
        "timestamp": as_int(raw.get("timestamp")),
    }


def chat_sessions(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The chat rooms in a course, with their sessions and messages.

    `course_id` accepts a numeric course id or part of a course code/name.

    RETURN SHAPE:
        {
          "status": "ok",
          "course_id": <int>,
          "chats": [
            {
              "cmid": <int|None>,       # the course-module id of the chat
              "instance": <int|None>,   # the chat's own instance id (NOT the
                                       #   instance/site name)
              "name": <str|None>,       # the chat's title
              "sessions": [
                {
                  "id": <int|None>,      # Moodle has no session id; the start
                                       #   timestamp identifies the session
                  "started": <int|None>, # when the session began
                  "ended": <int|None>,   # when it ended
                  "messages": [
                    {
                      "id": <int|None>,
                      "from_user": <str|None>,   # who wrote it
                      "from_user_id": <int|None>,
                      "text": <str>,
                      "timestamp": <int|None>,
                    }, ...
                  ],
                  "users": [
                    {
                      "id": <int|None>,          # a participant's user id
                      "message_count": <int>,    # how much they said
                    }, ...
                  ],
                }, ...
              ],
              "latest": [ ...the same message shape... ],
            }, ...
          ],
          "notes": [<str>, ...],
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`. A chat
    whose sessions cannot be read is a note; the other chats still list.
    """
    try:
        client = get_instance(instance)
        cid = _resolve_course_id(course_id, instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), course_id=course_id)

    try:
        data = client.call("mod_chat_get_chats_by_courses", courseids=[cid])
    except MoodleError as exc:
        return _error(_reason(exc), course_id=cid)
    except Exception as exc:  # noqa: BLE001
        logger.warning("chat_sessions: listing chats failed: %s", exc)
        return _error(f"Could not list the chat rooms: {exc}", course_id=cid)

    notes: list[str] = []
    if isinstance(data, dict):
        notes.extend(_warning_lines(data.get("warnings")))
    chats: list[dict[str, Any]] = []

    for raw in _rows(data, "chats", notes):
        if not isinstance(raw, dict):
            continue
        chat_id = as_int(raw.get("id"))
        if chat_id is None:
            continue
        chat: dict[str, Any] = {
            "cmid": as_int(raw.get("coursemodule")),
            "instance": as_int(raw.get("instance")),
            "name": raw.get("name"),
            "sessions": [],
            "latest": [],
        }
        try:
            session_data = client.call("mod_chat_get_sessions", chatid=chat_id)
        except MoodleError as exc:
            notes.append(f"Could not read the sessions of chat {chat_id}: {_reason(exc)}")
            chats.append(chat)
            continue
        except Exception as exc:  # noqa: BLE001
            notes.append(f"Could not read the sessions of chat {chat_id}: {exc}")
            chats.append(chat)
            continue

        sessions: list[dict[str, Any]] = []
        for raw_session in _rows(session_data, "sessions", notes):
            if not isinstance(raw_session, dict):
                continue
            started = as_int(raw_session.get("sessionstart"))
            ended = as_int(raw_session.get("sessionend"))
            session: dict[str, Any] = {
                "id": started,
                "started": started,
                "ended": ended,
                "messages": [],
                "users": [],
            }
            for raw_user in raw_session.get("sessionusers", []) or []:
                if not isinstance(raw_user, dict):
                    continue
                session["users"].append(
                    {
                        "id": as_int(raw_user.get("userid")),
                        "message_count": as_int(raw_user.get("messagecount")) or 0,
                    }
                )
            if started is not None and ended is not None:
                try:
                    message_data = client.call(
                        "mod_chat_get_session_messages",
                        chatid=chat_id,
                        sessionstart=started,
                        sessionend=ended,
                    )
                except MoodleError as exc:
                    notes.append(
                        f"Could not read the messages of session {started}: {_reason(exc)}"
                    )
                except Exception as exc:  # noqa: BLE001
                    notes.append(f"Could not read the messages of session {started}: {exc}")
                else:
                    for raw_message in _rows(message_data, "messages", notes):
                        if isinstance(raw_message, dict):
                            session["messages"].append(_chat_message(raw_message))
            sessions.append(session)

        sessions.sort(key=lambda s: (s["started"] if s["started"] is not None else 0))
        chat["sessions"] = sessions
        if sessions:
            chat["latest"] = list(sessions[-1]["messages"])
        chats.append(chat)

    return {"status": "ok", "course_id": cid, "chats": chats, "notes": notes}


# ---------------------------------------------------------------------------
# 7. one aggregate for the whole course
# ---------------------------------------------------------------------------


def social_overview(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Comments, ratings and notes for every activity in a course, rolled up.

    This is built on top of `course_comments`, `activity_ratings` and
    `course_notes` — it does not re-implement them.

    `course_id` accepts a numeric course id or part of a course code/name.

    RETURN SHAPE:
        {
          "status": "ok",
          "course_id": <int>,
          "activities": [
            {
              "cmid": <int|None>,         # the course-module id
              "name": <str|None>,         # the activity's title
              "comment_count": <int>,     # how many comments it carries
              "rating_average": <float|None>,  # its mean rating, or None
              "has_note": <bool>,         # whether this course carries notes
            }, ...
          ],
          "notes": [<str>, ...],
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`. An
    activity Moodle would not answer for is a note; the other activities
    still list.
    """
    try:
        client = get_instance(instance)
        cid = _resolve_course_id(course_id, instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), course_id=course_id)

    notes: list[str] = []

    notes_result = course_notes(cid, instance)
    if notes_result.get("status") == "ok":
        course_has_notes = bool(notes_result.get("notes"))
    else:
        course_has_notes = False
        reason = str(notes_result.get("reason") or "")
        if reason:
            notes.append(f"Could not read the course notes: {reason}")

    activities: list[dict[str, Any]] = []
    modules, failure = _course_activities(cid, instance)
    if failure is not None:
        return _error(
            f"Could not list the activities of course {cid}: {failure}",
            course_id=cid,
            activities=[],
            notes=notes,
        )
    for module in modules:
        cmid = as_int(module.get("id"))
        if cmid is None:
            continue
        modname = str(module.get("modname") or "")
        entry: dict[str, Any] = {
            "cmid": cmid,
            "name": html_to_text(module.get("name")),
            "comment_count": 0,
            "rating_average": None,
            "has_note": course_has_notes,
        }

        if modname in _COMMENT_AREAS:
            comments = course_comments(cmid, instance)
            if comments.get("status") == "ok":
                entry["comment_count"] = len(comments.get("comments") or [])
            else:
                notes.append(
                    f"Could not read the comments on activity {cmid}: "
                    f"{comments.get('reason')}"
                )

        if modname in _RATING_AREAS:
            ratings = activity_ratings(cmid, instance)
            if ratings.get("status") == "ok":
                averages = [
                    r["average"]
                    for r in ratings.get("ratings") or []
                    if r.get("average") is not None
                ]
                if averages:
                    entry["rating_average"] = round(
                        sum(averages) / len(averages), 2
                    )
            else:
                notes.append(
                    f"Could not read the ratings on activity {cmid}: "
                    f"{ratings.get('reason')}"
                )

        activities.append(entry)

    return {"status": "ok", "course_id": cid, "activities": activities, "notes": notes}
