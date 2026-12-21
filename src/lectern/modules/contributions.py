"""Student contributions — the writes a student makes on their own work.

This module owns the *contribution* half of the dashboard: the seven things a
Moodle student can add to a course that the read-only clone cannot do. It is
the write counterpart of `lectern.modules.submissions`, which only reads.

    submit_workshop       submit or update a workshop submission
    set_journal_entry     write or replace a journal entry
    add_database_entry    add a row to a database activity
    add_glossary_entry    add a term to a glossary
    create_wiki_page      create a page in a wiki sub-wiki
    withdraw_assignment   destroy an assignment submission
    submit_questionnaire  answer a questionnaire

    contribution_status   what the student already contributed (READ)

Ground rules
------------
- A write never raises for a Moodle refusal. It returns
  `{"status": "error", "reason": "<Moodle's own words>"}`.
- A read never calls a write. `contribution_status` is the only reader here
  and it only reads.
- Input is validated BEFORE Moodle is called, so an empty title never reaches
  a real course.
- The Moodle token never appears in a return value or a log line.

The Moodle facts behind the shapes (all read off Moodle 4.5's own source and
probed with deliberately invalid ids — never a live write):

- **`mod_workshop_add_submission`** takes `workshopid` (the activity's own
  id, not the cmid), `title` (PARAM_TEXT) and `content` (PARAM_RAW) plus an
  optional `contentformat` (default FORMAT_MOODLE). It is NOT a single
  JSON-string `submission` parameter — that shape belongs to other plugins.
  It answers `{"status": bool, "submissionid": int, "warnings": []}` and
  answers `status: false` (rather than raising) when its own validation
  rejects the text.
- **`mod_workshop_update_submission`** takes `submissionid`, `title` and
  `content`, and answers `{"status": bool, "warnings": []}` — no id, because
  the id is the one the caller already has.
- **`mod_workshop_get_submission`** and
  **`mod_workshop_get_submission_assessments`** take a `submissionid`; only
  the plural **`mod_workshop_get_submissions`** takes a `workshopid`.
- **`mod_journal_set_text`** takes `journalid` — and that is the COURSE
  MODULE id, not the journal's instance id (the plugin's own source calls it
  "course module id of journal" and resolves it with
  `get_coursemodule_from_instance('journal', $journalid)`). `mod_journal` is
  not Moodle core; it is the third-party `elearningsoftware/moodle-mod_journal`
  plugin, so its parameter names cannot be read off Moodle's own tree.
- **`mod_data_add_entry`** takes `databaseid` and a `data` list of
  `{"fieldid", "subfield", "value"}` — and each `value` must be JSON
  ENCODED, because Moodle runs `json_decode()` on it before storing it.
  It answers `{"newentryid": int, ...}` where `newentryid` is 0 when the
  entry was rejected rather than created.
- **`mod_glossary_add_entry`** takes `glossaryid`, `concept`, `definition`
  and `definitionformat` (the format companion of an
  `external_format_value`, and required).
- **`mod_wiki_new_page`** takes `title` and `content`, plus `wikiid` or
  `subwikiid` and `userid`/`groupid`. An unknown `wikiid` answers
  `[incorrectwikiid]`; a title that already exists answers `[pageexists]`.
- **`mod_assign_remove_submission`** takes `userid` and `assignid` — the
  assignment's own id, not the cmid — and answers `{"status": bool,
  "warnings": []}`.
- **`mod_questionnaire_submit_questionnaire_response`** takes
  `questionnaireid`, `surveyid`, `userid`, `cmid`, `sec`, `completed`,
  `rid`, `submit`, `action` and a `responses` list of `{"name", "value"}`.
  The `name` of each answer must be `response_<questionnaireid>_<questionid>`
  (with `_<choiceid>` for a multiple-choice answer), because the plugin
  splits it on `_`. `mod_questionnaire` is also NOT core — it is the
  third-party `moodle-mod_questionnaire` plugin, and on these instances only
  the SUBMIT function is registered: the read functions are absent from the
  site's `external_functions` table, so the question ids cannot be listed
  through the web service and must be supplied by the caller.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from ..instances import get_instance
from ..moodle_client import MoodleError
from ..moodle_service import DEFAULT_INSTANCE, as_int, resolve_activity_module

logger = logging.getLogger(__name__)

# Moodle's own text format constants (lib/weblib.php).
FORMAT_MOODLE = 0
FORMAT_HTML = 1

# The glossary's "every category" sentinel (mod_glossary).
_GLOSSARY_ALL_CATEGORIES = -1


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------


def _error(reason: str) -> dict[str, Any]:
    """A refusal, in the one shape every function here uses."""
    return {"status": "error", "reason": reason}


def _describe(exc: Exception) -> str:
    """A Moodle refusal as one line of prose: `[code] message`."""
    if isinstance(exc, MoodleError):
        return f"[{exc.errorcode}] {exc.message}"
    return f"{type(exc).__name__}: {exc}"


def _rows(payload: Any, key: str) -> list[dict[str, Any]]:
    """The list under `key` of a Moodle payload, or an empty list."""
    if isinstance(payload, dict):
        value = payload.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
    return []


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _warning_text(warnings: Any) -> list[str]:
    """Moodle's warnings as plain sentences."""
    text: list[str] = []
    for warning in warnings if isinstance(warnings, list) else []:
        if not isinstance(warning, dict):
            continue
        item = warning.get("item") or warning.get("fieldname")
        message = warning.get("message") or warning.get("notification") or ""
        if item and message:
            text.append(f"{item}: {message}")
        elif message:
            text.append(str(message))
    return text


def _activity(client: Any, cmid: int) -> tuple[dict[str, Any] | None, str | None]:
    """Resolve a cmid to its activity: `{modname, instance, name}`.

    Returns `(None, reason)` when the cmid does not resolve to an activity.
    """
    try:
        resolved = resolve_activity_module(client, cmid)
    except Exception as exc:  # noqa: BLE001 - a bad cmid is a refusal, not a crash
        return None, _describe(exc)
    modname = resolved.get("modname")
    instance = as_int(resolved.get("instance"))
    if not modname or instance is None:
        return None, f"cmid {cmid} does not resolve to an activity"
    return {
        "modname": str(modname),
        "instance": instance,
        "name": resolved.get("name"),
    }, None


def _expect(activity: dict[str, Any], cmid: int, modname: str) -> str | None:
    """Complain when a cmid is not the kind of activity the caller expects."""
    if activity["modname"] != modname:
        return f"cmid {cmid} is a '{activity['modname']}' activity, not a {modname}"
    return None


def _student_workshop_submission(client: Any, workshop_id: int) -> int | None:
    """The student's own workshop submission id, or None if they have none.

    `mod_workshop_get_submissions` is the plural call: it takes a
    `workshopid`, not a `submissionid`.
    """
    payload = client.call(
        "mod_workshop_get_submissions",
        workshopid=workshop_id,
        userid=client.userid,
    )
    rows = _rows(payload, "submissions")
    mine = [row for row in rows if as_int(row.get("authorid")) == client.userid]
    if not mine:
        # Moodle hides the author on some workshops; the call was already
        # scoped to this student, so an unnamed row is still theirs.
        mine = [row for row in rows if row.get("authorid") in (None, "")]
    for row in mine:
        submission_id = as_int(row.get("id"))
        if submission_id is not None:
            return submission_id
    return None


# --------------------------------------------------------------------------
# the writes
# --------------------------------------------------------------------------


def submit_workshop(
    cmid: int, title: str, text: str, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Submit, or update, the student's own workshop submission. WRITES.

    The student keeps exactly one submission per workshop. If they already
    have one it is updated in place; if they have none a new one is created.
    A second submission is never created.

    RETURN SHAPE:
        `{"status": "ok", "cmid": int, "submission_id": int | None,
        "updated": bool, "notes": [str]}`
        - `status` is "ok" when Moodle stored the submission, "error"
          otherwise.
        - `cmid` echoes the course module id that was asked for.
        - `submission_id` is the workshop submission's own id, or None when
          Moodle did not give one.
        - `updated` is True when an existing submission was changed, False
          when a new one was created.
        - `notes` holds short human-readable remarks, including any warning
          Moodle attached to the write.
    """
    if not isinstance(title, str) or not title.strip():
        return _error("a workshop submission needs a non-empty title")
    if not isinstance(text, str) or not text.strip():
        return _error("a workshop submission needs non-empty content")

    client = get_instance(instance)
    activity, problem = _activity(client, cmid)
    if activity is None:
        return _error(problem or f"cmid {cmid} does not resolve to an activity")
    wrong = _expect(activity, cmid, "workshop")
    if wrong:
        return _error(wrong)

    notes: list[str] = []
    try:
        submission_id = _student_workshop_submission(client, activity["instance"])
    except Exception as exc:  # noqa: BLE001
        return _error(f"could not read the existing workshop submission: {_describe(exc)}")

    updated = submission_id is not None
    try:
        if updated:
            result = client.call(
                "mod_workshop_update_submission",
                submissionid=submission_id,
                title=title,
                content=text,
                contentformat=FORMAT_MOODLE,
            )
        else:
            result = client.call(
                "mod_workshop_add_submission",
                workshopid=activity["instance"],
                title=title,
                content=text,
                contentformat=FORMAT_MOODLE,
            )
    except Exception as exc:  # noqa: BLE001
        return _error(f"the workshop refused the submission: {_describe(exc)}")

    result = _as_dict(result)
    notes.extend(_warning_text(result.get("warnings")))
    if not result.get("status"):
        # Moodle's own validation refused the text. Nothing was written.
        reason = "; ".join(notes) or "Moodle refused the workshop submission"
        return _error(reason)

    if not updated:
        submission_id = as_int(result.get("submissionid"))
    notes.insert(
        0,
        f"existing submission {submission_id} updated"
        if updated
        else f"new submission {submission_id} created",
    )
    return {
        "status": "ok",
        "cmid": int(cmid),
        "submission_id": submission_id,
        "updated": updated,
        "notes": notes,
    }


def set_journal_entry(
    cmid: int, text: str, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Write or replace the student's journal entry. WRITES.

    The `journalid` parameter of `mod_journal_set_text` is the COURSE MODULE
    id, not the journal's instance id — established live on 2026-10-20 and
    the source of a bug in the older `_journal_entry` helper. `mod_journal` is
    NOT Moodle core: it is the third-party `elearningsoftware/moodle-mod_journal`
    plugin, so its parameter names cannot be read off Moodle's own tree and
    are taken from that plugin's `classes/external/set_text.php`.

    RETURN SHAPE:
        `{"status": "ok", "cmid": int, "text": str, "notes": [str]}`
        - `status` is "ok" when Moodle stored the entry, "error" otherwise.
        - `cmid` echoes the course module id that was asked for.
        - `text` is the entry as Moodle now holds it.
        - `notes` holds short human-readable remarks.
    """
    if not isinstance(text, str) or not text.strip():
        return _error("a journal entry needs non-empty text")

    client = get_instance(instance)
    try:
        payload = client.call(
            "mod_journal_set_text",
            journalid=int(cmid),
            text=text,
            format=FORMAT_HTML,
            itemid=0,
        )
    except Exception as exc:  # noqa: BLE001
        return _error(f"the journal refused the entry: {_describe(exc)}")

    payload = _as_dict(payload)
    notes: list[str] = []
    status = payload.get("status")
    if isinstance(status, str) and status.lower() != "ok":
        return _error(f"the journal refused the entry: {status}")
    written = payload.get("text")
    notes.append("journal entry written")
    return {
        "status": "ok",
        "cmid": int(cmid),
        "text": written if isinstance(written, str) else text,
        "notes": notes,
    }


def add_database_entry(
    cmid: int, fields: list[dict[str, Any]], instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Add an entry to a database activity. WRITES.

    `fields` is a list of `{"fieldid": int, "value": str}` — one per field of
    the database. Each value is JSON-encoded before it is sent, because
    Moodle runs `json_decode()` on it: a plain text value must arrive as a
    JSON string and a multiple-choice value as a JSON array.

    RETURN SHAPE:
        `{"status": "ok", "cmid": int, "entry_id": int | None, "notes": [str]}`
        - `status` is "ok" when Moodle created the entry, "error" otherwise.
        - `cmid` echoes the course module id that was asked for.
        - `entry_id` is the new entry's id, or None when Moodle did not
          create one.
        - `notes` holds short human-readable remarks, including any field
          notification Moodle attached.
    """
    if not isinstance(fields, list) or not fields:
        return _error("a database entry needs at least one field")
    payload: list[dict[str, Any]] = []
    for item in fields:
        if not isinstance(item, dict):
            return _error("every database field must be a dict with 'fieldid' and 'value'")
        if "fieldid" not in item:
            return _error("every database field needs a 'fieldid'")
        field_id = as_int(item.get("fieldid"))
        if field_id is None:
            return _error(f"database field {item.get('fieldid')!r} has no usable 'fieldid'")
        if "value" not in item:
            return _error(f"database field {field_id} has no 'value'")
        try:
            encoded = json.dumps(item.get("value"))
        except (TypeError, ValueError) as exc:
            return _error(f"database field {field_id} has a value that cannot be encoded: {exc}")
        payload.append(
            {"fieldid": field_id, "subfield": str(item.get("subfield") or ""), "value": encoded}
        )

    client = get_instance(instance)
    activity, problem = _activity(client, cmid)
    if activity is None:
        return _error(problem or f"cmid {cmid} does not resolve to an activity")
    wrong = _expect(activity, cmid, "data")
    if wrong:
        return _error(wrong)

    try:
        result = client.call(
            "mod_data_add_entry",
            databaseid=activity["instance"],
            groupid=0,
            data=payload,
        )
    except Exception as exc:  # noqa: BLE001
        return _error(f"the database refused the entry: {_describe(exc)}")

    result = _as_dict(result)
    notes: list[str] = []
    # Moodle splits its complaints over three keys: a general notice, one
    # notice per field, and the usual warnings.
    notes.extend(_warning_text(result.get("generalnotifications")))
    notes.extend(_warning_text(result.get("fieldnotifications")))
    notes.extend(_warning_text(result.get("warnings")))
    entry_id = as_int(result.get("newentryid"))
    if not entry_id:
        # Moodle reports 0 when its own validation rejected the entry, so
        # nothing was written.
        reason = "; ".join(notes) or "Moodle did not create the database entry"
        return _error(reason)
    notes.insert(0, f"database entry {entry_id} created")
    return {
        "status": "ok",
        "cmid": int(cmid),
        "entry_id": entry_id,
        "notes": notes,
    }


def add_glossary_entry(
    cmid: int, term: str, definition: str, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Add a term to a glossary. WRITES.

    RETURN SHAPE:
        `{"status": "ok", "cmid": int, "entry_id": int | None, "notes": [str]}`
        - `status` is "ok" when Moodle stored the entry, "error" otherwise.
        - `cmid` echoes the course module id that was asked for.
        - `entry_id` is the glossary entry's id, or None when Moodle did not
          create one.
        - `notes` holds short human-readable remarks.
    """
    if not isinstance(term, str) or not term.strip():
        return _error("a glossary entry needs a non-empty term")
    if not isinstance(definition, str) or not definition.strip():
        return _error("a glossary entry needs a non-empty definition")

    client = get_instance(instance)
    activity, problem = _activity(client, cmid)
    if activity is None:
        return _error(problem or f"cmid {cmid} does not resolve to an activity")
    wrong = _expect(activity, cmid, "glossary")
    if wrong:
        return _error(wrong)

    try:
        result = client.call(
            "mod_glossary_add_entry",
            glossaryid=activity["instance"],
            concept=term,
            definition=definition,
            definitionformat=FORMAT_HTML,
            options=[],
        )
    except Exception as exc:  # noqa: BLE001
        return _error(f"the glossary refused the entry: {_describe(exc)}")

    result = _as_dict(result)
    notes: list[str] = []
    notes.extend(_warning_text(result.get("warnings")))
    entry_id = as_int(result.get("entryid"))
    if not entry_id:
        reason = "; ".join(notes) or "Moodle did not create the glossary entry"
        return _error(reason)
    notes.insert(0, f"glossary entry {entry_id} created")
    return {
        "status": "ok",
        "cmid": int(cmid),
        "entry_id": entry_id,
        "notes": notes,
    }


def create_wiki_page(
    cmid: int, title: str, text: str, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Create a page in a wiki sub-wiki. WRITES.

    The page is created in the student's own sub-wiki: Moodle picks it from
    the group and user ids. A title that already exists in that sub-wiki is
    refused by Moodle with `[pageexists]`.

    RETURN SHAPE:
        `{"status": "ok", "cmid": int, "page_id": int | None, "notes": [str]}`
        - `status` is "ok" when Moodle created the page, "error" otherwise.
        - `cmid` echoes the course module id that was asked for.
        - `page_id` is the new page's id, or None when Moodle did not create
          one.
        - `notes` holds short human-readable remarks.
    """
    if not isinstance(title, str) or not title.strip():
        return _error("a wiki page needs a non-empty title")
    if not isinstance(text, str) or not text.strip():
        return _error("a wiki page needs non-empty content")

    client = get_instance(instance)
    activity, problem = _activity(client, cmid)
    if activity is None:
        return _error(problem or f"cmid {cmid} does not resolve to an activity")
    wrong = _expect(activity, cmid, "wiki")
    if wrong:
        return _error(wrong)

    try:
        result = client.call(
            "mod_wiki_new_page",
            title=title,
            content=text,
            wikiid=activity["instance"],
            userid=client.userid,
            groupid=0,
        )
    except Exception as exc:  # noqa: BLE001
        return _error(f"the wiki refused the page: {_describe(exc)}")

    result = _as_dict(result)
    notes: list[str] = []
    notes.extend(_warning_text(result.get("warnings")))
    page_id = as_int(result.get("pageid"))
    if not page_id:
        reason = "; ".join(notes) or "Moodle did not create the wiki page"
        return _error(reason)
    notes.insert(0, f"wiki page {page_id} created")
    return {
        "status": "ok",
        "cmid": int(cmid),
        "page_id": page_id,
        "notes": notes,
    }


def withdraw_assignment(cmid: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Withdraw the student's assignment submission. WRITES — AND DESTROYS IT.

    This discards the student's submitted work permanently. Moodle deletes
    the submission and its attached files; there is no undo, and the
    assignment has to be submitted again from scratch. Only call it when the
    student has asked for it in so many words.

    RETURN SHAPE:
        `{"status": "ok", "cmid": int, "assignment_id": int, "notes": [str]}`
        - `status` is "ok" when Moodle removed the submission, "error"
          otherwise.
        - `cmid` echoes the course module id that was asked for.
        - `assignment_id` is the assignment's own id (not the cmid) — the id
          `mod_assign_remove_submission` needs.
        - `notes` holds short human-readable remarks.
    """
    client = get_instance(instance)
    activity, problem = _activity(client, cmid)
    if activity is None:
        return _error(problem or f"cmid {cmid} does not resolve to an activity")
    wrong = _expect(activity, cmid, "assign")
    if wrong:
        return _error(wrong)

    try:
        result = client.call(
            "mod_assign_remove_submission",
            userid=client.userid,
            assignid=activity["instance"],
        )
    except Exception as exc:  # noqa: BLE001
        return _error(f"the assignment refused the withdrawal: {_describe(exc)}")

    result = _as_dict(result)
    notes: list[str] = []
    notes.extend(_warning_text(result.get("warnings")))
    if not result.get("status"):
        reason = "; ".join(notes) or "Moodle did not remove the submission"
        return _error(reason)
    notes.insert(0, f"submission withdrawn from assignment {activity['instance']}")
    return {
        "status": "ok",
        "cmid": int(cmid),
        "assignment_id": activity["instance"],
        "notes": notes,
    }


def submit_questionnaire(
    cmid: int, responses: list[dict[str, Any]], instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Answer a questionnaire activity. WRITES.

    `responses` is a list of `{"name": str, "value": str}`. The `name` must be
    `response_<questionnaireid>_<questionid>` — optionally with a
    `_<choiceid>` for a multiple-choice answer — because the plugin splits it
    on `_` to work out which question an answer belongs to.

    The question ids cannot be listed through the web service: only
    `mod_questionnaire_submit_questionnaire_response` is registered on these
    Moodle instances, and the read functions are missing from the site's
    `external_functions` table altogether. The caller therefore has to
    supply the question ids, which are visible in the questionnaire's own
    HTML. A response built from the wrong ids is rejected by Moodle's own
    format check and never stored.

    RETURN SHAPE:
        `{"status": "ok", "cmid": int, "notes": [str]}`
        - `status` is "ok" when Moodle accepted the response, "error"
          otherwise.
        - `cmid` echoes the course module id that was asked for.
        - `notes` holds short human-readable remarks, including any warning
          Moodle attached to the submission.
    """
    if not isinstance(responses, list) or not responses:
        return _error("a questionnaire response needs at least one answer")
    cleaned: list[dict[str, Any]] = []
    for item in responses:
        if not isinstance(item, dict):
            return _error("every questionnaire answer must be a dict with 'name' and 'value'")
        name = str(item.get("name") or "").strip()
        if not name:
            return _error("every questionnaire answer needs a 'name' (the question id)")
        if "value" not in item:
            return _error(f"questionnaire answer {name} has no 'value'")
        cleaned.append({"name": name, "value": str(item.get("value"))})

    client = get_instance(instance)
    activity, problem = _activity(client, cmid)
    if activity is None:
        return _error(problem or f"cmid {cmid} does not resolve to an activity")
    wrong = _expect(activity, cmid, "questionnaire")
    if wrong:
        return _error(wrong)

    try:
        result = client.call(
            "mod_questionnaire_submit_questionnaire_response",
            questionnaireid=activity["instance"],
            # The plugin ignores this one; the survey is read from the
            # activity itself.
            surveyid=0,
            userid=client.userid,
            cmid=int(cmid),
            sec=0,
            completed=0,
            rid=0,
            submit=1,
            action="submit",
            responses=cleaned,
        )
    except Exception as exc:  # noqa: BLE001
        return _error(f"the questionnaire refused the response: {_describe(exc)}")

    result = _as_dict(result)
    notes: list[str] = []
    notes.extend(_warning_text(result.get("warnings")))
    if not result.get("submitted"):
        reason = "; ".join(notes) or "Moodle did not accept the questionnaire response"
        return _error(reason)
    notes.insert(0, "questionnaire response submitted")
    return {
        "status": "ok",
        "cmid": int(cmid),
        "notes": notes,
    }


# --------------------------------------------------------------------------
# the read
# --------------------------------------------------------------------------


def contribution_status(cmid: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """What the student has already contributed in one activity. READS.

    One call per activity family, and a refusal from one family never
    empties the answer: it becomes a note and the answer stays "unknown
    contribution".

    RETURN SHAPE:
        `{"status": "ok", "cmid": int, "modname": str, "contributed": bool,
        "detail": str, "notes": [str]}`
        - `status` is "ok" when the activity could be read, "error" when it
          could not be resolved at all.
        - `cmid` echoes the course module id that was asked for.
        - `modname` is Moodle's name for the activity type ("workshop",
          "journal", "assign", ...).
        - `contributed` is True when the student has already added something
          of their own to the activity, False when they have not, or when
          Moodle will not say.
        - `detail` is one short sentence saying what was found.
        - `notes` holds short human-readable remarks about anything Moodle
          would not answer.
    """
    client = get_instance(instance)
    activity, problem = _activity(client, cmid)
    if activity is None:
        return _error(problem or f"cmid {cmid} does not resolve to an activity")

    modname = activity["modname"]
    notes: list[str] = []
    contributed = False
    detail = f"nothing recorded for this {modname} activity"

    try:
        if modname == "workshop":
            contributed, detail = _workshop_contribution(client, activity["instance"])
        elif modname == "journal":
            contributed, detail = _journal_contribution(client, int(cmid))
        elif modname == "data":
            contributed, detail = _data_contribution(client, activity["instance"])
        elif modname == "glossary":
            contributed, detail = _glossary_contribution(client, activity["instance"])
        elif modname == "wiki":
            contributed, detail = _wiki_contribution(client, activity["instance"])
        elif modname == "assign":
            contributed, detail = _assign_contribution(client, activity["instance"])
        elif modname == "questionnaire":
            detail = "this Moodle cannot read questionnaire answers back"
            notes.append(
                "the questionnaire read functions are not registered on this site, "
                "so a submitted answer cannot be confirmed"
            )
        else:
            detail = f"a {modname} activity is not a contribution surface"
    except Exception as exc:  # noqa: BLE001
        notes.append(f"contribution unknown: {_describe(exc)}")
        detail = f"could not read the {modname} activity"

    return {
        "status": "ok",
        "cmid": int(cmid),
        "modname": modname,
        "contributed": contributed,
        "detail": detail,
        "notes": notes,
    }


def _workshop_contribution(client: Any, workshop_id: int) -> tuple[bool, str]:
    """Has the student submitted to this workshop?"""
    payload = client.call(
        "mod_workshop_get_submissions",
        workshopid=workshop_id,
        userid=client.userid,
    )
    rows = _rows(payload, "submissions")
    mine = [row for row in rows if as_int(row.get("authorid")) == client.userid]
    if not mine:
        mine = [row for row in rows if row.get("authorid") in (None, "")]
    if not mine:
        return False, "no workshop submission yet"
    title = mine[0].get("title")
    stamp = mine[0].get("timemodified") or mine[0].get("timecreated")
    when = f" (last changed {stamp})" if stamp else ""
    label = f' "{title}"' if title else ""
    return True, f"workshop submission{label}{when}"


def _journal_contribution(client: Any, cmid: int) -> tuple[bool, str]:
    """Has the student written a journal entry?"""
    payload = _as_dict(client.call("mod_journal_get_entry", journalid=cmid))
    text = payload.get("text")
    if isinstance(text, str) and text.strip():
        return True, f"journal entry written ({len(text.strip())} characters)"
    return False, "no journal entry yet"


def _data_contribution(client: Any, database_id: int) -> tuple[bool, str]:
    """Has the student added a row to this database?"""
    payload = client.call("mod_data_search_entries", databaseid=database_id, returncontents=True)
    rows = _rows(payload, "entries")
    mine = [row for row in rows if as_int(row.get("userid")) == client.userid]
    if not mine:
        return False, "no database entry yet"
    return True, f"{len(mine)} database entry/entries by the student"


def _glossary_contribution(client: Any, glossary_id: int) -> tuple[bool, str]:
    """Has the student added a term to this glossary?"""
    payload = client.call(
        "mod_glossary_get_entries_by_category",
        id=glossary_id,
        categoryid=_GLOSSARY_ALL_CATEGORIES,
    )
    rows = _rows(payload, "entries")
    mine = [row for row in rows if as_int(row.get("userid")) == client.userid]
    if not mine:
        return False, "no glossary entry yet"
    return True, f"{len(mine)} glossary entry/entries by the student"


def _wiki_contribution(client: Any, wiki_id: int) -> tuple[bool, str]:
    """Has the student written a page in this wiki?"""
    subwikis = _rows(client.call("mod_wiki_get_subwikis", wikiid=wiki_id), "subwikis")
    for subwiki in subwikis:
        subwiki_id = as_int(subwiki.get("id"))
        if subwiki_id is None:
            continue
        try:
            listing = _rows(
                client.call(
                    "mod_wiki_get_subwiki_pages",
                    wikiid=subwiki_id,
                    groupid=as_int(subwiki.get("groupid")) or 0,
                    userid=client.userid,
                ),
                "pages",
            )
        except Exception:  # noqa: BLE001 - one unreadable sub-wiki is not fatal
            continue
        mine = [row for row in listing if as_int(row.get("userid")) == client.userid]
        if mine:
            return True, f"{len(mine)} wiki page(s) by the student"
    return False, "no wiki page yet"


def _assign_contribution(client: Any, assignment_id: int) -> tuple[bool, str]:
    """Has the student handed in this assignment?"""
    payload = _as_dict(client.call("mod_assign_get_submission_status", assignid=assignment_id))
    last = _as_dict(payload.get("lastattempt"))
    submission = _as_dict(last.get("submission"))
    status = submission.get("status")
    if status in (None, "", "new"):
        return False, "no assignment submission yet"
    return True, f"assignment submitted (status {status})"
