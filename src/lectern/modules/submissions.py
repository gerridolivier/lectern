"""What has this student actually PRODUCED in a course's per-activity modules.

Moodle's generic completion tracking is switched off on most of the tested
courses, so `core_completion_get_activities_completion_status` answers "nothing
has been completed" even for a student who has done the work. The only honest
way to answer "what have I submitted in this activity?" is the module type's own
read web service:

    workshop  mod_workshop_get_submissions / _get_submission / _get_submission_assessments
    database  mod_data_get_fields / _search_entries / _get_entry
    journal   mod_journal_get_entry   (the journal PLUGIN, not Moodle core)
    glossary  mod_glossary_get_entries_by_category / _by_author / get_authors
    wiki      mod_wiki_get_subwikis / _get_subwiki_pages / _get_page_for_editing

Every function here is read-only. A Moodle refusal is reported, never raised:
one activity the student cannot open must not empty the list of the ones they
can. Nothing here logs or returns a credential.

Moodle facts this module encodes (verified live on school + college,
Moodle 4.5.8, 2026-10-20):

- The `mod_*_get_*` calls want the ACTIVITY INSTANCE id (the workshop id, the
  database id, ...), never the course-module id. `resolve_activity_module`
  turns a cmid into that instance.
- `mod_journal_get_entry` is the odd one out: its `journalid` parameter is the
  COURSE MODULE id, even though it is called `journalid`. The journal plugin
  is also not part of Moodle core, so its parameter names cannot be read off
  Moodle's own source.
- An unknown parameter is refused with the same `[invalidparameter] Invalid
  parameter value detected` as a missing one, so the error alone never says
  which parameter was wrong.
- A workshop hides reviewer names when it is set up that way, and then
  Moodle answers `reviewerid: 0` - an assessor with no name is a setting,
  not a failure.
"""
from __future__ import annotations

import logging
from typing import Any

from ..instances import get_instance
from ..moodle_client import MoodleError
from ..moodle_service import (
    DEFAULT_INSTANCE,
    as_int,
    get_activity_content,
    resolve_activity_module,
    resolve_course,
)
from ..util import fmt_time, html_to_text

logger = logging.getLogger(__name__)

# GLOSSARY_SHOW_ALL_CATEGORIES - the "every category" sentinel Moodle uses.
_GLOSSARY_ALL_CATEGORIES = -1
# mod_glossary_get_entries_by_author wants a letter, or this for every author.
_GLOSSARY_ALL_AUTHORS = "ALL"
# The marker that tells `submissions_overview` a note is about an activity
# whose state could NOT be read (as opposed to a note that merely adds detail).
_REFUSED_PREFIX = "Moodle refused to read"


def _error(exc: Exception) -> dict[str, Any]:
    """A Moodle refusal, as the dict these functions return instead of raising."""
    if isinstance(exc, MoodleError):
        return {"status": "error", "reason": f"[{exc.errorcode}] {exc.message}"}
    return {"status": "error", "reason": str(exc)}


def _describe(exc: Exception) -> str:
    """One line saying why a call failed, for a note."""
    if isinstance(exc, MoodleError):
        return f"[{exc.errorcode}] {exc.message}"
    return str(exc)


def _rows(payload: Any, key: str) -> list[Any]:
    """The rows of a Moodle answer, whatever shape that answer took.

    Moodle is not contractually obliged to answer with a list, and a plugin
    that answers with something else must not take the dashboard down with
    it.
    """
    value = payload.get(key) if isinstance(payload, dict) else payload
    return value if isinstance(value, list) else []


def _pick(payload: Any, key: str) -> Any:
    """One key of a Moodle answer, or None when the answer is not a dict."""
    if isinstance(payload, dict):
        return payload.get(key)
    return None


def _as_dict(value: Any) -> dict[str, Any]:
    """A Moodle answer as a dict, whatever shape it came in."""
    return value if isinstance(value, dict) else {}


def _when(epoch: Any) -> str | None:
    """A timestamp as a short date-time, for a one-line summary."""
    formatted = fmt_time(epoch)
    return formatted.get("iso") if formatted else None


def _course_activities(client: Any, course_id: int, modname: str) -> list[dict[str, Any]]:
    """Every activity of one type in a course, as `{cmid, instance, name}`.

    `core_course_get_contents` is the one Moodle call that hands back BOTH the
    course-module id and the activity's own instance id, and it still lists
    activities the student is not allowed to open (with `uservisible: false`) -
    which is what "what is in this course" needs.
    """
    activities: list[dict[str, Any]] = []
    sections = client.call("core_course_get_contents", courseid=int(course_id))
    if not isinstance(sections, list):
        return activities
    for section in sections:
        if not isinstance(section, dict):
            continue
        for module in _rows(section, "modules"):
            if not isinstance(module, dict) or module.get("modname") != modname:
                continue
            activities.append(
                {
                    "cmid": as_int(module.get("id")),
                    "instance": as_int(module.get("instance")),
                    "name": html_to_text(module.get("name")) or "",
                }
            )
    return activities


def _resolve_instance(
    client: Any, cmid: int, fallback: int | None, notes: list[str], label: str
) -> int | None:
    """The activity's own instance id, resolved the authoritative way.

    Moodle's `mod_*_get_*` calls are keyed on the activity instance, so the
    cmid has to become that id first. `resolve_activity_module` asks Moodle
    (`core_course_get_course_module`), which is the mapping Moodle itself
    uses; the course contents are only the fallback.
    """
    try:
        resolved = resolve_activity_module(client, cmid)
    except Exception as exc:  # noqa: BLE001 - a note, never a crash
        notes.append(f"{_REFUSED_PREFIX} {label} {cmid} ({_describe(exc)})")
        return fallback
    instance = as_int(resolved.get("instance"))
    if instance is None:
        notes.append(f"{label} {cmid}: Moodle did not report an activity id")
        return fallback
    return instance


def _user_names(client: Any, user_ids: set[int]) -> dict[int, str]:
    """Full names for a handful of user ids, resolved in one call.

    Only the full name is kept - Moodle's user record also carries an email
    address and an id number, and neither belongs in a dashboard response.
    """
    ids = sorted(i for i in user_ids if i)
    if not ids:
        return {}
    try:
        payload = client.call("core_user_get_users_by_field", field="id", values=ids)
    except Exception as exc:  # noqa: BLE001 - names are a nicety
        logger.warning("user names unavailable for %s id(s) (%s)", len(ids), exc)
        return {}
    names: dict[int, str] = {}
    for user in payload or []:
        if not isinstance(user, dict):
            continue
        uid = as_int(user.get("id"))
        if uid is not None:
            names[uid] = user.get("fullname") or ""
    return names


def _plan_phases(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """The workshop's task plan, as a flat list of phases.

    `mod_workshop_get_user_plan` answers `{"userplan": {"phases": [...]}}` -
    the phases are nested one level deeper than the other workshop calls.
    """
    userplan = _pick(payload, "userplan") or {}
    if isinstance(userplan, dict):
        phases = userplan.get("phases") or []
    elif isinstance(userplan, list):
        phases = userplan
    else:
        phases = []
    out: list[dict[str, Any]] = []
    for phase in phases:
        if not isinstance(phase, dict):
            continue
        tasks: list[dict[str, Any]] = []
        for task in _rows(phase, "tasks"):
            if not isinstance(task, dict):
                continue
            tasks.append(
                {
                    "code": task.get("code"),
                    "title": html_to_text(task.get("title") or "") or None,
                    "completed": task.get("completed"),
                }
            )
        out.append(
            {
                "code": phase.get("code"),
                "title": html_to_text(phase.get("title") or "") or None,
                "active": bool(phase.get("active")),
                "tasks": tasks,
            }
        )
    return out


def _entry_status(record: dict[str, Any], requires_approval: bool) -> str:
    """How far along an entry in a database is.

    Moodle's `data_records.entry_status` (blank / draft / published) is NOT
    exposed by the data web service, so this is derived: "approved" when a
    teacher has approved the entry, "draft" when the database asks for
    approval and it has not come, "published" otherwise.
    """
    if record.get("approved"):
        return "approved"
    if requires_approval:
        return "draft"
    return "published"


def workshop_submission(
    course_id: Any, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """What this student handed in to the course's workshops, and how it was marked.

    A workshop is the one activity where "submitted" is not the end of the
    story: the student also RECEIVES assessments from their peers. Both are
    reported here.

    RETURN SHAPE:

        {"status": "ok",
         "course_id": <int>,
         "workshops": [
             {"cmid": <int course-module id>,
              "instance": <int workshop id>,
              "name": <str activity name>,
              "submitted": <bool the student handed work in>,
              "submitted_at": <int unix seconds of the newest submission, or None>,
              "grade": <float grade for the submission, or None>,
              "assessments": [{"assessor": <str peer name or None>,
                               "grade": <float the peer awarded>,
                               "feedback": <str the peer's feedback, or None>}],
              "plan": [{"code": <int phase code>,
                        "title": <str phase name>,
                        "active": <bool the phase is the current one>,
                        "tasks": [{"code": <str>, "title": <str>,
                                   "completed": <str Moodle's completion flag>}]}]},
             ...],
         "notes": [<str why something is missing>]}

    `assessor` is None when the workshop hides reviewer names - Moodle answers
    `reviewerid: 0` in that case, and that is a setting, not a failure.
    """
    try:
        client = get_instance(instance)
        course = resolve_course(course_id, instance)
    except Exception as exc:  # noqa: BLE001 - tools report, never raise
        return _error(exc)

    notes: list[str] = []
    workshops: list[dict[str, Any]] = []
    try:
        activities = _course_activities(client, course, "workshop")
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    for activity in activities:
        cmid = activity["cmid"]
        workshop_id = _resolve_instance(client, cmid, activity["instance"], notes, "workshop")
        if workshop_id is None:
            continue
        record: dict[str, Any] = {
            "cmid": cmid,
            "instance": workshop_id,
            "name": activity["name"],
            "submitted": False,
            "submitted_at": None,
            "grade": None,
            "assessments": [],
            "plan": [],
        }
        workshops.append(record)

        # The student's own submissions. Passing the user id keeps Moodle from
        # answering with everybody else's work as well.
        try:
            payload = client.call(
                "mod_workshop_get_submissions",
                workshopid=workshop_id,
                userid=client.userid,
            )
        except Exception as exc:  # noqa: BLE001
            notes.append(f"{_REFUSED_PREFIX} workshop {cmid} ({_describe(exc)})")
            continue
        mine = [
            submission
            for submission in _rows(payload, "submissions")
            if isinstance(submission, dict)
            and submission.get("authorid") in (None, client.userid)
        ]
        if not mine:
            continue

        record["submitted"] = True
        stamps = [
            as_int(submission.get("timemodified")) or as_int(submission.get("timecreated"))
            for submission in mine
        ]
        stamps = [stamp for stamp in stamps if stamp]
        record["submitted_at"] = max(stamps) if stamps else None

        assessments: list[dict[str, Any]] = []
        for submission in mine:
            submission_id = as_int(submission.get("id"))
            if submission_id is None:
                continue
            try:
                detail = _as_dict(
                    _pick(
                        client.call("mod_workshop_get_submission", submissionid=submission_id),
                        "submission",
                    )
                )
            except Exception as exc:  # noqa: BLE001
                notes.append(f"workshop {cmid}: submission {submission_id} unavailable ({_describe(exc)})")
                detail = {}
            stamp = as_int(detail.get("timemodified")) or as_int(detail.get("timecreated"))
            if stamp and (record["submitted_at"] is None or stamp > record["submitted_at"]):
                record["submitted_at"] = stamp

            try:
                assessed = client.call(
                    "mod_workshop_get_submission_assessments", submissionid=submission_id
                )
            except Exception as exc:  # noqa: BLE001
                notes.append(f"workshop {cmid}: assessments unavailable ({_describe(exc)})")
                continue
            for assessment in _rows(assessed, "assessments"):
                if not isinstance(assessment, dict):
                    continue
                assessments.append(
                    {
                        "assessor": None,  # filled in below, when the name is visible
                        "reviewer_id": as_int(assessment.get("reviewerid")),
                        "grade": assessment.get("gradinggrade")
                        if assessment.get("gradinggrade") is not None
                        else assessment.get("grade"),
                        # Moodle calls the reviewer's feedback FOR the author
                        # `feedbackauthor`; `feedbackreviewer` is the author's
                        # reply to the reviewer.
                        "feedback": html_to_text(assessment.get("feedbackauthor") or "") or None,
                    }
                )

        names = _user_names(
            client,
            {a["reviewer_id"] for a in assessments if a.get("reviewer_id")},
        )
        for assessment in assessments:
            reviewer_id = assessment.pop("reviewer_id", None)
            assessment["assessor"] = names.get(reviewer_id) if reviewer_id else None
        record["assessments"] = assessments

        try:
            grades = client.call("mod_workshop_get_grades", workshopid=workshop_id)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"workshop {cmid}: grade unavailable ({_describe(exc)})")
        else:
            grades = _as_dict(grades)
            raw = grades.get("submissionrawgrade")
            if raw is None:
                raw = grades.get("assessmentrawgrade")
            try:
                record["grade"] = float(raw) if raw is not None else None
            except (TypeError, ValueError):
                record["grade"] = None

        try:
            plan = client.call(
                "mod_workshop_get_user_plan", workshopid=workshop_id, userid=client.userid
            )
        except Exception as exc:  # noqa: BLE001
            notes.append(f"workshop {cmid}: plan unavailable ({_describe(exc)})")
        else:
            record["plan"] = _plan_phases(plan)

        try:
            access = client.call(
                "mod_workshop_get_workshop_access_information", workshopid=workshop_id
            )
        except Exception as exc:  # noqa: BLE001
            notes.append(f"workshop {cmid}: access information unavailable ({_describe(exc)})")
        else:
            access = _as_dict(access)
            if access.get("cansubmit") and not access.get("modifyingsubmissionallowed"):
                notes.append(f"workshop {cmid}: a new submission would replace the current one")
            if not access.get("canviewreviewernames"):
                notes.append(f"workshop {cmid}: the workshop hides reviewer names")

    return {"status": "ok", "course_id": course, "workshops": workshops, "notes": notes}


def data_entries(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The field definitions of the course's databases, and the entries this
    student added to them.

    A database (mod_data) is a form with a fixed set of fields; what a student
    "submitted" is a row in that form. Only the student's own rows are
    reported.

    RETURN SHAPE:

        {"status": "ok",
         "course_id": <int>,
         "databases": [
             {"cmid": <int course-module id>,
              "instance": <int database id>,
              "name": <str activity name>,
              "fields": [{"id": <int>, "name": <str>, "type": <str field type>}],
              "entries": [{"id": <int>,
                           "entry_status": <str "approved" / "draft" / "published">,
                           "fields": {<field name>: <str the value entered>},
                           "created": <int unix seconds, or None>}]},
             ...],
         "notes": [<str why something is missing>]}

    `entry_status` is derived: Moodle's data web service does not expose the
    record's own `entry_status` column, so "approved" means a teacher approved
    it, "draft" means the database asks for approval and it has not come, and
    "published" means the entry is live.
    """
    try:
        client = get_instance(instance)
        course = resolve_course(course_id, instance)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    notes: list[str] = []
    databases: list[dict[str, Any]] = []
    try:
        payload = client.call("mod_data_get_databases_by_courses", courseids=[course])
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    for database in _rows(payload, "databases"):
        if not isinstance(database, dict):
            continue
        database_id = as_int(database.get("id"))
        if database_id is None:
            continue
        cmid = as_int(database.get("coursemodule"))
        label = cmid if cmid is not None else database_id
        record: dict[str, Any] = {
            "cmid": cmid,
            "instance": database_id,
            "name": html_to_text(database.get("name")) or "",
            "fields": [],
            "entries": [],
        }
        databases.append(record)

        try:
            fields_payload = client.call("mod_data_get_fields", databaseid=database_id)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"database {label}: fields unavailable ({_describe(exc)})")
            continue
        by_id: dict[int, str] = {}
        for field in _rows(fields_payload, "fields"):
            if not isinstance(field, dict):
                continue
            field_id = as_int(field.get("id"))
            record["fields"].append(
                {"id": field_id, "name": field.get("name"), "type": field.get("type")}
            )
            if field_id is not None:
                by_id[field_id] = str(field.get("name") or f"field {field_id}")

        try:
            search = client.call(
                "mod_data_search_entries", databaseid=database_id, returncontents=True
            )
        except Exception as exc:  # noqa: BLE001
            notes.append(f"{_REFUSED_PREFIX} database {label} ({_describe(exc)})")
            continue

        requires_approval = bool(as_int(database.get("approval")))
        for row in _rows(search, "entries"):
            if not isinstance(row, dict) or as_int(row.get("userid")) != client.userid:
                continue
            entry_id = as_int(row.get("id"))
            detail = row
            if entry_id is not None:
                try:
                    detail = (
                        _as_dict(
                            _pick(
                                client.call(
                                    "mod_data_get_entry", entryid=entry_id, returncontents=True
                                ),
                                "entry",
                            )
                        )
                        or row
                    )
                except Exception as exc:  # noqa: BLE001
                    notes.append(
                        f"database {label}: entry {entry_id} unavailable ({_describe(exc)})"
                    )
            values: dict[str, Any] = {}
            for content in _rows(detail, "contents"):
                if not isinstance(content, dict):
                    continue
                field_id = as_int(content.get("fieldid"))
                values[by_id.get(field_id, f"field {field_id}")] = content.get("content")
            record["entries"].append(
                {
                    "id": entry_id,
                    "entry_status": _entry_status(detail, requires_approval),
                    "fields": values,
                    "created": as_int(detail.get("timecreated")) or as_int(row.get("timecreated")),
                }
            )

        try:
            access = client.call(
                "mod_data_get_data_access_information", databaseid=database_id, groupid=0
            )
        except Exception as exc:  # noqa: BLE001
            notes.append(f"database {label}: access information unavailable ({_describe(exc)})")
        else:
            access = _as_dict(access)
            if not access.get("canaddentry") and not record["entries"]:
                notes.append(f"database {label}: you cannot add entries to this database")

    return {"status": "ok", "course_id": course, "databases": databases, "notes": notes}


def journal_entries(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The journal entries this student wrote.

    A journal holds ONE entry per student, so each journal contributes at most
    one entry here.

    RETURN SHAPE:

        {"status": "ok",
         "course_id": <int>,
         "journals": [
             {"cmid": <int course-module id>,
              "instance": <int journal id>,
              "name": <str activity name>,
              "entries": [{"text": <str the entry, flattened to plain text>,
                           "created": <int unix seconds, or None>}],
              "notes": [<str why the entry is missing>]}],
         "notes": [<str why something is missing>]}

    The journal activity is a plugin rather than Moodle core, and its
    `mod_journal_get_entry` call takes the COURSE MODULE id in a parameter
    called `journalid`. The dashboard's own `get_activity_content` helper
    passes the journal's instance id instead, which Moodle refuses with
    `[invalidparameter]`, so the entry is read here with the parameter the
    plugin actually wants.
    """
    try:
        client = get_instance(instance)
        course = resolve_course(course_id, instance)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    notes: list[str] = []
    journals: list[dict[str, Any]] = []
    try:
        activities = _course_activities(client, course, "journal")
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    for activity in activities:
        cmid = activity["cmid"]
        record: dict[str, Any] = {
            "cmid": cmid,
            "instance": activity["instance"],
            "name": activity["name"],
            "entries": [],
            "notes": [],
        }
        journals.append(record)

        content = get_activity_content(cmid, instance)
        meta = content.get("meta") or {}
        text = meta.get("text")
        if text:
            record["entries"].append(
                {"text": text, "created": meta.get("modified") or meta.get("timemodified")}
            )
            continue

        try:
            raw = _as_dict(client.call("mod_journal_get_entry", journalid=cmid))
        except Exception as exc:  # noqa: BLE001
            reason = _describe(exc)
            record["notes"].append(f"entry unavailable ({reason})")
            notes.append(f"{_REFUSED_PREFIX} journal {cmid} ({reason})")
            continue

        raw_text = raw.get("text")
        if not raw_text:
            record["notes"].append("you have not written an entry in this journal yet")
            continue
        record["entries"].append(
            {"text": html_to_text(raw_text) or "", "created": as_int(raw.get("modified"))}
        )

    return {"status": "ok", "course_id": course, "journals": journals, "notes": notes}


def glossary_entries(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The entries in the course's glossaries, and which ones this student wrote.

    RETURN SHAPE:

        {"status": "ok",
         "course_id": <int>,
         "glossaries": [
             {"cmid": <int course-module id>,
              "instance": <int glossary id>,
              "name": <str activity name>,
              "entries": [{"id": <int>,
                           "term": <str the concept>,
                           "definition": <str the definition, flattened to plain text>,
                           "author": <str the author's full name>,
                           "mine": <bool the student wrote this one>}]},
             ...],
         "notes": [<str why something is missing>]}

    `mine` is what answers "which ones this student authored": Moodle's
    glossary web service reports the author of every entry, and the student's
    own entries are marked by comparing that author with the signed-in user.
    """
    try:
        client = get_instance(instance)
        course = resolve_course(course_id, instance)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    notes: list[str] = []
    glossaries: list[dict[str, Any]] = []
    try:
        payload = client.call("mod_glossary_get_glossaries_by_courses", courseids=[course])
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    for glossary in _rows(payload, "glossaries"):
        if not isinstance(glossary, dict):
            continue
        glossary_id = as_int(glossary.get("id"))
        if glossary_id is None:
            continue
        cmid = as_int(glossary.get("coursemodule"))
        label = cmid if cmid is not None else glossary_id
        record: dict[str, Any] = {
            "cmid": cmid,
            "instance": glossary_id,
            "name": html_to_text(glossary.get("name")) or "",
            "entries": [],
        }
        glossaries.append(record)

        try:
            authors_payload = client.call("mod_glossary_get_authors", id=glossary_id)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"glossary {label}: authors unavailable ({_describe(exc)})")
            authors_payload = {}
        author_names = {
            as_int(author.get("id")): author.get("fullname") or ""
            for author in _rows(authors_payload, "authors")
            if isinstance(author, dict)
        }

        try:
            client.call(
                "mod_glossary_get_entries_by_author",
                id=glossary_id,
                letter=_GLOSSARY_ALL_AUTHORS,
            )
        except Exception as exc:  # noqa: BLE001
            notes.append(f"glossary {label}: entries by author unavailable ({_describe(exc)})")

        try:
            entries_payload = client.call(
                "mod_glossary_get_entries_by_category",
                id=glossary_id,
                categoryid=_GLOSSARY_ALL_CATEGORIES,
            )
        except Exception as exc:  # noqa: BLE001
            notes.append(f"{_REFUSED_PREFIX} glossary {label} ({_describe(exc)})")
            continue

        for entry in _rows(entries_payload, "entries"):
            if not isinstance(entry, dict):
                continue
            author_id = as_int(entry.get("userid"))
            record["entries"].append(
                {
                    "id": as_int(entry.get("id")),
                    "term": html_to_text(entry.get("concept") or "") or None,
                    "definition": html_to_text(entry.get("definition") or "") or None,
                    "author": entry.get("userfullname") or author_names.get(author_id) or "",
                    "mine": author_id == client.userid,
                }
            )

    return {"status": "ok", "course_id": course, "glossaries": glossaries, "notes": notes}


def wiki_pages(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The pages in the course's wikis.

    A wiki activity is made of SUB-WIKIS (one per group in a group wiki, one
    per student in an individual wiki), and every sub-wiki holds pages. The
    pages are listed for each sub-wiki.

    RETURN SHAPE:

        {"status": "ok",
         "course_id": <int>,
         "wikis": [
             {"cmid": <int course-module id>,
              "instance": <int wiki id>,
              "name": <str activity name>,
              "pages": [{"title": <str>,
                         "version": <int the page version, or None>,
                         "author": <str the author, or their user id as text>,
                         "modified": <int unix seconds, or None>}]},
             ...],
         "notes": [<str why something is missing>]}

    `version` comes from `mod_wiki_get_page_for_editing`, which a student is
    normally refused (`[cannoteditpage]`) - the page list itself still carries
    the title, the author and the modification time, so a refused version is a
    missing field, not a missing page.
    """
    try:
        client = get_instance(instance)
        course = resolve_course(course_id, instance)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    notes: list[str] = []
    wikis: list[dict[str, Any]] = []
    try:
        payload = client.call("mod_wiki_get_wikis_by_courses", courseids=[course])
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    for wiki in _rows(payload, "wikis"):
        if not isinstance(wiki, dict):
            continue
        wiki_id = as_int(wiki.get("id"))
        if wiki_id is None:
            continue
        cmid = as_int(wiki.get("coursemodule"))
        label = cmid if cmid is not None else wiki_id
        record: dict[str, Any] = {
            "cmid": cmid,
            "instance": wiki_id,
            "name": html_to_text(wiki.get("name")) or "",
            "pages": [],
        }
        wikis.append(record)

        try:
            subwikis = _rows(client.call("mod_wiki_get_subwikis", wikiid=wiki_id), "subwikis")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"{_REFUSED_PREFIX} wiki {label} ({_describe(exc)})")
            continue

        author_ids: set[int] = set()
        for subwiki in subwikis:
            if not isinstance(subwiki, dict):
                continue
            try:
                listing = _rows(
                    client.call(
                        "mod_wiki_get_subwiki_pages",
                        wikiid=wiki_id,
                        groupid=as_int(subwiki.get("groupid")) or 0,
                        userid=as_int(subwiki.get("userid")) or 0,
                    ),
                    "pages",
                )
            except Exception as exc:  # noqa: BLE001
                notes.append(f"{_REFUSED_PREFIX} wiki {label} ({_describe(exc)})")
                continue
            for page in listing:
                if not isinstance(page, dict):
                    continue
                page_id = as_int(page.get("id"))
                version: Any = None
                if page_id is not None:
                    try:
                        detail = client.call("mod_wiki_get_page_for_editing", pageid=page_id)
                        version = _as_dict(_pick(detail, "pagesection")).get("version")
                    except Exception as exc:  # noqa: BLE001
                        notes.append(
                            f"wiki {label}: page {page_id} version unavailable ({_describe(exc)})"
                        )
                author_id = as_int(page.get("userid"))
                if author_id is not None:
                    author_ids.add(author_id)
                record["pages"].append(
                    {
                        "title": html_to_text(page.get("title") or "") or None,
                        "version": version,
                        "author": str(author_id) if author_id is not None else "",
                        "modified": as_int(page.get("timemodified")),
                    }
                )

        # Names for the page authors, in one call for the whole wiki.
        names = _user_names(client, author_ids)
        for page in record["pages"]:
            for author_id, name in names.items():
                if page.get("author") == str(author_id):
                    page["author"] = name
                    break

        try:
            files = _rows(client.call("mod_wiki_get_subwiki_files", wikiid=wiki_id), "files")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"wiki {label}: files unavailable ({_describe(exc)})")
        else:
            if files:
                notes.append(f"wiki {label}: {len(files)} attached file(s)")

    return {"status": "ok", "course_id": course, "wikis": wikis, "notes": notes}


def _activity_state(modname: str, item: dict[str, Any], notes: list[str]) -> tuple[str, str]:
    """One activity's state and one-line detail, for the overview.

    The state is "unknown" when the family reported a refusal for this very
    activity, because "Moodle would not tell us" is not the same as "nothing
    was handed in".
    """
    cmid = item.get("cmid")
    refused = any(
        note.startswith(_REFUSED_PREFIX) and f" {cmid} (" in note for note in notes
    )

    if modname == "workshop":
        if refused:
            return "unknown", "Moodle would not report this workshop"
        if item.get("submitted"):
            stamp = _when(item.get("submitted_at"))
            detail = f"submitted{f' on {stamp}' if stamp else ''}"
            if item.get("grade") is not None:
                detail += f", grade {item.get('grade')}"
            assessments = item.get("assessments") or []
            if assessments:
                detail += f", {len(assessments)} assessment(s) received"
            return "submitted", detail
        return "not_submitted", "nothing handed in yet"

    if modname == "data":
        if refused:
            return "unknown", "Moodle would not report this database"
        entries = item.get("entries") or []
        if entries:
            count = len(entries)
            return "submitted", f"{count} entr{'y' if count == 1 else 'ies'} added"
        return "not_submitted", "no entries added"

    if modname == "journal":
        if refused:
            return "unknown", "Moodle would not report this journal"
        entries = item.get("entries") or []
        if entries:
            count = len(entries)
            return "submitted", f"{count} entr{'y' if count == 1 else 'ies'} written"
        return "not_submitted", "no entry written yet"

    if modname == "glossary":
        if refused:
            return "unknown", "Moodle would not report this glossary"
        entries = item.get("entries") or []
        mine = [entry for entry in entries if entry.get("mine")]
        if mine:
            return "submitted", f"{len(mine)} of {len(entries)} entries are yours"
        return "not_submitted", "no glossary entries written yet"

    if modname == "wiki":
        if refused:
            return "unknown", "Moodle would not report this wiki"
        pages = item.get("pages") or []
        if pages:
            count = len(pages)
            return "submitted", f"{count} page(s) in the wiki"
        return "not_submitted", "the wiki has no pages yet"

    return "unknown", "no state available"


def submissions_overview(
    course_id: Any, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """One line per activity the student has produced something in.

    This is the course-wide answer to "what have I actually handed in?", built
    on the per-activity functions above.

    RETURN SHAPE:

        {"status": "ok",
         "course_id": <int>,
         "activities": [
             {"cmid": <int course-module id>,
              "name": <str activity name>,
              "modname": <str "workshop" / "data" / "journal" / "glossary" / "wiki">,
              "state": <str "submitted" / "not_submitted" / "unknown">,
              "detail": <str one line saying what and when>}],
         "notes": [<str why something is missing>]}

    `state` is "submitted" when the student has produced something in the
    activity, "not_submitted" when the activity exists but is empty for them,
    and "unknown" when Moodle refused to say.
    """
    try:
        client = get_instance(instance)
        course = resolve_course(course_id, instance)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)

    notes: list[str] = []
    activities: list[dict[str, Any]] = []

    families = (
        ("workshop", "workshops", workshop_submission),
        ("data", "databases", data_entries),
        ("journal", "journals", journal_entries),
        ("glossary", "glossaries", glossary_entries),
        ("wiki", "wikis", wiki_pages),
    )
    for modname, collection, function in families:
        try:
            result = function(course, instance)
        except Exception as exc:  # noqa: BLE001 - one family must not sink the rest
            notes.append(f"{modname}: {_describe(exc)}")
            continue
        if result.get("status") != "ok":
            notes.append(f"{modname}: {result.get('reason')}")
            continue
        for item in result.get(collection) or []:
            if not isinstance(item, dict):
                continue
            state, detail = _activity_state(modname, item, result.get("notes") or [])
            activities.append(
                {
                    "cmid": item.get("cmid"),
                    "name": item.get("name") or "",
                    "modname": modname,
                    "state": state,
                    "detail": detail,
                }
            )

    return {"status": "ok", "course_id": course, "activities": activities, "notes": notes}
