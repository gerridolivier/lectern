"""Cross-family rollup: one row per activity saying what the student did in it.

Each family module (`quiz_extras`, `progress`, `submissions`, `feedback`,
`social`) answers the same question for its own activity types, but with its
own vocabulary and its own keys. This module joins them by cmid so the
dashboard can put a single state line on every activity card in a course.

The join is deliberately cheap. Every family exposes a per-COURSE aggregate
(about five Moodle calls each), and this module joins those — it never calls
Moodle per activity. A course with a hundred activities costs the same handful
of calls as a course with ten.

The state vocabulary is deliberately small, because the UI renders it as a
chip and a sentence:

    graded        Moodle has a mark for it
    submitted     handed in, not marked yet
    completed     finished, and no mark is expected
    in_progress   started, not finished
    not_started   nothing done yet
    unknown       Moodle would not say

"unknown" is a real answer, not a failure. Moodle's generic completion
tracking is switched off for most of these courses, so a family that has no
per-activity API for a given activity type simply says nothing about it.

Every public function returns a dict with a "status" key and never raises.
"""

from __future__ import annotations

import logging
from typing import Any

from ..moodle_service import (
    DEFAULT_INSTANCE,
    course_names,
    enrolled_courses,
    get_course_contents,
    list_assignments_detailed,
    resolve_course,
)
from ..sites import connection_revision
from ..util import parallel_map, ttl_cache
from .feedback import feedback_overview
from .progress import h5p_attempts, lesson_progress, scorm_progress
from .quiz_extras import quiz_best_grades, quiz_overview
from .social import social_overview
from .submissions import submissions_overview

logger = logging.getLogger(__name__)

# The state vocabulary, most informative first. A family that reports one of
# these is used as-is; anything else is normalised through _normalise_state.
STATES = ("graded", "submitted", "completed", "in_progress", "not_started", "unknown")

_STATE_ALIASES = {
    "not attempted": "not_started",
    "not attempted yet": "not_started",
    "not_submitted": "not_started",
    "not started": "not_started",
    "none": "not_started",
    "never attempted": "not_started",
    "in progress": "in_progress",
    "inprogress": "in_progress",
    "started": "in_progress",
    "finished": "completed",
    "done": "completed",
    "graded": "graded",
    "submitted": "submitted",
    "not_submitted_draft": "submitted",
    "draft": "submitted",
}


def _normalise_state(value: Any) -> str:
    """Map a family's own word for a state onto the shared vocabulary.

    An unrecognised word becomes "unknown" rather than being passed through —
    the UI only knows the six states above, and a stray word would render as
    an undefined chip.

    The lookup tries both the underscored and the spaced spelling, because
    families disagree: one says "not_submitted", another says "not
    attempted", a third says "not attempted".
    """
    if value is None:
        return "unknown"
    text = str(value).strip().lower().replace("-", " ").replace(" ", "_")
    if text in STATES:
        return text
    for candidate in (text, text.replace("_", " ")):
        if candidate in _STATE_ALIASES:
            return _STATE_ALIASES[candidate]
    return "unknown"


def _rows(result: Any, key: str) -> list[dict[str, Any]]:
    """The list under `key` of a family result, or [] for anything else.

    A family that errored, or answered with a shape we do not recognise,
    contributes nothing rather than breaking the join.
    """
    if not isinstance(result, dict):
        return []
    if result.get("status") == "error":
        return []
    value = result.get(key)
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def _notes(result: Any) -> list[str]:
    if not isinstance(result, dict):
        return []
    notes = result.get("notes")
    return [str(n) for n in notes] if isinstance(notes, list) else []


def _cmid(value: Any) -> str:
    """A cmid as a string key, so 844327 and "844327" join."""
    if value is None:
        return ""
    return str(value)


def _course_activities(course_id: Any, instance: str) -> list[dict[str, Any]]:
    """The course's activities, as {cmid, name, modname} rows.

    The course contents are the spine of the rollup: every activity in the
    course gets a row, even when no family knows anything about it.
    """
    activities: list[dict[str, Any]] = []
    try:
        sections = get_course_contents(course_id, instance=instance)
    except Exception as exc:  # noqa: BLE001 - a read service never raises
        logger.warning("overview: could not read the course contents: %s", exc)
        return activities
    for section in sections:
        for module in section.get("modules") or []:
            activities.append(
                {
                    "cmid": module.get("id"),
                    "name": module.get("name"),
                    "modname": module.get("modname"),
                }
            )
    return activities


@ttl_cache(300, scope=lambda course_id, instance=DEFAULT_INSTANCE: connection_revision(instance))
def course_activity_state(
    course_id: Any, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """What the student has actually done in every activity of one course.

    `course_id` accepts a numeric id or part of a course code/name.

    RETURN SHAPE:

        {
          "status": "ok",
          "course_id": <int>,
          "activities": [
            {
              "cmid": <int>,
              "name": <str>,
              "modname": <str>,
              "state": <str>,      # one of STATES
              "detail": <str>,     # one short human sentence, may be ""
              "source": <str>,     # which family knew about it
            }, ...
          ],
          "counts": {"graded": 2, "not_started": 5, ...},
          "notes": [<str>, ...],
        }

    `counts` is a tally over the six states, so the UI can say "3 of 12
    activities done" without counting in the browser. `notes` carries what
    Moodle would not answer, in plain sentences.
    """
    notes: list[str] = []
    try:
        cid = resolve_course(course_id, instance)
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "reason": str(exc)}

    activities = _course_activities(cid, instance)
    if not activities:
        return {
            "status": "ok",
            "course_id": cid,
            "activities": [],
            "counts": {state: 0 for state in STATES},
            "notes": ["This course has no activities the dashboard can see."],
        }

    # cmid -> row, seeded from the course contents.
    by_cmid: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for activity in activities:
        key = _cmid(activity.get("cmid"))
        if not key:
            continue
        if key not in by_cmid:
            by_cmid[key] = {
                "cmid": activity.get("cmid"),
                "name": activity.get("name"),
                "modname": activity.get("modname"),
                "state": "unknown",
                "detail": "",
                "source": "",
            }
            order.append(key)

    def apply(rows: list[dict[str, Any]], source: str, state_of: Any, detail_of: Any) -> None:
        for row in rows:
            key = _cmid(row.get("cmid"))
            target = by_cmid.get(key)
            if target is None:
                continue
            state = _normalise_state(state_of(row))
            if state == "unknown" and target["state"] != "unknown":
                # Another family already knew more than this one does.
                continue
            target["state"] = state
            target["source"] = source
            detail = detail_of(row)
            if detail:
                target["detail"] = detail

    # Every family is read SEQUENTIALLY, and deliberately so. Reading them
    # concurrently was tried and made things WORSE (61s on one large
    # course against 45s sequential): six families fanning out at once saturates
    # Moodle's own workers, and the per-request latency on a shared
    # academic server rises faster than the parallelism saves. The win is
    # INSIDE each family, where the fan-out is over one kind of activity.
    def _read(spec: tuple[str, Any, str]) -> Any:
        _source, fn, _key = spec
        if _source == "scorm":
            # The rollup only needs "is this package finished?" and the
            # score, both of which come from the committed cmi data. The
            # per-SCO raw track read is a second copy of the same data
            # and costs one Moodle call per SCO — forty-odd calls on a
            # course with a dozen packages, for nothing the rollup uses.
            return fn(cid, instance=instance, include_tracks=False)
        return fn(cid, instance=instance)

    specs: tuple[tuple[str, Any, str], ...] = (
        ("quiz", quiz_best_grades, "quizzes"),
        ("feedback", feedback_overview, "feedbacks"),
        ("submission", submissions_overview, "activities"),
        ("lesson", lesson_progress, "lessons"),
        ("h5p", h5p_attempts, "activities"),
        ("scorm", scorm_progress, "scorms"),
    )
    fetched = dict(zip((s[0] for s in specs), parallel_map(_read, list(specs), max_workers=1)))

    # The assignment detail is a whole-site listing, filtered to this
    # course below. It is read alongside the families rather than after
    # them, for the same reason.
    def _read_assignments() -> Any:
        return list_assignments_detailed(instance=instance)

    assignment_result = parallel_map(lambda _: _read_assignments(), [None])[0]

    # --- quizzes -----------------------------------------------------------
    # `quiz_best_grades` is the CHEAP path: two Moodle calls per quiz, and
    # the quiz's open/close dates come free with the quiz list.
    # `quiz_overview` costs four per quiz (it also asks Moodle for the
    # access rules) and took half a minute on a course with thirty
    # quizzes — far too slow for a page render. The richer access reasons
    # are still one call away through /api/quizzes/access.
    quiz_result = fetched["quiz"]
    notes.extend(_notes(quiz_result))

    def quiz_state(row: dict[str, Any]) -> str:
        if row.get("best_grade") is not None:
            return "graded"
        used = row.get("num_attempts")
        if isinstance(used, int) and used > 0:
            return "in_progress"
        return "not_started"

    def quiz_detail(row: dict[str, Any]) -> str:
        best = row.get("best_grade")
        maximum = row.get("max_grade")
        if best is not None:
            return f"Best {best:g}/{maximum:g}" if isinstance(maximum, (int, float)) else f"Best {best:g}"
        window = row.get("window")
        return str(window) if window else ""

    apply(_rows(quiz_result, "quizzes"), "quiz", quiz_state, quiz_detail)

    # --- assignments (wave 1) ---------------------------------------------
    if isinstance(assignment_result, dict):
        notes.extend(_notes(assignment_result))

    def assignment_state(row: dict[str, Any]) -> str:
        raw = str(row.get("state") or "").strip().lower()
        if raw == "graded":
            return "graded"
        if raw in ("submitted", "draft"):
            return "submitted"
        return "not_started"

    def assignment_detail(row: dict[str, Any]) -> str:
        grade = row.get("grade")
        maximum = row.get("maxgrade")
        if grade is not None:
            return f"Mark {grade:g}/{maximum:g}" if isinstance(maximum, (int, float)) else f"Mark {grade:g}"
        if row.get("submitted_at"):
            return "Submitted, awaiting mark"
        return ""

    for row in _rows(assignment_result, "assignments"):
        if str(row.get("courseid")) != str(cid):
            continue
        apply([row], "assign", assignment_state, assignment_detail)

    # --- feedback forms ----------------------------------------------------
    feedback_result = fetched["feedback"]
    notes.extend(_notes(feedback_result))

    def feedback_state(row: dict[str, Any]) -> str:
        return "completed" if row.get("completed") else "not_started"

    def feedback_detail(row: dict[str, Any]) -> str:
        total = row.get("total")
        answered = row.get("answered")
        if isinstance(total, int) and total:
            return f"{answered}/{total} answered"
        return "Submitted" if row.get("completed") else ""

    apply(_rows(feedback_result, "feedbacks"), "feedback", feedback_state, feedback_detail)

    # --- workshops, databases, journals, glossaries, wikis -----------------
    submission_result = fetched["submission"]
    notes.extend(_notes(submission_result))

    def submission_state(row: dict[str, Any]) -> str:
        return _normalise_state(row.get("state"))

    def submission_detail(row: dict[str, Any]) -> str:
        return str(row.get("detail") or "")

    apply(_rows(submission_result, "activities"), "submission", submission_state, submission_detail)

    # --- lessons, H5P, SCORM ----------------------------------------------
    def progress_state(row: dict[str, Any]) -> str:
        if row.get("completed"):
            return "completed"
        if row.get("grade") is not None:
            return "graded"
        viewed = row.get("pages_viewed")
        total = row.get("pages_total")
        if isinstance(viewed, int) and viewed > 0:
            return "in_progress"
        if isinstance(viewed, int) and isinstance(total, int) and total and viewed >= total:
            return "completed"
        return "not_started"

    def progress_detail(row: dict[str, Any]) -> str:
        viewed = row.get("pages_viewed")
        total = row.get("pages_total")
        if isinstance(viewed, int) and isinstance(total, int) and total:
            return f"{viewed}/{total} pages viewed"
        grade = row.get("grade")
        if grade is not None:
            return f"Grade {grade:g}"
        return ""

    for source, key in (("lesson", "lessons"), ("h5p", "activities"), ("scorm", "scorms")):
        result = fetched[source]
        notes.extend(_notes(result))
        apply(_rows(result, key), source, progress_state, progress_detail)

    # --- comments, ratings, notes -----------------------------------------
    social_result = social_overview(cid, instance=instance)
    notes.extend(_notes(social_result))

    def social_state(row: dict[str, Any]) -> str:
        return "unknown"

    def social_detail(row: dict[str, Any]) -> str:
        comments = row.get("comment_count")
        if isinstance(comments, int) and comments:
            return f"{comments} comment{'s' if comments != 1 else ''}"
        return ""

    social_rows = _rows(social_result, "activities")
    for row in social_rows:
        key = _cmid(row.get("cmid"))
        target = by_cmid.get(key)
        if target is None:
            continue
        detail = social_detail(row)
        if detail and not target["detail"]:
            target["detail"] = detail

    rows = [by_cmid[key] for key in order]
    counts = {state: 0 for state in STATES}
    for row in rows:
        counts[row["state"]] = counts.get(row["state"], 0) + 1

    return {
        "status": "ok",
        "course_id": cid,
        "activities": rows,
        "counts": counts,
        "notes": notes,
    }


@ttl_cache(300, scope=lambda instance=DEFAULT_INSTANCE: connection_revision(instance))
def quiz_states(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The best grade of every quiz on the site, across every course.

    This is the cross-course version of `quiz_extras.quiz_best_grades`:
    one flat list of every quiz the student can see, so a dashboard view
    can show "what did I score" in one request instead of one per course.

    The courses are read CONCURRENTLY. Reading them one at a time meant
    the Quizzes view waited for the sum of every course's Moodle calls.

    RETURN SHAPE:

        {
          "status": "ok",
          "quizzes": [
            {"cmid", "instance", "course_id", "course", "name", "best_grade",
             "max_grade", "num_attempts", "open", "window"},
            ...
          ],
          "notes": [<str>, ...],
        }
    """
    try:
        client_courses = enrolled_courses(instance)
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "reason": str(exc)}
    names = {c.get("id"): c.get("fullname") for c in client_courses}
    if not names:
        return {"status": "ok", "quizzes": [], "notes": []}

    def one(course_id: Any) -> dict[str, Any]:
        return quiz_best_grades(course_id, instance=instance)

    notes: list[str] = []
    quizzes: list[dict[str, Any]] = []
    for course_id, result in zip(names, parallel_map(one, list(names))):
        if not isinstance(result, dict):
            continue
        if result.get("status") == "error":
            notes.append(f"{names.get(course_id)}: {result.get('reason')}")
            continue
        notes.extend(_notes(result))
        for row in _rows(result, "quizzes"):
            quizzes.append(
                {
                    "cmid": row.get("cmid"),
                    "instance": row.get("instance"),
                    "course_id": course_id,
                    "course": names.get(course_id),
                    "name": row.get("name"),
                    "best_grade": row.get("best_grade"),
                    "max_grade": row.get("max_grade"),
                    "num_attempts": row.get("num_attempts"),
                    "open": row.get("open"),
                    "window": row.get("window"),
                }
            )

    return {"status": "ok", "quizzes": quizzes, "notes": notes}
