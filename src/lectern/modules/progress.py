"""Per-activity progress: what has actually happened inside a lesson, an H5P
interactive, a SCORM package or an xAPI-tracked activity.

Moodle's generic completion tracking
(`core_completion_get_activities_completion_status`) is switched off for most
of these courses, so it answers "nothing at all". The module-type-specific web
services are the only place the real per-student history lives, so this module
wraps them:

* `mod_lesson_*` — which lesson pages the student has actually seen, the
  attempt they are on and the grade they earned.
* `mod_h5pactivity_*` — the attempts on an H5P interactive and their results.
* `mod_scorm_*` — the committed cmi runtime data of every SCO in a package.
* `core_xapi_*` — the Tin Can states some activities record instead.

`action_events()` is the odd one out: it answers "which courses have something
ACTIONABLE for me right now", using Moodle's own action-event course list
rather than the enrolled-course list, which silently omits hidden courses.

Conventions this module follows (see `lectern.modules.__init__`):

* Every function that talks to Moodle takes `instance: str = DEFAULT_INSTANCE`.
* A Moodle refusal is RETURNED, never raised: `{"status": "error", "reason":
  "<Moodle's own words>"}`.
* A list endpoint that meets one unreadable activity keeps the rest of the
  list and records the problem in `notes`.
* Nothing here ever logs or returns a credential.
"""
from __future__ import annotations

import json
import logging
import re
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
from ..util import html_to_text, parallel_map

logger = logging.getLogger(__name__)

# Moodle's lesson web services want the attempt NUMBER, and the attempt a
# student is on is not exposed anywhere: the only way to find it is to ask for
# attempt 1, 2, 3 ... until one of them answers. A lesson normally has a
# handful of attempts, so the search is capped.
_MAX_LESSON_ATTEMPTS = 5

# The xAPI activity id is an IRI, and Moodle only accepts letters, digits,
# "_" and "-" in a state id. A state id carrying anything else (a dot, most
# notably) is refused by the web service before it ever reaches Moodle.
_STATE_ID_SAFE = re.compile(r"[^A-Za-z0-9_-]")

# Module types that can hold xAPI state. Moodle 4.5 core ships an xAPI handler
# for mod_h5pactivity only; mod_scorm is listed because a SCORM package is the
# usual suspect for "where did my progress go", and the refusal is worth
# reporting once rather than staying silent.
_XAPI_COMPONENTS = ("h5pactivity", "scorm")

# Timeline classifications Moodle understands for the action-events list.
_TIMELINES = ("future", "inprogress", "past")


class _Notes:
    """A list of human-readable notes that never repeats itself.

    One unreadable activity must not empty the list, but a refusal that
    applies to every activity of a kind (the class-wide views need teacher
    rights) would otherwise be repeated once per activity.
    """

    def __init__(self) -> None:
        self._items: list[str] = []
        self._seen: set[str] = set()

    def add(self, text: str) -> None:
        text = str(text).strip()
        if not text or text in self._seen:
            return
        # The note carries Moodle's own error code and message — never a
        # credential — so it is safe to log for the operator.
        logger.debug("progress: %s", text)
        self._seen.add(text)
        self._items.append(text)

    def as_list(self) -> list[str]:
        return list(self._items)


# ---------------------------------------------------------------------------
# small shared helpers
# ---------------------------------------------------------------------------


def _modules(course_id: int, instance: str) -> list[dict[str, Any]]:
    """Every activity of the course, flattened out of the course sections.

    The raw `core_course_get_contents` module carries the course-module id
    (`id`), the ACTIVITY's own id (`instance`), the module context id
    (`contextid`) and the activity's display name.
    """
    out: list[dict[str, Any]] = []
    for section in _as_list(course_sections(int(course_id), instance)):
        for module in _as_dict(section).get("modules") or []:
            if isinstance(module, dict) and module.get("id"):
                out.append(module)
    return out


def _modules_of(course_id: int, instance: str, modname: str) -> list[dict[str, Any]]:
    """The activities of one module type (lesson, h5pactivity, scorm)."""
    return [m for m in _modules(course_id, instance) if m.get("modname") == modname]


def _module_name(module: dict[str, Any]) -> str | None:
    """The activity's display name, with Moodle's HTML entities flattened."""
    name = html_to_text(module.get("name") or "")
    return name or None


def _label(module: dict[str, Any]) -> str:
    """A short human label for a module, for use inside a note."""
    return _module_name(module) or f"cmid {module.get('id')}"


def _as_float(value: Any) -> float | None:
    """A number, or None. Moodle sends grades as floats, but not always."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _first_number(values: dict[str, Any], keys: tuple[str, ...]) -> float | int | None:
    """The first of `keys` present in `values` and parseable as a number."""
    for key in keys:
        if key not in values:
            continue
        raw = values[key]
        if raw in (None, ""):
            continue
        try:
            number = float(raw)
        except (TypeError, ValueError):
            continue
        return int(number) if number.is_integer() else number
    return None


def _resolve(course_id: Any, instance: str) -> tuple[int | None, str | None]:
    """The numeric course id, or the reason it could not be resolved."""
    try:
        return resolve_course(course_id, instance), None
    except MoodleError as exc:
        return None, str(exc)
    except ValueError as exc:
        return None, str(exc)


def _as_dict(payload: Any) -> dict[str, Any]:
    """Moodle's answer as a dict, whatever shape it arrived in."""
    return payload if isinstance(payload, dict) else {}


def _as_list(payload: Any) -> list[Any]:
    """Moodle's answer as a list, whatever shape it arrived in."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        return list(payload.values())
    return []


# ---------------------------------------------------------------------------
# lesson
# ---------------------------------------------------------------------------


def _lesson_attempt(
    client: Any, lesson_id: int, notes: _Notes
) -> tuple[int | None, dict[str, Any]]:
    """The attempt number the student is on, plus the attempt's own report.

    `mod_lesson_get_user_attempt` wants the attempt NUMBER and nothing
    exposes which one that is, so the attempts are tried in order until one
    answers. A lesson the student never opened refuses every number.
    """
    for number in range(1, _MAX_LESSON_ATTEMPTS + 1):
        try:
            data = client.call(
                "mod_lesson_get_user_attempt",
                lessonid=lesson_id,
                userid=client.userid,
                lessonattempt=number,
            )
        except MoodleError as exc:
            if exc.errorcode == "invalidattempt":
                continue
            notes.add(f"lesson {lesson_id}: attempt report unavailable — {exc}")
            return None, {}
        return number, data if isinstance(data, dict) else {}
    return None, {}


def _lesson_progress_for(course_id: int, instance: str) -> dict[str, Any]:
    """The body of `lesson_progress`, for an already-resolved course id."""
    client = get_instance(instance)
    notes = _Notes()
    lessons: list[dict[str, Any]] = []

    for module in _modules_of(course_id, instance, "lesson"):
        cmid = as_int(module.get("id"))
        lesson_id = as_int(module.get("instance"))
        entry: dict[str, Any] = {
            "cmid": cmid,
            "instance": lesson_id,
            "name": _module_name(module),
            "pages_total": None,
            "pages_viewed": None,
            "attempt_status": "unknown",
            "completed": False,
            "grade": None,
            "max_grade": None,
            "last_seen": None,
        }
        lessons.append(entry)
        if lesson_id is None:
            notes.add(f"{_label(module)}: the course contents carry no lesson id")
            continue

        try:
            record = _as_dict(client.call("mod_lesson_get_lesson", lessonid=lesson_id)).get("lesson") or {}
        except MoodleError as exc:
            notes.add(f"{_label(module)}: {exc}")
            continue
        entry["name"] = html_to_text(record.get("name") or "") or entry["name"]
        # Moodle's lesson `grade` is "the total that the grade is scaled to be
        # out of" — i.e. the maximum, not the mark.
        entry["max_grade"] = as_int(record.get("grade"))

        try:
            pages = _as_list(_as_dict(client.call("mod_lesson_get_pages", lessonid=lesson_id)).get("pages"))
        except MoodleError as exc:
            notes.add(f"{_label(module)}: lesson pages unavailable — {exc}")
            pages = []
        entry["pages_total"] = len(pages)

        attempt, report = _lesson_attempt(client, lesson_id, notes)
        if attempt is None:
            entry["attempt_status"] = "not_attempted"
        else:
            stats = report.get("userstats") or {}
            entry["attempt_status"] = "completed" if stats.get("completed") else "in_progress"
            entry["completed"] = entry["attempt_status"] == "completed"
            grade = _as_float(stats.get("grade"))
            if grade is None:
                grade = _as_float((stats.get("gradeinfo") or {}).get("grade"))
            entry["grade"] = grade

            try:
                viewed = _as_list(
                    _as_dict(
                        client.call(
                            "mod_lesson_get_content_pages_viewed",
                            lessonid=lesson_id,
                            lessonattempt=attempt,
                            userid=client.userid,
                        )
                    ).get("pages")
                )
            except MoodleError as exc:
                notes.add(f"{_label(module)}: viewed pages unavailable — {exc}")
                viewed = []
            entry["pages_viewed"] = len(viewed)
            seen = [
                as_int(p.get("timeseen")) for p in viewed if isinstance(p, dict)
            ]
            seen = [t for t in seen if t]
            entry["last_seen"] = max(seen) if seen else None

            try:
                grade_info = _as_dict(
                    client.call(
                        "mod_lesson_get_user_attempt_grade",
                        lessonid=lesson_id,
                        lessonattempt=attempt,
                        userid=client.userid,
                    )
                ).get("grade") or {}
            except MoodleError as exc:
                notes.add(f"{_label(module)}: attempt grade unavailable — {exc}")
                grade_info = {}
            if entry["grade"] is None:
                entry["grade"] = _as_float(grade_info.get("grade"))

        # The class-wide overview needs `mod/lesson:viewreports`, which a
        # student does not have. It is asked for anyway so the dashboard can
        # say WHY there is no class overview.
        try:
            client.call("mod_lesson_get_attempts_overview", lessonid=lesson_id)
        except MoodleError as exc:
            notes.add(f"Class attempt overview unavailable for students — {exc}")

    return {"status": "ok", "course_id": int(course_id), "lessons": lessons, "notes": notes.as_list()}


def lesson_progress(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Per-lesson progress for the current user in one course.

    course_id accepts a numeric id or part of a course code/name.

    RETURN SHAPE:
    `{"status": "ok", "course_id": int, "lessons": [...], "notes": [...]}`
    where each lesson is
    `{"cmid", "instance", "name", "pages_total", "pages_viewed",
      "attempt_status", "completed", "grade", "max_grade", "last_seen"}`:
    * `cmid` — the course-module id of the lesson.
    * `instance` — the LESSON's own id (an int). It is not the site name;
      the site's name is the `instance` parameter of this function.
    * `name` — the lesson's display name, joined in from the course contents.
    * `pages_total` — how many pages the lesson has.
    * `pages_viewed` — how many of those pages this student has opened.
    * `attempt_status` — "not_attempted", "in_progress" or "completed".
    * `completed` — the same verdict as a plain boolean.
    * `grade` — the grade for the attempt, or None when there is none.
    * `max_grade` — the total the grade is scaled to be out of.
    * `last_seen` — epoch seconds of the last page view, or None.

    `notes` collects anything Moodle would not answer: a lesson it refuses, a
    class overview that needs teacher rights, and so on. One unreadable lesson
    never empties the list. On a Moodle refusal the whole call answers
    `{"status": "error", "reason": "<Moodle's own words>"}`.
    """
    cid, reason = _resolve(course_id, instance)
    if cid is None:
        return {"status": "error", "reason": reason}
    try:
        return _lesson_progress_for(cid, instance)
    except MoodleError as exc:
        return {"status": "error", "reason": str(exc)}


# ---------------------------------------------------------------------------
# H5P
# ---------------------------------------------------------------------------


def _h5p_attempt(entry: dict[str, Any]) -> dict[str, Any]:
    """One H5P attempt, projected down to the fields that matter."""
    return {
        "id": as_int(entry.get("id")),
        "attempt": as_int(entry.get("attempt")),
        "rawscore": as_int(entry.get("rawscore")),
        "maxscore": as_int(entry.get("maxscore")),
        "scaled": entry.get("scaled"),
        "duration": as_int(entry.get("duration")),
        "completion": as_int(entry.get("completion")),
        "success": as_int(entry.get("success")),
        "timecreated": as_int(entry.get("timecreated")),
        "timemodified": as_int(entry.get("timemodified")),
        # The per-interaction result statements, when Moodle has them.
        "results": [],
    }


def _h5p_result(entry: dict[str, Any]) -> dict[str, Any]:
    """One H5P result statement, projected down to the fields that matter."""
    return {
        "id": as_int(entry.get("id")),
        "attemptid": as_int(entry.get("attemptid")),
        "subcontent": entry.get("subcontent"),
        "rawscore": as_int(entry.get("rawscore")),
        "maxscore": as_int(entry.get("maxscore")),
        "duration": as_int(entry.get("duration")),
        "completion": as_int(entry.get("completion")),
        "success": as_int(entry.get("success")),
        "interactiontype": entry.get("interactiontype"),
        "description": entry.get("description"),
        "track": entry.get("track"),
    }


def _h5p_progress_for(course_id: int, instance: str) -> dict[str, Any]:
    """The body of `h5p_attempts`, for an already-resolved course id."""
    client = get_instance(instance)
    notes = _Notes()
    activities: list[dict[str, Any]] = []

    for module in _modules_of(course_id, instance, "h5pactivity"):
        cmid = as_int(module.get("id"))
        h5p_id = as_int(module.get("instance"))
        entry: dict[str, Any] = {
            "cmid": cmid,
            "instance": h5p_id,
            "name": _module_name(module),
            "attempts": [],
            "best_result": None,
            "completed": False,
        }
        activities.append(entry)
        if h5p_id is None:
            notes.add(f"{_label(module)}: the course contents carry no H5P activity id")
            continue

        try:
            data = _as_dict(client.call("mod_h5pactivity_get_attempts", h5pactivityid=h5p_id))
        except MoodleError as exc:
            notes.add(f"{_label(module)}: {exc}")
            continue
        users = _as_list(data.get("usersattempts"))
        mine = next(
            (
                u
                for u in users
                if isinstance(u, dict) and as_int(u.get("userid")) == client.userid
            ),
            None,
        )
        raw_attempts = [a for a in _as_list((mine or {}).get("attempts")) if isinstance(a, dict)]
        attempts = [_h5p_attempt(a) for a in raw_attempts]
        entry["attempts"] = attempts

        scores = [a["rawscore"] for a in attempts if a.get("rawscore") is not None]
        entry["best_result"] = max(scores) if scores else None
        entry["completed"] = any(
            bool(a.get("completion")) or bool(a.get("success")) for a in attempts
        )

        attempt_ids = [a["id"] for a in attempts if a.get("id")]
        if attempt_ids:
            try:
                results = _as_dict(
                    client.call(
                        "mod_h5pactivity_get_results",
                        h5pactivityid=h5p_id,
                        attemptids=attempt_ids,
                    )
                )
            except MoodleError as exc:
                notes.add(f"{_label(module)}: results unavailable — {exc}")
            else:
                by_attempt: dict[int, list[dict[str, Any]]] = {}
                for raw in _as_list(results.get("attempts")):
                    if not isinstance(raw, dict):
                        continue
                    attemptid = as_int(raw.get("attemptid"))
                    by_attempt.setdefault(attemptid, []).append(_h5p_result(raw))
                for attempt in attempts:
                    attempt["results"] = by_attempt.get(attempt.get("id"), [])

        # The all-users view is a teacher's view. Asking for it either works
        # (then it is worth saying so) or it is refused, and the refusal is
        # the reason the dashboard cannot show a class leaderboard.
        try:
            everyone = _as_dict(
                client.call("mod_h5pactivity_get_user_attempts", h5pactivityid=h5p_id)
            )
        except MoodleError as exc:
            notes.add(f"Class attempt overview unavailable for students — {exc}")
        else:
            count = len(_as_list(everyone.get("usersattempts")))
            if count:
                notes.add(f"{_label(module)}: {count} user(s) have attempted this activity.")

    return {
        "status": "ok",
        "course_id": int(course_id),
        "activities": activities,
        "notes": notes.as_list(),
    }


def h5p_attempts(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """H5P interactive content: this student's attempts and their results.

    course_id accepts a numeric id or part of a course code/name.

    RETURN SHAPE:
    `{"status": "ok", "course_id": int, "activities": [...], "notes": [...]}`
    where each activity is
    `{"cmid", "instance", "name", "attempts", "best_result", "completed"}`:
    * `cmid` — the course-module id of the interactive.
    * `instance` — the H5P activity's own id (an int), not the site name.
    * `name` — the activity's display name.
    * `attempts` — this student's attempts, each with its id, attempt number,
      raw and maximum score, scaled score, duration, completion and success
      flags, and (when Moodle has them) the per-interaction `results`.
    * `best_result` — the highest raw score across the attempts, or None.
    * `completed` — whether any attempt is marked completed or successful.

    `notes` collects anything Moodle would not answer. One unreadable
    interactive never empties the list. On a Moodle refusal the whole call
    answers `{"status": "error", "reason": "<Moodle's own words>"}`.
    """
    cid, reason = _resolve(course_id, instance)
    if cid is None:
        return {"status": "error", "reason": reason}
    try:
        return _h5p_progress_for(cid, instance)
    except MoodleError as exc:
        return {"status": "error", "reason": str(exc)}


# ---------------------------------------------------------------------------
# SCORM
# ---------------------------------------------------------------------------


def _scorm_status(values: dict[str, Any]) -> str | None:
    """The SCO's completion status, whichever cmi dialect it used."""
    for key in ("cmi.completion_status", "cmi.core.lesson_status", "status"):
        raw = values.get(key)
        if raw not in (None, ""):
            return str(raw)
    return None


def _scorm_entry(
    client: Any, module: dict[str, Any], include_tracks: bool = True
) -> tuple[dict[str, Any], list[str]]:
    """One SCORM package's progress, and the notes it produced.

    Each package costs several Moodle calls (attempt count, the SCO list,
    the committed cmi data, and a track read per SCO), and a course can
    hold a dozen packages. Reading them one after another made the whole
    course's SCORM view take the sum of every package's round trips; one
    worker per package does the same number of requests concurrently.
    """
    local = _Notes()

    cmid = as_int(module.get("id"))
    scorm_id = as_int(module.get("instance"))
    entry: dict[str, Any] = {
        "cmid": cmid,
        "instance": scorm_id,
        "name": _module_name(module),
        "attempt_count": None,
        "completed": False,
        "scoes": [],
    }
    if scorm_id is None:
        local.add(f"{_label(module)}: the course contents carry no SCORM id")
        return entry, local.as_list()

    try:
        count = _as_dict(
            client.call(
                "mod_scorm_get_scorm_attempt_count",
                scormid=scorm_id,
                userid=client.userid,
            )
        )
        entry["attempt_count"] = as_int(count.get("attemptscount"))
    except MoodleError as exc:
        local.add(f"{_label(module)}: attempt count unavailable — {exc}")

    try:
        scoes = _as_list(
            _as_dict(client.call("mod_scorm_get_scorm_scoes", scormid=scorm_id)).get("scoes")
        )
    except MoodleError as exc:
        local.add(f"{_label(module)}: SCO list unavailable — {exc}")
        scoes = []

    # The cmi runtime data: what the package last committed, plus the
    # defaults Moodle would report for anything never set.
    attempt = entry["attempt_count"] or 1
    committed: dict[int, dict[str, Any]] = {}
    try:
        user_data = _as_dict(
            client.call("mod_scorm_get_scorm_user_data", scormid=scorm_id, attempt=attempt)
        )
    except MoodleError as exc:
        local.add(f"{_label(module)}: cmi data unavailable — {exc}")
    else:
        for block in _as_list(user_data.get("data")):
            if not isinstance(block, dict):
                continue
            sco_id = as_int(block.get("scoid"))
            values: dict[str, Any] = {}
            for source in (block.get("defaultdata") or [], block.get("userdata") or []):
                for pair in source:
                    element = pair.get("element")
                    if element:
                        values[str(element)] = pair.get("value")
            committed[sco_id] = values

    for sco in scoes:
        if not isinstance(sco, dict):
            continue
        sco_id = as_int(sco.get("id"))
        values = dict(committed.get(sco_id) or {})
        # The raw per-SCO tracks are a SECOND source of the same cmi data
        # that `mod_scorm_get_scorm_user_data` already carries. They cost
        # one Moodle call per SCO, which on a course with a dozen
        # packages is forty-odd calls for data the rollup does not use.
        # `include_tracks=False` skips them; the full view keeps them.
        if include_tracks:
            try:
                tracks = _as_dict(
                    client.call(
                        "mod_scorm_get_scorm_sco_tracks",
                        scoid=sco_id,
                        userid=client.userid,
                    )
                )
            except MoodleError as exc:
                local.add(f"{_label(module)}: committed data for SCO {sco_id} unavailable — {exc}")
                tracks = {}
            for pair in _as_list(_as_dict(tracks.get("data")).get("tracks")):
                element = pair.get("element")
                if element:
                    values[str(element)] = pair.get("value")

        raw_score = _first_number(
            values, ("cmi.core.score.raw", "cmi.raw_score", "score_raw")
        )
        max_score = _first_number(
            values,
            ("cmi.core.max_score", "cmi.core.score.max", "cmi.max_score", "max_score"),
        )
        entry["scoes"].append(
            {
                "sco_id": sco_id,
                "title": sco.get("title"),
                "status": _scorm_status(values),
                "scored": raw_score is not None,
                "max_score": max_score,
                "raw_score": raw_score,
                "data": values,
            }
        )


    return entry, local.as_list()


def _scorm_progress_for(
    course_id: int, instance: str, include_tracks: bool = True
) -> dict[str, Any]:
    """The body of `scorm_progress`, for an already-resolved course id."""
    client = get_instance(instance)
    notes = _Notes()
    scorms: list[dict[str, Any]] = []

    modules = _modules_of(course_id, instance, "scorm")
    for entry, local_notes in parallel_map(
        lambda m: _scorm_entry(client, m, include_tracks), modules
    ):
        if isinstance(entry, Exception):
            notes.add(f"A SCORM package could not be read ({entry}).")
            continue
        scorms.append(entry)
        for note in local_notes:
            notes.add(note)

    for entry in scorms:
        statuses = [
            str(sco.get("status") or "").lower()
            for sco in entry["scoes"]
            if sco.get("status")
        ]
        entry["completed"] = any(s in ("completed", "passed") for s in statuses)

    return {"status": "ok", "course_id": int(course_id), "scorms": scorms, "notes": notes.as_list()}


def scorm_progress(
    course_id: Any, instance: str = DEFAULT_INSTANCE, include_tracks: bool = True
) -> dict[str, Any]:
    """SCORM packages: which SCOs the student has seen and what they committed.

    course_id accepts a numeric id or part of a course code/name.

    RETURN SHAPE:
    `{"status": "ok", "course_id": int, "scorms": [...], "notes": [...]}`
    where each SCORM is
    `{"cmid", "instance", "name", "attempt_count", "completed",
      "scoes": [...]}` and each
    SCO is
    `{"sco_id", "title", "status", "scored", "max_score", "raw_score", "data"}`:
    * `cmid` — the course-module id of the SCORM activity.
    * `instance` — the SCORM's own id (an int), not the site name.
    * `name` — the activity's display name.
    * `attempt_count` — how many attempts the student has made, or None when
      Moodle would not say.
    * `completed` — whether any SCO of the package reported "completed" or
      "passed".
    * `sco_id` — the SCO's own id inside the package.
    * `title` — the SCO's title.
    * `status` — the completion status the package reported ("completed",
      "passed", "incomplete", ...), or None when it reported none.
    * `scored` — whether a raw score was committed for this SCO.
    * `max_score` / `raw_score` — the committed scores, as numbers.
    * `data` — the committed cmi runtime data, as an element/value mapping.

    `notes` collects anything Moodle would not answer. One unreadable package
    never empties the list. On a Moodle refusal the whole call answers
    `{"status": "error", "reason": "<Moodle's own words>"}".

    `include_tracks=False` skips the per-SCO raw track read. The status
    and the score come from `mod_scorm_get_scorm_user_data` either way;
    the tracks are a second copy of the same cmi data, and they cost one
    Moodle call per SCO.
    """
    cid, reason = _resolve(course_id, instance)
    if cid is None:
        return {"status": "error", "reason": reason}
    try:
        return _scorm_progress_for(cid, instance, include_tracks)
    except MoodleError as exc:
        return {"status": "error", "reason": str(exc)}


# ---------------------------------------------------------------------------
# xAPI
# ---------------------------------------------------------------------------


def _xapi_agent(client: Any) -> str:
    """The xAPI agent for the current user, as the JSON Moodle expects.

    Moodle resolves the agent to a Moodle user: it must carry either an
    `account` (the site's home page plus the user's id) or an `mbox` (the
    user's email). An agent with only a `name` is refused.
    """
    return json.dumps(
        {
            "objectType": "Agent",
            "account": {"homePage": client.base_url, "name": str(client.userid)},
        }
    )


def _xapi_state_for(course_id: int, instance: str) -> dict[str, Any]:
    """The body of `xapi_state`, for an already-resolved course id."""
    client = get_instance(instance)
    notes = _Notes()
    states: list[dict[str, Any]] = []
    agent = _xapi_agent(client)

    modules = _modules(course_id, instance)
    for modname in _XAPI_COMPONENTS:
        group = [m for m in modules if m.get("modname") == modname]
        if not group:
            continue
        component = f"mod_{modname}"
        # Moodle refuses the whole component when the module type has no xAPI
        # handler at all, so the first activity of the kind is asked before
        # the rest: one refusal, one note.
        for module in group:
            # The xAPI activity id is the activity's CONTEXT id, which the
            # course contents carry as `contextid`.
            activity_id = as_int(module.get("contextid")) or as_int(module.get("id"))
            iri = f"{client.base_url.rstrip('/')}/xapi/activity/{activity_id}"
            try:
                state_ids = _as_list(
                    client.call(
                        "core_xapi_get_states",
                        component=component,
                        activityId=iri,
                        agent=agent,
                    )
                )
            except MoodleError as exc:
                if "unknown handler" in f"{exc.errorcode} {exc.message}".lower():
                    notes.add(
                        f"Moodle has no xAPI handler for {component} — this activity type "
                        "records no xAPI state."
                    )
                    break
                notes.add(f"{_label(module)}: xAPI states unavailable — {exc}")
                continue
            for raw_id in state_ids:
                state_id = str(raw_id)
                safe = _STATE_ID_SAFE.sub("", state_id)
                if safe != state_id or not safe:
                    notes.add(
                        f"{_label(module)}: state id {state_id!r} cannot be read back — "
                        "Moodle's state lookup accepts only letters, digits, '_' and '-'."
                    )
                    continue
                try:
                    value = client.call(
                        "core_xapi_get_state",
                        component=component,
                        activityId=iri,
                        agent=agent,
                        stateId=safe,
                    )
                except MoodleError as exc:
                    notes.add(f"{_label(module)}: xAPI state {safe!r} unavailable — {exc}")
                    continue
                states.append(
                    {
                        "cmid": as_int(module.get("id")),
                        "instance": as_int(module.get("instance")),
                        "name": _module_name(module),
                        "component": component,
                        "activity_id": activity_id,
                        "state_id": safe,
                        "value": value,
                    }
                )

    return {"status": "ok", "course_id": int(course_id), "states": states, "notes": notes.as_list()}


def xapi_state(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The xAPI (Tin Can) states recorded against this course's activities.

    Some activities record their progress as xAPI state instead of as a
    module-specific attempt, so this is where "the activity says I am 60%
    through" actually comes from.

    course_id accepts a numeric id or part of a course code/name.

    RETURN SHAPE:
    `{"status": "ok", "course_id": int, "states": [...], "notes": [...]}`
    where each state is
    `{"cmid", "instance", "name", "component", "activity_id", "state_id", "value"}`:
    * `cmid` — the course-module id of the activity.
    * `instance` — the activity's own id (an int), not the site name.
    * `name` — the activity's display name.
    * `component` — the Moodle component that owns the state ("mod_h5pactivity").
    * `activity_id` — the xAPI activity id (the activity's context id).
    * `state_id` — the xAPI state id.
    * `value` — the state itself, as Moodle returns it (a JSON document).

    `notes` collects anything Moodle would not answer — in particular, that a
    module type has no xAPI handler at all, so no state can exist for it.
    On a Moodle refusal the whole call answers
    `{"status": "error", "reason": "<Moodle's own words>"}`.
    """
    cid, reason = _resolve(course_id, instance)
    if cid is None:
        return {"status": "error", "reason": reason}
    try:
        return _xapi_state_for(cid, instance)
    except MoodleError as exc:
        return {"status": "error", "reason": str(exc)}


# ---------------------------------------------------------------------------
# action events
# ---------------------------------------------------------------------------


def _action_event(event: dict[str, Any]) -> dict[str, Any]:
    """One calendar action event, projected down to the fields that matter."""
    return {
        "id": as_int(event.get("id")),
        "name": event.get("name"),
        "eventtype": event.get("eventtype"),
        "component": event.get("component"),
        "activityname": event.get("activityname"),
        "timestart": as_int(event.get("timestart")),
        "timeduration": as_int(event.get("timeduration")),
        "overdue": bool(event.get("overdue")),
    }


def action_events(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The courses that have something ACTIONABLE for this student right now.

    This uses Moodle's own action-event course list rather than the plain
    enrolled-course list, which silently omits hidden courses.

    RETURN SHAPE:
    `{"status": "ok", "courses": [...], "notes": [...]}`
    where each course is
    `{"course_id", "name", "shortname", "timeline", "action_events": [...]}`:
    * `course_id` — the course's id.
    * `name` — the course's full name.
    * `shortname` — the course's short name (its code).
    * `timeline` — the timeline classification that surfaced the course:
      "inprogress", "future" or "past".
    * `action_events` — the course's action events, each with an id, a name,
      an event type ("closesubmission", "opensubmission", ...), the component
      that owns it, when it starts, how long it lasts and whether it is
      overdue.

    `notes` collects anything Moodle would not answer. On a Moodle refusal
    the whole call answers `{"status": "error", "reason": "<Moodle's own
    words>"}`.
    """
    client = get_instance(instance)
    notes = _Notes()
    courses: dict[int, dict[str, Any]] = {}

    for timeline in _TIMELINES:
        try:
            data = _as_dict(
                client.call(
                    "core_course_get_enrolled_courses_with_action_events_by_timeline_classification",
                    classification=timeline,
                )
            )
        except MoodleError as exc:
            notes.add(f"{timeline}: {exc}")
            continue
        for course in _as_list(data.get("courses")):
            cid = as_int(course.get("id"))
            if cid is None:
                continue
            entry = courses.get(cid)
            if entry is None:
                entry = {
                    "course_id": cid,
                    "name": course.get("fullname"),
                    "shortname": course.get("shortname"),
                    "timeline": timeline,
                    "action_events": [],
                }
                courses[cid] = entry
            elif timeline != "past" and entry["timeline"] == "past":
                entry["timeline"] = timeline

    if courses:
        try:
            events = _as_dict(
                client.call(
                    "core_calendar_get_action_events_by_courses", courseids=list(courses)
                )
            )
        except MoodleError as exc:
            notes.add(f"Calendar action events unavailable — {exc}")
        else:
            for group in _as_list(events.get("groupedbycourse")):
                cid = as_int(group.get("courseid"))
                entry = courses.get(cid) if cid is not None else None
                if entry is None:
                    continue
                entry["action_events"] = [
                    _action_event(e)
                    for e in _as_list(group.get("events"))
                    if isinstance(e, dict) and e.get("isactionevent", True)
                ]

    return {
        "status": "ok",
        "courses": [courses[cid] for cid in sorted(courses)],
        "notes": notes.as_list(),
    }


# ---------------------------------------------------------------------------
# the entry point
# ---------------------------------------------------------------------------


def activity_progress(cmid: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The progress of ONE activity, dispatched on its module type.

    This is the entry point the dashboard uses: it takes a course-module id,
    works out what kind of activity it is, and answers with that activity's
    own progress.

    RETURN SHAPE:
    `{"status": "ok", "cmid": int, "modname": str, "course_id": int,
      "activity": {...}, "notes": [...]}`
    where `activity` is the matching entry from the relevant collection
    (a lesson, an H5P activity or a SCORM package).

    For a module type with no per-activity progress API the call answers
    `{"status": "error", "reason": "No per-activity progress API for
    '<modname>'"}`. An activity Moodle will not resolve at all answers
    `{"status": "error", "reason": "<why>"}`.
    """
    client = get_instance(instance)
    try:
        resolved = resolve_activity_module(client, int(cmid))
    except MoodleError as exc:
        return {"status": "error", "reason": str(exc)}
    except ValueError as exc:
        return {"status": "error", "reason": str(exc)}

    modname = resolved.get("modname")
    course_id = as_int(resolved.get("course"))

    if modname == "lesson":
        result = _lesson_progress_for(course_id, instance) if course_id is not None else {}
        collection = "lessons"
    elif modname == "h5pactivity":
        result = _h5p_progress_for(course_id, instance) if course_id is not None else {}
        collection = "activities"
    elif modname == "scorm":
        result = _scorm_progress_for(course_id, instance) if course_id is not None else {}
        collection = "scorms"
    else:
        return {"status": "error", "reason": f"No per-activity progress API for '{modname}'"}

    if not result:
        return {"status": "error", "reason": f"Activity {cmid} belongs to an unknown course"}

    activity = None
    for entry in result.get(collection) or []:
        if entry.get("cmid") == int(cmid):
            activity = entry
            break
    if activity is None:
        return {
            "status": "error",
            "reason": f"Activity {cmid} is not present in the course contents",
        }

    return {
        "status": "ok",
        "cmid": int(cmid),
        "modname": modname,
        "course_id": course_id,
        "activity": activity,
        "notes": result.get("notes") or [],
    }
