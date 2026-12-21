"""Read and vote services for Moodle's `choice` activity — a poll.

`mod_choice` is Moodle's poll: a question with a set of options, one of which
the student picks. The read side tells the dashboard what the options are and
whether the student has already voted; the write side casts a vote.

Everything in `poll_choices` and `polls_overview` is READ-ONLY.
`submit_vote` is the only function here that WRITES, and it is the only one
that calls `mod_choice_submit_choice_response`. `mod_choice_view_choice` and
`mod_choice_delete_choice_responses` are never called: the first is an event
trigger that writes a log row, the second deletes responses.

Moodle facts this module is built on (read from Moodle 4.5's own
`mod/choice/classes/external.php`, `mod/choice/db/services.php` and
`mod/choice/lib.php`, then verified live against school + college,
Moodle 4.5.8, on 2026-10-20):

  * **Both `mod_choice_get_choice_options` and
    `mod_choice_submit_choice_response` want the CHOICE INSTANCE id**, not the
    course-module id. The instance ids are usually small and the
    course-module ids large, so the two id spaces never
    collide and a mistake is easy to miss.
    Passing the cmid where an instance id belongs answers
    `[invalidcoursemodule] Invalid course module ID` — the SAME error a
    genuinely non-existent poll gives. It reads like "that poll does not
    exist" instead of "you used the wrong id space", so the cmid is resolved
    to its instance id before any call is made.

  * **An OPTION id is in the `choice_options` table's own id space** — one
    global sequence across every poll on the site (the option ids of one
    poll can sit next to another poll's). It is NOT the choice's id and NOT the cmid. The only way to
    know that an option id belongs to a poll is to read that poll's options
    and look for it, which is why `submit_vote` reads before it writes.

  * **`responses` is a LIST of option ids**, and it must be sent as an
    indexed array (`responses[0]=4757`). A scalar answers
    `[invalidparameter] Invalid parameter value detected`, and so does a
    missing key, a misspelled key and an extra key — Moodle never says
    which. An empty list is refused the same way, because the request then
    carries no `responses` key at all.
    The one-element list is deliberate: Moodle's own external function
    collapses a single-element array to a scalar before submitting, so a
    one-option vote on a poll that does not allow multiple answers is not
    refused with `multiplenotallowederror`.

  * **A re-vote is a property of the poll, not of the student.**
    `submit_choice_response` submits only when the student has no response
    yet OR the poll has `allowupdate` set; otherwise Moodle answers
    `[missingrequiredcapability] ... allowupdate`. When `allowupdate` IS set,
    Moodle's `choice_user_submit_response` DELETES the student's previous
    answers that are not in the new payload and inserts the new ones — so a
    re-vote replaces the old one rather than adding to it, and on a poll that
    allows multiple answers a one-option vote narrows the student's whole
    selection to that one option.
    A poll with `allowupdate` off refuses a second vote
    once the first has been cast.

  * **The student's own answer comes from the `checked` flag** on each option
    of `mod_choice_get_choice_options`. There is no
    `mod_choice_get_choice_options_response` in Moodle core and none is
    enabled on either instance — the only `mod_choice_*` web services these
    tokens have are `get_choice_options`, `get_choice_results`,
    `get_choices_by_courses`, `submit_choice_response`, `view_choice` and
    `delete_choice_responses`.

  * **A poll that is not open answers with NO options and a warning**
    (`notopenyet` / `expired`), not with an error. The options list is
    therefore empty rather than missing, and the warning is reported in
    `notes`.

  * **`mod_choicegroup` is a DIFFERENT plugin.** Its activities are
    `choicegroup` activities with their own web services
    (`mod_choicegroup_get_choicegroup_options` and friends); they are not
    polls and are refused rather than mis-read as one.

Naming note: inside the returned dicts, `instance` is the poll's OWN instance
id (an int) — the same thing `resolve_activity_module` calls `instance`. It
is NOT the `instance: str` parameter, which names the Moodle site.
"""
from __future__ import annotations

import logging
from typing import Any

from ..instances import get_instance
from ..moodle_client import MoodleError
from ..moodle_service import (
    DEFAULT_INSTANCE,
    as_int,
    resolve_activity_module,
    resolve_course,
)
from ..util import html_to_text

logger = logging.getLogger(__name__)

# The Moodle module type that owns a poll. `choicegroup` is a different
# plugin with a different set of web services.
_POLL_MODNAME = "choice"


def _empty_poll() -> dict[str, Any]:
    """The empty collection that goes with a failure.

    A fresh dict every time: a shared list would let one caller mutate the
    failure shape of every other call.
    """
    return {"options": [], "selected": None}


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
        lines.append(message or "Moodle returned a warning with no message.")
    return lines


def _error(reason: str, **extra: Any) -> dict[str, Any]:
    """The standard failure shape: never an exception, always a reason."""
    return {"status": "error", "reason": reason, "notes": [], **extra}


def _is_checked(value: Any) -> bool:
    """Whether Moodle marked an option as the one the student already chose.

    Moodle's return structure declares `checked` as a boolean, so it arrives
    as `true` / `false`; older builds send `1` / `0`. Both are accepted.
    """
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes"}
    return bool(value)


def _project_options(payload: Any, notes: list[str]) -> tuple[list[dict[str, Any]], int | None]:
    """The poll's options, and the id of the one the student already chose.

    A payload that is not the expected shape is reported as a note and yields
    no options — never an exception.
    """
    if not isinstance(payload, dict):
        notes.append("Moodle answered with an unexpected payload.")
        return [], None
    raw = payload.get("options")
    if raw is None:
        raw = []
    elif not isinstance(raw, list):
        notes.append("Moodle answered with an unexpected 'options' payload.")
        raw = []
    options: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        options.append(
            {
                "id": as_int(item.get("id")),
                "text": html_to_text(item.get("text")) or "",
                "votes": as_int(item.get("countanswers")) or 0,
                "selected": _is_checked(item.get("checked")),
            }
        )
    chosen = [o["id"] for o in options if o["selected"] and o["id"] is not None]
    if len(chosen) > 1:
        notes.append(
            "More than one option is marked as chosen; the first one is "
            "reported as the selection."
        )
    return options, (chosen[0] if chosen else None)


def _options_of(
    client: Any, choice_id: int
) -> tuple[list[dict[str, Any]], int | None, list[str]]:
    """The options of one poll, the chosen option id, and Moodle's warnings.

    Raises `MoodleError` when Moodle refuses the call — the callers decide
    whether that is a failure or a note.
    """
    payload = client.call("mod_choice_get_choice_options", choiceid=int(choice_id))
    notes: list[str] = []
    if isinstance(payload, dict):
        notes.extend(_warning_lines(payload.get("warnings")))
    options, selected = _project_options(payload, notes)
    return options, selected, notes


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


def _poll_activity(client: Any, cmid: int) -> tuple[int, str]:
    """The choice instance id and the name of the poll behind a cmid.

    Raises `ValueError` when the activity cannot be identified, is not a
    poll, or Moodle does not say which poll it is.
    """
    activity = resolve_activity_module(client, int(cmid))
    modname = str(activity.get("modname") or "")
    if modname != _POLL_MODNAME:
        raise ValueError(
            f"Activity {cmid} is a '{modname or 'unknown'}' activity, not a poll. "
            "Moodle's polls are `choice` activities."
        )
    choice_id = as_int(activity.get("instance"))
    if choice_id is None:
        raise ValueError(f"Moodle did not say which poll activity {cmid} is.")
    return choice_id, str(activity.get("name") or "")


# ---------------------------------------------------------------------------
# 1. one poll
# ---------------------------------------------------------------------------


def poll_choices(cmid: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The options of one poll, and whether the student has already voted.

    `cmid` is the poll's course-module id — the id the dashboard's activity
    cards carry. It is resolved to the choice activity's own instance id
    before Moodle is asked anything, because both `mod_choice_get_choice_options`
    and `mod_choice_submit_choice_response` want the INSTANCE id.

    READ-ONLY: this function never votes, and never calls
    `mod_choice_submit_choice_response` or `mod_choice_view_choice`.

    RETURN SHAPE:
        {
          "status": "ok",
          "cmid": <int>,                 # the course-module id that was asked for
          "name": <str>,                 # the poll's title
          "options": [
            {
              "id": <int|None>,         # the option's own id, in the
                                        #   `choice_options` id space
              "text": <str>,             # the option's label, as plain text
              "votes": <int>,            # how many votes it has
              "selected": <bool>,        # True when the student chose it
            }, ...
          ],
          "selected": <int|None>,       # the id of the option the student
                                        #   chose, or None when they have not
          "notes": [<str>, ...],         # Moodle's warnings, and anything
                                        #   that could not be read
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", "cmid": <int>,
    "options": [], "selected": None, "notes": [...]}`.
    """
    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001 - an unconfigured instance is a reason
        return _error(str(exc), cmid=cmid, **_empty_poll())

    try:
        choice_id, name = _poll_activity(client, int(cmid))
    except Exception as exc:  # noqa: BLE001 - an unidentifiable activity is a reason
        return _error(f"Could not identify poll {cmid}: {exc}", cmid=cmid, **_empty_poll())

    try:
        options, selected, notes = _options_of(client, choice_id)
    except MoodleError as exc:
        return _error(_reason(exc), cmid=cmid, **_empty_poll())
    except Exception as exc:  # noqa: BLE001
        logger.warning("poll %s: options unavailable (%s)", cmid, exc)
        return _error(f"Could not read the options of poll {cmid}: {exc}", cmid=cmid,
                      **_empty_poll())

    return {
        "status": "ok",
        "cmid": int(cmid),
        "name": name,
        "options": options,
        "selected": selected,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# 2. cast a vote — THE WRITE
# ---------------------------------------------------------------------------


def submit_vote(cmid: int, option_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Cast the student's vote in a poll. WRITES to Moodle.

    `cmid` is the poll's course-module id; `option_id` is the id of the
    option to choose, as listed by `poll_choices`.

    The option id is validated against the poll's own options BEFORE anything
    is written: an option id that belongs to a different poll is refused
    locally and Moodle is never asked to submit it. (Option ids live in one
    global `choice_options` sequence, so a stale id from another poll would
    otherwise be a real vote on the wrong question.)

    Voting in Moodle is normally a one-off per poll: the student picks one
    option and that is that. Whether a vote may be changed afterwards is a
    property of the poll (`allowupdate`), not of the student. This function
    does not attempt to change a vote that has already been made unless
    Moodle's own web service allows it — when the poll does not allow
    updates, Moodle refuses the submission and the refusal is reported here.
    Note that when Moodle DOES allow an update it replaces the previous
    answer rather than adding to it, and on a poll that allows several
    answers a one-option vote narrows the student's whole selection to that
    one option.

    This is the only function in this module that writes. It is never called
    from `poll_choices` or `polls_overview`.

    RETURN SHAPE:
        {
          "status": "ok",
          "cmid": <int>,                 # the course-module id that was asked for
          "option_id": <int>,            # the option that was voted for
          "selected": <int|None>,       # the option id Moodle stored, read
                                        #   back from its own answer, or None
                                        #   when Moodle reported none
          "notes": [<str>, ...],         # anything worth reporting alongside
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", "cmid": <int>,
    "option_id": <int>, "selected": None, "notes": [...]}`. Nothing is written
    when the option does not belong to the poll.
    """
    choice_option = as_int(option_id)
    if choice_option is None:
        return _error(
            f"Option id {option_id!r} is not a number.",
            cmid=cmid,
            option_id=option_id,
            selected=None,
        )

    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001 - an unconfigured instance is a reason
        return _error(str(exc), cmid=cmid, option_id=option_id, selected=None)

    try:
        choice_id, _name = _poll_activity(client, int(cmid))
    except Exception as exc:  # noqa: BLE001 - an unidentifiable activity is a reason
        return _error(f"Could not identify poll {cmid}: {exc}", cmid=cmid,
                      option_id=option_id, selected=None)

    # READ FIRST: the option has to belong to THIS poll. The option ids of
    # every poll on the site share one sequence, so this check is the only
    # thing standing between a stale id and a vote on the wrong question.
    try:
        options, _selected, notes = _options_of(client, choice_id)
    except MoodleError as exc:
        return _error(_reason(exc), cmid=cmid, option_id=option_id, selected=None)
    except Exception as exc:  # noqa: BLE001
        logger.warning("poll %s: options unavailable (%s)", cmid, exc)
        return _error(
            f"Could not read the options of poll {cmid}: {exc}",
            cmid=cmid,
            option_id=option_id,
            selected=None,
        )

    valid = [o["id"] for o in options if o["id"] is not None]
    if choice_option not in valid:
        return _error(
            f"Option {option_id} is not one of the options of poll {cmid}.",
            cmid=cmid,
            option_id=option_id,
            selected=None,
            notes=notes,
        )

    # THE WRITE. `responses` is a LIST of option ids; Moodle collapses a
    # one-element list to a scalar itself, so a single vote is sent as one
    # element even on a poll that allows several answers.
    try:
        result = client.call(
            "mod_choice_submit_choice_response",
            choiceid=choice_id,
            responses=[choice_option],
        )
    except MoodleError as exc:
        return _error(_reason(exc), cmid=cmid, option_id=option_id, selected=None,
                      notes=notes)
    except Exception as exc:  # noqa: BLE001
        logger.warning("poll %s: vote refused (%s)", cmid, exc)
        return _error(
            f"Could not record the vote in poll {cmid}: {exc}",
            cmid=cmid,
            option_id=option_id,
            selected=None,
            notes=notes,
        )

    # Moodle's own answer carries the rows it stored, so it IS the read-back.
    stored: int | None = None
    answers = result.get("answers") if isinstance(result, dict) else None
    if isinstance(answers, list):
        for answer in answers:
            if isinstance(answer, dict):
                stored = as_int(answer.get("optionid"))
                break
    if stored is None:
        notes.append(
            "Moodle accepted the vote but reported no stored answer; "
            "read the poll again to see what was recorded."
        )

    return {
        "status": "ok",
        "cmid": int(cmid),
        "option_id": choice_option,
        "selected": stored,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# 3. every poll in a course
# ---------------------------------------------------------------------------


def polls_overview(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Every poll in a course, with its options and whether the student voted.

    `course_id` accepts a numeric course id or part of a course code/name.

    The list of polls comes from one `mod_choice_get_choices_by_courses`
    call; the options of each poll come from one
    `mod_choice_get_choice_options` call per poll. A poll whose options
    Moodle will not answer for is reported as a note — it never empties the
    list.

    READ-ONLY: this function never votes.

    RETURN SHAPE:
        {
          "status": "ok",
          "course_id": <int>,
          "polls": [
            {
              "cmid": <int|None>,     # the poll's course-module id
              "instance": <int|None>, # the poll's OWN instance id (NOT the
                                      #   instance/site name)
              "name": <str|None>,     # the poll's title
              "options": [ ...the same option shape as poll_choices... ],
              "selected": <int|None>, # the id of the option the student chose
            }, ...
          ],
          "notes": [<str>, ...],
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>",
    "course_id": <int>, "polls": [], "notes": [...]}`.
    """
    try:
        client = get_instance(instance)
        cid = _resolve_course_id(course_id, instance)
    except Exception as exc:  # noqa: BLE001 - an unknown course is a reason
        return _error(str(exc), course_id=course_id, polls=[])

    try:
        data = client.call("mod_choice_get_choices_by_courses", courseids=[cid])
    except MoodleError as exc:
        return _error(_reason(exc), course_id=cid, polls=[])
    except Exception as exc:  # noqa: BLE001
        logger.warning("polls_overview: listing polls failed: %s", exc)
        return _error(f"Could not list the polls of course {cid}: {exc}",
                      course_id=cid, polls=[])

    notes: list[str] = []
    if isinstance(data, dict):
        notes.extend(_warning_lines(data.get("warnings")))
    raw_polls = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(raw_polls, list):
        notes.append("Moodle answered with an unexpected 'choices' payload.")
        raw_polls = []

    polls: list[dict[str, Any]] = []
    for raw in raw_polls:
        if not isinstance(raw, dict):
            continue
        choice_id = as_int(raw.get("id"))
        if choice_id is None:
            continue
        poll: dict[str, Any] = {
            "cmid": as_int(raw.get("coursemodule")),
            "instance": choice_id,
            "name": raw.get("name"),
            "options": [],
            "selected": None,
        }
        try:
            options, selected, poll_notes = _options_of(client, choice_id)
        except MoodleError as exc:
            notes.append(f"Could not read the options of poll {choice_id}: {_reason(exc)}")
            polls.append(poll)
            continue
        except Exception as exc:  # noqa: BLE001
            notes.append(f"Could not read the options of poll {choice_id}: {exc}")
            polls.append(poll)
            continue
        poll["options"] = options
        poll["selected"] = selected
        notes.extend(poll_notes)
        polls.append(poll)

    return {"status": "ok", "course_id": cid, "polls": polls, "notes": notes}
