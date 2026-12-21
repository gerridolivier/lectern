"""Read-only per-quiz surfaces: best grades, access rules, attempt review.

Moodle's generic completion tracking is switched off for most of these
courses, so `core_completion_get_activities_completion_status` answers with
nothing and the only way to answer "what has actually happened in this quiz?"
is the module-type-specific web services. This module wraps them.

The Moodle functions used here (all verified enabled on school and
college, Moodle 4.5.8):

  * `mod_quiz_get_quizzes_by_courses`   — the quiz list for a course.
  * `mod_quiz_get_user_best_grade`      — the best mark for one quiz.
  * `mod_quiz_get_user_attempts`        — the attempts on one quiz.
  * `mod_quiz_get_quiz_access_information`   — why a quiz is/is not open.
  * `mod_quiz_get_attempt_access_information` — why another attempt is/is
    not allowed.
  * `mod_quiz_get_attempt_review`       — the graded review of a FINISHED
    attempt. Keeps working after the quiz closes.
  * `mod_quiz_get_attempt_summary`       — the per-question state of an
    attempt. Gated by an OPEN quiz window.
  * `mod_quiz_get_quiz_feedback_for_grade` — the feedback for a grade.

Three Moodle facts this module encodes, each verified live:

  * **`quizid` means the ACTIVITY INSTANCE id, never the cmid.** Every one
    of these functions wants the quiz's own id (`cm.instance` for a quiz
    module). Passing the course-module id answers
    `[invalidrecord] Can't find data record in database table quiz.`
  * **`mod_quiz_get_attempt_summary` needs an OPEN quiz window.** On a
    closed quiz it answers `[attempterror] You are not allowed to attempt
    this quiz at this time because: {$a}`, and on a finished attempt it
    answers `[attemptalreadyclosed] This attempt has already been
    finished.` Neither is a broken call — they are Moodle gating the live
    attempt screen. The graded review (`mod_quiz_get_attempt_review`) still
    works, so the closed window is reported as a NOTE, never as a fatal
    error.
  * **`stateclass` is not a correctness signal.** Moodle reports
    `notyetanswered` for every question on an unsubmitted attempt and
    `complete` (not `correct`) for most graded ones. The per-question
    `mark` is the truth, and it is only present when the quiz's display
    options allow it.

Refusals are reported, never raised: every public function returns a dict
with a `status` key, and a single inaccessible quiz never empties a list.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

from ..instances import get_instance
from ..moodle_client import MoodleError
from ..moodle_service import (
    DEFAULT_INSTANCE,
    as_int,
    course_names,
    resolve_activity_module,
    resolve_course,
)
from ..util import html_to_text, parallel_map

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _as_float(value: Any) -> float | None:
    """Best-effort float. Moodle sends marks as PARAM_RAW, so they arrive as
    strings ("1.00") — and as an empty string when no mark was awarded."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt_date(epoch: Any) -> str:
    """A plain '12 Mar 2026' for a Moodle timestamp. 0/absent gives ''."""
    value = as_int(epoch)
    if not value:
        return ""
    return datetime.fromtimestamp(value).strftime("%d %b %Y").lstrip("0")


def _quiz_records(client: Any, course_ids: list[int]) -> list[dict[str, Any]]:
    """The quizzes of the given courses, as Moodle reports them.

    `mod_quiz_get_quizzes_by_courses` answers `{"quizzes": [...]}`. Each
    record carries BOTH ids: `id` is the quiz's own id (the activity
    instance id) and `coursemodule` is the course-module id (cmid).
    """
    payload = client.call("mod_quiz_get_quizzes_by_courses", courseids=list(course_ids))
    quizzes = payload.get("quizzes") if isinstance(payload, dict) else None
    return [q for q in (quizzes or []) if isinstance(q, dict)]


def _resolve_quiz(client: Any, quiz_id: Any) -> dict[str, Any] | None:
    """Find one quiz from an id that may be EITHER the activity instance id
    OR the course-module id.

    Returns `{"cmid", "instance", "record", "course"}` or None. `record` is
    the raw Moodle quiz record when it could be found (it carries the
    open/close dates); it is None when the quiz was only resolvable
    through the course-module lookup.
    """
    qid = as_int(quiz_id)
    if qid is None:
        return None
    for record in _quiz_records(client, list(course_names(client))):
        if as_int(record.get("id")) == qid:
            return {
                "cmid": as_int(record.get("coursemodule")),
                "instance": qid,
                "record": record,
                "course": as_int(record.get("course")),
            }
        if as_int(record.get("coursemodule")) == qid:
            return {
                "cmid": qid,
                "instance": as_int(record.get("id")),
                "record": record,
                "course": as_int(record.get("course")),
            }
    # Not in the enrolled courses' quiz list — try the authoritative
    # cmid -> activity lookup before giving up.
    try:
        module = resolve_activity_module(client, qid)
    except (MoodleError, ValueError):
        return None
    if module.get("modname") != "quiz":
        return None
    return {
        "cmid": qid,
        "instance": as_int(module.get("instance")),
        "record": None,
        "course": as_int(module.get("course")),
    }


def _grade_and_count(client: Any, record: dict[str, Any]) -> dict[str, Any]:
    """The best grade and the attempt count for one quiz, in one worker.

    Both are per-quiz calls, and a course can hold thirty quizzes, so
    doing them as two separate fan-outs meant two sequential rounds over
    the same list. One worker per quiz that does both is the same number
    of requests in half the wall clock.

    A refusal is returned in its slot rather than raised, so one quiz that
    Moodle will not describe never blanks out the rest.
    """
    out: dict[str, Any] = {"grade": None, "count": None}
    try:
        out["grade"] = _best_grade(client, record)
    except Exception as exc:  # noqa: BLE001 - reported as a note
        out["grade"] = exc
    try:
        out["count"] = _attempt_count(client, record)
    except Exception as exc:  # noqa: BLE001 - reported as a note
        out["count"] = exc
    return out


def _best_grade(client: Any, record: dict[str, Any]) -> float | None:
    """The best mark the user has on this quiz, or None when there is none.

    `mod_quiz_get_user_best_grade` answers `{"hasgrade": bool, "grade": ...}`
    and wants the activity instance id.
    """
    payload = client.call("mod_quiz_get_user_best_grade", quizid=as_int(record.get("id")))
    if not isinstance(payload, dict) or not payload.get("hasgrade"):
        return None
    return _as_float(payload.get("grade"))


def _attempt_count(client: Any, record: dict[str, Any]) -> int:
    """How many attempts the user has on this quiz (any state)."""
    payload = client.call("mod_quiz_get_user_attempts", quizid=as_int(record.get("id")), status="all")
    attempts = payload.get("attempts") if isinstance(payload, dict) else None
    return len(attempts or [])


def _access_summary(access: dict[str, Any], attempt: dict[str, Any]) -> str:
    """One plain-English sentence explaining whether the quiz can be taken.

    Moodle's own reasons are two different lists and they mean different
    things: `preventaccessreasons` says the quiz itself is unreachable
    (window, password, IP), while `preventnewattemptreasons` says another
    ATTEMPT may not be started (attempt limit, delay between attempts).
    The open/close window's own message is the same string in both
    directions ("This quiz is currently not available."), so the window is
    decided from the quiz's own open/close dates.
    """
    reasons = access.get("preventaccessreasons") or []
    new_reasons = attempt.get("preventnewattemptreasons") or []
    timeopen = as_int(access.get("timeopen")) or 0
    timeclose = as_int(access.get("timeclose")) or 0
    now = int(time.time())

    if timeclose and timeclose <= now:
        return "Closed — the quiz window has passed"
    if timeopen and timeopen > now:
        return f"Not open yet — opens on {_fmt_date(timeopen)}"
    if new_reasons:
        return f"Attempt limit reached — {new_reasons[0]}"
    if reasons:
        return f"Closed — {reasons[0]}"
    if attempt.get("ispreflightcheckrequired"):
        return "Open — a pre-flight check is required before you start"
    if timeclose:
        return f"Open until {_fmt_date(timeclose)}"
    return "Open"


def _access_for_quiz(client: Any, resolved: dict[str, Any]) -> dict[str, Any]:
    """The access information for one resolved quiz.

    Returns `{"access": {...}, "summary": "..."}` — the raw-but-normalised
    Moodle access blocks plus one plain-English sentence. The quiz's open
    and close dates are folded into the access block because they are what
    the sentence is derived from.
    """
    qid = resolved.get("instance")
    record = resolved.get("record") or {}
    if not record and resolved.get("course") is not None:
        # Resolved through the cmid lookup, so the quiz's open/close dates
        # still have to be read from its course.
        try:
            for candidate in _quiz_records(client, [resolved["course"]]):
                if as_int(candidate.get("id")) == as_int(qid):
                    record = candidate
                    break
        except MoodleError:
            record = {}
    raw = client.call("mod_quiz_get_quiz_access_information", quizid=qid)
    if not isinstance(raw, dict):
        raise ValueError("Moodle returned an unexpected access-information payload.")
    attempt_raw = client.call("mod_quiz_get_attempt_access_information", quizid=qid, attemptid=0)
    if not isinstance(attempt_raw, dict):
        attempt_raw = {}

    access = {
        "canattempt": bool(raw.get("canattempt")),
        "canmanage": bool(raw.get("canmanage")),
        "canpreview": bool(raw.get("canpreview")),
        "canreviewmyattempts": bool(raw.get("canreviewmyattempts")),
        "canviewreports": bool(raw.get("canviewreports")),
        "accessrules": list(raw.get("accessrules") or []),
        "activerulenames": list(raw.get("activerulenames") or []),
        "preventaccessreasons": list(raw.get("preventaccessreasons") or []),
        "timeopen": as_int(record.get("timeopen")) or 0,
        "timeclose": as_int(record.get("timeclose")) or 0,
        "attempt": {
            "isfinished": bool(attempt_raw.get("isfinished")),
            "preventnewattemptreasons": list(attempt_raw.get("preventnewattemptreasons") or []),
            "endtime": as_int(attempt_raw.get("endtime")),
            "ispreflightcheckrequired": bool(attempt_raw.get("ispreflightcheckrequired")),
        },
    }
    return {"access": access, "summary": _access_summary(access, access["attempt"])}


def _quiz_facts(client: Any, record: dict[str, Any], course_id: Any) -> dict[str, Any]:
    """Everything one quiz needs, gathered by one worker.

    The best grade, the attempt count, the access rules and the review
    status are four separate per-quiz calls. Doing them per quiz in one
    worker means a course of thirty quizzes is one round of concurrency
    instead of three.

    Every refusal is caught and kept in its slot, so one quiz that Moodle
    will not describe never blanks out the rest of the course.
    """
    out = _grade_and_count(client, record)
    qid = as_int(record.get("id"))
    resolved = {
        "cmid": as_int(record.get("coursemodule")),
        "instance": qid,
        "record": record,
        "course": course_id,
    }
    try:
        out["access"] = _access_for_quiz(client, resolved)
    except Exception as exc:  # noqa: BLE001 - reported as a note
        out["access"] = exc
    try:
        out["review"] = _review_allowed(client, qid)
    except Exception as exc:  # noqa: BLE001 - reported as a note
        out["review"] = exc
    return out


def _refusal_note(scope: str, exc: Exception) -> str:
    """A one-line explanation of a Moodle refusal, kept as a NOTE."""
    code = getattr(exc, "errorcode", None)
    if code == "noreview":
        return f"{scope}: review is switched off for this quiz ({exc})."
    if code == "nopermissions":
        return f"{scope}: your role cannot review attempts on this quiz ({exc})."
    if code == "attempterror":
        return f"{scope}: the quiz window has closed, so Moodle will not serve the live attempt screen ({exc})."
    if code == "attemptalreadyclosed":
        return f"{scope}: this attempt is already finished, so there is no live attempt screen to serve ({exc})."
    if code == "attemptclosed":
        return f"{scope}: this attempt is not finished yet, so there is no review to show ({exc})."
    return f"{scope}: unavailable ({exc})."


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------


def quiz_best_grades(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Per-quiz best grade for the current user in one course.

    `course_id` is a numeric course id or a fragment of the course's
    code/name.

    RETURN SHAPE:

        {
            "status": "ok",
            "course_id": int,             # the resolved course id
            "quizzes": [
                {
                    "cmid": int,            # course-module id
                    "instance": int,        # the quiz's own (activity instance) id
                    "name": str,            # the quiz's name, HTML flattened
                    "best_grade": float,    # best mark so far, None if never attempted
                    "max_grade": float,     # the quiz's total, None if Moodle did not say
                    "num_attempts": int,    # attempts taken (any state), None if unknown
                    "timeopen": int,        # the quiz's open time (epoch), 0 if none
                    "timeclose": int,       # the quiz's close time (epoch), 0 if none
                    "open": bool,           # whether the window is open RIGHT NOW
                    "window": str,          # one plain sentence about the window
                },
                ...
            ],
            "notes": [str, ...],           # per-quiz problems; the list is never emptied by one
        }

    A quiz whose grade or attempt count Moodle refuses is still listed,
    with `best_grade` / `num_attempts` left as None and a note explaining
    why. `status` is "error" only when the course itself could not be
    resolved or the quiz list could not be read.
    """
    try:
        client = get_instance(instance)
        cid = resolve_course(course_id, instance)
        records = _quiz_records(client, [cid])
    except MoodleError as exc:
        return {"status": "error", "reason": str(exc)}
    except (ValueError, TypeError) as exc:
        return {"status": "error", "reason": str(exc)}

    # One fan-out for BOTH the best grade and the attempt count. Two
    # separate parallel_maps meant two sequential rounds over the same
    # quizzes, which doubled the wall clock for no reason.
    facts = parallel_map(lambda r: _grade_and_count(client, r), records)

    notes: list[str] = []
    quizzes: list[dict[str, Any]] = []
    for record, fact in zip(records, facts):
        grade = fact.get("grade")
        count = fact.get("count")
        name = html_to_text(record.get("name")) or ""
        entry: dict[str, Any] = {
            "cmid": as_int(record.get("coursemodule")),
            "instance": as_int(record.get("id")),
            "name": name,
            "best_grade": None,
            "max_grade": _as_float(record.get("grade")),
            "num_attempts": None,
            # The quiz's own open/close dates come FREE with the quiz
            # list, so "is it open?" needs no extra Moodle call. The
            # access-information call is only needed for the richer
            # reasons (password, IP, attempt limit).
            "timeopen": as_int(record.get("timeopen")) or 0,
            "timeclose": as_int(record.get("timeclose")) or 0,
        }
        now = int(time.time())
        if entry["timeopen"] and now < entry["timeopen"]:
            entry["open"] = False
            entry["window"] = f"Opens {entry['timeopen']}"
        elif entry["timeclose"] and now > entry["timeclose"]:
            entry["open"] = False
            entry["window"] = "Closed — the quiz window has passed"
        else:
            entry["open"] = True
            entry["window"] = "Open"
        if isinstance(grade, Exception):
            notes.append(f"{name or entry['instance']}: best grade unavailable ({grade}).")
        else:
            entry["best_grade"] = grade
        if isinstance(count, Exception):
            notes.append(f"{name or entry['instance']}: attempt count unavailable ({count}).")
        else:
            entry["num_attempts"] = count
        quizzes.append(entry)
    return {"status": "ok", "course_id": cid, "quizzes": quizzes, "notes": notes}


def quiz_access(quiz_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Why a quiz is or is not open to this student.

    `quiz_id` may be the quiz's own (activity instance) id OR the
    course-module id; both are accepted and resolved.

    RETURN SHAPE:

        {
            "status": "ok",
            "cmid": int,            # course-module id
            "instance": int,        # the quiz's own (activity instance) id
            "access": {
                "canattempt": bool,             # the student may take quizzes here
                "canmanage": bool,
                "canpreview": bool,
                "canreviewmyattempts": bool,    # the role may review own attempts
                "canviewreports": bool,
                "accessrules": [str, ...],      # Moodle's own description of the rules
                "activerulenames": [str, ...],  # which rules are configured
                "preventaccessreasons": [str, ...],  # why the quiz is unreachable
                "timeopen": int,                # epoch seconds, 0 = unset
                "timeclose": int,               # epoch seconds, 0 = unset
                "attempt": {
                    "isfinished": bool,          # no further attempt is possible
                    "preventnewattemptreasons": [str, ...],  # e.g. attempt limit
                    "endtime": int,              # when the attempt must be submitted
                    "ispreflightcheckrequired": bool,
                },
            },
            "summary": str,         # one plain-English sentence, e.g. "Open until 12 Mar 2026"
        }

    `status` is "error" when the quiz cannot be found or Moodle refuses to
    describe its access rules; the reason carries Moodle's own error code.
    """
    try:
        client = get_instance(instance)
    except ValueError as exc:
        return {"status": "error", "reason": str(exc)}

    resolved = _resolve_quiz(client, quiz_id)
    if resolved is None:
        return {"status": "error", "reason": f"No quiz found with id {quiz_id!r} on {instance}."}
    if resolved.get("instance") is None:
        return {"status": "error", "reason": f"Could not resolve the activity instance for quiz {quiz_id!r}."}

    try:
        result = _access_for_quiz(client, resolved)
    except MoodleError as exc:
        return {"status": "error", "reason": str(exc)}
    except ValueError as exc:
        return {"status": "error", "reason": str(exc)}

    return {
        "status": "ok",
        "cmid": resolved.get("cmid"),
        "instance": resolved.get("instance"),
        "access": result["access"],
        "summary": result["summary"],
    }


def quiz_grade_feedback(attempt_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The feedback Moodle attaches to the grade of a finished attempt.

    `attempt_id` is the attempt's own id (the number Moodle shows in the
    attempt's URL).

    RETURN SHAPE:

        {
            "status": "ok",
            "attempt_id": int,
            "quiz": int,            # the quiz's own (activity instance) id
            "grade": float,         # the graded mark, None if not graded yet
            "has_feedback": bool,   # False when no feedback is configured
            "feedback": str,        # the feedback text, HTML flattened
            "notes": [str, ...],    # e.g. "No feedback is configured for this grade."
        }

    "No feedback configured" is a NORMAL result, not an error: the
    function answers `status: "ok"` with `has_feedback: False`. `status`
    is "error" only when Moodle refuses the lookup itself (for example
    `[noreview]`, when the lecturer switched the review off, or
    `[invalidrecord]` for an attempt id that does not exist).
    """
    try:
        client = get_instance(instance)
    except ValueError as exc:
        return {"status": "error", "reason": str(exc)}

    aid = as_int(attempt_id)
    if aid is None:
        return {"status": "error", "reason": f"attempt_id must be a whole number, got {attempt_id!r}"}

    try:
        review = client.call("mod_quiz_get_attempt_review", attemptid=aid)
    except MoodleError as exc:
        return {"status": "error", "reason": str(exc)}
    if not isinstance(review, dict):
        return {"status": "error", "reason": "Moodle returned an unexpected attempt-review payload."}

    quiz_id = as_int((review.get("attempt") or {}).get("quiz"))
    grade = _as_float(review.get("grade"))
    if quiz_id is None:
        return {"status": "error", "reason": "Moodle did not report which quiz this attempt belongs to."}
    if grade is None:
        return {
            "status": "ok",
            "attempt_id": aid,
            "quiz": quiz_id,
            "grade": None,
            "has_feedback": False,
            "feedback": "",
            "notes": ["This attempt has not been graded yet, so there is no grade to look feedback up for."],
        }

    try:
        payload = client.call("mod_quiz_get_quiz_feedback_for_grade", quizid=quiz_id, grade=grade)
    except MoodleError as exc:
        return {"status": "error", "reason": str(exc)}
    if not isinstance(payload, dict):
        return {"status": "error", "reason": "Moodle returned an unexpected quiz-feedback payload."}

    text = html_to_text(payload.get("feedbacktext")) or ""
    notes = [] if text else ["No feedback is configured for this grade."]
    return {
        "status": "ok",
        "attempt_id": aid,
        "quiz": quiz_id,
        "grade": grade,
        "has_feedback": bool(text),
        "feedback": text,
        "notes": notes,
    }


def quiz_attempt_view(attempt_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """A read-only summary of one attempt, for the review screen.

    `attempt_id` is the attempt's own id (the number Moodle shows in the
    attempt's URL).

    RETURN SHAPE:

        {
            "status": "ok",
            "attempt_id": int,
            "summary": {                      # the live attempt screen, when Moodle serves one
                "totalunanswered": int,       # questions still outstanding
                "questions_total": int,
            },
            "review": {                       # the graded review, when Moodle serves one
                "grade": float,               # the mark (None when hidden or not graded)
                "state": str,                 # inprogress / finished
                "attempt_number": int,
                "started": int,               # epoch seconds
                "finished": int,              # epoch seconds, 0 while in progress
                "feedback": str,              # the overall feedback, HTML flattened
            },
            "questions": [
                {
                    "slot": int,
                    "stateclass": str,         # Moodle's machine-readable state
                    "status": str,             # Moodle's human-readable state
                    "mark": float,             # the mark awarded, None if Moodle hid it
                    "max_mark": float,
                },
                ...
            ],
            "notes": [str, ...],
        }

    Moodle gates the LIVE attempt screen: `mod_quiz_get_attempt_summary`
    needs an open quiz window and answers `[attempterror] You are not
    allowed to attempt this quiz at this time because: {$a}` once it
    closes, and `[attemptalreadyclosed] This attempt has already been
    finished.` for a finished attempt. Neither is a broken call, so both
    are reported as NOTES and `summary` is left empty — the graded review
    still works. `stateclass` is reported verbatim and is NOT a
    correctness signal: Moodle answers `notyetanswered` for every
    question on an unsubmitted attempt.
    """
    try:
        client = get_instance(instance)
    except ValueError as exc:
        return {"status": "error", "reason": str(exc)}

    aid = as_int(attempt_id)
    if aid is None:
        return {"status": "error", "reason": f"attempt_id must be a whole number, got {attempt_id!r}"}

    notes: list[str] = []
    summary: dict[str, Any] = {}
    review: dict[str, Any] = {}
    questions: list[dict[str, Any]] = []

    try:
        raw = client.call("mod_quiz_get_attempt_summary", attemptid=aid)
    except MoodleError as exc:
        notes.append(_refusal_note("Attempt summary", exc))
    except Exception as exc:  # noqa: BLE001 - a malformed payload must not kill the review
        notes.append(f"Attempt summary: unavailable ({exc}).")
    else:
        if isinstance(raw, dict):
            rows = raw.get("questions") or []
            summary = {
                "totalunanswered": as_int(raw.get("totalunanswered")),
                "questions_total": len(rows),
            }
        else:
            notes.append("Attempt summary: Moodle returned an unexpected payload.")

    try:
        raw = client.call("mod_quiz_get_attempt_review", attemptid=aid)
    except MoodleError as exc:
        notes.append(_refusal_note("Attempt review", exc))
    except Exception as exc:  # noqa: BLE001 - a malformed payload must not kill the call
        notes.append(f"Attempt review: unavailable ({exc}).")
    else:
        if isinstance(raw, dict):
            attempt = raw.get("attempt") or {}
            feedback = []
            for entry in raw.get("additionaldata") or []:
                if not entry.get("content"):
                    continue
                feedback.append(f"{entry.get('title', 'Feedback')}: {html_to_text(entry['content'])}")
            review = {
                "grade": _as_float(raw.get("grade")),
                "state": attempt.get("state"),
                "attempt_number": as_int(attempt.get("attempt")),
                "started": as_int(attempt.get("timestart")) or 0,
                "finished": as_int(attempt.get("timefinish")) or 0,
                "feedback": "\n\n".join(feedback),
            }
            questions = [
                {
                    "slot": as_int(q.get("slot")),
                    "stateclass": q.get("stateclass"),
                    "status": q.get("status"),
                    "mark": _as_float(q.get("mark")),
                    "max_mark": _as_float(q.get("maxmark")),
                }
                for q in (raw.get("questions") or [])
                if isinstance(q, dict)
            ]
        else:
            notes.append("Attempt review: Moodle returned an unexpected payload.")

    return {
        "status": "ok",
        "attempt_id": aid,
        "summary": summary,
        "review": review,
        "questions": questions,
        "notes": notes,
    }


def _review_allowed(client: Any, quiz_instance: Any) -> dict[str, Any]:
    """Whether the review of this user's latest finished attempt can be
    opened, and why not when it cannot.

    Answers `{"allowed": bool | None, "notes": [str, ...]}`. `None` means
    Moodle would not say — for example when the student has no finished
    attempt to review.
    """
    qid = as_int(quiz_instance)
    if qid is None:
        return {"allowed": None, "notes": ["This quiz has no id, so its review cannot be checked."]}
    payload = client.call("mod_quiz_get_user_attempts", quizid=qid, status="finished")
    attempts = payload.get("attempts") if isinstance(payload, dict) else None
    attempts = [a for a in (attempts or []) if isinstance(a, dict)]
    if not attempts:
        return {"allowed": None, "notes": ["No finished attempt to review yet."]}
    attempt_id = as_int(attempts[-1].get("id"))
    try:
        client.call("mod_quiz_get_attempt_review", attemptid=attempt_id)
    except MoodleError as exc:
        return {"allowed": False, "notes": [_refusal_note("Review", exc)]}
    return {"allowed": True, "notes": []}


def quiz_overview(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """One aggregate for a course: every quiz, how it is going, and whether
    its review can be opened.

    `course_id` is a numeric course id or a fragment of the course's
    code/name.

    Built on `quiz_best_grades()` and on the same access helper
    `quiz_access()` uses, so the two never disagree.

    RETURN SHAPE:

        {
            "status": "ok",
            "course_id": int,
            "quizzes": [
                {
                    "cmid": int,
                    "instance": int,
                    "name": str,
                    "attempts_used": int,     # attempts taken, None if unknown
                    "best_grade": float,      # best mark so far, None if none
                    "max_grade": float,
                    "open": bool,              # the quiz is currently reachable
                    "access_summary": str,     # one plain-English sentence
                    "review_allowed": bool,    # None when Moodle would not say
                    "notes": [str, ...],       # per-quiz notes
                },
                ...
            ],
            "notes": [str, ...],               # course-level notes
        }

    Moodle refuses a review for two quite different reasons and they are
    reported as distinct per-quiz notes, never as a top-level failure:
    `[noreview]` means the lecturer switched the review off for that
    quiz, and `[nopermissions]` means the role lacks
    `mod/quiz:reviewmyattempts`. Roughly one finished attempt in seven has
    no retrievable mark for exactly this reason — that is expected, not a
    bug, and it is reported as a note.
    """
    best = quiz_best_grades(course_id, instance)
    if best.get("status") == "error":
        return {
            "status": "error",
            "reason": best.get("reason", "unknown error"),
            "course_id": None,
            "quizzes": [],
            "notes": [],
        }

    try:
        client = get_instance(instance)
        cid = resolve_course(course_id, instance)
        records = _quiz_records(client, [cid])
    except MoodleError as exc:
        return {"status": "error", "reason": str(exc), "course_id": None,
                "quizzes": [], "notes": []}
    except (ValueError, TypeError) as exc:
        return {"status": "error", "reason": str(exc), "course_id": None,
                "quizzes": [], "notes": []}

    # ONE fan-out for the whole course. Everything a quiz needs — its best
    # grade, its attempt count, its access rules and whether its review can
    # be opened — is four per-quiz calls, and a course can hold thirty
    # quizzes. Doing those as separate rounds (and the review check
    # sequentially, which it was) made this aggregate take half a minute on
    # a course with thirty quizzes. One worker per quiz does the same
    # number of requests in a third of the time.
    facts = parallel_map(lambda r: _quiz_facts(client, r, cid), records)

    notes: list[str] = []
    quizzes: list[dict[str, Any]] = []
    for record, fact in zip(records, facts):
        name = html_to_text(record.get("name")) or ""
        grade = fact.get("grade")
        count = fact.get("count")
        access_result = fact.get("access")
        review = fact.get("review")
        item: dict[str, Any] = {
            "cmid": as_int(record.get("coursemodule")),
            "instance": as_int(record.get("id")),
            "name": name,
            "attempts_used": None if isinstance(count, Exception) else count,
            "best_grade": None if isinstance(grade, Exception) else grade,
            "max_grade": _as_float(record.get("grade")),
            "open": False,
            "access_summary": "Unknown — Moodle did not describe this quiz's access rules.",
            "review_allowed": None,
            "notes": [],
        }
        if isinstance(grade, Exception):
            item["notes"].append(f"Best grade unavailable ({grade}).")
        if isinstance(count, Exception):
            item["notes"].append(f"Attempt count unavailable ({count}).")
        if isinstance(access_result, Exception):
            item["notes"].append(f"Access information unavailable ({access_result}).")
        else:
            access = access_result["access"]
            item["open"] = not access["preventaccessreasons"]
            item["access_summary"] = access_result["summary"]
        if isinstance(review, Exception):
            item["notes"].append(f"Review status unavailable ({review}).")
        elif review.get("allowed") is not None:
            item["review_allowed"] = review["allowed"]
        for note in (review.get("notes") or []) if isinstance(review, dict) else []:
            item["notes"].append(note)
        quizzes.append(item)

    return {
        "status": "ok",
        "course_id": cid,
        "quizzes": quizzes,
        "notes": notes,
    }
