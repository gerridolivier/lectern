"""WRITE + READ services for the annotation layer: completion, comments,
ratings, notes and forum favourites.

This is the write side of the dashboard's social surface. It owns the five
things Moodle supports that the read-only clone could not do:

  * `mark_complete(cmid, completed)`      -> the student's own completion state
  * `add_comment(cmid, text)`             -> a comment on an activity
  * `add_rating(cmid, rating)`            -> a rating on an activity
  * `create_note(course_id, text, ...)`   -> a personal note on a course
  * `toggle_forum_favourite(post_id, ...)`-> a forum favourite

and one read that says what the student has already done in an activity:

  * `annotation_overview(cmid)`           -> completion, own comment, own
                                             rating, own note

Moodle facts this module is built on (read from Moodle 4.5's own
`completion/classes/external.php`, `comment/classes/external.php`,
`rating/classes/external.php`, `notes/externallib.php` and
`mod/forum/externallib.php`, then verified live against school + college,
Moodle 4.5.8, on 2026-10-20):

  * **`[invalidparameter] Invalid parameter value detected` does NOT prove the
    parameter shape is wrong.** `external_api::get_context_from_params()`
    resolves the context with `IGNORE_MISSING`, so a context id that matches
    no record produces NO context, and the next line —
    `validate_context()` — throws `invalid_parameter_exception('Context does
    not exist')`. That reaches the client as the same generic
    `[invalidparameter] Invalid parameter value detected` that a missing or
    misspelled parameter produces. A probe with a made-up id therefore proves
    nothing on its own: probe again with a REAL id and compare the codes.
    (The same trap bit the comment and the rating probe: a fake cmid gave
    `invalidparameter`, a real cmid gave `invalidcommentparam` and
    `ratepermissiondenied` — the shapes were right all along.)
  * **COMPLETION IS THE ONE WRITE THAT WORKS.** The call is
    `core_completion_update_activity_completion_status_manually(cmid,
    completed)` and it answers `{"status": true, "warnings": []}`. It needs
    the COURSE to have completion enabled (`completionnotenabled` otherwise)
    and the ACTIVITY to be manually tracked (`cannotmanualctrack` for an
    auto-tracked one, e.g. a quiz with `completion = 2`). Live-verified on
    a label: marked complete, read back as
    `state: 1`, then set back to `state: 0`. It is the student's own progress
    record and is fully reversible.
    Completion tracking is on in some courses and off in others, even on
    one site (`core_completion_get_activities_completion_status` answers
    `statuses` where it is on); where it is off, the write is refused with
    `completionnotenabled`.
  * **COMMENTS ARE REFUSED, AND THE READ AND THE WRITE AGREE.**
    `core_comment_add_comments(comments = [{contextlevel, instanceid,
    component, content, itemid, area}])` answers a LIST of comment
    structures. It does NOT take a `contextid`; it takes `contextlevel`
    ("module") plus `instanceid` (the cmid) and resolves the context itself.
    A comment area only exists for a module type whose `*_comment_validate`
    callback exists, and in Moodle 4.5 core only `mod_data` and
    `mod_glossary` have one. `mod_assign` DECLARES `FEATURE_COMMENT` but
    ships no `assign_comment_validate`, so it is refused too. Every module
    on these courses is refused with `[invalidcommentparam] Invalid comment
    parameters` — live-verified on a label and on a forum — and the read
    (`core_comment_get_comments`) is refused the same way.
  * **RATINGS ARE REFUSED, BECAUSE EVERY FORUM IS UNASSESSED.**
    `core_rating_add_rating(contextlevel, instanceid, component, ratingarea,
    itemid, scaleid, rating, rateduserid)` — `instanceid` is the CMID (not
    the forum's own id), `ratingarea` for a forum is "post" (never
    "rating"), `itemid` is a post id and `rateduserid` is that post's
    author. `scaleid` must be a REAL scale id: `scaleid = 0` makes
    `make_grades_menu()` return an empty menu and `max()` then dies with
    `[unknown] max(): Argument #1 ($value) must contain at least one
    element`. A forum with `assessed = 0` is refused with
    `[ratepermissiondenied] You do not have permission to rate this item`,
    which is every forum on these courses. The read is refused as well
    (`[noviewrate] You do not have the capability to view item ratings`).
  * **NOTES ARE REFUSED FOR A STUDENT.** `core_notes_create_notes(notes =
    [{userid, publishstate, courseid, text, format, clientnoteid}])` takes
    `publishstate` — "personal", "course" or "site" — NOT `ispublished`; the
    `ispublished` name belongs to no Moodle 4.5 API. A personal note
    (`publishstate = "personal"`) is visible only to the user it is about
    and to its author, so a note about yourself is private. The write is
    still refused: the student role does not hold `moodle/notes:manage`, so
    Moodle answers `[nopermissions] Sorry, but you do not currently have
    permissions to do that (Manage notes).` The read is refused as well
    (`(View notes)`).
  * **A FORUM FAVOURITE IS A DISCUSSION FAVOURITE.** Moodle has no
    per-post favourite: `mod_forum_toggle_favourite_state(discussionid,
    targetstate)` stores the flag against ("mod_forum", "discussions",
    discussion id). This module therefore takes a POST id and resolves it to
    its discussion with `mod_forum_get_discussion_post(postid)`.
  * **THE DISCUSSION ID IS NOT THE `id` OF A DISCUSSION.**
    `mod_forum_get_forum_discussions(forumid)` answers each discussion with
    an `id` that is the id of its FIRST POST and a `discussion` that is the
    id every forum call wants. `mod_forum_get_discussion_posts(discussionid
    = <the id>)` dies with `[unknown] Call to a member function
    get_forum_id() on null`; the same call with the `discussion` value
    works. `mod_forum_get_discussion_post(postid)` answers
    `post.discussionid`, which is that same value.

Naming note: inside the returned dicts, `instance` is an ACTIVITY's own
instance id (an int) — the same thing `resolve_activity_module` calls
`instance`. It is NOT the `instance: str` parameter, which names the Moodle
site.
"""
from __future__ import annotations

import logging
from html import escape
from typing import Any

from ..instances import get_instance
from ..moodle_client import MoodleError
from ..moodle_service import (
    DEFAULT_INSTANCE,
    as_int,
    resolve_activity_module,
    resolve_course,
)

logger = logging.getLogger(__name__)

# The Moodle module types that have a working comment area, with the area
# they use. In Moodle 4.5 core only `mod_data` and `mod_glossary` ship a
# `*_comment_validate` callback; `mod_assign` declares FEATURE_COMMENT but
# has no callback, so Moodle refuses it with `invalidcommentparam`.
_COMMENT_AREAS: dict[str, str] = {
    "data": "database_entry",
    "glossary": "glossary_entry",
}

# The Moodle module types that can be rated, with the rating area they use.
# A forum rates its POSTS ("post"), never the forum itself.
_RATING_AREAS: dict[str, str] = {
    "forum": "post",
}

# The default Moodle scale (scale id 100) has ten points. Moodle's scale API
# (`core_scale_get_scale`) is not enabled on these instances, so the maximum
# of a custom scale cannot be confirmed — the default is used and the
# result says so.
_DEFAULT_SCALE_MAX = 10

# How many discussions of a forum are walked to find a post to rate. A
# forum with a hundred discussions would otherwise mean a hundred
# round-trips.
_MAX_DISCUSSIONS = 5

# The completion states Moodle reports: 0 = incomplete, 1 = complete,
# 2 = complete (pass). Anything else is not "complete".
_COMPLETE_STATES = (1, 2)


# ---------------------------------------------------------------------------
# small helpers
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


def _activity(client: Any, cmid: int, notes: list[str]) -> dict[str, Any] | None:
    """The activity behind a cmid, or None when Moodle cannot say."""
    try:
        return resolve_activity_module(client, cmid)
    except Exception as exc:  # noqa: BLE001 - an unreadable activity is a note
        notes.append(f"Could not identify activity {cmid}: {_reason(exc)}")
        return None


def _valid_cmid(cmid: Any) -> bool:
    """True when the argument is a plausible course-module id."""
    return isinstance(cmid, int) and not isinstance(cmid, bool) and cmid > 0


def _completion_state(client: Any, cmid: int, notes: list[str]) -> bool | None:
    """Moodle's own completion state for one activity, or None when unknown.

    Moodle reports the state per COURSE, so this costs one call for the
    course the activity belongs to. `None` means "Moodle does not track
    completion for this activity" — which is a real answer, not a failure:
    four of the enrolled school courses do not use completion at all.
    """
    try:
        activity = resolve_activity_module(client, cmid)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Could not identify activity {cmid}: {_reason(exc)}")
        return None
    course_id = as_int(activity.get("course"))
    if course_id is None:
        notes.append(f"Moodle did not report a course for activity {cmid}.")
        return None
    try:
        data = client.call(
            "core_completion_get_activities_completion_status",
            courseid=course_id,
            userid=client.userid,
        )
    except MoodleError as exc:
        notes.append(f"Moodle did not report the completion state: {_reason(exc)}")
        return None
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Moodle did not report the completion state: {exc}")
        return None
    rows = data.get("statuses") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        notes.append("Moodle answered the completion status with an unexpected payload.")
        return None
    for row in rows:
        if not isinstance(row, dict) or as_int(row.get("cmid")) != cmid:
            continue
        state = as_int(row.get("state"))
        if state is None:
            notes.append("Moodle reported a completion state it did not number.")
            return None
        return state in _COMPLETE_STATES
    notes.append("Moodle does not track completion for this activity.")
    return None


# ---------------------------------------------------------------------------
# 1. the student's own completion state
# ---------------------------------------------------------------------------


def mark_complete(
    cmid: int, completed: bool = True, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Mark one activity complete (or clear the mark).

    This WRITES to Moodle: it sets the student's own manual completion state
    for one activity. The record belongs to the student alone, and setting
    `completed=False` again undoes it — the call was live-verified in both
    directions on 2026-10-20.

    `cmid` is the course-module id — the activity's id on the course page,
    not the activity's own instance id.

    Moodle only applies this to an activity whose completion is tracked
    MANUALLY, and only in a course that has completion switched on. An
    auto-tracked activity (a quiz, say) is refused with
    `[cannotmanualctrack] Activity does not provide manual completion
    tracking`, and a course without completion with
    `[completionnotenabled]`. The activity's own completion mode is the
    `completion` field of `core_course_get_contents`: 0 = none, 1 =
    manual, 2 = automatic.

    RETURN SHAPE:
        {
          "status": "ok",
          "cmid": <int>,          # the activity that was marked
          "completed": <bool>,    # True when Moodle now reports the activity
                                  #   as complete, False when it reports it
                                  #   as not complete. When Moodle's state
                                  #   could not be read back this is the
                                  #   value that was ASKED for, and the
                                  #   notes say so.
          "notes": [<str>, ...],   # what Moodle actually did, in plain
                                  #   sentences
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`.
    """
    if not _valid_cmid(cmid):
        return _error(
            f"Activity {cmid!r} is not a course-module id.",
            cmid=cmid,
            completed=bool(completed),
        )
    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001 - a service never raises
        return _error(str(exc), cmid=cmid, completed=completed)

    notes: list[str] = []
    try:
        result = client.call(
            "core_completion_update_activity_completion_status_manually",
            cmid=cmid,
            completed=completed,
        )
    except MoodleError as exc:
        return _error(_reason(exc), cmid=cmid, completed=completed, notes=notes)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), cmid=cmid, completed=completed, notes=notes)

    confirmed = bool(result.get("status")) if isinstance(result, dict) else True
    if not confirmed:
        return _error(
            "Moodle did not confirm the change.",
            cmid=cmid,
            completed=completed,
            notes=notes,
        )

    state = _completion_state(client, cmid, notes)
    if state is None:
        notes.append(
            "Moodle accepted the request, but it does not report a completion "
            "state for this activity, so the change cannot be confirmed."
        )
        return {"status": "ok", "cmid": cmid, "completed": bool(completed), "notes": notes}
    if state == bool(completed):
        notes.append(
            "Moodle reports the activity as complete."
            if state
            else "Moodle reports the activity as not complete."
        )
    else:
        notes.append(
            "Moodle accepted the request but still reports the activity as "
            + ("complete." if state else "not complete.")
        )
    return {"status": "ok", "cmid": cmid, "completed": state, "notes": notes}


# ---------------------------------------------------------------------------
# 2. a comment on an activity
# ---------------------------------------------------------------------------


def add_comment(cmid: int, text: str, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Post a comment on one activity.

    This WRITES to Moodle. A comment is visible to everybody who can see
    the activity, so it is NOT a private note — use `create_note` for that.

    `cmid` is the course-module id. `text` is plain text: it is HTML-escaped
    before it goes over the wire, because Moodle stores a comment as HTML.

    The comment API takes `contextlevel` ("module") plus `instanceid` (the
    cmid) — NOT a `contextid` — and resolves the context itself.

    EXPECTED OUTCOME ON THIS MOODLE: Moodle refuses. A comment area only
    exists for a module type that ships a `*_comment_validate` callback, and
    in Moodle 4.5 core only `mod_data` and `mod_glossary` have one. Every
    activity on these courses is therefore refused with `[invalidcommentparam]
    Invalid comment parameters` — live-verified on a label and on a forum,
    and the same refusal comes back from the read. `mod_assign` is the
    interesting case: it DECLARES `FEATURE_COMMENT` but has no
    `assign_comment_validate`, so it is refused as well.

    RETURN SHAPE:
        {
          "status": "ok",
          "cmid": <int>,            # the activity that was commented on
          "comment_id": <int|None>, # the id of the new comment, or None when
                                    #   Moodle did not report one
          "notes": [<str>, ...],
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`.
    """
    if not _valid_cmid(cmid):
        return _error(f"Activity {cmid!r} is not a course-module id.", cmid=cmid)
    if not isinstance(text, str) or not text.strip():
        return _error("A comment needs some text.", cmid=cmid)

    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001 - a service never raises
        return _error(str(exc), cmid=cmid)

    notes: list[str] = []
    activity = _activity(client, cmid, notes)
    if activity is None:
        return _error(notes[0] if notes else f"Activity {cmid} not found", cmid=cmid)

    modname = str(activity.get("modname") or "")
    area = _COMMENT_AREAS.get(modname)
    if area is None:
        return _error(
            f"Moodle has no comment area for {modname or 'this'} activities: "
            "on Moodle 4.5 only mod_data and mod_glossary have one, so there "
            "is nothing to comment on.",
            cmid=cmid,
            notes=notes,
        )
    itemid = as_int(activity.get("instance"))
    if itemid is None:
        return _error(
            f"Moodle did not report an instance id for activity {cmid}.",
            cmid=cmid,
            notes=notes,
        )

    component = f"mod_{modname}"
    try:
        result = client.call(
            "core_comment_add_comments",
            comments=[
                {
                    "contextlevel": "module",
                    "instanceid": cmid,
                    "component": component,
                    "content": escape(text),
                    "itemid": itemid,
                    "area": area,
                }
            ],
        )
    except MoodleError as exc:
        return _error(_reason(exc), cmid=cmid, notes=notes)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), cmid=cmid, notes=notes)

    rows = result if isinstance(result, list) else []
    if not rows:
        notes.append("Moodle accepted the comment but did not report it back.")
        return {"status": "ok", "cmid": cmid, "comment_id": None, "notes": notes}
    first = rows[0] if isinstance(rows[0], dict) else {}
    comment_id = as_int(first.get("id"))
    if comment_id is None:
        notes.append("Moodle accepted the comment but did not report its id.")
    return {"status": "ok", "cmid": cmid, "comment_id": comment_id, "notes": notes}


# ---------------------------------------------------------------------------
# 3. a rating on an activity
# ---------------------------------------------------------------------------


def _forum_scale(client: Any, forum_id: int, course_id: Any) -> int | None:
    """The rating scale id a forum uses, or None when it has no rating.

    Moodle's rating API needs a REAL scale id: `scaleid = 0` makes
    `make_grades_menu()` return an empty menu and `max()` then dies with
    `[unknown] max(): Argument #1 ($value) must contain at least one
    element`. A forum with `assessed = 0` reports a scale of 0 — it is not
    rated at all.
    """
    try:
        data = client.call("mod_forum_get_forums_by_courses", courseids=[course_id])
    except MoodleError as exc:
        logger.info("annotations: forum list unreadable: %s", exc)
        return None
    forums = data if isinstance(data, list) else (data.get("forums") or [])
    for forum in forums:
        if not isinstance(forum, dict):
            continue
        if as_int(forum.get("id")) == forum_id:
            return as_int(forum.get("scale"))
    return None


def _forum_post(client: Any, forum_id: int, notes: list[str]) -> dict[str, Any] | None:
    """The first post of a forum's first discussion, or None.

    A forum rates POSTS, not the forum, so a rating needs a post id and the
    author of that post. The walk is bounded: a forum with a hundred
    discussions would otherwise mean a hundred round-trips.

    The id that every forum call wants is the `discussion` field of
    `mod_forum_get_forum_discussions` — NOT its `id`, which is the id of
    the discussion's first post. Passing the wrong one dies with
    `[unknown] Call to a member function get_forum_id() on null`.
    """
    try:
        data = client.call("mod_forum_get_forum_discussions", forumid=forum_id)
    except MoodleError as exc:
        notes.append(f"Could not list the forum discussions: {_reason(exc)}")
        return None
    discussions = data.get("discussions") if isinstance(data, dict) else None
    if not isinstance(discussions, list) or not discussions:
        return None
    if len(discussions) > _MAX_DISCUSSIONS:
        notes.append(
            f"Only the first {_MAX_DISCUSSIONS} of {len(discussions)} "
            "discussions were looked at."
        )
    for discussion in discussions[:_MAX_DISCUSSIONS]:
        if not isinstance(discussion, dict):
            continue
        discussion_id = as_int(discussion.get("discussion")) or as_int(discussion.get("id"))
        if discussion_id is None:
            continue
        try:
            posts = client.call("mod_forum_get_discussion_posts", discussionid=discussion_id)
        except MoodleError as exc:
            notes.append(f"Could not read the posts of discussion {discussion_id}: {_reason(exc)}")
            continue
        rows = posts.get("posts") if isinstance(posts, dict) else None
        if not isinstance(rows, list):
            continue
        for post in rows:
            if isinstance(post, dict) and as_int(post.get("id")) is not None:
                return post
    return None


def add_rating(cmid: int, rating: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Rate one activity on a 1..N scale.

    This WRITES to Moodle, and a rating on a forum is visible to everybody
    in the course.

    `cmid` is the course-module id. `rating` is the number of points.

    A forum rates its POSTS, never the forum itself, so rating a forum
    rates the first post of its first discussion — the notes say which post
    that was. Every other activity type is refused without asking Moodle.

    EXPECTED OUTCOME ON THIS MOODLE: Moodle refuses. Every forum on these
    courses has `assessed = 0`, so the write comes back as
    `[ratepermissiondenied] You do not have permission to rate this item` —
    live-verified — and the read as `[noviewrate] You do not have the
    capability to view item ratings`.

    RETURN SHAPE:
        {
          "status": "ok",
          "cmid": <int>,         # the activity that was rated
          "rating": <int>,       # the rating that was given
          "notes": [<str>, ...], # including which post was rated, when the
                                 #   activity was a forum
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`.
    """
    if not _valid_cmid(cmid):
        return _error(f"Activity {cmid!r} is not a course-module id.", cmid=cmid)
    if isinstance(rating, bool) or not isinstance(rating, int):
        return _error(
            f"A rating is a whole number of points, not {rating!r}.",
            cmid=cmid,
        )
    if rating < 1 or rating > _DEFAULT_SCALE_MAX:
        return _error(
            f"A rating must be between 1 and {_DEFAULT_SCALE_MAX}; {rating} is "
            "outside the scale.",
            cmid=cmid,
        )

    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001 - a service never raises
        return _error(str(exc), cmid=cmid)

    notes: list[str] = []
    activity = _activity(client, cmid, notes)
    if activity is None:
        return _error(notes[0] if notes else f"Activity {cmid} not found", cmid=cmid)

    modname = str(activity.get("modname") or "")
    area = _RATING_AREAS.get(modname)
    if area is None:
        return _error(
            f"Moodle cannot rate {modname or 'this'} activities.",
            cmid=cmid,
            notes=notes,
        )
    forum_id = as_int(activity.get("instance"))
    if forum_id is None:
        return _error(
            f"Moodle did not report an instance id for activity {cmid}.",
            cmid=cmid,
            notes=notes,
        )

    scale_id = _forum_scale(client, forum_id, activity.get("course"))
    if not scale_id:
        return _error(
            "This forum is not rated: Moodle reports a rating scale of 0, and "
            "a scale id of 0 makes Moodle crash rather than refuse.",
            cmid=cmid,
            notes=notes,
        )
    post = _forum_post(client, forum_id, notes)
    if post is None:
        return _error(
            "Moodle rates a forum's posts, and this forum has no post that "
            "could be rated.",
            cmid=cmid,
            notes=notes,
        )
    itemid = as_int(post.get("id"))
    author = post.get("author") if isinstance(post.get("author"), dict) else {}
    rateduserid = as_int(author.get("id")) or 0
    notes.append(
        f"Moodle rates a forum's posts, so the first post of the forum's first "
        f"discussion (post {itemid}) was rated."
    )

    try:
        result = client.call(
            "core_rating_add_rating",
            contextlevel="module",
            instanceid=cmid,
            component=f"mod_{modname}",
            ratingarea=area,
            itemid=itemid,
            scaleid=scale_id,
            rating=rating,
            rateduserid=rateduserid,
        )
    except MoodleError as exc:
        return _error(_reason(exc), cmid=cmid, rating=rating, notes=notes)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), cmid=cmid, rating=rating, notes=notes)

    if isinstance(result, dict) and not result.get("success", True):
        return _error(
            "Moodle did not confirm the rating.",
            cmid=cmid,
            rating=rating,
            notes=notes,
        )
    return {"status": "ok", "cmid": cmid, "rating": rating, "notes": notes}


# ---------------------------------------------------------------------------
# 4. a personal note on a course
# ---------------------------------------------------------------------------


def create_note(
    course_id: Any,
    text: str,
    published: bool = False,
    page: str = "",
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Pin a personal note to a course.

    This WRITES to Moodle. `published=False` keeps the note to the student:
    Moodle's `publishstate` is "personal" for a note only the student (and
    the user the note is about) can see, "course" for one the course can
    see and "site" for one everybody can see. A personal note about
    yourself is private to you.

    `course_id` is a course id, or a fragment of a course's name or code.
    `text` is the note itself. `page` is an optional label for the course
    page the note belongs to — Moodle's notes attach to the whole course
    and have no page field, so a non-empty `page` is reported in the notes
    and not sent to Moodle.

    EXPECTED OUTCOME ON THIS MOODLE: Moodle refuses. The student role does
    not hold `moodle/notes:manage`, so the write comes back as
    `[nopermissions] Sorry, but you do not currently have permissions to do
    that (Manage notes).` — live-verified — and the read is refused with
    `(View notes)`. The call is kept because the refusal is Moodle's
    permission model, not a wrong parameter shape: the same call with a
    course id that matches nothing is refused differently
    (`Invalid course ID`), which proves the parameters are accepted.

    RETURN SHAPE:
        {
          "status": "ok",
          "course_id": <int>,      # the course the note was pinned to
          "note_id": <int|None>,   # the id of the new note, or None when
                                   #   Moodle did not report one
          "notes": [<str>, ...],   # the publishstate that was used, and
                                   #   anything Moodle would not say
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`.
    """
    if not isinstance(text, str) or not text.strip():
        return _error("A note needs some text.", course_id=course_id)
    try:
        resolved = resolve_course(course_id, instance)
    except ValueError as exc:
        return _error(str(exc), course_id=course_id)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), course_id=course_id)

    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001 - a service never raises
        return _error(str(exc), course_id=course_id)

    notes: list[str] = []
    publishstate = "course" if published else "personal"
    notes.append(
        "The note was sent to Moodle with publishstate "
        f"'{publishstate}'"
        + (
            ", so only the student can see it."
            if publishstate == "personal"
            else ", so the course can see it."
        )
    )
    if page:
        notes.append(
            f"Moodle's notes attach to the whole course and have no page field, "
            f"so the page label {page!r} was not sent to Moodle."
        )

    try:
        result = client.call(
            "core_notes_create_notes",
            notes=[
                {
                    "userid": client.userid,
                    "publishstate": publishstate,
                    "courseid": resolved,
                    "text": text,
                }
            ],
        )
    except MoodleError as exc:
        return _error(_reason(exc), course_id=resolved, notes=notes)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), course_id=resolved, notes=notes)

    rows = result if isinstance(result, list) else []
    if not rows:
        notes.append("Moodle accepted the note but did not report it back.")
        return {"status": "ok", "course_id": resolved, "note_id": None, "notes": notes}
    first = rows[0] if isinstance(rows[0], dict) else {}
    errormessage = str(first.get("errormessage") or "").strip()
    if errormessage:
        return _error(errormessage, course_id=resolved, notes=notes)
    note_id = as_int(first.get("noteid"))
    if note_id is None or note_id < 0:
        notes.append("Moodle accepted the note but did not report its id.")
    return {"status": "ok", "course_id": resolved, "note_id": note_id, "notes": notes}


# ---------------------------------------------------------------------------
# 5. a forum favourite
# ---------------------------------------------------------------------------


def toggle_forum_favourite(
    post_id: int, favourite: bool = True, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Favourite (or unfavourite) a forum post.

    This WRITES to Moodle. The flag is PRIVATE — it is the student's own
    list of favourites and nobody else sees it — but it is still a write,
    so it is not exercised against the live sites.

    Moodle has no per-post favourite: `mod_forum_toggle_favourite_state`
    stores the flag against a DISCUSSION. This function therefore takes a
    post id and resolves it to its discussion with
    `mod_forum_get_discussion_post(postid)`, whose `discussionid` is the id
    every forum call wants. (The `id` of a discussion in
    `mod_forum_get_forum_discussions` is the id of its first post and is NOT
    that id — passing it dies with `[unknown] Call to a member function
    get_forum_id() on null`.)

    RETURN SHAPE:
        {
          "status": "ok",
          "post_id": <int>,        # the post that was favourited
          "favourite": <bool>,     # the state that was asked for
          "notes": [<str>, ...],   # including the discussion the flag went
                                  #   onto, because Moodle stores it there
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`.
    """
    if not _valid_cmid(post_id):
        return _error(f"Post {post_id!r} is not a forum post id.", post_id=post_id)

    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001 - a service never raises
        return _error(str(exc), post_id=post_id)

    notes: list[str] = []
    try:
        data = client.call("mod_forum_get_discussion_post", postid=post_id)
    except MoodleError as exc:
        return _error(_reason(exc), post_id=post_id, notes=notes)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), post_id=post_id, notes=notes)

    post = data.get("post") if isinstance(data, dict) else None
    discussion_id = as_int(post.get("discussionid")) if isinstance(post, dict) else None
    if discussion_id is None:
        return _error(
            f"Moodle did not report a discussion for post {post_id}.",
            post_id=post_id,
            notes=notes,
        )
    notes.append(
        f"Moodle has no per-post favourite: the flag went onto the discussion "
        f"(discussion {discussion_id}) that the post belongs to."
    )

    try:
        client.call(
            "mod_forum_toggle_favourite_state",
            discussionid=discussion_id,
            targetstate=bool(favourite),
        )
    except MoodleError as exc:
        return _error(_reason(exc), post_id=post_id, favourite=bool(favourite), notes=notes)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc), post_id=post_id, favourite=bool(favourite), notes=notes)

    return {
        "status": "ok",
        "post_id": post_id,
        "favourite": bool(favourite),
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# 6. what the student has already done in one activity
# ---------------------------------------------------------------------------


def _own_comment(client: Any, cmid: int, modname: str, itemid: int, notes: list[str]) -> dict[str, Any] | None:
    """The student's own comment on an activity, or None."""
    area = _COMMENT_AREAS.get(modname)
    if area is None:
        notes.append(
            f"Moodle has no comment area for {modname or 'this'} activities, so "
            "there is no comment to read."
        )
        return None
    try:
        data = client.call(
            "core_comment_get_comments",
            contextlevel="module",
            instanceid=cmid,
            component=f"mod_{modname}",
            itemid=itemid,
            area=area,
        )
    except MoodleError as exc:
        notes.append(f"Moodle refused to read the comments: {_reason(exc)}")
        return None
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Moodle refused to read the comments: {exc}")
        return None
    rows = data.get("comments") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict):
            continue
        if as_int(row.get("author_id")) == client.userid:
            return {
                "id": as_int(row.get("id")),
                "text": str(row.get("text") or ""),
                "created": as_int(row.get("created")),
            }
    return None


def _own_rating(
    client: Any,
    cmid: int,
    modname: str,
    post: dict[str, Any] | None,
    scale_id: int | None,
    notes: list[str],
) -> int | None:
    """The student's own rating on an activity, or None."""
    area = _RATING_AREAS.get(modname)
    if area is None:
        notes.append(
            f"Moodle cannot rate {modname or 'this'} activities, so there is "
            "no rating to read."
        )
        return None
    if post is None:
        return None
    itemid = as_int(post.get("id"))
    if itemid is None:
        return None
    if not scale_id:
        notes.append("This forum is not rated, so it has no rating to read.")
        return None
    try:
        data = client.call(
            "core_rating_get_item_ratings",
            contextlevel="module",
            instanceid=cmid,
            component=f"mod_{modname}",
            ratingarea=area,
            itemid=itemid,
            scaleid=scale_id,
            sort="rating",
        )
    except MoodleError as exc:
        notes.append(f"Moodle refused to read the ratings: {_reason(exc)}")
        return None
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Moodle refused to read the ratings: {exc}")
        return None
    rows = data.get("ratings") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict):
            continue
        if as_int(row.get("userid")) != client.userid:
            continue
        value = row.get("rating")
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return int(value)
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return None
    return None


def _own_note(client: Any, course_id: int | None, notes: list[str]) -> bool:
    """Whether the student has a note on the course, or None when unknown."""
    if course_id is None:
        return False
    try:
        data = client.call("core_notes_get_course_notes", courseid=course_id)
    except MoodleError as exc:
        notes.append(f"Moodle refused to read the notes: {_reason(exc)}")
        return False
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Moodle refused to read the notes: {exc}")
        return False
    if not isinstance(data, dict):
        return False
    for key in ("personalnotes", "coursenotes"):
        rows = data.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict) and as_int(row.get("usermodified")) == client.userid:
                return True
    return False


def annotation_overview(cmid: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """What the student has already done in one activity.

    This is a READ. It never writes: it asks Moodle what the student has
    done with one activity — its completion state, the student's own
    comment, the student's own rating and the student's own note.

    `cmid` is the course-module id.

    Every part is read separately and a refusal in one part never empties
    the others: an unreadable part is reported in the notes and its value
    is None (or False for the note). On these instances only the
    completion state is readable — Moodle refuses the comment, the rating
    and the note.

    RETURN SHAPE:
        {
          "status": "ok",
          "cmid": <int>,            # the activity
          "completed": <bool|None>, # True when Moodle reports the activity
                                    #   as complete, False when it reports
                                    #   it as not complete, None when Moodle
                                    #   does not track it
          "comment": {<dict>|None}, # the student's own comment:
                                    #   {"id": <int|None>, "text": <str>,
                                    #    "created": <int|None>}
          "rating": <int|None>,     # the student's own rating, or None
          "has_note": <bool>,       # whether the student has a note on the
                                    #   course the activity belongs to
          "notes": [<str>, ...],    # what Moodle would not answer
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`.
    """
    if not _valid_cmid(cmid):
        return _error(f"Activity {cmid!r} is not a course-module id.", cmid=cmid)

    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001 - a service never raises
        return _error(str(exc), cmid=cmid)

    notes: list[str] = []
    activity = _activity(client, cmid, notes)
    if activity is None:
        return _error(notes[0] if notes else f"Activity {cmid} not found", cmid=cmid)

    modname = str(activity.get("modname") or "")
    itemid = as_int(activity.get("instance"))
    course_id = as_int(activity.get("course"))

    completed = _completion_state(client, cmid, notes)

    comment: dict[str, Any] | None = None
    if itemid is None:
        notes.append(f"Moodle did not report an instance id for activity {cmid}.")
    else:
        comment = _own_comment(client, cmid, modname, itemid, notes)

    post = None
    rating: int | None = None
    if modname in _RATING_AREAS:
        forum_id = itemid
        scale_id = _forum_scale(client, forum_id, activity.get("course")) if forum_id else None
        if forum_id is not None:
            post = _forum_post(client, forum_id, notes)
        rating = _own_rating(client, cmid, modname, post, scale_id, notes)

    has_note = _own_note(client, course_id, notes)

    return {
        "status": "ok",
        "cmid": cmid,
        "completed": completed,
        "comment": comment,
        "rating": rating,
        "has_note": has_note,
        "notes": notes,
    }
