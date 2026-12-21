"""Read-only Moodle services for the `feedback` activity (Moodle's survey /
questionnaire module).

Moodle's generic completion tracking is switched off on most of our courses, so
`core_completion_get_activities_completion_status` reports nothing for them and
the only way to answer "what has actually happened in this activity?" is the
activity module's own web services. That is what this module exposes.

Everything here is READ-ONLY. `mod_feedback_launch_feedback`,
`mod_feedback_process_page` and `mod_feedback_submit_feedback` are never
called — submitting a feedback is a write and belongs to a different wave.

Moodle facts this module is built on (read from Moodle 4.5's own
`mod/feedback/classes/external.php` + exporters, and verified live against
school + college, Moodle 4.5.8, on 2026-10-20):

  * `mod_feedback_get_feedbacks_by_courses` takes `courseids` — a LIST of
    COURSE ids. A scalar `courseid` is refused with
    `[invalidparameter] Invalid parameter value detected`.
  * Its answer is `{"feedbacks": [...], "warnings": [...]}` — the collection
    is `feedbacks`, not `feedback`.
  * A course the caller cannot see is a WARNING, not an error:
    `{"item": "course", "itemid": N, "warningcode": "1", "message": "No access
    rights in course context"}`.
  * Each feedback record carries the course-module id under `coursemodule`
    (NOT `cmid`) and the activity's own instance id under `id`.
  * `timeopen` / `timeclose` / `timemodified` are OPTIONAL properties that
    Moodle strips for anybody without `mod/feedback:edititems`, so a student
    never sees them. Whether the activity accepts answers right now has to
    come from `mod_feedback_get_feedback_access_information` (`isopen`).
  * `mod_feedback_get_items` names the question type `typ` (not `type`) and
    returns `options` as a PARAM_ALPHA string, not a list.
  * `mod_feedback_get_last_completed` raises `[not_completed_yet]` when the
    student has not submitted. That is a normal state, not a failure.
  * `mod_feedback_get_analysis` and `mod_feedback_get_responses_analysis` are
    teacher-only (`mod/feedback:viewanalysepage` / `mod/feedback:viewreports`)
    and answer `[nopermission]` for a student.

Naming note: inside the returned dicts, `instance` is the feedback activity's
own instance id (an int) — the same thing `resolve_activity_module` calls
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
    resolve_activity_module,
    resolve_course,
)

logger = logging.getLogger(__name__)

# Moodle error codes that mean "you are not allowed to see this", as opposed
# to "that does not exist" or "that was built wrong". A refusal is a normal
# outcome for a student, so it is reported, never worked around.
_PERMISSION_ERROR_CODES = frozenset(
    {"nopermission", "nopermissions", "accessexception", "requireloginerror"}
)

# The two teacher-only analysis calls and the keys each contributes.
_ANALYSIS_CALLS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "mod_feedback_get_responses_analysis",
        ("attempts", "totalattempts", "anonattempts", "totalanonattempts"),
    ),
    ("mod_feedback_get_analysis", ("completedcount", "itemscount", "itemsdata")),
)

# Question types whose answers are picked from a list of choices. Moodle keeps
# those choices as newline-separated text in the item's `presentation` field.
_CHOICE_ITEM_TYPES = frozenset(
    {"radiogroup", "multiradiogroup", "dropdown", "multiselect"}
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
    """Moodle's `warnings` array as plain sentences.

    Moodle reports a course the caller cannot see as a warning rather than an
    error, so these are surfaced as notes instead of being dropped.
    """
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


def _is_answered(value: Any) -> bool:
    """Whether a stored response value counts as the student having answered.

    Moodle stores "not answered" as an empty value, so an empty string (or an
    empty list) is the only thing that does not count. A stored "0" is a real
    answer — a rating of zero is still an answer.
    """
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip() != ""
    if isinstance(value, (list, tuple, dict)):
        return len(value) > 0
    return True


def _resolve_course_id(course_id: Any, instance: str) -> int:
    """The numeric course id.

    A course name fragment is looked up among the enrolled courses. A number
    that is not one of them is still passed on to Moodle: the caller may have
    access to a course they are not enrolled in, and Moodle answers with a
    warning rather than an error when they do not.
    """
    try:
        return resolve_course(course_id, instance)
    except ValueError:
        if isinstance(course_id, int) or (
            isinstance(course_id, str) and course_id.strip().isdigit()
        ):
            return int(course_id)
        raise


# ---------------------------------------------------------------------------
# 1. the feedback activities in a course
# ---------------------------------------------------------------------------


def _course_feedback_modules(
    course_id: int, instance: str
) -> dict[int, dict[str, Any]]:
    """The course's feedback activities, keyed by their activity instance id.

    `core_course_get_contents` is the one call that carries both the
    course-module id and the activity's own instance id, so it is what the
    listing joins against. It is best-effort: a course whose contents cannot
    be read still yields a listing from Moodle's own records.
    """
    by_instance: dict[int, dict[str, Any]] = {}
    try:
        sections = course_sections(course_id, instance)
    except Exception as exc:  # noqa: BLE001 - the join is best-effort
        logger.info("feedback: course contents for %s unreadable: %s", course_id, exc)
        return by_instance
    for section in sections or []:
        for module in section.get("modules", []) or []:
            if module.get("modname") != "feedback":
                continue
            instance_id = as_int(module.get("instance"))
            if instance_id is None:
                continue
            by_instance[instance_id] = {
                "cmid": as_int(module.get("id")),
                "name": module.get("name"),
            }
    return by_instance


def _access_information(
    client: Any, feedback_id: int | None, notes: list[str]
) -> dict[str, Any]:
    """What the logged-in user may do with a feedback activity.

    This is the only student-visible source for "is it open?" and "have I
    already submitted it?" — Moodle strips `timeopen` / `timeclose` from the
    activity listing for anyone without `mod/feedback:edititems`.
    """
    if feedback_id is None:
        return {}
    try:
        data = client.call(
            "mod_feedback_get_feedback_access_information", feedbackid=feedback_id
        )
    except MoodleError as exc:
        notes.append(
            f"Could not read the access information for feedback {feedback_id}: {_reason(exc)}"
        )
        return {}
    return data if isinstance(data, dict) else {}


def _feedback_entry(
    client: Any,
    record: dict[str, Any],
    joined: dict[int, dict[str, Any]],
    notes: list[str],
) -> dict[str, Any]:
    """One feedback activity, projected onto the keys the dashboard needs."""
    activity_id = as_int(record.get("id"))
    cmid = as_int(record.get("coursemodule"))
    name = record.get("name")

    match = joined.get(activity_id) if activity_id is not None else None
    if match is not None:
        cmid = cmid if cmid is not None else match.get("cmid")
        name = name or match.get("name")

    if name is None and cmid is not None:
        # Moodle's own module resolution is the fallback when the course
        # contents could not be read.
        try:
            resolved = resolve_activity_module(client, cmid)
        except Exception as exc:  # noqa: BLE001 - the name is a nicety
            logger.info("feedback: could not resolve cmid %s: %s", cmid, exc)
            resolved = {}
        name = name or resolved.get("name")
        if activity_id is None:
            activity_id = as_int(resolved.get("instance"))

    entry: dict[str, Any] = {
        "cmid": cmid,
        "instance": activity_id,
        "name": name,
        "anonymous": bool(record.get("anonymous")),
        "completion_status": None,
        "open": None,
        "closed": None,
    }

    access = _access_information(client, activity_id, notes)
    submitted = access.get("isalreadysubmitted")
    is_open = access.get("isopen")
    if submitted is not None:
        entry["completion_status"] = bool(submitted)
    if is_open is not None:
        entry["open"] = bool(is_open)
        entry["closed"] = not bool(is_open)
    return entry


def feedback_activities(
    course_id: Any, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """List the feedback (survey/questionnaire) activities in one course.

    `course_id` accepts a numeric course id or part of a course code/name.

    RETURN SHAPE:
        {
          "status": "ok",
          "course_id": <int>,
          "feedbacks": [
            {
              "cmid": <int|None>,       # course-module id — the activity's id
                                        #   in the course page
              "instance": <int|None>,   # the feedback activity's own instance
                                        #   id (NOT the instance/site name)
              "name": <str|None>,       # the activity's title
              "anonymous": <bool>,      # True when responses are anonymous
              "completion_status": <bool|None>,
                                        #   True when the logged-in user has
                                        #   already submitted this feedback;
                                        #   None when Moodle would not say
              "open": <bool|None>,      # True when the activity accepts
                                        #   answers right now
              "closed": <bool|None>,    # True when it no longer does
            }, ...
          ],
          "notes": [<str>, ...],       # what Moodle would not answer, in
                                        #   plain sentences
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`.
    A course with no feedback activities is NOT an error: it is an empty list.
    """
    try:
        client = get_instance(instance)
        cid = _resolve_course_id(course_id, instance)
    except Exception as exc:  # noqa: BLE001 - a read service never raises
        return _error(str(exc))

    try:
        data = client.call("mod_feedback_get_feedbacks_by_courses", courseids=[cid])
    except MoodleError as exc:
        return _error(_reason(exc), course_id=cid)
    except Exception as exc:  # noqa: BLE001
        logger.warning("feedback_activities: listing failed: %s", exc)
        return _error(f"Could not list the feedback activities: {exc}", course_id=cid)

    notes: list[str] = []
    records: list[Any] = []
    if isinstance(data, dict):
        notes.extend(_warning_lines(data.get("warnings")))
        raw = data.get("feedbacks")
        if isinstance(raw, list):
            records = raw
        elif raw is not None:
            notes.append("Moodle answered with an unexpected 'feedbacks' payload.")
    else:
        notes.append("Moodle answered with an unexpected payload.")

    joined = _course_feedback_modules(cid, instance)
    feedbacks: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            notes.append("Moodle returned a feedback record that was not an object; skipped.")
            continue
        feedbacks.append(_feedback_entry(client, record, joined, notes))

    return {"status": "ok", "course_id": cid, "feedbacks": feedbacks, "notes": notes}


# ---------------------------------------------------------------------------
# 2. the questions in one feedback activity
# ---------------------------------------------------------------------------


def _item_options(item_type: Any, presentation: Any) -> list[str]:
    """The choices a student can pick for one question.

    Moodle keeps a choice item's options as newline-separated text in the
    item's `presentation` field; its own `options` field is a settings string
    that is empty for every item type we care about. Free-text and numeric
    questions have no options, so they get an empty list.
    """
    if item_type not in _CHOICE_ITEM_TYPES:
        return []
    if not isinstance(presentation, str):
        return []
    return [line.strip() for line in presentation.splitlines() if line.strip()]


def _item(raw: dict[str, Any]) -> dict[str, Any]:
    """One feedback question, projected onto the keys the dashboard needs."""
    item_type = raw.get("typ")
    presentation = raw.get("presentation")
    return {
        "id": as_int(raw.get("id")),
        "name": raw.get("name"),
        "type": item_type,
        "required": bool(raw.get("required")),
        "position": as_int(raw.get("position")),
        "options": _item_options(item_type, presentation),
        "presentation": presentation if isinstance(presentation, str) else None,
    }


def feedback_items(
    feedback_id: int, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """The questions in one feedback activity, in the order they are shown.

    `feedback_id` is the feedback activity's own instance id, as reported by
    `feedback_activities`.

    RETURN SHAPE:
        {
          "status": "ok",
          "feedback_id": <int>,
          "items": [
            {
              "id": <int|None>,       # the item id (the same id the answers
                                        #   in feedback_responses are keyed by)
              "name": <str|None>,      # the question text
              "type": <str|None>,      # Moodle's question type: radiogroup,
                                        #   multiradiogroup, dropdown,
                                        #   multiselect, text, textarea,
                                        #   numeric
              "required": <bool>,      # True when the question must be answered
              "position": <int|None>,  # the question's order in the activity
              "options": [<str>, ...],  # the choices, empty when the question
                                        #   has none
              "presentation": <str|None>,
                                        # Moodle's raw choices text, so the
                                        #   split above can be checked
            }, ...
          ],
          "notes": [<str>, ...],
        }

    On a Moodle refusal the result is
    `{"status": "error", "reason": "<moodle code and message>", ...}`.
    An activity the student may not open is NOT an error: Moodle answers 200
    with an empty item list and a warning, which becomes a note.
    """
    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc))
    fid = as_int(feedback_id)

    try:
        data = client.call("mod_feedback_get_items", feedbackid=fid)
    except MoodleError as exc:
        return _error(_reason(exc), feedback_id=fid)
    except Exception as exc:  # noqa: BLE001
        logger.warning("feedback_items: reading items failed: %s", exc)
        return _error(f"Could not read the questions: {exc}", feedback_id=fid)

    notes: list[str] = []
    raw: list[Any] = []
    if isinstance(data, dict):
        notes.extend(_warning_lines(data.get("warnings")))
        listed = data.get("items")
        if isinstance(listed, list):
            raw = listed
        elif listed is not None:
            notes.append("Moodle answered with an unexpected 'items' payload.")
    else:
        notes.append("Moodle answered with an unexpected payload.")

    items = [_item(raw_item) for raw_item in raw if isinstance(raw_item, dict)]
    items.sort(key=lambda i: (i["position"] if i["position"] is not None else 0, i["id"] or 0))
    return {"status": "ok", "feedback_id": fid, "items": items, "notes": notes}


# ---------------------------------------------------------------------------
# 3. the logged-in user's own responses
# ---------------------------------------------------------------------------


def _response_items(
    client: Any, feedback_id: int, notes: list[str]
) -> dict[str, Any]:
    """The answers the student gave, keyed by the feedback item id.

    `mod_feedback_get_last_completed` reports THAT and WHEN the feedback was
    completed but not what was answered; the answers live in
    `mod_feedback_get_finished_responses`, one row per item.
    """
    try:
        data = client.call("mod_feedback_get_finished_responses", feedbackid=feedback_id)
    except MoodleError as exc:
        notes.append(f"Could not read the answers: {_reason(exc)}")
        return {}
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Could not read the answers: {exc}")
        return {}
    rows = data.get("responses") if isinstance(data, dict) else None
    answers: dict[str, Any] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        item = as_int(row.get("item"))
        if item is None:
            continue
        answers[str(item)] = row.get("value")
    return answers


def _last_completed(
    client: Any, feedback_id: int, notes: list[str]
) -> tuple[dict[str, Any] | None, str | None]:
    """The most recent response the student completed, or None.

    Returns the response and, separately, the reason the response could not
    be read at all (None when it could).

    "Not completed yet" and "this feedback is anonymous" are states, not
    failures, so they become notes rather than errors. Any other Moodle
    refusal is a real failure and is handed back to the caller.
    """
    try:
        data = client.call("mod_feedback_get_last_completed", feedbackid=feedback_id)
    except MoodleError as exc:
        code = str(getattr(exc, "errorcode", "") or "").strip().lower()
        if code in ("not_completed_yet", "notcompletedyet"):
            notes.append("You have not completed this feedback yet.")
            return None, None
        if code == "anonymous":
            notes.append(
                "This feedback is anonymous, so Moodle does not report who completed it."
            )
            return None, None
        reason = _reason(exc)
        notes.append(f"Could not read the completed response: {reason}")
        return None, reason
    except Exception as exc:  # noqa: BLE001
        reason = f"{type(exc).__name__}: {exc}"
        notes.append(f"Could not read the completed response: {reason}")
        return None, reason

    completed = data.get("completed") if isinstance(data, dict) else None
    if not isinstance(completed, dict):
        notes.append("Moodle reported no completed response.")
        return None, None
    return (
        {
            "completed_at": as_int(completed.get("timemodified")),
            "items": _response_items(client, feedback_id, notes),
        },
        None,
    )


def _unfinished(
    client: Any, feedback_id: int, notes: list[str]
) -> list[dict[str, Any]]:
    """The answers saved so far in a response the student has not submitted."""
    try:
        data = client.call("mod_feedback_get_unfinished_responses", feedbackid=feedback_id)
    except MoodleError as exc:
        notes.append(f"Could not read the unfinished response: {_reason(exc)}")
        return []
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Could not read the unfinished response: {exc}")
        return []
    rows = data.get("responses") if isinstance(data, dict) else None
    out: list[dict[str, Any]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        out.append(
            {
                "id": as_int(row.get("id")),
                "item": as_int(row.get("item")),
                "value": row.get("value"),
            }
        )
    return out


def feedback_responses(
    feedback_id: int, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """The logged-in user's own responses to one feedback activity.

    `feedback_id` is the feedback activity's own instance id, as reported by
    `feedback_activities`.

    RETURN SHAPE:
        {
          "status": "ok",
          "feedback_id": <int>,
          "completed": {
            "completed_at": <int|None>,   # when the response was submitted
                                          #   (epoch seconds), None when
                                          #   Moodle did not say
            "items": {"<item id>": <value>},
                                          # the answers, keyed by the same item
                                          #   ids feedback_items reports
          } | None,                      # None when there is no completed
                                          #   response (yet)
          "unfinished": [
            {"id": <int|None>, "item": <int|None>, "value": <value>}, ...
          ],                             # the answers saved so far in a response
                                          #   that has not been submitted
          "notes": [<str>, ...],
        }

    "Not completed yet" is a normal state, not an error: it comes back as
    `completed: None` with a note. A Moodle refusal that is neither of those
    is reported as `status: "error"` with the Moodle code in `reason` — the
    function never raises.
    """
    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc))
    fid = as_int(feedback_id)

    notes: list[str] = []
    completed, refusal = _last_completed(client, fid, notes)
    if refusal is not None:
        return {
            "status": "error",
            "feedback_id": fid,
            "completed": None,
            "unfinished": [],
            "reason": refusal,
            "notes": notes,
        }
    unfinished = _unfinished(client, fid, notes)
    return {
        "status": "ok",
        "feedback_id": fid,
        "completed": completed,
        "unfinished": unfinished,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# 4. the aggregate analysis (teacher-only in practice)
# ---------------------------------------------------------------------------


def feedback_analysis(
    feedback_id: int, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """The aggregate analysis of the responses to one feedback activity.

    `feedback_id` is the feedback activity's own instance id.

    The two analysis calls are teacher-only: `mod_feedback_get_analysis` needs
    `mod/feedback:viewanalysepage` and `mod_feedback_get_responses_analysis`
    needs `mod/feedback:viewreports`. A student's token is normally refused
    with `[nopermission]`, and that is the expected outcome for a student —
    it is reported as a refusal, never worked around and never raised.

    RETURN SHAPE:
        {
          "status": "ok" | "error",
          "feedback_id": <int>,
          "analysis": {
            "completedcount": <int>,     # how many responses were completed
            "itemscount": <int>,         # how many questions the activity has
            "itemsdata": [...],           # the per-question analysis
            "attempts": [...],            # the individual responses
            "totalattempts": <int>,
            "anonattempts": [...],        # the anonymous responses
            "totalanonattempts": <int>,
          } | None,
          "reason": "<moodle code and message>",   # only when refused
          "notes": [<str>, ...],
        }

    When Moodle refuses both calls the result is `status: "error"` with
    `analysis: None` and the Moodle code in `reason` — a clean refusal, not a
    crash. A refusal of one call while the other succeeds keeps what was read
    and reports the refusal in the notes.
    """
    try:
        client = get_instance(instance)
    except Exception as exc:  # noqa: BLE001
        return _error(str(exc))
    fid = as_int(feedback_id)

    notes: list[str] = []
    analysis: dict[str, Any] = {}
    refusals: list[str] = []

    for wsfunction, keys in _ANALYSIS_CALLS:
        try:
            data = client.call(wsfunction, feedbackid=fid)
        except MoodleError as exc:
            reason = _reason(exc)
            code = str(getattr(exc, "errorcode", "") or "").strip().lower()
            refusals.append(reason)
            if code in _PERMISSION_ERROR_CODES:
                notes.append(
                    f"{wsfunction} is a teacher-only view and Moodle refused it: {reason}"
                )
            else:
                notes.append(f"{wsfunction} failed: {reason}")
            continue
        except Exception as exc:  # noqa: BLE001
            reason = f"{type(exc).__name__}: {exc}"
            refusals.append(reason)
            notes.append(f"{wsfunction} failed: {reason}")
            continue
        if not isinstance(data, dict):
            notes.append(f"{wsfunction} answered with an unexpected payload.")
            continue
        for key in keys:
            analysis[key] = data.get(key)
        notes.extend(_warning_lines(data.get("warnings")))

    if refusals and not analysis:
        return {
            "status": "error",
            "feedback_id": fid,
            "analysis": None,
            "reason": refusals[0],
            "notes": notes,
        }
    return {
        "status": "ok",
        "feedback_id": fid,
        "analysis": analysis or None,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# 5. one aggregate for the whole course
# ---------------------------------------------------------------------------


def feedback_overview(
    course_id: Any, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """One aggregate for a course: every feedback activity and how far the
    logged-in user got with it.

    `course_id` accepts a numeric course id or part of a course code/name.

    RETURN SHAPE:
        {
          "status": "ok",
          "course_id": <int>,
          "feedbacks": [
            {
              "cmid": <int|None>,       # course-module id
              "name": <str|None>,       # the activity's title
              "completed": <bool>,      # True when the user has submitted it
              "completed_at": <int|None>,
                                        # when they submitted it (epoch
                                        #   seconds), None otherwise
              "answered": <int>,        # how many questions they answered
              "total": <int>,           # how many questions the activity has
            }, ...
          ],
          "notes": [<str>, ...],
        }

    Built on `feedback_activities`, `feedback_items` and `feedback_responses`
    — the listing and the responses are not re-implemented here. One activity
    that cannot be read is noted and the rest of the list still comes back.
    """
    activities = feedback_activities(course_id, instance=instance)
    if activities.get("status") == "error":
        return activities

    notes: list[str] = list(activities.get("notes") or [])
    rows: list[dict[str, Any]] = []

    for entry in activities.get("feedbacks") or []:
        activity_id = entry.get("instance")
        row: dict[str, Any] = {
            "cmid": entry.get("cmid"),
            "name": entry.get("name"),
            "completed": bool(entry.get("completion_status")),
            "completed_at": None,
            "answered": 0,
            "total": 0,
        }
        if activity_id is None:
            rows.append(row)
            continue

        items = feedback_items(activity_id, instance=instance)
        if items.get("status") == "ok":
            row["total"] = len(items.get("items") or [])
        else:
            notes.append(
                f"Could not read the questions of feedback {activity_id}: {items.get('reason')}"
            )

        responses = feedback_responses(activity_id, instance=instance)
        notes.extend(responses.get("notes") or [])
        if responses.get("status") == "error":
            notes.append(
                f"Could not read the responses of feedback {activity_id}: "
                f"{responses.get('reason')}"
            )
        completed = responses.get("completed")
        if completed:
            row["completed"] = True
            row["completed_at"] = completed.get("completed_at")
            row["answered"] = sum(
                1
                for value in (completed.get("items") or {}).values()
                if _is_answered(value)
            )
        rows.append(row)

    return {
        "status": "ok",
        "course_id": activities.get("course_id"),
        "feedbacks": rows,
        "notes": notes,
    }
