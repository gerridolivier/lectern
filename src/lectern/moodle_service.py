"""Domain logic for Lectern — plain Python functions callable from anything
(web, MCP, scripts). Returns JSON-able dicts. No MCP types, no ImageContent, no
docstring fluff for the model — those concerns belong in `server.py`.
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import httpx

from .instances import canonical_instance, get_instance, list_instance_names
from .moodle_client import MoodleError, TOKEN_EXPIRY_ERRORCODES
from .sites import connection_revision
from .util import fmt_time, html_to_text, parallel_map, ttl_cache, MAX_WORKERS

logger = logging.getLogger(__name__)

# "default" is resolved by instances.canonical_instance to LECTERN_DEFAULT_INSTANCE
# or the first connected site. Setting LECTERN_DEFAULT_INSTANCE also makes it the
# literal default argument, which the test suite relies on (tests/conftest.py).
DEFAULT_INSTANCE = os.environ.get("LECTERN_DEFAULT_INSTANCE", "").strip().lower() or "default"


def list_instances() -> list[str]:
    """List the configured Moodle instance names (e.g. 'school', 'college')."""
    return list_instance_names()


def instance_base_url(name: str) -> str | None:
    """Return the Moodle base URL for a configured instance
    ('https://school.example.edu' etc.) — used by the UI to build
    iframe `<base href>` tags so the iframe's relative paths
    (CSS, images, JS) resolve against the Moodle origin instead of
    the lectern-web origin (which would 404 everything)."""
    try:
        return get_instance(name).base_url.rstrip("/")
    except ValueError:
        return None


def set_discussion_subscription(
    discussion_id: int, forum_id: int, subscribed: bool, instance: str
) -> dict[str, Any]:
    """Toggle the per-thread notification bell. Moodle echoes back the resulting
    state, so report that rather than assuming the write landed."""
    client = get_instance(instance)
    result = client.call(
        "mod_forum_set_subscription_state",
        forumid=forum_id,
        discussionid=discussion_id,
        targetstate=1 if subscribed else 0,
    )
    state = result.get("userstate", {})
    sub = state.get("subscribed")
    return {
        "discussion_id": result.get("id"),
        "name": result.get("name"),
        "subscribed": sub,
        # None means Moodle didn't report a state. Collapsing that to "muted:
        # False" would read as a confirmed "still subscribed" when the truth is
        # that the read-back told us nothing.
        "muted": None if sub is None else sub is False,
        **({"warning": "Moodle did not report a subscription state; treat as unknown."}
           if sub is None else {}),
    }


def mute_forum_discussion(
    discussion_id: int, forum_id: int, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Mute a forum discussion thread — stop receiving notifications for new
    posts and replies in it. This is the bell/'mute' toggle shown on a
    discussion in Moodle's web UI (it unsubscribes you from that thread).

    Get discussion_id and forum_id from get_forum_discussions. Some forums
    (typically Announcements) are force-subscribed by the lecturer and cannot
    be muted — those raise a 'cannotsubscribe' error. For those, turn down
    forum notifications globally with update_user_preferences instead."""
    return set_discussion_subscription(discussion_id, forum_id, subscribed=False, instance=instance)


def unmute_forum_discussion(
    discussion_id: int, forum_id: int, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Unmute a forum discussion thread previously muted with
    mute_forum_discussion — resume notifications for new posts/replies."""
    return set_discussion_subscription(discussion_id, forum_id, subscribed=True, instance=instance)


def get_user_preferences(instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Get the logged-in user's Moodle preferences (notification settings,
    message processor toggles, etc.). Use this before update_user_preferences
    to see current keys/values."""
    client = get_instance(instance)
    data = client.call("core_user_get_user_preferences")
    return [{"name": p.get("name"), "value": p.get("value")} for p in data.get("preferences", [])]


def update_user_preferences(preferences: list[dict[str, str]], instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Update one or more of the logged-in user's Moodle preferences, e.g. to
    quiet down notifications. Each item is {"name": <preference key>, "value":
    <new value>}. Call get_user_preferences first to see valid keys/current
    values — preference names follow Moodle's internal notification-provider
    naming (e.g. 'message_provider_mod_forum_posts_enabled').

    Returns 'applied' (confirmed written), 'unchanged' (already had that value)
    and 'rejected' (silently dropped by Moodle) — always check 'rejected' before telling the user it worked."""
    client = get_instance(instance)
    before = {p["name"]: p["value"] for p in get_user_preferences(instance)}
    payload = [{"type": p["name"], "value": p["value"]} for p in preferences]
    client.call("core_user_update_user_preferences", userid=client.userid, preferences=payload)

    # Moodle silently ignores names outside its allowed set, so confirm by
    # reading back rather than assuming the write landed.
    after = {p["name"]: p["value"] for p in get_user_preferences(instance)}
    applied, unchanged, rejected = [], [], []
    for p in preferences:
        actual = after.get(p["name"])
        if str(actual) == str(p["value"]) == str(before.get(p["name"])):
            # The read-back can't tell a landed write from an ignored one here.
            unchanged.append({"name": p["name"], "value": actual})
        elif str(actual) == str(p["value"]):
            applied.append({"name": p["name"], "value": actual})
        else:
            rejected.append({"name": p["name"], "requested": p["value"], "actual": actual})
    result: dict[str, Any] = {"applied": applied, "unchanged": unchanged, "rejected": rejected}
    if rejected:
        result["note"] = (
            "Moodle ignored the 'rejected' names — they are not settable via this API. "
            "Check the exact key with get_user_preferences."
        )
    return result


# Profile fields a user may change themselves, per auth plugin. Moodle decides
# the authoritative answer; this allowlist stops us sending anything else
# (username and idnumber are never editable). To support another auth plugin,
# add its name here with the fields its config allows.
_EDITABLE_PROFILE_FIELDS: dict[str, tuple[str, ...]] = {
    "manual": (
        "firstname", "lastname", "email", "city", "country", "timezone",
        "description", "url", "phone1", "phone2", "address",
    ),
}
_PROFILE_KEYS = (
    "id", "username", "firstname", "lastname", "fullname", "email", "city",
    "country", "timezone", "description", "url", "phone1", "phone2", "address", "auth",
)


def _editable_fields(auth: Optional[str]) -> list[str]:
    return list(_EDITABLE_PROFILE_FIELDS.get(auth or "", ()))


def get_user_profile(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Get the logged-in user's profile (name, email, city, country, ...) plus
    'editable_fields', the fields update_user_profile will accept for this
    instance's auth plugin. Read-only and safe."""
    client = get_instance(instance)
    users = client.call("core_user_get_users_by_field", field="id", values=[client.userid])
    if not users:
        raise ValueError("Moodle returned no profile for the logged-in user")
    user = {k: users[0].get(k) for k in _PROFILE_KEYS if k in users[0]}
    return {"user": user, "editable_fields": _editable_fields(user.get("auth")), "instance": instance}


def update_user_profile(updates: dict[str, Any], instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Change the logged-in user's profile fields, e.g. {"city": "Springfield"}.
    WRITES to Moodle immediately and cannot be undone from here. Call
    get_user_profile first: only its 'editable_fields' are accepted (never
    username or idnumber).

    Returns 'applied' (field names sent) and 'rejected' ([{field, reason}]) —
    always check 'rejected' before telling the user it worked."""
    profile = get_user_profile(instance)
    allowed = set(profile["editable_fields"])
    applied: list[str] = []
    rejected: list[dict[str, str]] = []
    to_send: dict[str, Any] = {}
    for field, value in updates.items():
        if field not in allowed:
            rejected.append({"field": field, "reason": "not editable"})
        elif field == "email" and "@" not in str(value):
            rejected.append({"field": field, "reason": "invalid email address"})
        else:
            to_send[field] = value
    if not to_send:
        return {"applied": applied, "rejected": rejected}

    client = get_instance(instance)
    try:
        warnings = client.call("core_user_update_users", users=[{"id": client.userid, **to_send}])
    except MoodleError as e:
        rejected.extend({"field": f, "reason": str(e)} for f in to_send)
        return {"applied": applied, "rejected": rejected}
    if warnings:
        # Moodle reports warnings per request, not per field: surface them all
        # rather than guessing which fields landed.
        msg = "; ".join(str(w.get("message", w)) if isinstance(w, dict) else str(w) for w in warnings)
        rejected.extend({"field": f, "reason": msg} for f in to_send)
        return {"applied": applied, "rejected": rejected}
    applied.extend(to_send)
    return {"applied": applied, "rejected": rejected}


def _enrolment_course_id(ref: Any, instance: str) -> int:
    """Like resolve_course, but for courses the user is NOT enrolled in yet
    (resolve_course only sees enrolled ones): numeric ids pass straight
    through, text is looked up with the site's course search."""
    if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
        return int(ref)
    found = get_instance(instance).call(
        "core_course_search_courses", criterianame="search", criteriavalue=str(ref)
    ).get("courses", [])
    if len(found) == 1:
        return found[0]["id"]
    if not found:
        raise ValueError(f"No course matches {ref!r}.")
    raise ValueError(
        f"{ref!r} matches {len(found)} courses: "
        + ", ".join(f"{c['id']}={c.get('shortname')}" for c in found[:6])
        + ". Be more specific or pass the numeric id."
    )


def _self_enrol_methods(course_id: int, client: Any) -> list[dict[str, Any]]:
    methods = []
    for m in client.call("core_enrol_get_course_enrolment_methods", courseid=course_id):
        if m.get("type") != "self":
            continue
        if m.get("status") not in (None, True, "true", 1):
            continue
        required = None  # unknown unless the site tells us
        try:
            info = client.call("enrol_self_get_instance_info", instanceid=m["id"])
            required = bool(info.get("enrolpassword"))
        except MoodleError:
            pass
        methods.append({
            "id": m["id"], "type": "self", "name": m.get("name"),
            "required_key": required, "sortorder": m.get("sortorder", 0),
        })
    return methods


def get_enrollment_methods(course: Any, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """List the self-enrolment methods open on a course (by numeric id, code or
    name fragment): [{id, type, name, required_key, sortorder}]. required_key
    is true when an enrolment key is needed, null if the site did not say.
    Empty list = self-enrolment is not available. Read-only."""
    client = get_instance(instance)
    return _self_enrol_methods(_enrolment_course_id(course, instance), client)


def self_enroll_in_course(course: Any, password: Optional[str] = None, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Enrol the logged-in user in a course via self-enrolment, with the
    enrolment key if one is required. WRITES immediately; there is no
    unenroll tool, leaving is done in the Moodle UI. Only on an explicit user
    request. Never raises: returns {"status": "enrolled", "course_id": N} or
    {"status": "error", "reason": ...}."""
    try:
        client = get_instance(instance)
        course_id = _enrolment_course_id(course, instance)
        methods = _self_enrol_methods(course_id, client)
    except (ValueError, MoodleError) as e:
        return {"status": "error", "reason": str(e)}
    if not methods:
        return {"status": "error", "reason": "self-enrollment closed or unavailable for this course"}
    method = methods[0]
    if method["required_key"] and not password:
        return {"status": "error", "reason": "an enrollment key is required for this course"}
    try:
        result = client.call(
            "enrol_self_enrol_user", courseid=course_id, password=password or "", instanceid=method["id"]
        )
    except MoodleError as e:
        return {"status": "error", "reason": str(e)}
    if isinstance(result, dict) and not result.get("status", True):
        warnings = result.get("warnings") or []
        reason = "; ".join(str(w.get("message", w)) if isinstance(w, dict) else str(w) for w in warnings)
        return {"status": "error", "reason": reason or "invalid enrollment key"}
    return {"status": "enrolled", "course_id": course_id}


def as_int(value: Any) -> int | None:
    """Best-effort int. Moodle returns ids as strings in some fields."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def list_courses(instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """List the courses the logged-in user is enrolled in on a given instance."""
    courses = enrolled_courses(instance)
    return [
        {
            "id": c["id"],
            "shortname": c["shortname"],
            "fullname": c["fullname"],
            "visible": c.get("visible", 1) == 1,
            # Moodle's core_enrol_get_users_courses returns isfavourite as 0/1;
            # surface as a strict boolean so the frontend doesn't have to
            # normalise. Default False when Moodle omits the field (older
            # backends / different WS functions).
            "isfavourite": bool(int(c.get("isfavourite", 0))),
            # Moodle exposes the category id as `category` (a STRING).
            # Normalise to an int `categoryid` so the frontend can group
            # courses under their category without string games.
            "categoryid": as_int(c.get("category")),
        }
        for c in courses
    ]


def get_course_contents(course_id: Any, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Get the section/module structure of a course: topics, resources, links, and files."""
    client = get_instance(instance)
    sections = course_sections(resolve_course(course_id, instance), instance)
    result = []
    for section in sections:
        modules = [
            {
                "id": m.get("id"),
                "name": m.get("name"),
                "modname": m.get("modname"),
                "url": m.get("url"),
                "description": html_to_text(m.get("description")),
                "files": [
                    {
                        "filename": f.get("filename"),
                        "fileurl": f.get("fileurl"),
                        "mimetype": f.get("mimetype"),
                        "filesize": f.get("filesize"),
                    }
                    for f in m.get("contents", [])
                    if f.get("type") == "file" and f.get("fileurl")
                ],
            }
            for m in section.get("modules", [])
        ]
        result.append(
            {
                "id": section.get("id"),
                "name": section.get("name"),
                "summary": html_to_text(section.get("summary")),
                "modules": modules,
            }
        )
    return result


def list_assignments(course_id: Any = None, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """List assignments (with due dates) for one course, or all enrolled courses
    if course_id is omitted. Accepts a numeric id or part of a course code/name."""
    client = get_instance(instance)
    if course_id is not None:
        course_ids = [resolve_course(course_id, instance)]
    else:
        course_ids = list(course_names(client))

    data = client.call("mod_assign_get_assignments", courseids=course_ids)
    assignments = []
    for course in data.get("courses", []):
        for a in course.get("assignments", []):
            assignments.append(
                {
                    "id": a.get("id"),
                    "courseid": a.get("course"),
                    "name": a.get("name"),
                    "duedate": fmt_time(a.get("duedate")),
                    "cutoffdate": fmt_time(a.get("cutoffdate")),
                    "intro": html_to_text(a.get("intro")),
                }
            )
    return assignments


# ---- handing in an assignment ----
#
# Saving a submission replaces it: a typed answer that isn't sent is blanked,
# and files missing from a new set are deleted. Moodle also drops files it
# doesn't accept without saying so. So everything is checked first, sent back in
# full, and read back afterwards. The website does the same in
# site/js/data/handin.js.


def _assignment_settings(client: Any, assignment_id: int) -> dict[str, Any]:
    data = client.call("mod_assign_get_assignments")
    for course in data.get("courses") or []:
        for a in course.get("assignments") or []:
            if a.get("id") == assignment_id:
                return a
    raise ValueError(f"No assignment with id {assignment_id} in your courses. Use the 'id' from list_assignments.")


def _own_submission(client: Any, assignment: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(last attempt, submission) as Moodle has them now; the group's
    submission when the assignment is handed in as a group."""
    data = client.call("mod_assign_get_submission_status", assignid=assignment["id"])
    last = data.get("lastattempt") or {}
    return last, last.get("teamsubmission" if assignment.get("teamsubmission") else "submission") or {}


def _plugin(submission: dict[str, Any], kind: str) -> dict[str, Any]:
    return next((p for p in submission.get("plugins") or [] if p.get("type") == kind), {})


def _typed_answer(submission: dict[str, Any]) -> dict[str, Any]:
    fields = _plugin(submission, "onlinetext").get("editorfields") or []
    return next((f for f in fields if f.get("name") == "onlinetext"), {})


def _submitted_files(submission: dict[str, Any]) -> list[dict[str, Any]]:
    return [f for area in _plugin(submission, "file").get("fileareas") or [] for f in area.get("files") or []]


def _version(submission: dict[str, Any]) -> tuple[Any, Any]:
    return submission.get("status") or "new", submission.get("timemodified")


def _plain_to_html(text: str) -> str:
    paragraphs = re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip())
    return "".join("<p>" + html.escape(p, quote=False).replace("\n", "<br>") + "</p>" for p in paragraphs)


def _same_text(a: Any, b: Any) -> bool:
    return (html_to_text(a) or "").split() == (html_to_text(b) or "").split()


def _stored_filename(name: str) -> str:
    """The name Moodle will store (its PARAM_FILE cleaning), so it can be
    recognised when the submission is read back."""
    name = re.sub(r"[\x00-\x1f\x7f]|[&<>\"`|':\\/]", "", unicodedata.normalize("NFC", name))
    name = re.sub(r"\.\.+", "", name)
    if name in ("", "."):
        raise ValueError("Give the file a proper name first.")
    return name


def _file_set(client: Any, submission: dict[str, Any], limit: int, name: str, content: bytes) -> list[tuple[str, bytes]]:
    """The full new set of files. Files already there are kept, except one with
    the same name, or the only one when just one is allowed."""
    old = [f for f in _submitted_files(submission) if f.get("filename") != name]
    if limit == 1:
        return [(name, content)]
    if len(old) + 1 > limit:
        raise ValueError(f"This assignment allows {limit} files and already has {len(old)}. Remove one in Moodle first.")
    if any((f.get("filepath") or "/") != "/" for f in old):
        raise ValueError("Your files there are in folders, which would be lost. Add this file in Moodle instead.")
    files = []
    for f in old:
        data = client.download_file(f["fileurl"])
        if f.get("filesize") and len(data) != f["filesize"]:
            raise ValueError(f"Could not load {f['filename']} in full, so nothing was changed. Try again.")
        files.append((f["filename"], data))
    return [*files, (name, content)]


def _needs_statement(assignment: dict[str, Any], accept_statement: bool) -> Optional[dict[str, Any]]:
    if not assignment.get("requiresubmissionstatement") or accept_statement:
        return None
    return {
        "status": "statement_required",
        "statement": html_to_text(assignment.get("submissionstatement"))
        or "This submission is my own work, except where I have acknowledged the use of the works of other people.",
        "warnings": ["Nothing was sent. Show the student this statement; only they can agree to it."],
    }


def _finalize(client: Any, assignment: dict[str, Any], accept_statement: bool) -> list[Any]:
    """Ask Moodle to take the draft as handed in. Returns its complaints; the
    caller reads the real status back either way."""
    try:
        return list(client.call("mod_assign_submit_for_grading", assignmentid=assignment["id"],
                                acceptsubmissionstatement=bool(accept_statement)) or [])
    except (MoodleError, httpx.HTTPError) as exc:
        message = str(exc) if isinstance(exc, MoodleError) else "Lost the connection to Moodle."
        logger.warning("assignment %s: hand-in failed: %s", assignment["id"], type(exc).__name__)
        return [{"item": "submit_for_grading", "message": message}]


def _outcome(
    assignment: dict[str, Any], submission: dict[str, Any], warnings: list[Any], finalize: bool,
    last: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """What Moodle holds now, never what we asked for."""
    status = submission.get("status") or "new"
    if finalize and status != "submitted" and not warnings:
        own = ((last or {}).get("submission") or {}).get("status")
        if assignment.get("teamsubmission") and own == "submitted":
            # The group's work stays a draft until every member hands in.
            warnings = ["The student's own part is handed in. Moodle is waiting for the other group members to hand in too."]
        else:
            warnings = ["Moodle has not marked this as handed in. Check the assignment in Moodle."]
    result = {"status": status if status in ("draft", "submitted") else "failed",
              "submission_id": submission.get("id"), "warnings": warnings}
    if assignment.get("teamsubmission"):
        result["group_submission"] = True
    return result


def _submission_rules(a: dict[str, Any]) -> tuple[dict[tuple[Any, Any], Any], set[Any]]:
    """(submission settings, enabled kinds). Refuses what Lectern can't hand in."""
    settings = {(c.get("plugin"), c.get("name")): c.get("value")
                for c in a.get("configs") or [] if c.get("subtype") == "assignsubmission"}
    kinds = {plugin for (plugin, name), value in settings.items() if name == "enabled" and str(value) == "1"}
    if a.get("nosubmissions") or not kinds & {"file", "onlinetext"}:
        raise ValueError("This assignment takes no online submissions.")
    if kinds - {"file", "onlinetext", "comments"}:
        raise ValueError("This assignment asks for something Lectern can't hand in. Use Moodle.")
    if a.get("timelimit"):
        raise ValueError("This assignment has a time limit, which only starts properly in Moodle. Use Moodle.")
    return settings, kinds


def _file_types(settings: dict[tuple[Any, Any], Any]) -> list[str]:
    """The allowed file types, or [""] when any type is fine."""
    return re.split(r"[\s,;]+", str(settings.get(("file", "filetypeslist")) or "").strip().lower())


def _save_submission(
    client: Any,
    assignment_id: int,
    *,
    text: Optional[str] = None,
    file: Optional[tuple[str, bytes]] = None,
    finalize: bool = False,
    accept_statement: bool = False,
) -> dict[str, Any]:
    """Save a typed answer and/or one file, and hand it in only if `finalize`."""
    a = _assignment_settings(client, assignment_id)
    settings, kinds = _submission_rules(a)
    if text is not None and "onlinetext" not in kinds:
        raise ValueError("This assignment doesn't take a typed answer, only files.")
    if file and "file" not in kinds:
        raise ValueError("This assignment doesn't take files, only a typed answer.")
    if not finalize and not a.get("submissiondrafts"):
        raise ValueError("This assignment has no drafts: saving hands it in straight away. Nothing was sent. "
                         "If the student wants to hand it in now, use finalize=True.")
    if finalize and (statement := _needs_statement(a, accept_statement)):
        return statement

    last, before = _own_submission(client, a)
    if last.get("canedit") is not True or last.get("locked"):
        raise ValueError("Moodle doesn't allow changes to this submission now. It may be closed, locked or already handed in.")

    plugindata: dict[str, Any] = {}
    if "onlinetext" in kinds:
        old = _typed_answer(before)
        if text is not None:
            if "pluginfile.php" in (old.get("text") or ""):
                raise ValueError("Your answer in Moodle has pictures or files in it, which would be lost. Edit it in Moodle.")
            limit = int(settings.get(("onlinetext", "wordlimit")) or 0)
            if str(settings.get(("onlinetext", "wordlimitenabled"))) == "1" and limit and len(text.split()) > limit:
                raise ValueError(f"The answer is over the limit of {limit} words.")
            answer = {"text": _plain_to_html(text), "format": 1}
        else:
            if "pluginfile.php" in (old.get("text") or ""):
                raise ValueError("Your answer in Moodle has pictures or files in it, which would be lost. Add the file in Moodle.")
            answer = {"text": old.get("text") or "", "format": old.get("format") or 1}
        plugindata["onlinetext_editor"] = {**answer, "itemid": 0}

    names: Optional[set[str]] = None
    if file:
        name, content = _stored_filename(file[0]), file[1]
        if not content:
            raise ValueError(f"{name} is empty.")
        max_bytes = int(settings.get(("file", "maxsubmissionsizebytes")) or 0)
        if max_bytes and len(content) > max_bytes:
            raise ValueError(f"{name} is too large for this assignment.")
        # Groups such as "document" are Moodle's own; only it knows what's in them.
        types = _file_types(settings)
        if all(t.startswith(".") for t in types) and Path(name).suffix.lower() not in types:
            raise ValueError(f"{name} isn't a type this assignment takes ({', '.join(types)}).")
        files = _file_set(client, before, int(settings.get(("file", "maxfilesubmissions")) or 1), name, content)
        itemid = 0
        for each, data in files:
            itemid = client.upload_file(each, data, itemid)
        plugindata["files_filemanager"] = itemid
        names = {each for each, _ in files}
        if _version(_own_submission(client, a)[1]) != _version(before):
            raise ValueError("Your submission changed somewhere else in the meantime, so nothing was saved. Try again.")

    refused = client.call("mod_assign_save_submission", assignmentid=a["id"], plugindata=plugindata)
    if refused:
        return {"status": "failed", "submission_id": before.get("id"), "warnings": list(refused)}

    _, saved = _own_submission(client, a)
    problems = []
    if names is not None:
        kept = {f.get("filename") for f in _submitted_files(saved)}
        if names - kept:
            problems.append(f"Moodle left out {', '.join(sorted(names - kept))}. Check your submission in Moodle.")
        elif kept != names:
            problems.append("Moodle's list of files isn't what was sent. Check your submission in Moodle.")
    if "onlinetext_editor" in plugindata and not _same_text(_typed_answer(saved).get("text"), plugindata["onlinetext_editor"]["text"]):
        problems.append("Moodle's copy of the answer isn't what was sent. Check your submission in Moodle.")
    if problems:
        if saved.get("status") != "submitted":
            problems.append("It was not handed in.")
        return {**_outcome(a, saved, problems, False), "status": "failed"}

    warnings: list[Any] = []
    if finalize and a.get("submissiondrafts"):
        warnings = _finalize(client, a, accept_statement)
        last, saved = _own_submission(client, a)
    logger.info("assignment %s: saved, now %s", a["id"], saved.get("status"))
    return _outcome(a, saved, warnings, finalize, last)


def submit_assignment_text(
    assignment_id: int, text: str, finalize: bool = False, instance: str = DEFAULT_INSTANCE,
    accept_statement: bool = False,
) -> dict[str, Any]:
    """Save a plain-text answer as a draft, or hand it in with finalize=True.
    WRITES to Moodle. Replaces the earlier typed answer; files stay."""
    if not text or not text.strip():
        raise ValueError("text must not be empty")
    return _save_submission(get_instance(instance), int(assignment_id), text=text, finalize=finalize,
                            accept_statement=accept_statement)


def _read_upload(file_path: str) -> tuple[str, bytes]:
    path = Path(file_path).expanduser()
    if not path.is_file():
        raise ValueError(f"not a file: {file_path}")
    return path.name, path.read_bytes()


def submit_assignment_file(
    assignment_id: int,
    file_path: str,
    filename: Optional[str] = None,
    finalize: bool = False,
    instance: str = DEFAULT_INSTANCE,
    accept_statement: bool = False,
) -> dict[str, Any]:
    """Save a local file as a draft, or hand it in with finalize=True. WRITES to
    Moodle. The typed answer and other files stay; see _file_set."""
    name, content = _read_upload(file_path)
    return _save_submission(get_instance(instance), int(assignment_id), file=(filename or name, content),
                            finalize=finalize, accept_statement=accept_statement)


def submit_assignment_content(
    assignment_id: int, filename: str, content: bytes, finalize: bool = False, instance: str = DEFAULT_INSTANCE,
    accept_statement: bool = False,
) -> dict[str, Any]:
    """submit_assignment_file for a file already in memory. WRITES to Moodle."""
    return _save_submission(get_instance(instance), int(assignment_id), file=(filename, content),
                            finalize=finalize, accept_statement=accept_statement)


def upload_target(assignment_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """What the upload page must tell the student first. Read-only. Refuses
    assignments that wouldn't take a file; saving checks everything again."""
    client = get_instance(instance)
    a = _assignment_settings(client, int(assignment_id))
    settings, kinds = _submission_rules(a)
    if "file" not in kinds:
        raise ValueError("This assignment doesn't take files, only a typed answer.")
    last, _ = _own_submission(client, a)
    if last.get("canedit") is not True or last.get("locked"):
        raise ValueError("Moodle doesn't allow changes to this submission now. It may be closed, locked or already handed in.")
    hands_in = not a.get("submissiondrafts")
    statement = _needs_statement(a, False) if hands_in else None
    return {
        "name": a.get("name") or "Assignment",
        "hands_in": hands_in,
        "statement": statement["statement"] if statement else None,
        "max_bytes": int(settings.get(("file", "maxsubmissionsizebytes")) or 0),
        "file_types": [t for t in _file_types(settings) if t],
        "replaces_file": int(settings.get(("file", "maxfilesubmissions")) or 1) == 1,
    }


def hand_in_assignment(
    assignment_id: int, accept_statement: bool = False, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Hand in the draft exactly as Moodle has it now. WRITES to Moodle."""
    client = get_instance(instance)
    a = _assignment_settings(client, int(assignment_id))
    _, before = _own_submission(client, a)
    if before.get("status") == "submitted":
        return _outcome(a, before, ["It was already handed in; nothing was changed."], True)
    if before.get("status") != "draft":
        raise ValueError("There is no saved draft to hand in.")
    if statement := _needs_statement(a, accept_statement):
        return statement
    warnings = _finalize(client, a, accept_statement)
    last, after = _own_submission(client, a)
    return _outcome(a, after, warnings, True, last)


def list_conversations(instance: str = DEFAULT_INSTANCE, limit: int = 50) -> list[dict[str, Any]]:
    """List the user's recent direct-message conversations (newest first), with
    the other party, last message and unread count. 'id' is what get_messages takes."""
    client = get_instance(instance)
    me = client.userid
    data = client.call("core_message_get_conversations", userid=me, limitnum=limit, limitfrom=0)
    conversations = []
    for c in data.get("conversations", []):
        others = [m for m in c.get("members", []) if m.get("id") != me] or c.get("members", [])
        other = others[0] if others else {}
        last = (c.get("messages") or [{}])[-1]
        conversations.append(
            {
                "id": c.get("id"),
                "name": c.get("name"),
                "user_id": other.get("id"),
                "user_fullname": other.get("fullname"),
                "last_message": html_to_text(last.get("text")),
                "last_message_time": fmt_time(last.get("timecreated")),
                "unread_count": c.get("unreadcount") or 0,
            }
        )
    return conversations


def get_messages(conversation_id: int, limit: int = 50, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Get messages in a conversation (from list_conversations), oldest first,
    up to the `limit` most recent. Message ids feed mark_message_read."""
    client = get_instance(instance)
    me = client.userid
    data = client.call(
        "core_message_get_conversation_messages",
        currentuserid=me,
        convid=conversation_id,
        limitnum=limit,
        newest=True,
    )
    members = {m.get("id"): m for m in data.get("members", [])}
    messages = []
    for m in data.get("messages", []):
        sender = m.get("useridfrom")
        recipients = [uid for uid in members if uid != sender]
        messages.append(
            {
                "id": m.get("id"),
                "user_id_from": sender,
                "user_fullname_from": (members.get(sender) or {}).get("fullname"),
                "user_id_to": recipients[0] if len(recipients) == 1 else None,
                "text": html_to_text(m.get("text")),
                "time_created": fmt_time(m.get("timecreated")),
                "sent_by_me": sender == me,
            }
        )
    messages.sort(key=lambda x: (x["time_created"] or {}).get("epoch", 0))
    return messages


def mark_message_read(message_id: int, instance: str = DEFAULT_INSTANCE) -> bool:
    """Mark a received direct message as read. Returns True on success."""
    client = get_instance(instance)
    client.call("core_message_mark_message_read", messageid=message_id, timeread=int(time.time()))
    return True


# Moodle's mod/quiz/lib.php: QUIZ_GRADEHIGHEST, QUIZ_GRADEAVERAGE,
# QUIZ_ATTEMPTFIRST, QUIZ_ATTEMPTLAST.
_GRADE_METHODS = {
    1: "graded on the highest attempt",
    2: "graded on the average of attempts",
    3: "graded on the first attempt",
    4: "graded on the last attempt",
}


def pick_attempt(
    scored: list[tuple[dict, int, Any]], grademethod: Any
) -> tuple[Any, Any]:
    """Choose which attempt's mark to report, per the quiz's grading method.

    Taking the newest attempt is wrong for the common case: Moodle's default
    is QUIZ_GRADEHIGHEST, so a student whose second attempt went worse would
    be told a lower mark than the gradebook would ever award. Defaults to
    highest when the method is unknown, matching Moodle's own default.
    """
    if grademethod == 2:  # average — no single attempt to point at
        grades = [g for _, _, g in scored]
        # None, not a sentence: the caller interpolates this into "attempt {id}"
        # and a string here produced "attempt 3 attempts averaged".
        return None, sum(grades) / len(grades)
    if grademethod == 3:
        _, aid, g = scored[0]
    elif grademethod == 4:
        _, aid, g = scored[-1]
    else:
        _, aid, g = max(scored, key=lambda s: s[2])
    return aid, g


def grade_status(item: dict[str, Any], review_checked: str | None) -> str:
    """Say what the data actually supports about a missing mark.

    "Not marked yet" is an inference, and frequently a wrong one — a mark can
    be absent from the gradebook because the lecturer hid it, because it was
    dropped from the total, or because Moodle failed to render it, all while
    the mark exists. Report the observable reason instead of guessing.
    """
    if review_checked == "ok":
        where = "the gradebook or the quiz attempt review"
    elif review_checked:
        where = f"the gradebook (the quiz attempt review could not be read — {review_checked})"
    else:
        where = "the gradebook"
    notes = []
    if item.get("gradeishidden"):
        notes.append("the item is hidden by the lecturer")
    if item.get("status") == "dropped":
        notes.append("it is dropped from the course total")
    if item.get("gradeneedsupdate"):
        notes.append("Moodle flags it as needing recalculation")
    graded, submitted = item.get("gradedategraded"), item.get("gradedatesubmitted")
    if graded and (when := fmt_time(graded)):
        notes.append(f"Moodle records it as marked on {when['iso']}")
    elif submitted and (when := fmt_time(submitted)):
        notes.append(f"it was submitted on {when['iso']} but not marked yet")
    elif review_checked and review_checked != "ok":
        # Absent gradedatesubmitted is not evidence of nothing submitted when
        # we were just denied access — don't staple a definite claim about
        # submission to an admission that we could not look.
        notes.append("submission state unknown — the attempt could not be accessed")
    else:
        notes.append("nothing was submitted and no mark is on record")
    detail = "; ".join(notes)
    # Not .capitalize() — that lowercases the rest, mangling ISO timestamps.
    return f"No mark found in {where}. {detail[0].upper()}{detail[1:]}."


def grade_label(formatted: Any) -> str | None:
    """Moodle's formatted mark, but only when it says more than the number does.

    "24.00" repeats graderaw on every row. "Present" or "B+" is the only
    readable form of a scale or letter mark, whose graderaw is just an index.
    """
    text = html_to_text(formatted) or ""
    if not text or text == "-" or re.fullmatch(r"-?[\d\s.,]+%?", text):
        return None
    return text


def get_grades(
    course_id: Any = None, graded_only: bool = False, check_quizzes: bool = True,
    instance: str = DEFAULT_INSTANCE,
) -> list[dict[str, Any]]:
    """Every mark the user has, from the course gradebook — this is the right
    tool for any "what did I get for X" question.

    Covers far more than assignments and quizzes: most items here are columns
    the lecturer types in by hand (tutorial tests, tuts, practicals, semester
    marks), which no other tool can see. Naming is inconsistent between
    courses ("TT2", "Tut Test 4 (out of 10)", "Tutorial test 1"), so match
    loosely rather than filtering on an exact name.

    A missing mark is NOT the same as "not marked yet". With check_quizzes on
    (the default) any quiz lacking a gradebook mark is followed up in its
    attempt review, which often does hold the mark; recovered ones carry
    `grade_source`. Anything still missing gets a `grade_status` saying what
    was actually looked at and why the mark is absent (hidden by the lecturer,
    dropped from the total, never submitted). Report that, rather than
    inferring "not marked yet".

    course_id accepts a numeric id or part of a course code/name; omit it for
    all enrolled courses."""
    client = get_instance(instance)
    names = course_names(client)
    if course_id is not None:
        course_ids = [resolve_course(course_id, instance)]
    else:
        course_ids = list(names)

    grades: list[dict[str, Any]] = []
    unmarked: list[tuple[dict, dict]] = []
    fetched = parallel_map(
        lambda cid: _cached_grade_items(instance, cid),
        course_ids,
    )
    for cid, data in zip(course_ids, fetched):
        if isinstance(data, Exception):
            # One course with a hidden/inaccessible gradebook shouldn't blank
            # out grades for every other course.
            grades.append({"courseid": cid, "course": names.get(cid), "error": str(data)})
            continue
        for usergrades in data.get("usergrades", []):
            for item in usergrades.get("gradeitems", []):
                name = item.get("itemname")
                # Unnamed category rows are pure structure and carry nothing;
                # an all-courses call returns dozens of them.
                if not name and item.get("itemtype") in (None, "", "category"):
                    continue
                if not name and item.get("itemtype") == "course":
                    name = "Course total"  # Moodle leaves this row unnamed
                row = {
                    "courseid": cid,
                    "course": names.get(cid),
                    "itemname": name,
                    "itemtype": item.get("itemtype"),
                    "graderaw": item.get("graderaw"),
                    "percentageformatted": item.get("percentageformatted"),
                    "out_of": item.get("grademax"),
                    "feedback": html_to_text(item.get("feedback")),
                }
                if label := grade_label(item.get("gradeformatted")):
                    row["gradeformatted"] = label
                if item.get("graderaw") is None:
                    unmarked.append((row, item))
                grades.append(row)

    if unmarked:
        resolve_missing_marks(client, unmarked, check_quizzes)
    # Filtered after recovery, not before — a mark rescued from a quiz review
    # is a real mark and must survive graded_only.
    if graded_only:
        # Keep per-course error rows: dropping them turns a partial gradebook
        # outage into a silently shorter list of marks.
        return [r for r in grades if r.get("graderaw") is not None or "error" in r]
    return grades


def resolve_missing_marks(
    client: Any, unmarked: list[tuple[dict, dict]], check_quizzes: bool
) -> None:
    """Fill in marks the gradebook can't show, and explain the ones still absent.

    Quizzes are the case worth chasing: the mark can live only on the attempt
    review. On a typical account, dozens of quiz items have no gradebook mark
    but only a few have a finished attempt, so filtering on attempts first keeps
    this to ~2s — cheap enough to be the default.
    """
    checked: dict[int, str] = {}
    if check_quizzes:
        quiz_rows = [
            (row, item) for row, item in unmarked
            if item.get("itemmodule") == "quiz" and item.get("iteminstance")
        ]
        # Which attempt counts is the quiz's own setting, not "the last one".
        # One call covers every affected course.
        methods: dict[int, int] = {}
        if quiz_rows:
            try:
                cids = sorted({row["courseid"] for row, _ in quiz_rows})
                for q in client.call(
                    "mod_quiz_get_quizzes_by_courses", courseids=cids
                ).get("quizzes", []):
                    methods[q["id"]] = q.get("grademethod")
            except MoodleError:
                pass  # fall back to pick_attempt's documented default
        for row, item in quiz_rows:
            row["_grademethod"] = methods.get(item["iteminstance"])

        attempts = parallel_map(
            lambda p: client.call(
                "mod_quiz_get_user_attempts", quizid=p[1]["iteminstance"], status="finished"
            ),
            quiz_rows,
        )
        pending = []
        for (row, item), att in zip(quiz_rows, attempts):
            # Only claim the review was consulted when the call actually
            # succeeded — otherwise grade_status would assert we looked
            # somewhere we never reached, which is the exact false confidence
            # this whole path exists to remove.
            if isinstance(att, Exception):
                checked[id(row)] = f"failed: {att}"
                continue
            checked[id(row)] = "ok"
            for a in att.get("attempts", []):
                pending.append((row, item, a["id"]))

        reviews = parallel_map(lambda p: attempt_grade(client, p[2]), pending)
        by_row: dict[int, list[tuple[dict, int, Any]]] = {}
        # Attempts we tried to review vs. attempts we could actually read. A row
        # whose every review failed was NOT checked, however well the attempts
        # listing went one call earlier — claiming otherwise is the same false
        # confidence this path exists to remove, one stage deeper.
        tried: dict[int, int] = {}
        failures: dict[int, str] = {}
        for (row, item, attempt_id), grade in zip(pending, reviews):
            tried[id(row)] = tried.get(id(row), 0) + 1
            if isinstance(grade, Exception):
                failures.setdefault(id(row), f"failed: {grade}")
                continue
            if grade is None:
                continue
            by_row.setdefault(id(row), []).append((row, attempt_id, grade))

        for key, count in tried.items():
            if key not in by_row and key in failures:
                checked[key] = failures[key]

        for scored in by_row.values():
            row = scored[0][0]
            attempt_id, grade = pick_attempt(scored, row.get("_grademethod"))
            row["graderaw"] = grade
            where = (
                f"averaged over {len(scored)} attempts"
                if attempt_id is None
                else f"attempt {attempt_id}"
            )
            row["grade_source"] = (
                f"quiz attempt review ({where}) — not readable in the gradebook"
            )
            if len(scored) > 1:
                row["grade_source"] += (
                    f"; {len(scored)} finished attempts, "
                    f"{_GRADE_METHODS.get(row.get('_grademethod'), 'grading method unknown')}"
                )
            # "First attempt" can only mean "first one we could read". Say so
            # rather than presenting a fallback as the graded attempt.
            unread = tried.get(id(row), 0) - len(scored)
            if unread > 0:
                row["grade_source"] += (
                    f"; {unread} further attempt(s) could not be read, so this may not be"
                    " the attempt the gradebook would award"
                )

    for row, _ in unmarked:
        row.pop("_grademethod", None)

    for row, item in unmarked:
        if row.get("graderaw") is not None:
            continue
        row["grade_status"] = grade_status(item, review_checked=checked.get(id(row)))


CACHE_TTL = 600

# Course list / contents change rarely; the user navigates /api/courses and
# /api/courses/{id}/contents far more often than they actually edit either.
# Bump from 10min to 1h so the dashboard's per-card refetches stay free.
COURSES_CACHE_TTL = 3600

# Grade items change per mark the lecturer enters. Cache for 5 min so a
# refresh of /api/grades after a new entry still surfaces it inside ~10
# minutes; the per-row reducer (combine marks) is unchanged.
GRADES_CACHE_TTL = 300


@ttl_cache(COURSES_CACHE_TTL, scope=connection_revision)
def enrolled_courses(instance: str) -> list[dict[str, Any]]:
    client = get_instance(instance)
    return client.call("core_enrol_get_users_courses", userid=client.userid)


@ttl_cache(COURSES_CACHE_TTL, scope=lambda course_id, instance: connection_revision(instance))
def course_sections(course_id: int, instance: str) -> list[dict[str, Any]]:
    return get_instance(instance).call("core_course_get_contents", courseid=course_id)


def _fetch_grade_items(client: Any, course_id: int) -> dict[str, Any]:
    """Wrap gradereport_user_get_grade_items with a per-course 5min TTL.

    The gradebook view does one call per enrolled course. With 10+ courses
    and ~1s per Moodle round-trip, that's the bulk of /api/grades latency.
    A 5min TTL is the right tradeoff: marks entered since the last fetch
    surface within ~10 min (the fetch latency itself), but repeated renders
    of the Grades tab don't re-hit Moodle.
    """
    return client.call(
        "gradereport_user_get_grade_items", courseid=course_id, userid=client.userid
    )


@ttl_cache(GRADES_CACHE_TTL, scope=lambda instance, course_id: connection_revision(instance))
def _cached_grade_items(instance: str, course_id: int) -> dict[str, Any]:
    # The cache key needs to span (instance, course_id) so per-course
    # fetches stay independent and per-instance fetches stay independent.
    return _fetch_grade_items(get_instance(instance), course_id)


def module_titles(course_id: int, instance: str) -> dict[int, str]:
    """cmid -> the activity's real name, from the (cached) course contents."""
    try:
        sections = course_sections(course_id, instance)
    except MoodleError:
        return {}
    return {
        m["id"]: html_to_text(m.get("name"))
        for s in sections
        for m in s.get("modules", [])
        if m.get("id") and m.get("name")
    }


def is_complete(status: dict[str, Any]) -> bool:
    """Moodle's own completion verdict, with a fallback for older sites.

    `bool(state)` is wrong: state 3 is COMPLETION_COMPLETE_FAIL — completed,
    but failed — and would be reported as ticked off.
    """
    if "isoverallcomplete" in status:  # Moodle 4.3+, present on this site
        return bool(status["isoverallcomplete"])
    return status.get("state") in (1, 2)  # COMPLETE, COMPLETE_PASS


def course_names(client: Any) -> dict[int, str]:
    courses = enrolled_courses(client.name)
    return {c["id"]: c.get("fullname") or c.get("shortname") for c in courses}


def resolve_course(ref: Any, instance: str) -> int:
    """Accept a numeric course id OR a fragment of its code/name, so callers
    can say 'PHYS101' or 'Mathematics' instead of looking up a numeric id first."""
    courses = enrolled_courses(instance)
    ids = {c["id"] for c in courses}
    if isinstance(ref, int):
        # A bare int is an assertion that this IS the course id, so a miss is an
        # error. Falling through to fragment matching turns a stray cmid or a
        # course id from a URL into a silent match on a different course:
        # resolve_course(101) would quietly resolve to "Physics 101".
        if ref in ids:
            return ref
        raise ValueError(
            f"No enrolled course has id {ref}. Open Courses to see the list "
            "courses, or pass a course code fragment as a string."
        )
    if isinstance(ref, str) and ref.isdigit() and int(ref) in ids:
        return int(ref)
    needle = str(ref).lower()
    matches = [
        c for c in courses
        if needle in str(c.get("shortname", "")).lower() or needle in str(c.get("fullname", "")).lower()
    ]
    if len(matches) == 1:
        return matches[0]["id"]
    if not matches:
        raise ValueError(
            f"No enrolled course matches {ref!r}. Open Courses to see the list."
        )
    raise ValueError(
        f"{ref!r} matches {len(matches)} courses: "
        + ", ".join(f"{c['id']}={c['shortname']}" for c in matches[:6])
        + ". Be more specific or pass the numeric id."
    )


def get_todo(
    days_ahead: int = 14, include_overdue_days: int = 14, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """What the user still has to DO — assignments not yet submitted and
    quizzes not yet attempted, due inside the window, most urgent first.

    This is the tool to reach for on "what's due", "what do I still owe",
    "what's outstanding". Unlike list_assignments, it checks per-item
    submission/attempt state and hides anything already handed in, so what
    comes back is only work that is actually still outstanding.

    include_overdue_days also surfaces items whose deadline has already
    passed but which were never submitted (flagged 'overdue'), since those
    usually matter more than upcoming ones. An older assignment still appears
    while its cut-off date is ahead, because it can still be handed in late.
    'closed' means it can no longer be handed in; closed items are not counted
    as overdue. Items with no due date set are skipped to avoid listing every
    ungraded activity forever."""
    client = get_instance(instance)
    names = course_names(client)
    course_ids = list(names)
    now = int(time.time())
    start, end = now - include_overdue_days * 86400, now + days_ahead * 86400

    items: list[dict[str, Any]] = []
    warnings: list[str] = []

    def entry(kind, cid, iid, name, due, url, done_known, closes):
        closed = bool(closes and closes < now)
        return {
            "type": kind,
            "id": iid,
            "course": names.get(cid, cid),
            "course_id": cid,
            "name": name,
            "due": fmt_time(due),
            "overdue": bool(due and due < now) and not closed,
            "closed": closed,
            "closes": fmt_time(closes),
            "url": url,
            "status_known": done_known,
        }

    # Assignments + quizzes: previously the two listing calls ran serially,
    # each followed by its own parallel fan-out. With many courses the per-item
    # fan-outs dominated, and the listing round-trips idled the worker pool
    # between phases. Now: both listing calls go in one concurrent pool, then
    # both fan-outs go in one concurrent pool. The pool stays warm end-to-end,
    # which is where the ~1-2s improvement comes from on real instances.
    from concurrent.futures import ThreadPoolExecutor

    def _list_assignments():
        try:
            return client.call("mod_assign_get_assignments", courseids=course_ids)
        except MoodleError as e:
            warnings.append(f"could not list assignments: {e}")
            return {}

    def _list_quizzes():
        try:
            return client.call("mod_quiz_get_quizzes_by_courses", courseids=course_ids).get("quizzes", [])
        except MoodleError as e:
            warnings.append(f"could not list quizzes: {e}")
            return []

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        list_a_future = pool.submit(_list_assignments)
        list_q_future = pool.submit(_list_quizzes)
        data = list_a_future.result()
        qdata_list = list_q_future.result()

    assigns = [a for c in data.get("courses", []) for a in c.get("assignments", [])]
    # A passed due date is not the end: work is accepted until the cut-off.
    due_soon = [
        a for a in assigns
        if a.get("duedate") and a["duedate"] <= end
        and (a["duedate"] >= start or (a.get("cutoffdate") or 0) > now)
    ]
    quizzes = [q for q in qdata_list if q.get("timeclose") and start <= q["timeclose"] <= end]

    # Single fan-out for all per-item state calls. Both phases share the
    # pool, so a slow quiz attempt doesn't block an unrelated assignment
    # status call that could've finished in the meantime.
    def _state_for_assignment(a):
        try:
            return ("assign", a, client.call("mod_assign_get_submission_status", assignid=a["id"]))
        except MoodleError as e:
            return ("assign", a, e)

    def _attempts_for_quiz(q):
        try:
            return ("quiz", q, client.call("mod_quiz_get_user_attempts", quizid=q["id"], status="all"))
        except MoodleError as e:
            return ("quiz", q, e)

    work = [("assign", a) for a in due_soon] + [("quiz", q) for q in quizzes]
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = [pool.submit(_state_for_assignment if t == "assign" else _attempts_for_quiz, item)
                   for t, item in work]
        # We don't care about ordering between assignments and quizzes —
        # each result already carries its own source record.
        results = [f.result() for f in futures]

    for kind, source, payload in results:
        if kind == "assign":
            a = source
            state = payload
            due, closes = a.get("duedate"), a.get("cutoffdate") or 0
            if isinstance(state, Exception):
                warnings.append(f"assignment {a.get('name')!r}: {state}")
                known = False
            else:
                sub = (state.get("lastattempt") or {}).get("submission") or {}
                if sub.get("status") == "submitted":
                    continue  # already handed in
                known = True
                # A personal extension moves both dates for this student.
                extension = (state.get("lastattempt") or {}).get("extensionduedate") or 0
                due = max(due, extension)
                closes = max(closes, extension) if closes else 0
            items.append(
                entry(
                    "assignment",
                    a.get("course"),
                    a.get("id"),
                    a.get("name"),
                    due,
                    f"{client.base_url}/mod/assign/view.php?id={a.get('cmid')}" if a.get("cmid") else None,
                    known,
                    closes,
                )
            )
        else:
            q = source
            att = payload
            if isinstance(att, Exception):
                warnings.append(f"quiz {q.get('name')!r}: {att}")
                known = False
            else:
                taken = att.get("attempts", [])
                if any(x.get("state") == "finished" for x in taken):
                    continue  # already attempted
                # An abandoned attempt can't be resumed. The quiz is only still
                # to do if it is open and allows another attempt (0 = no limit).
                used_up = q.get("attempts") and len(taken) >= q["attempts"]
                if taken and all(x.get("state") == "abandoned" for x in taken) and (used_up or q["timeclose"] < now):
                    continue
                known = True
            items.append(
                entry(
                    "quiz",
                    q.get("course"),
                    q.get("id"),
                    q.get("name"),
                    q.get("timeclose"),
                    f"{client.base_url}/mod/quiz/view.php?id={q.get('coursemodule')}"
                    if q.get("coursemodule")
                    else None,
                    known,
                    q.get("timeclose"),
                )
            )

    items.sort(key=lambda i: (i["due"] or {}).get("epoch", 0))
    result: dict[str, Any] = {
        "outstanding": items,
        "counts": {
            "total": len(items),
            "overdue": sum(1 for i in items if i["overdue"]),
            "closed": sum(1 for i in items if i["closed"]),
            "assignments": sum(1 for i in items if i["type"] == "assignment"),
            "quizzes": sum(1 for i in items if i["type"] == "quiz"),
        },
    }
    if warnings:
        result["warnings"] = warnings
    return result


def snippet(text: str, pos: int, width: int = 160) -> str:
    """About `width` characters around `pos`; the start when pos is negative."""
    if pos < 0:
        return text[:width].strip()
    start = max(0, pos - width // 3)
    out = text[start : start + width].strip()
    return ("…" if start else "") + out + ("…" if start + width < len(text) else "")


def search_courses(
    query: str, course: Any = None, limit: int = 25, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Search across your course material by keyword — activity and resource
    names, section headings, descriptions, assignment briefs, and attached
    filenames — instead of walking courses by hand.

    `course` optionally narrows to one course (numeric id, or part of its code
    or name). Returns matches with a snippet and a direct URL.

    Scope, so a miss is not read as "it isn't there": this searches titles and
    descriptions, NOT the contents of attached PDFs/slides, and NOT forum or
    announcement text. For announcements use get_announcements on the course;
    to read inside a file, find it here (or with get_course_contents) and then
    use read_course_file. Moodle's own global search is disabled on this site,
    so this is a client-side index."""
    terms = [t for t in query.lower().split() if t]
    if not terms:
        raise ValueError("query is empty")
    # Word-boundary prefix match: plain substring makes a short token like "1"
    # match mid-word, e.g. "2016" or "week1". It still matches at the START of
    # a longer word ("1" matches "144"), which is deliberate — that is what
    # makes a partial code like "PHYS" find "PHYS101".
    patterns = [re.compile(r"\b" + re.escape(t)) for t in terms]

    courses = enrolled_courses(instance)
    if course is not None:
        cid = resolve_course(course, instance)
        courses = [c for c in courses if c["id"] == cid]

    hits: list[dict[str, Any]] = []
    # A search that quietly skipped half its sources still returns a confident
    # "total", which reads as "this is everything". Track what was missed.
    warnings: list[str] = []

    def anchor(text: str) -> int:
        """Where to cut the snippet: the term that occurs least in this text."""
        found = [m for m in ([x.start() for x in pat.finditer(text.lower())] for pat in patterns) if m]
        return min(found, key=len)[0] if found else -1

    def add(cname, cid, kind, name, body, url):
        haystack = f"{name}\n{body or ''}"
        flat = html_to_text(haystack).lower()
        if not all(pat.search(flat) for pat in patterns):
            return
        title = (name or "").lower()
        shown = html_to_text(body) or name
        in_title = sum(1 for pat in patterns if pat.search(title))
        hits.append(
            {
                "course": cname,
                "course_id": cid,
                "type": kind,
                "name": name,
                "snippet": snippet(shown, anchor(shown)),
                "url": url,
                "_score": in_title * 10 + sum(len(pat.findall(flat)) for pat in patterns),
            }
        )

    # Course contents: sections, activities, resources and attached filenames.
    sections_per_course = parallel_map(lambda c: course_sections(c["id"], instance), courses)
    for c, sections in zip(courses, sections_per_course):
        cname = c.get("fullname") or c.get("shortname")
        if isinstance(sections, Exception):
            warnings.append(f"{cname}: course contents not searched ({sections})")
            continue
        for section in sections:
            add(cname, c["id"], "section", section.get("name"), section.get("summary"), None)
            for m in section.get("modules", []):
                add(cname, c["id"], m.get("modname") or "activity", m.get("name"),
                    m.get("description"), m.get("url"))
                for f in m.get("contents", []) or []:
                    if f.get("type") == "file" and f.get("filename"):
                        add(cname, c["id"], "file", f.get("filename"), m.get("name"), f.get("fileurl"))

    # Assignment briefs.
    try:
        data = get_instance(instance).call(
            "mod_assign_get_assignments", courseids=[c["id"] for c in courses]
        )
        names = {c["id"]: (c.get("fullname") or c.get("shortname")) for c in courses}
        for cc in data.get("courses", []):
            for a in cc.get("assignments", []):
                add(names.get(a.get("course")), a.get("course"), "assignment",
                    a.get("name"), a.get("intro"), None)
    except MoodleError as exc:
        warnings.append(f"assignment briefs not searched across all courses ({exc})")

    hits.sort(key=lambda h: -h["_score"])
    for h in hits:
        h.pop("_score", None)
    out = {"query": query, "total": len(hits), "results": hits[:limit]}
    if warnings:
        out["warnings"] = warnings
        out["note"] = "Some sources were not searched — 'total' is a floor, not a complete count."
    return out


def get_upcoming_deadlines(days_ahead: int = 14, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Get upcoming calendar deadlines/events (assignments, quizzes, etc.) across all courses."""
    client = get_instance(instance)
    now = int(time.time())
    params = {"timesortfrom": now, "timesortto": now + days_ahead * 86400, "limitnum": 50}
    # Preserve Moodle's order across overlapping pages, including tied deadlines.
    by_id = {}
    seen_cursors = set()
    while True:
        data = client.call("core_calendar_get_action_events_by_timesort", **params)
        page = data.get("events", [])
        by_id.update((event["id"], event) for event in page)
        if len(page) < params["limitnum"]:
            break
        cursor = data.get("lastid") or page[-1]["id"]
        if cursor in seen_cursors:
            raise MoodleError("pagination", "Calendar pagination stalled; deadlines may be incomplete")
        seen_cursors.add(cursor)
        params["aftereventid"] = cursor

    events = []
    for e in by_id.values():
        events.append(
            {
                "id": e.get("id"),
                "name": e.get("name"),
                "course": (e.get("course") or {}).get("fullname"),
                "timesort": fmt_time(e.get("timesort")),
                "url": e.get("url"),
                "eventtype": e.get("eventtype"),
            }
        )
    return events


def get_calendar_events(
    start: Optional[int] = None,
    end: Optional[int] = None,
    course_ids: Optional[list[int]] = None,
    instance: str = DEFAULT_INSTANCE,
) -> list[dict[str, Any]]:
    """Get calendar events (assignment due dates, quiz open/close, course, user
    and site events) between two epoch-second timestamps, sorted by start time.
    Defaults: start = now - 7 days, end = now + 60 days, course_ids = all enrolled."""
    client = get_instance(instance)
    now = int(time.time())
    start = now - 7 * 86400 if start is None else int(start)
    end = now + 60 * 86400 if end is None else int(end)
    if end < start:
        raise ValueError("end must not be before start")
    if course_ids is None:
        course_ids = [c["id"] for c in enrolled_courses(instance) if c.get("id")]
    names = {c["id"]: c.get("fullname") for c in enrolled_courses(instance)}
    data = client.call(
        "core_calendar_get_calendar_events",
        events={"courseids": list(course_ids)},
        options={"timestart": start, "timeend": end, "userevents": 1, "siteevents": 1},
    )
    seen: set[Any] = set()
    events = []
    for e in data.get("events", []):
        if e.get("id") in seen:
            continue
        seen.add(e.get("id"))
        cid = e.get("courseid") or None
        events.append(
            {
                "id": e.get("id"),
                "name": e.get("name"),
                "description": html_to_text(e.get("description")),
                "timestart": fmt_time(e.get("timestart")),
                "timeduration": e.get("timeduration") or 0,
                "modulename": e.get("modulename") or None,
                "course_id": cid,
                "course": names.get(cid),
                "eventtype": e.get("eventtype"),
                "url": e.get("url"),
            }
        )
    events.sort(key=lambda ev: (ev["timestart"] or {}).get("epoch", 0))
    return events


def list_forums(course_id: int, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """List forums in a course, including the announcements forum (type 'news')."""
    client = get_instance(instance)
    forums = client.call("mod_forum_get_forums_by_courses", courseids=[course_id])
    return [
        {
            "id": f.get("id"),
            "name": f.get("name"),
            "type": f.get("type"),
            "intro": html_to_text(f.get("intro")),
        }
        for f in forums
    ]


def get_forum_discussions(forum_id: int, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """List discussion threads in a forum. The returned 'id' and 'forum_id'
    are what mute_forum_discussion / unmute_forum_discussion take."""
    client = get_instance(instance)
    data = client.call("mod_forum_get_forum_discussions", forumid=forum_id)
    return [
        {
            "id": d.get("discussion"),
            "forum_id": forum_id,
            "name": d.get("name"),
            "userfullname": d.get("userfullname"),
            "timemodified": fmt_time(d.get("timemodified")),
            "numreplies": d.get("numreplies"),
        }
        for d in data.get("discussions", [])
    ]


def get_discussion_posts(
    discussion_id: int, instance: str = DEFAULT_INSTANCE, limit: Optional[int] = None
) -> list[dict[str, Any]]:
    """Posts in a forum discussion thread, including message text. With `limit`,
    only the newest `limit` posts, newest first."""
    client = get_instance(instance)
    data = client.call("mod_forum_get_discussion_posts", discussionid=discussion_id)
    posts = data.get("posts", [])
    if limit is not None:
        posts = sorted(posts, key=lambda p: p.get("timecreated") or 0, reverse=True)[: max(int(limit), 1)]
    return [
        {
            "id": p.get("id"),
            "subject": p.get("subject"),
            "message": html_to_text(p.get("message")),
            "author": p.get("author", {}).get("fullname"),
            "timecreated": fmt_time(p.get("timecreated")),
        }
        for p in posts
    ]


def get_announcements(
    course_id: int, instance: str = DEFAULT_INSTANCE, limit: Optional[int] = None
) -> list[dict[str, Any]]:
    """Get announcement posts for a course (shortcut for the course's 'news' forum
    discussions). With `limit`, only the newest `limit`, newest first."""
    client = get_instance(instance)
    forums = client.call("mod_forum_get_forums_by_courses", courseids=[course_id])
    news_forums = [f for f in forums if f.get("type") == "news"]
    if not news_forums:
        return []
    forum_id = news_forums[0]["id"]
    data = client.call("mod_forum_get_forum_discussions", forumid=forum_id)
    discussions = data.get("discussions", [])
    if limit is not None:
        # Sorted here because Moodle lists pinned discussions first, whatever their age.
        discussions = sorted(discussions, key=lambda d: d.get("timemodified") or 0, reverse=True)[: max(int(limit), 1)]
    results = []
    for d in discussions:
        results.append(
            {
                "id": d.get("discussion"),
                "name": d.get("name"),
                "message": html_to_text(d.get("message")),
                "author": d.get("userfullname"),
                "timemodified": fmt_time(d.get("timemodified")),
            }
        )
    return results


def get_notifications(limit: int = 20, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Get the logged-in user's recent notifications (assignment reminders,
    forum digests, grading notices, etc.)."""
    client = get_instance(instance)
    data = client.call("message_popup_get_popup_notifications", useridto=client.userid, limit=limit)
    return [
        {
            "id": n.get("id"),
            "subject": n.get("subject"),
            "fullmessage": html_to_text(n.get("fullmessage")),
            "timecreated": fmt_time(n.get("timecreated")),
            "read": bool(n.get("read")),
            "component": n.get("component"),
        }
        for n in data.get("notifications", [])
    ]


def list_quizzes(
    course_id: Any = None, include_grades: bool = False, instance: str = DEFAULT_INSTANCE
) -> list[dict[str, Any]]:
    """List quizzes with their open/close dates and your own attempt state
    (how many attempts taken, whether one is still in progress).

    `include_grades=True` also fetches the mark scored on each finished
    attempt, at one extra call per attempt, so it is off by default. It lists
    every attempt's mark unranked — it does NOT say which one the gradebook
    awards. For marks, prefer get_grades (it already chases quizzes into their
    attempt review); for one quiz plus a per-question breakdown, use
    get_quiz_results.

    course_id accepts a numeric id or part of a course code/name; omit it for
    all enrolled courses. For "what do I still need to do", prefer get_todo —
    this is the full picture including quizzes already completed."""
    client = get_instance(instance)
    names = course_names(client)
    course_ids = [resolve_course(course_id, instance)] if course_id is not None else list(names)

    data = client.call("mod_quiz_get_quizzes_by_courses", courseids=course_ids)
    quizzes = data.get("quizzes", [])
    attempts = parallel_map(
        lambda q: client.call("mod_quiz_get_user_attempts", quizid=q["id"], status="all"), quizzes
    )
    out = []
    for q, att in zip(quizzes, attempts):
        entry = {
            "id": q.get("id"),
            "course": names.get(q.get("course")),
            "course_id": q.get("course"),
            "name": html_to_text(q.get("name")),
            "opens": fmt_time(q.get("timeopen")),
            "closes": fmt_time(q.get("timeclose")),
            "attempts_allowed": q.get("attempts") or "unlimited",
            "url": f"{client.base_url}/mod/quiz/view.php?id={q.get('coursemodule')}"
            if q.get("coursemodule") else None,
        }
        if isinstance(att, Exception):
            entry["attempt_state"] = f"unavailable: {att}"
        else:
            taken = att.get("attempts", [])
            entry["attempts_taken"] = len(taken)
            entry["finished"] = sum(1 for a in taken if a.get("state") == "finished")
            in_progress = [a for a in taken if a.get("state") == "inprogress"]
            entry["in_progress"] = bool(in_progress)
            # Surface the in-progress attempt id so the dashboard's
            # Resume button can fetch it via mod_quiz_get_attempt_data
            # instead of starting a brand-new attempt. Without this
            # every click on Resume would create a new attempt row
            # on Moodle's side, which the user then has to abandon.
            entry["in_progress_attempt_id"] = in_progress[0]["id"] if in_progress else None
            # The most recent FINISHED attempt. Without this the quizzes
            # list has no way to reach a submitted attempt's review — the
            # Start button deep-links with no resume id, so the attempt
            # page had nothing to load and just sat there.
            finished_rows = [a for a in taken if a.get("state") == "finished"]
            entry["finished_attempt_id"] = finished_rows[-1]["id"] if finished_rows else None
            if include_grades:
                entry["attempt_ids"] = [
                    a["id"] for a in taken if a.get("state") == "finished"
                ]
        out.append(entry)

    if include_grades:
        # The grade only exists on the review, not on the attempt or the
        # gradebook, so it needs its own fan-out.
        pending = [(e, aid) for e in out for aid in e.pop("attempt_ids", [])]
        reviews = parallel_map(lambda p: attempt_grade(client, p[1]), pending)
        for (entry, _), grade in zip(pending, reviews):
            entry.setdefault("grades", []).append(
                f"unavailable: {grade}" if isinstance(grade, Exception) else grade
            )
    return out


# Moodle renders "Mark 4.00 out of 4.00" into the question's own HTML
# when it graded it, and puts a coarse "Complete" in the status field.
_MARK_RE = re.compile(r"Mark\s+(-?[\d.]+)\s+out of\s+(-?[\d.]+)")


def _classify_review_question(question: dict[str, Any]) -> str:
    """Was this question right? -> correct / partial / incorrect /
    unanswered / unclassified.

    `stateclass` alone is NOT an answer here. Measured across 83 questions
    on the live instance, Moodle returned "complete" for 38 graded ones
    and "correct" for only 29 — so counting stateclass alone reports
    "0 correct of 18" on a quiz the user actually scored on. The per
    question mark only ever appears in the HTML, and only 35% of
    questions carry it; the rest signal correctness through `status`.

    So: prefer the mark, fall back to status, and return "unclassified"
    rather than guess. A question lands there when Moodle exposed neither
    — report that count instead of pretending the question was wrong.
    """
    m = _MARK_RE.search(question.get("html") or "")
    if m:
        got, out_of = float(m.group(1)), float(m.group(2))
        if out_of > 0:
            if got >= out_of:
                return "correct"
            return "partial" if got > 0 else "incorrect"
    status = (question.get("status") or "").strip().lower()
    if status == "correct":
        return "correct"
    if status in ("partially correct", "partly correct"):
        return "partial"
    if status in ("incorrect", "graded wrong"):
        return "incorrect"
    if status in ("not answered", "not yet answered") or question.get("stateclass") == "notanswered":
        return "unanswered"
    return "unclassified"


def _tally_review_questions(questions: list[dict[str, Any]]) -> dict[str, int]:
    tally = {"correct": 0, "partial": 0, "incorrect": 0, "unanswered": 0, "unclassified": 0}
    for q in questions:
        tally[_classify_review_question(q)] += 1
    return tally


def attempt_grade(client: Any, attempt_id: int) -> Any:
    """The mark on an attempt review, or None if there isn't a numeric one.

    Moodle declares this field as PARAM_RAW, so "" and "notyetgraded" are
    legal returns even though every observed value here is a number. Coercing
    keeps a non-numeric string out of the comparisons in pick_attempt.
    """
    grade = client.call("mod_quiz_get_attempt_review", attemptid=attempt_id).get("grade")
    try:
        return float(grade)
    except (TypeError, ValueError):
        return None


def _match_quizzes(quizzes: list[dict[str, Any]], quiz: Any) -> list[dict[str, Any]]:
    """Quizzes matching an exact id, or a case-insensitive name fragment."""
    if isinstance(quiz, int) or (isinstance(quiz, str) and quiz.isdigit()):
        return [q for q in quizzes if q.get("id") == int(quiz)]
    needle = str(quiz).lower()
    return [q for q in quizzes if needle in html_to_text(q.get("name", "")).lower()]


def get_quiz_results(
    quiz: Any, course_id: Any = None, include_questions: bool = True,
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Open a quiz's attempt review and read the actual mark scored, plus a
    per-question breakdown of what was right and wrong.

    get_grades already recovers marks that exist only on the attempt review, so
    reach for this when you want the per-question breakdown, or to look at one
    quiz's attempts individually. It reports every finished attempt separately
    rather than picking the one the gradebook awards.

    `quiz` is a quiz id or part of its name ("Tutorial Test 1"); `course_id`
    optionally narrows an ambiguous name. Set include_questions=False for just
    the marks without the question list."""
    client = get_instance(instance)
    names = course_names(client)
    course_ids = [resolve_course(course_id, instance)] if course_id is not None else list(names)
    quizzes = client.call("mod_quiz_get_quizzes_by_courses", courseids=course_ids).get("quizzes", [])

    matches = _match_quizzes(quizzes, quiz)
    if not matches:
        raise ValueError(f"No quiz matching {quiz!r}. Use list_quizzes to see the names.")

    out: list[dict[str, Any]] = []
    for q in matches[:10]:  # a loose name like "tutorial test" matches many
        entry = {
            "quiz_id": q.get("id"),
            "name": html_to_text(q.get("name")),
            "course": names.get(q.get("course")),
            "out_of": q.get("grade") or None,
            "attempts": [],
        }
        try:
            taken = client.call(
                "mod_quiz_get_user_attempts", quizid=q["id"], status="all"
            ).get("attempts", [])
        except MoodleError as exc:
            entry["error"] = str(exc)
            out.append(entry)
            continue

        finished = [a for a in taken if a.get("state") == "finished"]
        reviews = parallel_map(
            lambda a: client.call("mod_quiz_get_attempt_review", attemptid=a["id"]), finished
        )
        for attempt, review in zip(finished, reviews):
            if isinstance(review, Exception):
                entry["attempts"].append({"attempt_id": attempt["id"], "error": str(review)})
                continue
            questions = review.get("questions", [])
            tally = _tally_review_questions(questions)
            item = {
                "attempt_id": attempt.get("id"),
                "grade": review.get("grade"),
                "finished": fmt_time(attempt.get("timefinish")),
                "correct": tally["correct"],
                "partial": tally["partial"],
                "incorrect": tally["incorrect"],
                "unanswered": tally["unanswered"],
                "unclassified": tally["unclassified"],
                "questions_total": len(questions),
            }
            if include_questions:
                item["questions"] = [
                    {
                        "number": x.get("number"),
                        "type": x.get("type"),
                        "status": x.get("status"),
                        "max_mark": x.get("maxmark"),
                        "flagged": bool(x.get("flagged")),
                    }
                    for x in questions
                ]
            entry["attempts"].append(item)
        if not finished:
            entry["note"] = "No finished attempts — nothing to review."
        out.append(entry)

    result: dict[str, Any] = {"matched": len(matches), "quizzes": out}
    if len(matches) > 10:
        result["note"] = f"{len(matches)} quizzes matched; showing 10. Narrow the name or pass course_id."
    return result


def get_course_progress(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Activity completion for one course — which activities are ticked off and
    which are still outstanding, as Moodle's own progress tracking sees it.

    course_id accepts a numeric id or part of a course code/name. Note this
    reflects completion tracking, which lecturers must enable; a course with it
    switched off returns no activities rather than an error."""
    client = get_instance(instance)
    cid = resolve_course(course_id, instance)
    data = client.call(
        "core_completion_get_activities_completion_status", courseid=cid, userid=client.userid
    )
    statuses = data.get("statuses", [])
    # The completion payload carries no activity name at all — only cmid and
    # modname (verified live: 98 rows, every one of them just "quiz"/"assign").
    # Without the join below every row comes back called "quiz" and the tool
    # cannot answer the question its own docstring promises.
    titles = module_titles(cid, instance)
    activities = [
        {
            "name": titles.get(a.get("cmid")) or a.get("modname"),
            "type": a.get("modname"),
            "cmid": a.get("cmid"),
            "completed": is_complete(a),
            "tracking": a.get("tracking"),
        }
        for a in statuses
    ]
    done = sum(1 for a in activities if a["completed"])
    return {
        "course_id": cid,
        "course": course_names(client).get(cid),
        "completed": done,
        "total": len(activities),
        "activities": activities,
        "note": "Completion tracking is not enabled for this course."
        if not activities else "",
    }


# ---------------------------------------------------------------------------
# Quiz attempt flow (start / save / submit / resume). Wraps Moodle's
# mod_quiz_start_attempt, mod_quiz_save_attempt, mod_quiz_process_attempt,
# and mod_quiz_get_attempt_data. Read-style — they return the raw Moodle
# response (questions, current answers, finished grade) for the UI to
# render. The web layer's quiz routes expose these four service fns.
#
# Why these live here rather than as write tools in extended_server.py:
# the underlying Moodle WS calls are the same as the user typing in the
# web UI — they're not "destructive" writes the way forum posts or
# assignment submissions are. The dashboard is a thin front-end; the
# service surface stays consistent with the read fns above.
#
# Since 2026-10-12 the four READ attempt fns are ALSO exposed to MCP
# (get_quiz_attempt_data / view_quiz_attempt / get_quiz_attempt_review /
# get_quiz_attempt_summary) — see the per-attempt section below. The
# write trio here (start / save / submit) is still web-only by design.
# ---------------------------------------------------------------------------


def _coerce_attempt_answers(raw: Any) -> list[dict[str, Any]]:
    """Normalise the answers payload from the web route into the list of
    {name, value} dicts Moodle expects. The route accepts three shapes:
      1. {slot, value}            -> map slot -> "q<slot>"
      2. {name, value}            -> pass through verbatim
      3. {slot, name, value}      -> prefer the explicit name (the
                                     iframe-rendered question HTML
                                     carries the right field name like
                                     "q100002:1_answer"; the slot is
                                     still in the payload for the UI's
                                     own bookkeeping but we don't
                                     override the name with it).
    Anything else raises ValueError so the route can short-circuit
    with a 400.
    """
    if not isinstance(raw, list):
        raise ValueError("answers must be a list of {slot, value}, {name, value}, or {slot, name, value} objects")
    out: list[dict[str, Any]] = []
    for a in raw:
        if not isinstance(a, dict):
            raise ValueError("each answer must be an object")
        if "value" not in a:
            raise ValueError("each answer must have a 'value'")
        if "name" in a:
            # Explicit name wins — the question HTML carries the
            # Moodle field name (e.g. "q<uniqueid>:<slot>_answer").
            out.append({"name": str(a["name"]), "value": str(a["value"])})
        elif "slot" in a:
            out.append({"name": f"q{int(a['slot'])}", "value": str(a["value"])})
        else:
            raise ValueError("each answer must have either 'slot' or 'name'")
    return out


def start_quiz_attempt(quiz_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Start a new quiz attempt. Returns {attemptid, questions, ...}.

    `questions` is the list Moodle returns with the attempt data — each
    item has at least {slot, type, html} (for rendered question text /
    inputs). The UI renders these directly.

    When Moodle accepts the call but returns no attempt row (empty
    result, or a response with only `warnings` and no attemptid), we
    surface that as an error rather than a silent empty form. The two
    most common reasons in practice are:
      1. the user has no remaining attempts (Moodle returns a warnings
         payload like `[{"warningcode":"noattemptsallowed",...}]`)
      2. the quiz is closed (time window has passed)
    Both show up as `{"status":"error","reason":"<readable copy>"}`
    so the UI can render a single, helpful line instead of an empty
    form the user mistakes for a failure.
    """
    try:
        client = get_instance(instance)
        result = client.call("mod_quiz_start_attempt", quizid=int(quiz_id)) or {}
        # Moodle returns `{attempt: {...}, warnings: [...]}` and nothing
        # else — there is NO top-level `attemptid` (the id lives at
        # `attempt.id`) and NO `questions`. Verified against
        # mod/quiz/classes/external.php::start_attempt_returns.
        #
        # The previous code unwrapped to `result["attempt"]` and then
        # looked for `attemptid`, which never exists there, so EVERY
        # start reported "Moodle did not return an attempt" even on
        # success — while Moodle had already created the attempt, so the
        # user got an error and an orphaned attempt they never saw.
        warnings = result.get("warnings") or []
        attempt = result.get("attempt") or {}
        attempt_id = attempt.get("id")
        if not attempt_id:
            if warnings:
                code = (warnings[0].get("warningcode") or "").lower()
                if "noattempts" in code or "exceeded" in code:
                    return {"status": "error", "reason": "No remaining attempts on this quiz."}
                if "closed" in code or "notopen" in code:
                    return {"status": "error", "reason": "The quiz is closed — outside its open/close window."}
                if "requirelogin" in code or "nologin" in code:
                    return {"status": "error", "reason": "The quiz requires login to start."}
                msg = warnings[0].get("message") or warnings[0].get("warningcode") or "Unknown Moodle warning"
                return {"status": "error", "reason": f"Moodle refused to start the attempt: {msg}"}
            return {
                "status": "error",
                "reason": "Moodle did not return an attempt — there may be no "
                          "remaining attempts on this quiz, or it is closed.",
            }
        # start_attempt gives us no questions, so follow it with the
        # attempt read to hand the UI the same {attemptid, questions}
        # shape it gets from a resume.
        data = _fetch_attempt_data(client, int(attempt_id))
        return {
            "status": "started",
            "attemptid": int(attempt_id),
            "state": data["attempt"].get("state") or attempt.get("state"),
            "questions": data["questions"],
            "page_count": data["page_count"],
            "warnings": warnings,
        }
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


# --- Moodle answers: verification ---------------------------------------
#
# Moodle's question engine checks page sequencing against a hidden
# `q<uid>:<slot>_:sequencecheck` input. Omit it and the engine DISCARDS
# the whole submission — while mod_quiz_save_attempt still answers
# `{status: true}`. So "the call returned success" proves nothing at all
# about whether the answer was kept.
#
# That is why save/finish now READ BACK. A save that reports `saved` when
# Moodle silently threw the answer away is the worst failure mode this
# codebase has: the UI says "Saved · 12:34:56" and the student reloads to
# find nothing there.
_ANSWER_SLOT_RE = re.compile(r"^q\d+:(\d+)_")
_SEQUENCE_SUFFIX = "_:sequencecheck"
_UNANSWERED = ("notyetanswered", "notanswered", "")


def _split_answers(answers: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[int]]:
    """Partition normalised answers into (real answers, slots with a value).

    `sequencecheck` fields are context, not answers. A slot is only
    considered answered when we sent a non-empty value — the user
    deliberately clearing an input must not trip the verification.
    """
    real: list[dict[str, Any]] = []
    slots: list[int] = []
    for a in answers:
        name = str(a.get("name") or "")
        if name.endswith(_SEQUENCE_SUFFIX):
            continue
        real.append(a)
        if str(a.get("value") or "") == "":
            continue
        m = _ANSWER_SLOT_RE.match(name)
        if m:
            slots.append(int(m.group(1)))
    return real, sorted(set(slots))


def _answered_slots(client: Any, attempt_id: int) -> set[int]:
    """Every slot Moodle currently considers answered.

    Read back over ALL slots, not just the ones in the payload we are
    about to send. The previous verifier only inspected the slots it had
    just sent, so it was blind by construction to the damage: when a
    one-field save causes Moodle to re-run every page, every page it
    blanked is a page we did not send.
    """
    try:
        summary = client.call("mod_quiz_get_attempt_summary", attemptid=int(attempt_id))
    except Exception:  # noqa: BLE001 - verification must not mask the real error
        return set()
    return {
        q.get("slot") for q in (summary.get("questions") or [])
        if str(q.get("stateclass") or "") not in _UNANSWERED
    }


def _unanswered_slots(client: Any, attempt_id: int, slots: list[int]) -> list[int]:
    """Which of these slots does Moodle still consider unanswered?

    Only ever called with a non-empty `slots` list. Returns [] when the
    verification itself cannot run (the quiz may have just closed), so a
    failed read never turns into a spurious "your save failed".
    """
    try:
        summary = client.call("mod_quiz_get_attempt_summary", attemptid=int(attempt_id))
    except Exception:  # noqa: BLE001 - verification must not mask the real error
        return []
    wanted = set(slots)
    out = []
    for q in summary.get("questions") or []:
        if q.get("slot") not in wanted:
            continue
        if str(q.get("stateclass") or "") in _UNANSWERED:
            out.append(q.get("slot"))
    return out


def _page_has_saved_answers(client: Any, attempt_id: int) -> bool:
    """Does the attempt already hold answers Moodle would re-process?"""
    try:
        summary = client.call("mod_quiz_get_attempt_summary", attemptid=int(attempt_id))
    except Exception:  # noqa: BLE001
        return False
    for q in summary.get("questions") or []:
        if str(q.get("stateclass") or "") not in _UNANSWERED:
            return True
    return False


def save_quiz_answers(
    attempt_id: int,
    answers: Any,
    finish: bool = False,
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Persist partial answers on an in-progress attempt. finish=False
    keeps the attempt in-progress. Idempotent: re-saving the same answer
    overwrites. Returns {status, attempt_id, warnings}.

    Signature verified against Moodle 4.5 (`mod/quiz/classes/external.php`):

        mod_quiz_save_attempt(attemptid, data=[{name, value}], preflightdata=[])

    Two things this got wrong before, both of which produced the
    "[invalidparameter] Invalid parameter value detected" the UI used to
    blame on Moodle being "intermittently broken":

    - `data` is a real `external_multiple_structure`, so it goes over
      the wire as an indexed array (`data[0][name]=...`), NOT as a JSON
      string. Moodle's validator rejects the string form outright.
    - There is no `finish` parameter on EITHER call. Finalising is
      `mod_quiz_process_attempt(attemptid, data=..., finishattempt=true)`
      — the name is `finishattempt`, not `finish`. Sending `finish` is an
      *unexpected* parameter and returns the same `[invalidparameter]`.

    `finish=True` maps to that single call, which is also where the
    answers are saved — exactly what Moodle's own submit button does, so
    there is no separate save round-trip to fall out of sync.

    Requires the quiz window to still be open; once it closes Moodle
    answers `[attempterror]`.

    One field the caller cannot invent: Moodle's question engine checks
    page sequencing against a hidden `q<uid>:<slot>_:sequencecheck`
    input. Omit it and the submission is DISCARDED while
    `mod_quiz_save_attempt` still answers `{status: true}` — the answer
    silently never saves. Live-verified on college: answer-only ->
    "Not yet answered"; answer + sequencecheck -> "Answer saved". The UI
    harvests those hidden fields from the question iframe and sends them
    with every write.
    """
    try:
        client = get_instance(instance)
        # One entry per Moodle field NAME, not per slot. A multianswer
        # question owns several inputs under one slot (`_sub1_answer`,
        # `_sub2_answer`, ...), so a slot-keyed map drops all but the
        # last sub-question.
        normalised = _coerce_attempt_answers(answers)
        if finish:
            # process_attempt rebuilds $_POST from `data` and re-runs the
            # engine for the attempt's CURRENT PAGE. If we send no answers
            # but Moodle already holds some for that page, this would blank
            # them and then finalise — the corruption that destroyed a real
            # attempt once. Refuse rather than guess. An empty submit of a
            # genuinely blank quiz still goes through, because then nothing
            # is at risk.
            real, _ = _split_answers(normalised)
            if not real and _page_has_saved_answers(client, int(attempt_id)):
                return {
                    "status": "error",
                    "attempt_id": int(attempt_id),
                    "reason": (
                        "Refusing to submit: no answers were collected but this "
                        "attempt already has saved answers, and submitting without "
                        "them would clear them. Reload the attempt and try again."
                    ),
                }
            graded = client.call(
                "mod_quiz_process_attempt",
                attemptid=int(attempt_id),
                data=normalised,
                # `_flatten` encodes this True as "1" for us. Passing a
                # raw string would also work, but a Python bool that
                # reached httpx unencoded would become "True" and Moodle
                # would reject it — see moodle_client._flatten.
                finishattempt=True,
                preflightdata=[],
            )
            graded = graded if isinstance(graded, dict) else {}
            return {
                "status": "submitted",
                "attempt_id": int(attempt_id),
                "state": graded.get("state", "finished"),
                "grade": graded.get("grade"),
                "warnings": graded.get("warnings") or [],
            }
        before = _answered_slots(client, int(attempt_id))
        saved = client.call(
            "mod_quiz_save_attempt",
            attemptid=int(attempt_id),
            data=normalised,
            preflightdata=[],
        )
        _, slots = _split_answers(normalised)
        lost = _unanswered_slots(client, int(attempt_id), slots)
        # Collateral damage: slots that were answered BEFORE this call and
        # are not after it. These are the ones the payload silently
        # omitted, so Moodle rebuilt them from an empty $_POST.
        cleared = sorted(before - _answered_slots(client, int(attempt_id)) - set(slots))
        if cleared:
            return {
                "status": "error",
                "attempt_id": int(attempt_id),
                "reason": (
                    "This save would have cleared answers you already gave "
                    f"(question {cleared[0]} and {len(cleared) - 1} more). Nothing "
                    "was written — reload the attempt and try again."
                ),
                "cleared_slots": cleared,
            }
        if lost:
            return {
                "status": "error",
                "attempt_id": int(attempt_id),
                "reason": (
                    "Moodle accepted the request but did not keep the answer for "
                    f"question {lost[0]}. This usually means the hidden sequence "
                    "field was missing — nothing was saved, so please try again."
                ),
                "lost_slots": lost,
            }
        return {
            "status": "saved",
            "attempt_id": int(attempt_id),
            "warnings": (saved or {}).get("warnings", []),
        }
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def submit_quiz_attempt(attempt_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Finalise an attempt and trigger grading. Returns {attempt_id,
    state, grade, ...} where available — the UI renders the grade.

    WARNING — this one can LOSE answers. `mod_quiz_process_attempt`
    re-runs the question engine for the attempt's CURRENT PAGE using
    whatever is in `$_POST`, which this call builds from `data`. Pass no
    data and Moodle sees an empty page: every answer on that page is
    re-marked "not answered" and then the attempt is finalised. Verified
    live — an answer saved on the page in progress came back
    `notanswered` after a data-less submit.

    Prefer `save_quiz_answers(..., finish=True)`, which carries the
    answers through the same call. This function is only safe when the
    current page is genuinely blank.

    Destructive: after submit the answers can no longer be changed. The
    route layer requires an explicit confirmation before calling it —
    the "no auto-submit on tab close" rule.
    """
    try:
        client = get_instance(instance)
        # Same guard as save_quiz_answers(finish=True). This route is a
        # raw "submit with no data" door straight onto that path, so it
        # refuses whenever Moodle already holds answers.
        if _page_has_saved_answers(client, int(attempt_id)):
            return {
                "status": "error",
                "attempt_id": int(attempt_id),
                "reason": (
                    "This attempt already has saved answers, and submitting "
                    "without them would clear them. Use the attempt page, which "
                    "sends the answers as part of submitting."
                ),
            }
        result = client.call(
            "mod_quiz_process_attempt",
            attemptid=int(attempt_id),
            finishattempt=True,
            preflightdata=[],
        )
        # process_attempt returns the graded attempt; normalise so the
        # UI gets a consistent shape even if Moodle returns different
        # shapes across versions.
        if isinstance(result, dict):
            return {
                "attempt_id": int(attempt_id),
                "state": result.get("state", "finished"),
                "grade": result.get("grade"),
                "warnings": result.get("warnings", []),
            }
        return {"attempt_id": int(attempt_id), "state": "finished"}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def _fetch_attempt_data(client: Any, attempt_id: int) -> dict[str, Any]:
    """Walk every page of `mod_quiz_get_attempt_data` for one attempt.

    Moodle's WS for this function REQUIRES the `page` parameter
    (default 0 — but explicitly passing it is what the WS validator
    accepts; passing nothing gets `Invalid parameter value detected`
    back from the gateway). The WS also returns multi-page quizzes
    one page at a time, so this loops on `nextpage` and tags every
    question with `_page` so the UI can render page dividers.

    Termination signals from `nextpage` (any of these ends the loop):
      - falsy (0, null, missing): no more pages
      - equal to current page: backend is repeating itself
      - less than current page (notably -1): last page already served;
        advancing would hit a "Invalid page number" WS error (which
        the live school instance does — page=-1 -> page=-1 would
        loop indefinitely without this check)
      - non-integer / nonsense: bail safely

    Capped at 20 pages as a backstop against pathological upstreams
    that keep promising nextpage forever.
    """
    questions: list[dict[str, Any]] = []
    attempt_meta: dict[str, Any] = {}
    messages: list[Any] = []
    page = 0
    max_pages = 20
    for _ in range(max_pages):
        result = client.call(
            "mod_quiz_get_attempt_data", attemptid=int(attempt_id), page=page
        )
        if not result:
            break
        if isinstance(result.get("attempt"), dict):
            attempt_meta = dict(result["attempt"])
        for q in result.get("questions") or []:
            q = dict(q)
            q["_page"] = page
            questions.append(q)
        messages.extend(result.get("messages") or [])
        nextpage = result.get("nextpage") or 0
        if not isinstance(nextpage, int) or not nextpage or nextpage <= page:
            break
        page = nextpage
    return {
        "attempt": attempt_meta,
        "questions": questions,
        "page_count": page + 1,
        "messages": messages,
    }


def _slim_question(question: dict[str, Any], include_html: bool = False) -> dict[str, Any]:
    """One question, without the rendered form unless it was asked for.

    Moodle ships 5-31 KB of HTML per question (the whole Remui-rendered
    input block, including a sesskey). A 20-question quiz is therefore
    hundreds of KB of markup that an LLM caller cannot use and would
    rather not pay to read. The status fields are what callers act on,
    so those are always kept; `html` is opt-in.
    """
    out = {
        "slot": question.get("slot"),
        "number": question.get("number"),
        "page": question.get("_page", question.get("page")),
        "type": question.get("type"),
        "status": question.get("status"),
        "stateclass": question.get("stateclass"),
        "maxmark": question.get("maxmark"),
        "flagged": bool(question.get("flagged")),
    }
    if include_html:
        out["html"] = question.get("html")
    return out


def get_quiz_attempt(attempt_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Resume an in-progress or finished attempt. Returns the attempt
    data including any answers saved so far — the UI uses this to
    reconstruct the answer state when the user navigates back.

    For finished attempts this is the graded review; for in-progress
    attempts it's the current draft. This is the web-facing shape (full
    HTML, the 4 keys the quiz routes read); `get_quiz_attempt_data` is
    the MCP-facing one and strips the HTML by default.
    """
    try:
        client = get_instance(instance)
        data = _fetch_attempt_data(client, int(attempt_id))
        return {
            "attemptid": int(attempt_id),
            "state": data["attempt"].get("state"),
            "questions": data["questions"],
            "page_count": data["page_count"],
        }
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def _resolve_attempt_target(
    client: Any, quiz: Any, attempt: Any = None
) -> tuple[int, dict[str, Any]]:
    """Turn a human description of an attempt into (attempt_id, meta).

    Callers mostly think in quiz names ("Week 11"), not Moodle's integer
    attempt ids, so every attempt-level tool accepts either. `attempt` is
    the 1-based attempt number; omitting it picks the most recent one,
    which is what "how did I do on Week 11" almost always means.
    """
    names = course_names(client)
    quizzes = client.call(
        "mod_quiz_get_quizzes_by_courses", courseids=list(names)
    ).get("quizzes", [])
    matches = _match_quizzes(quizzes, quiz)
    if not matches:
        raise ValueError(f"No quiz matching {quiz!r}. Use list_quizzes to see the names.")
    if len(matches) > 1:
        listed = ", ".join(f"{q['id']} ({html_to_text(q.get('name'))!r})" for q in matches[:8])
        raise ValueError(
            f"{len(matches)} quizzes match {quiz!r} ({listed}). Narrow it, or pass the "
            "attempt_id directly."
        )

    q = matches[0]
    taken = client.call(
        "mod_quiz_get_user_attempts", quizid=q["id"], status="all"
    ).get("attempts", [])
    if not taken:
        raise ValueError(f"No attempts yet on {html_to_text(q.get('name'))!r} (quiz {q['id']}).")

    if attempt is None:
        chosen = taken[-1]
    else:
        try:
            wanted = int(attempt)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"attempt must be a whole number, got {attempt!r}") from exc
        by_number = [a for a in taken if a.get("attempt") == wanted]
        if not by_number:
            have = ", ".join(str(a.get("attempt")) for a in taken)
            raise ValueError(
                f"No attempt {wanted} on {html_to_text(q.get('name'))!r}; it has {have}."
            )
        chosen = by_number[0]

    return int(chosen["id"]), {
        "quiz_id": q.get("id"),
        "quiz": html_to_text(q.get("name")),
        "course": names.get(q.get("course")),
        "attempt_number": chosen.get("attempt"),
        "state": chosen.get("state"),
    }


def _attempt_id_from(
    client: Any, attempt_id: Any, quiz: Any, attempt: Any
) -> tuple[int, dict[str, Any]]:
    """Accept an attempt id, or a (quiz, attempt) pair, and normalise both."""
    if attempt_id is not None and str(attempt_id).strip() != "":
        try:
            return int(attempt_id), {}
        except (TypeError, ValueError) as exc:
            raise ValueError(f"attempt_id must be a whole number, got {attempt_id!r}") from exc
    if quiz is not None:
        return _resolve_attempt_target(client, quiz, attempt)
    raise ValueError(
        "Pass attempt_id, or pass quiz (a quiz id or name) to look the attempt up."
    )


def _shape_attempt_meta(attempt: dict[str, Any]) -> dict[str, Any]:
    """The attempt block, with epoch timestamps rendered and the noisy
    bookkeeping fields kept but time-formatted."""
    return {
        "attemptid": attempt.get("id"),
        "quiz_id": attempt.get("quiz"),
        "attempt_number": attempt.get("attempt"),
        "state": attempt.get("state"),
        "currentpage": attempt.get("currentpage"),
        "preview": bool(attempt.get("preview")),
        "started": fmt_time(attempt.get("timestart")),
        "finished": fmt_time(attempt.get("timefinish")),
        "modified": fmt_time(attempt.get("timemodified")),
        "sumgrades": attempt.get("sumgrades"),
    }


def get_quiz_attempt_data(
    attempt_id: Any = None,
    quiz: Any = None,
    attempt: Any = None,
    include_html: bool = False,
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """mod_quiz_get_attempt_data — the live state of one attempt: every
    question with its rendered input and what the learner has saved so far.

    Works while the quiz window is OPEN. Once the quiz closes Moodle
    refuses this call with `[attempterror] You are not allowed to attempt
    this quiz at this time` — that is Moodle gating the attempt screen,
    not a bad id. For a closed quiz use get_quiz_attempt_review (finished
    attempts) instead.

    Pass `attempt_id`, or `quiz` (id or name) plus optionally `attempt`
    (1-based number, default the latest). `include_html=True` returns
    Moodle's rendered form markup per question; it is omitted by default
    because each question's HTML runs 5-31 KB.
    """
    try:
        client = get_instance(instance)
        aid, meta = _attempt_id_from(client, attempt_id, quiz, attempt)
        data = _fetch_attempt_data(client, aid)
        result: dict[str, Any] = {
            "attemptid": aid,
            **meta,
            "state": data["attempt"].get("state"),
            "page_count": data["page_count"],
            "questions": [_slim_question(q, include_html) for q in data["questions"]],
        }
        if data["messages"]:
            result["messages"] = data["messages"]
        return result
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def view_quiz_attempt(attempt_id: Any, page: int = 0, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """mod_quiz_view_attempt — tell Moodle the user has opened this attempt.

    WRITES. The live behaviour (mod/quiz/classes/external.php, 4.5):
      - fires the attempt-viewed event
      - sets the attempt's current page to `page` (`set_currentpage`),
        which raises "Out of sequence access" if you try to skip ahead on
        a sequential quiz — so pass 0, or the page actually being shown
    It does NOT touch answers, marks, or `timemodified` (verified live:
    timemodified was unchanged across the call).

    Moodle's ws returns only `{status, warnings}` — it is an event
    trigger, not a state read, so there is nothing to read back from it.
    For the attempt's state use get_quiz_attempt_data (returns the
    `attempt` block) or list_quizzes (state per attempt).

    `page` is REQUIRED by Moodle's validator with no default; passing
    nothing gets `[invalidparameter] Invalid parameter value detected`
    back, exactly like `page` on mod_quiz_get_attempt_data.
    """
    try:
        client = get_instance(instance)
        result = client.call(
            "mod_quiz_view_attempt", attemptid=int(attempt_id), page=int(page)
        )
        return {
            "attemptid": int(attempt_id),
            "page": int(page),
            "marked_viewed": bool(result.get("status")) if isinstance(result, dict) else bool(result),
            "warnings": (result.get("warnings") or []) if isinstance(result, dict) else [],
        }
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def get_quiz_attempt_review(
    attempt_id: Any,
    include_questions: bool = True,
    include_html: bool = False,
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """mod_quiz_get_attempt_review — the graded review of a FINISHED
    attempt: the mark, a per-question breakdown, and the overall feedback.

    Unlike get_attempt_data and get_attempt_summary this keeps working
    after the quiz closes, which makes it the right call for "what did I
    score". Moodle refuses it on an attempt that is not yet finished.

    The mark often exists ONLY here — `sumgrades` is null while the
    gradebook row stays empty — which is why get_grades chases it here
    too. `additionaldata` carries the overall feedback, stripped to text.
    """
    try:
        client = get_instance(instance)
        review = client.call("mod_quiz_get_attempt_review", attemptid=int(attempt_id))
        questions = review.get("questions") or []
        tally = _tally_review_questions(questions)
        result: dict[str, Any] = {
            "attemptid": int(attempt_id),
            "grade": review.get("grade"),
            "state": (review.get("attempt") or {}).get("state"),
            "correct": tally["correct"],
            "partial": tally["partial"],
            "incorrect": tally["incorrect"],
            "unanswered": tally["unanswered"],
            "unclassified": tally["unclassified"],
            "questions_total": len(questions),
        }
        if include_questions:
            result["questions"] = [_slim_question(x, include_html) for x in questions]
        feedback = []
        for entry in review.get("additionaldata") or []:
            if not entry.get("content"):
                continue
            feedback.append(f"{entry.get('title', 'Feedback')}: {html_to_text(entry['content'])}")
        if feedback:
            result["feedback"] = "\n\n".join(feedback)
        return result
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def get_quiz_attempt_summary(
    attempt_id: Any,
    include_html: bool = False,
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """mod_quiz_get_attempt_summary — what is still outstanding on an
    attempt you are still writing: per-question status plus a count of
    unanswered ones.

    Works while the quiz window is OPEN, same as get_attempt_data — after
    it closes Moodle answers `[attempterror]`. For a finished attempt use
    get_quiz_attempt_review instead.

    `totalunanswered` is the field to read for "how much is left to do";
    it is not present on every response, so a null there means the quiz
    has no such notion rather than that nothing is outstanding.
    """
    try:
        client = get_instance(instance)
        summary = client.call("mod_quiz_get_attempt_summary", attemptid=int(attempt_id))
        questions = summary.get("questions") or []
        by_state: dict[str, int] = {}
        for q in questions:
            key = q.get("stateclass") or "unknown"
            by_state[key] = by_state.get(key, 0) + 1
        return {
            "attemptid": int(attempt_id),
            "totalunanswered": summary.get("totalunanswered"),
            "questions_total": len(questions),
            "by_state": by_state,
            "questions": [_slim_question(q, include_html) for q in questions],
        }
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


# ---------------------------------------------------------------------------
# HIGH-priority tools added 2026-09-22
#
# Write-style tools never raise: they return {"status": "error", "reason": ...}
# like self_enroll_in_course. Read fan-outs are sequential on purpose.
# ---------------------------------------------------------------------------

import csv
import io
from datetime import datetime


def resolve_quiz_instance(quiz_id: Any) -> str | None:
    """Which configured instance owns this quiz id, or None if unknown.

    The attempt page can be deep-linked or reloaded with a hash that
    carries no `i=`, and `currentInstance()` then silently falls back to
    school — so an college quiz posts to the wrong Moodle. Rather than
    trust the hash, ask which instance actually owns the id.
    """
    try:
        qid = int(quiz_id)
    except (TypeError, ValueError):
        return None
    for name in list_instance_names():
        try:
            client = get_instance(name)
            quizzes = client.call(
                "mod_quiz_get_quizzes_by_courses",
                courseids=list(course_names(client)),
            ).get("quizzes", [])
        except Exception:  # noqa: BLE001 - diagnostic only
            continue
        if any(q.get("id") == qid for q in quizzes):
            return name
    return None


def find_quiz_elsewhere(quiz_id: Any, not_instance: str) -> dict[str, Any] | None:
    """Which OTHER configured instance owns this quiz id, if any.

    `[requireloginerror] Course or activity not accessible.` almost always
    means the request went to the wrong Moodle — every quiz id is only
    meaningful on the instance that owns it, and the ids overlap across
    sites. Naming the right instance turns a cryptic refusal into an
    actionable message. Returns {"instance", "name"} or None.
    """
    try:
        qid = int(quiz_id)
    except (TypeError, ValueError):
        return None
    try:
        not_instance = canonical_instance(not_instance)
    except ValueError:
        pass
    for name in list_instance_names():
        if name == not_instance:
            continue
        try:
            client = get_instance(name)
            quizzes = client.call(
                "mod_quiz_get_quizzes_by_courses",
                courseids=list(course_names(client)),
            ).get("quizzes", [])
        except Exception:  # noqa: BLE001 - diagnostic only, never fail on it
            continue
        for q in quizzes:
            if q.get("id") == qid:
                return {"instance": name, "name": html_to_text(q.get("name"))}
    return None


def _error(exc: Exception) -> dict[str, Any]:
    return {"status": "error", "reason": str(exc)}


def _to_epoch(value: Any) -> int:
    """Epoch seconds from an int/float, a numeric string, or an ISO-8601 string."""
    if isinstance(value, bool):
        raise ValueError(f"not a time: {value!r}")
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    try:
        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    except ValueError as exc:
        raise ValueError(f"not a valid time (use ISO-8601 or epoch seconds): {value!r}") from exc


# ---- personal calendar events ----

def add_calendar_event(
    name: str, timestart: Any, timeduration: int = 0, description: str = "",
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Create a personal (user) calendar event. WRITES to Moodle."""
    try:
        if not name or not name.strip():
            raise ValueError("name must not be empty")
        start = _to_epoch(timestart)
        client = get_instance(instance)
        data = client.call(
            "core_calendar_create_calendar_events",
            events=[{"name": name, "description": description, "format": 1,
                     "timestart": start, "timeduration": int(timeduration), "eventtype": "user"}],
        )
        events = data.get("events") or []
        if not events:
            return {"status": "error", "reason": "Moodle created no event", "warnings": data.get("warnings", [])}
        return {"status": "created", "event_id": events[0].get("id")}
    except Exception as exc:  # noqa: BLE001 - tools report, never raise
        return _error(exc)


def delete_calendar_event(event_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Delete a personal calendar event. WRITES to Moodle; cannot be undone."""
    try:
        get_instance(instance).call(
            "core_calendar_delete_calendar_events", events=[{"eventid": int(event_id), "repeat": 0}]
        )
        return {"status": "deleted", "event_id": int(event_id)}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def update_calendar_event(
    event_id: int, name: str, timestart: Any, timeduration: int = 0, description: str = "",
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Change a personal calendar event. Moodle's mobile web-service has no
    in-place update, so this creates the new version first and only then
    deletes the old one; the event therefore gets a NEW id (returned)."""
    created = add_calendar_event(name, timestart, timeduration, description, instance)
    if created.get("status") != "created":
        return created  # nothing was deleted
    deleted = delete_calendar_event(event_id, instance)
    if deleted.get("status") != "deleted":
        return {"status": "updated_with_warning", "event_id": created["event_id"],
                "warning": f"new event created but the old one ({event_id}) was not deleted: {deleted.get('reason')}"}
    return {"status": "updated", "event_id": created["event_id"], "replaced_event_id": int(event_id)}


# ---- submission status, rubric ----

def _plugin_texts(plugins: list[dict[str, Any]], ptype: str) -> tuple[Optional[str], list[dict[str, Any]]]:
    text, files = None, []
    for p in plugins or []:
        if p.get("type") != ptype:
            continue
        for area in p.get("editorfields") or []:
            if area.get("text"):
                text = html_to_text(area["text"])
        for area in p.get("fileareas") or []:
            for f in area.get("files") or []:
                files.append({"filename": f.get("filename"), "url": f.get("fileurl"), "size": f.get("filesize")})
    return text, files


def get_submission_status(assignment_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The user's own submission for an assignment plus any grade/feedback.
    Fields Moodle did not provide are None."""
    try:
        data = get_instance(instance).call("mod_assign_get_submission_status", assignid=int(assignment_id))
        last = data.get("lastattempt") or {}
        sub = last.get("submission") or {}
        status = sub.get("status") or "new"
        sub_text, sub_files = _plugin_texts(sub.get("plugins"), "onlinetext")
        _, file_files = _plugin_texts(sub.get("plugins"), "file")
        fb = data.get("feedback") or {}
        fb_text, _ = _plugin_texts(fb.get("plugins"), "comments")
        _, fb_files = _plugin_texts(fb.get("plugins"), "file")
        return {
            "status": "not submitted" if status == "new" else status,
            "submission_text": sub_text,
            "files": sub_files + file_files,
            "grading_status": last.get("gradingstatus"),
            "grade": (fb.get("grade") or {}).get("grade") if fb.get("grade") else None,
            "grade_display": fb.get("gradefordisplay"),
            "feedback_text": fb_text,
            "feedback_files": fb_files,
        }
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def get_assignment_rubric(assignment_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The rubric attached to an assignment: {criteria: [...]}; empty when there
    is none."""
    try:
        client = get_instance(instance)
        cmid = None
        data = client.call("mod_assign_get_assignments", courseids=list(course_names(client)))
        for course in data.get("courses", []):
            for a in course.get("assignments", []):
                if a.get("id") == int(assignment_id):
                    cmid = a.get("cmid")
        if cmid is None:
            return {"status": "error", "reason": f"assignment {assignment_id} not found"}
        defs = client.call("core_grading_get_definitions", cmids=[cmid], areaname="submissions")
        criteria: list[dict[str, Any]] = []
        for area in defs.get("areas", []):
            for d in area.get("definitions", []):
                rubric = d.get("rubric") or {}
                for c in rubric.get("rubric_criteria", []):
                    levels = [
                        {"id": lv.get("id"), "name": None, "score": lv.get("score"),
                         "definition": html_to_text(lv.get("definition"))}
                        for lv in c.get("levels", [])
                    ]
                    criteria.append({
                        "id": c.get("id"), "name": html_to_text(c.get("description")), "description": html_to_text(c.get("description")),
                        "max_score": max((lv["score"] for lv in levels if lv["score"] is not None), default=None),
                        "levels": levels,
                    })
        return {"assignment_id": int(assignment_id), "criteria": criteria}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


# ---- grades CSV ----

CSV_COLUMNS = ["course_name", "item_name", "item_type", "grade", "max_grade", "percentage", "feedback_short", "status"]


def export_grades_csv(course_id: Any = None, instance: str = DEFAULT_INSTANCE) -> str:
    """The live gradebook as one CSV string (header + one row per grade item),
    across all enrolled courses when course_id is omitted. Not a snapshot."""
    rows = get_grades(course_id=course_id, instance=instance)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    for r in rows:
        if "error" in r:  # a course whose gradebook could not be read
            writer.writerow([r.get("course"), "", "", "", "", "", "", "error: " + str(r["error"])])
            continue
        grade, maxg = r.get("graderaw"), r.get("out_of")
        pct = r.get("percentageformatted")
        if not pct and isinstance(grade, (int, float)) and isinstance(maxg, (int, float)) and maxg:
            pct = f"{100 * grade / maxg:.1f} %"
        writer.writerow([
            r.get("course"), r.get("itemname"), r.get("itemtype"), grade, maxg, pct,
            (r.get("feedback") or "")[:120], r.get("grade_status") or ("graded" if grade is not None else "no mark"),
        ])
    return out.getvalue()


# ---- forums / notifications / messages / favourites ----

def set_forum_subscription(forum_id: int, subscribe: bool, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Subscribe to (or unsubscribe from) a forum. WRITES to Moodle.

    Moodle's web-service only exposes the per-discussion bell
    (mod_forum_set_subscription_state), not a forum-level toggle, so this
    applies the state to every current discussion in the forum. New threads
    started later are NOT covered. Idempotent. `applied` counts discussions
    changed; `failed` lists ones Moodle refused (e.g. forced-subscription
    forums such as Announcements)."""
    try:
        client = get_instance(instance)
        applied, failed = 0, []
        for d in get_forum_discussions(int(forum_id), instance):
            try:
                set_discussion_subscription(d["id"], int(forum_id), bool(subscribe), instance)
                applied += 1
            except MoodleError as exc:
                failed.append({"discussion_id": d["id"], "reason": str(exc)})
        del client
        return {"forum_id": int(forum_id), "subscribed": bool(subscribe), "applied": applied, "failed": failed}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def mark_discussion_read(discussion_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Mark every post in a discussion as read. Moodle marks posts read when a
    discussion is viewed, so this calls mod_forum_view_forum_discussion.
    Idempotent."""
    try:
        get_instance(instance).call("mod_forum_view_forum_discussion", discussionid=int(discussion_id))
        return {"discussion_id": int(discussion_id), "read": True}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def mark_forum_read(forum_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Mark every post in a forum as read by viewing each of its discussions
    (sequentially). Idempotent."""
    try:
        done = 0
        for d in get_forum_discussions(int(forum_id), instance):
            get_instance(instance).call("mod_forum_view_forum_discussion", discussionid=int(d["id"]))
            done += 1
        return {"forum_id": int(forum_id), "read": True, "discussions": done}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def mark_notification_read(notification_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Mark one notification as read."""
    try:
        get_instance(instance).call(
            "core_message_mark_notification_read", notificationid=int(notification_id), timeread=int(time.time())
        )
        return {"notification_id": int(notification_id), "read": True}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def mark_all_notifications_read(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Mark all of the user's notifications as read. `marked` is how many were
    unread beforehand (counted from the popup list, at most 100)."""
    try:
        client = get_instance(instance)
        before = client.call("message_popup_get_popup_notifications", useridto=client.userid, limit=100)
        unread = sum(1 for n in before.get("notifications", []) if not n.get("read"))
        client.call("core_message_mark_all_notifications_as_read", useridto=client.userid, useridfrom=0)
        return {"marked": unread}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def search_messages(query: str, limit: int = 20, instance: str = DEFAULT_INSTANCE) -> Any:
    """Search the user's direct messages; a list newest first, or a structured
    error dict (e.g. empty query)."""
    if not query or not query.strip():
        return {"status": "error", "reason": "query must not be empty"}
    try:
        client = get_instance(instance)
        data = client.call("core_message_search_messages", userid=client.userid, search=query, limitnum=int(limit))
        found = [
            {"message_id": m.get("id"), "conversation_id": m.get("conversationid"),
             "from_user_id": m.get("userfromid"), "from": m.get("userfromfullname"),
             "text": html_to_text(m.get("smallmessage") or m.get("text")),
             "time_created": fmt_time(m.get("timecreated"))}
            for m in data.get("contacts", data.get("messages", []))
        ]
        found.sort(key=lambda m: (m["time_created"] or {}).get("epoch", 0), reverse=True)
        return found[: int(limit)]
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def set_course_favourite(course_id: int, favourite: bool = True, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Star / un-star a course. Idempotent."""
    try:
        get_instance(instance).call(
            "core_course_set_favourite_courses", courses=[{"id": int(course_id), "favourite": 1 if favourite else 0}]
        )
        return {"course_id": int(course_id), "favourited": bool(favourite)}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


# ---- aggregates ----

def get_completion_overview(instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """One row per tracked activity across all enrolled courses, most recently
    completed first (uncompleted last). Sequential, one call per course."""
    client = get_instance(instance)
    rows: list[dict[str, Any]] = []
    for course in enrolled_courses(instance):
        cid = course["id"]
        data = client.call("core_completion_get_activities_completion_status", courseid=cid, userid=client.userid)
        titles = module_titles(cid, instance)
        for a in data.get("statuses", []):
            rows.append({
                "course_id": cid, "course_shortname": course.get("shortname"), "cmid": a.get("cmid"),
                "module_name": titles.get(a.get("cmid")) or a.get("modname"),
                "state": a.get("state"), "time_completed": a.get("timecompleted") or None,
            })
    rows.sort(key=lambda r: r["time_completed"] or 0, reverse=True)
    return rows


def get_all_announcements(max_per_course: int = 5, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Announcements from every enrolled course, newest first, at most
    `max_per_course` from each."""
    out: list[dict[str, Any]] = []
    for course in enrolled_courses(instance):
        items = get_announcements(course["id"], instance)
        items.sort(key=lambda a: (a.get("timemodified") or {}).get("epoch", 0), reverse=True)
        for a in items[: int(max_per_course)]:
            out.append({**a, "course_id": course["id"], "course_shortname": course.get("shortname")})
    out.sort(key=lambda a: (a.get("timemodified") or {}).get("epoch", 0), reverse=True)
    return out


# ---------------------------------------------------------------------------
# MEDIUM-priority tools (served by extended_server.py), added 2026-09-22
# ---------------------------------------------------------------------------

from collections import Counter


def _own_post_or_error(client: Any, post_id: int) -> Optional[dict[str, Any]]:
    """None if the post is the user's own, else a structured error."""
    post = client.call("mod_forum_get_discussion_post", postid=int(post_id)).get("post") or {}
    author = (post.get("author") or {}).get("id", post.get("userid"))
    if author != client.userid:
        return {"status": "error", "reason": "not your post"}
    return None


def update_forum_post(post_id: int, subject: str, message: str, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Edit one of the user's own forum posts. WRITES to Moodle."""
    try:
        if not subject.strip() or not message.strip():
            raise ValueError("subject and message must not be empty")
        client = get_instance(instance)
        refused = _own_post_or_error(client, post_id)
        if refused:
            return refused
        result = client.call("mod_forum_update_discussion_post", postid=int(post_id), subject=subject,
                             message=message, messageformat=1)
        return {"status": "updated", "post_id": int(post_id), "warnings": (result or {}).get("warnings", [])}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def delete_forum_post(post_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Delete one of the user's own forum posts. WRITES; cannot be undone."""
    try:
        client = get_instance(instance)
        refused = _own_post_or_error(client, post_id)
        if refused:
            return refused
        result = client.call("mod_forum_delete_post", postid=int(post_id))
        if isinstance(result, dict) and result.get("status") is False:
            return {"status": "error", "reason": "Moodle refused to delete the post", "warnings": result.get("warnings", [])}
        return {"status": "deleted", "post_id": int(post_id)}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def add_forum_discussion(forum_id: int, subject: str, message: str, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Start a new discussion in a forum where the user has permission. WRITES to Moodle.

    messageformat=1 (HTML) is passed through — Moodle handles its own allowlist
    sanitization; we do not strip HTML here. Empty subject or message is refused
    locally before the round-trip so the user gets immediate feedback.
    """
    try:
        subject = (subject or "").strip()
        message = (message or "").strip()
        if not subject:
            raise ValueError("subject must not be empty")
        if not message:
            raise ValueError("message must not be empty")
        result = get_instance(instance).call(
            "mod_forum_add_discussion",
            forumid=int(forum_id),
            subject=subject,
            message=message,
            messageformat=1,
            options=None,
        )
        # Moodle returns a {discussionid, warnings} object; an empty/None
        # result means the WS rejected the request (e.g. permission denied).
        if not result:
            return {"status": "error", "reason": "Moodle refused to create the discussion (permission denied?)"}
        return {"status": "created", "discussion_id": result.get("discussionid"), "warnings": result.get("warnings", [])}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def add_forum_post(discussion_id: int, message: str, parent_post_id: int = 0, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Reply to an existing discussion (or reply to a specific post). WRITES to Moodle.

    parent_post_id == 0 (default) means top-level reply to the discussion;
    pass a specific post id to nest the reply under it.

    `mod_forum_add_discussion_post` is the ONLY reply function in Moodle
    4.5. The old `mod_forum_add_post` is not registered at all — calling
    it answers `[invalidrecord] Can't find data record in database table
    external_functions.`, so this route could never have worked.

    The function takes a POST id, not a discussion id: the post being
    replied to. A top-level reply therefore needs the discussion's FIRST
    post, which is the one with no `parentid`. Sending the extra
    `discussionid` key is also rejected — an unknown key and a missing
    required one both answer `[invalidparameter]`.

    Live-verified 2026-10-20 on school and college.
    """
    try:
        message = (message or "").strip()
        if not message:
            raise ValueError("message must not be empty")
        client = get_instance(instance)
        postid = int(parent_post_id or 0)
        if postid <= 0:
            # No parent given: reply to the thread's first post.
            posts = client.call("mod_forum_get_discussion_posts", discussionid=int(discussion_id))
            roots = [
                p for p in (posts or {}).get("posts", [])
                if isinstance(p, dict) and p.get("id") and not p.get("parentid")
            ]
            if not roots:
                return {
                    "status": "error",
                    "reason": f"Discussion {discussion_id} has no first post to reply to.",
                }
            postid = int(roots[0]["id"])
        result = client.call(
            "mod_forum_add_discussion_post",
            postid=postid,
            subject="",
            message=message,
            messageformat=1,
            options=None,
        )
        if not result:
            return {"status": "error", "reason": "Moodle refused to add the post (permission denied?)"}
        return {"status": "created", "post_id": result.get("postid"), "warnings": result.get("warnings", [])}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def get_scorm_status(sco_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Tracking data for a SCORM SCO: {status, score, completion_status,
    total_time, attempts}; an empty dict when Moodle has no tracks."""
    try:
        client = get_instance(instance)
        data = client.call("mod_scorm_get_scorm_sco_tracks", scoid=int(sco_id), userid=client.userid, attempt=0)
        tracks = {t.get("element"): t.get("value") for t in (data or {}).get("data", {}).get("tracks", [])}
        if not tracks:
            return {}
        return {
            "status": tracks.get("cmi.core.lesson_status") or tracks.get("cmi.completion_status"),
            "score": tracks.get("cmi.core.score.raw") or tracks.get("cmi.score.raw"),
            "completion_status": tracks.get("cmi.completion_status") or tracks.get("cmi.core.lesson_status"),
            "total_time": tracks.get("cmi.core.total_time") or tracks.get("cmi.total_time"),
            "attempts": (data.get("data") or {}).get("attempt"),
        }
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def get_user_badges(instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Badges the user has earned; empty when none."""
    client = get_instance(instance)
    data = client.call("core_badges_get_user_badges", userid=client.userid)
    shortnames = {c["id"]: c.get("shortname") for c in enrolled_courses(instance)}
    return [
        {"id": b.get("id"), "name": b.get("name"), "description": html_to_text(b.get("description")),
         "image_url": b.get("badgeurl"), "date_issued": fmt_time(b.get("dateissued")),
         "course_shortname": shortnames.get(b.get("courseid"))}
        for b in (data or {}).get("badges", [])
    ]


def request_data_export(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Ask the institution for an export of the user's own data (a GDPR-style
    data request). Returns Moodle's raw response so it is visible what the
    institution supports; many sites refuse this for students."""
    try:
        client = get_instance(instance)
        raw = client.call("tool_dataprivacy_create_data_request", type=2, comments="", userid=client.userid)
        return {"status": "requested", "response": raw}
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


def get_my_groups(instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """The groups the user belongs to, across all courses; empty when none."""
    client = get_instance(instance)
    data = client.call("core_group_get_course_user_groups", userid=client.userid)
    shortnames = {c["id"]: c.get("shortname") for c in enrolled_courses(instance)}
    return [{"id": g.get("id"), "name": g.get("name"), "course_id": g.get("courseid"),
             "course_shortname": shortnames.get(g.get("courseid"))} for g in (data or {}).get("groups", [])]


def get_group_members(group_id: int, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Members of a group (from get_my_groups): user_id and fullname."""
    client = get_instance(instance)
    groups = client.call("core_group_get_group_members", groupids=[int(group_id)])
    ids = [u for g in groups for u in g.get("userids", [])]
    if not ids:
        return []
    users = client.call("core_user_get_users_by_field", field="id", values=ids)
    return [{"user_id": u.get("id"), "fullname": u.get("fullname")} for u in users]


def save_assignment_draft(
    assignment_id: int, text: str = "", files: Optional[list[str]] = None, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Save a draft for the user's own assignment without handing it in. `files`
    are local paths; at most one. WRITES to Moodle."""
    try:
        files = files or []
        if not text.strip() and not files:
            raise ValueError("give some text or a file")
        if len(files) > 1:
            raise ValueError("only one file at a time is supported")
        return _save_submission(get_instance(instance), int(assignment_id), text=text if text.strip() else None,
                                file=_read_upload(files[0]) if files else None)
    except Exception as exc:  # noqa: BLE001
        return _error(exc)


_EXPORT_TOKENS: dict[tuple[str, Any], str] = {}


def get_calendar_ics_url(course_id: Any = None, instance: str = DEFAULT_INSTANCE) -> str:
    """A calendar-subscription (.ics) URL for the user's Moodle calendar, to
    paste into a calendar app. It is a secret: anyone with it can read the
    calendar. The token is cached per (instance, user). `course_id` is
    accepted for symmetry but Moodle's export URL is per user, so it is
    ignored; use get_calendar_events to filter by course."""
    client = get_instance(instance)
    key = (instance, client.userid)
    if key not in _EXPORT_TOKENS:
        _EXPORT_TOKENS[key] = client.call("core_calendar_get_calendar_export_token").get("token")
    return (f"{client.base_url}/calendar/export_execute.php?userid={client.userid}"
            f"&authtoken={_EXPORT_TOKENS[key]}&preset_what=all&preset_time=recentupcoming")


def _outstanding_epoch(item: dict[str, Any]) -> int:
    return (item.get("due") or {}).get("epoch", 0)


def get_study_load(days: int = 14, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """How busy the next stretch is. overdue / dueNext7Days / dueNext14Days come
    from get_todo; ungradedByCourse counts gradebook items with no mark yet
    (no quiz look-ups). loadScore is 0-1: 0.5 * min(overdue, 3) / 3 +
    0.5 * min(due in 7 days, 5) / 5, so 1.0 means 3+ overdue and 5+ due this
    week. (Moodle has no 'recently added activity' feed, so that list from the
    brief is not provided.)"""
    todo = get_todo(days_ahead=max(int(days), 14), instance=instance)
    now = int(time.time())
    items = todo["outstanding"]
    overdue = [i for i in items if i.get("overdue")]
    upcoming = [i for i in items if not i.get("overdue") and not i.get("closed")]
    next7 = [i for i in upcoming if _outstanding_epoch(i) <= now + 7 * 86400]
    next14 = [i for i in upcoming if _outstanding_epoch(i) <= now + 14 * 86400]
    ungraded: Counter[str] = Counter()
    for r in get_grades(check_quizzes=False, instance=instance):
        if "error" not in r and r.get("graderaw") is None and r.get("itemtype") not in ("course", "category"):
            ungraded[r.get("course") or "?"] += 1
    score = 0.5 * min(len(overdue), 3) / 3 + 0.5 * min(len(next7), 5) / 5
    return {
        "overdue": overdue, "dueNext7Days": next7, "dueNext14Days": next14,
        "ungradedByCourse": [{"course": c, "items": n} for c, n in ungraded.most_common()],
        "loadScore": round(score, 3),
    }


def get_recent_changes(since_days: int = 7, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """What is new in the last `since_days`: announcements (by their modified
    time) and grading / assignment notifications (by notification time),
    newest first. Moodle does not expose creation times for assignments or
    calendar entries, so those come only via notifications."""
    cutoff = int(time.time()) - int(since_days) * 86400
    announcements = [a for a in get_all_announcements(50, instance) if (a.get("timemodified") or {}).get("epoch", 0) >= cutoff]
    notes = [n for n in get_notifications(limit=100, instance=instance) if (n.get("timecreated") or {}).get("epoch", 0) >= cutoff]
    notes.sort(key=lambda n: n["timecreated"]["epoch"], reverse=True)
    def has(n: dict[str, Any], *words: str) -> bool:
        blob = f"{n.get('subject')} {n.get('component')}".lower()
        return any(w in blob for w in words)
    return {
        "since": fmt_time(cutoff),
        "newAnnouncements": announcements,
        "newGrades": [n for n in notes if has(n, "graded", "grade", "feedback")],
        "newAssignments": [n for n in notes if has(n, "new assignment", "assignment") and not has(n, "graded")],
        "calendarChanges": [],
    }


_SKIP_TYPES = ("course", "category")


def predict_course_mark(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Your own arithmetic, NOT an official result. Points are weighted by each
    item's 'out of' (the gradebook API does not expose category weights):
    currentMark = points earned / points available across ALL items x 100;
    expectedMark assumes the remaining items go as well as the graded ones did.
    None when nothing is graded yet."""
    rows = [r for r in get_grades(course_id=course_id, check_quizzes=False, instance=instance)
            if "error" not in r and r.get("itemtype") not in _SKIP_TYPES and isinstance(r.get("out_of"), (int, float)) and r["out_of"] > 0]
    total = sum(r["out_of"] for r in rows)
    graded = [r for r in rows if isinstance(r.get("graderaw"), (int, float))]
    remaining = [r for r in rows if r not in graded]
    earned = sum(r["graderaw"] for r in graded)
    graded_out = sum(r["out_of"] for r in graded)
    current = round(100 * earned / total, 1) if total and graded else None
    expected = round(100 * (earned + (earned / graded_out) * sum(r["out_of"] for r in remaining)) / total, 1) if graded_out else None
    return {
        "courseShortName": (rows[0].get("course") if rows else None),
        "currentMark": current, "maxPossible": 100,
        "expectedMark": expected,
        "remainingItems": [{"name": r.get("itemname"), "weight": round(r["out_of"] / total, 3), "status": "not graded"} for r in remaining],
        "disclaimer": "This is your own arithmetic from the gradebook, not an official result; category weights and dropped marks are not included.",
    }


_STOP = set("the a an and or but of to in on for with is are was were be been it this that as at by from your you i my have has had not no can will would should very more".split())


def summarize_feedback(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Feedback across a course's assignments and gradebook: how many comments,
    the 5 most common words (stop-words removed; a plain word count, not
    sentiment), and graded items scoring under 50% that carry feedback."""
    texts: list[str] = []
    for a in list_assignments(course_id, instance):
        st = get_submission_status(a["id"], instance)
        if st.get("feedback_text"):
            texts.append(st["feedback_text"])
    flagged = []
    course = None
    for r in get_grades(course_id=course_id, check_quizzes=False, instance=instance):
        if "error" in r:
            continue
        course = course or r.get("course")
        fb = (r.get("feedback") or "").strip()
        if fb:
            texts.append(fb)
            g, m = r.get("graderaw"), r.get("out_of")
            if isinstance(g, (int, float)) and isinstance(m, (int, float)) and m and g / m < 0.5:
                flagged.append({"item": r.get("itemname"), "score": g, "feedback": fb})
    words = Counter(w for t in texts for w in re.findall(r"[a-z']{3,}", t.lower()) if w not in _STOP)
    return {"courseShortName": course, "commentCount": len(texts),
            "commonPhrases": [{"phrase": w, "count": n} for w, n in words.most_common(5)], "flaggedGrades": flagged}


# ---------------------------------------------------------------------------
# LOW-priority, READ-ONLY per-activity readers (served by niche_server.py)
#
# Never raise: a Moodle refusal (e.g. a teacher-only activity) comes back as
# {"status": "error", "reason": ...}. Nothing here writes to Moodle.
# ---------------------------------------------------------------------------

import functools


def _niche(fn):
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            return _error(exc)
    return wrapper


def _find_by_id(client: Any, instance: str, function: str, key: str, activity_id: int) -> Optional[dict[str, Any]]:
    """Look an activity instance up across all enrolled courses via a
    mod_*_get_*_by_courses call."""
    data = client.call(function, courseids=[c["id"] for c in enrolled_courses(instance)])
    for item in data.get(key, []) if isinstance(data, dict) else data:
        if item.get("id") == int(activity_id):
            return item
    return None


@_niche
def get_lesson_status(lesson_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    client = get_instance(instance)
    lesson = _find_by_id(client, instance, "mod_lesson_get_lessons_by_courses", "lessons", lesson_id)
    if lesson is None:
        return {"status": "error", "reason": f"lesson {lesson_id} not found"}
    pages = client.call("mod_lesson_get_pages", lessonid=int(lesson_id)).get("pages", [])
    return {
        "name": lesson.get("name"), "intro": html_to_text(lesson.get("intro")),
        "pages": [{"id": p["page"].get("id"), "title": p["page"].get("title"), "type": p["page"].get("typestring")} for p in pages],
        "completed_pages": None, "last_attempt": None,
        "note": "Per-page completion is not exposed to the read-only view.",
    }


@_niche
def get_workshop_status(workshop_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    client = get_instance(instance)
    ws = _find_by_id(client, instance, "mod_workshop_get_workshops_by_courses", "workshops", workshop_id)
    if ws is None:
        return {"status": "error", "reason": f"workshop {workshop_id} not found"}
    subs = client.call("mod_workshop_get_submissions", workshopid=int(workshop_id), userid=client.userid).get("submissions", [])
    assessed = client.call("mod_workshop_get_reviewer_assessments", workshopid=int(workshop_id), userid=client.userid).get("assessments", [])
    phases = {10: "setup", 20: "submission", 30: "assessment", 40: "grading evaluation", 50: "closed"}
    return {"name": ws.get("name"), "phase": phases.get(ws.get("phase"), ws.get("phase")),
            "your_submission": subs[0] if subs else None, "your_assessments": assessed}


@_niche
def get_database_entries(database_id: int, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    data = get_instance(instance).call("mod_data_get_entries", databaseid=int(database_id))
    return [{"id": e.get("id"), "fields": {str(c.get("fieldid")): c.get("content") for c in e.get("contents", [])}}
            for e in data.get("entries", [])]


@_niche
def get_glossary_entries(glossary_id: int, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    data = get_instance(instance).call("mod_glossary_get_entries_by_letter", id=int(glossary_id), letter="ALL", **{"from": 0}, limit=50)
    return [{"id": e.get("id"), "concept": e.get("concept"), "definition": html_to_text(e.get("definition")),
             "author": e.get("userfullname")} for e in data.get("entries", [])]


@_niche
def get_choice_results(choice_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    client = get_instance(instance)
    choice = _find_by_id(client, instance, "mod_choice_get_choices_by_courses", "choices", choice_id) or {}
    data = client.call("mod_choice_get_choice_results", choiceid=int(choice_id))
    options, mine = [], None
    for o in data.get("options", []):
        options.append({"id": o.get("id"), "text": o.get("text"), "count": o.get("numberofuser", 0)})
        if any(u.get("userid") == client.userid for u in o.get("userresponses", [])):
            mine = o.get("text")
    return {"name": choice.get("name"), "question": html_to_text(choice.get("intro")), "options": options,
            "your_vote": mine, "total_responses": sum(o["count"] for o in options)}


@_niche
def get_my_survey_responses(survey_id: int, instance: str = DEFAULT_INSTANCE) -> Any:
    client = get_instance(instance)
    questions = client.call("mod_survey_get_questions", surveyid=int(survey_id)).get("questions", [])
    return {"status": "error", "reason": "Moodle's web service does not return a student's own survey answers",
            "questions": [q.get("text") for q in questions]}


@_niche
def get_wiki_pages(wiki_id: int, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    client = get_instance(instance)
    pages = client.call("mod_wiki_get_subwiki_pages", wikiid=int(wiki_id)).get("pages", [])
    out = []
    for p in pages:
        content = client.call("mod_wiki_get_page_contents", pageid=p["id"]).get("page", {})
        out.append({"id": p["id"], "title": p.get("title"), "html_content": content.get("cachedcontent"),
                    "last_modified": fmt_time(p.get("timemodified"))})
    return out


@_niche
def get_my_attendance(attendance_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    client = get_instance(instance)
    try:
        sessions = client.call("mod_attendance_get_sessions", attendanceid=int(attendance_id))
    except MoodleError as exc:
        if exc.errorcode in ("invalidrecord", "accessexception", "invalidparameter") or "function" in str(exc).lower():
            return {"error": "no attendance access"}
        raise
    rows = [{"date": fmt_time(s.get("sessdate")), "status": s.get("status") or s.get("statusdescription"),
             "taken_by": s.get("takenby")} for s in sessions or []]
    summary = {k: sum(1 for r in rows if (r["status"] or "").lower() == k) for k in ("present", "absent", "late", "excused")}
    return {"sessions": rows, "summary": summary}


@_niche
def get_book_chapters(book_id: int, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    client = get_instance(instance)
    for course in enrolled_courses(instance):
        for section in course_sections(course["id"], instance):
            for m in section.get("modules", []):
                if m.get("modname") == "book" and m.get("instance") == int(book_id):
                    return _book_chapters(client, m)
    return []


def _book_chapters(client: Any, module: dict[str, Any]) -> list[dict[str, Any]]:
    import json as _json
    contents = module.get("contents") or []
    structure = []
    for c in contents:
        if c.get("filename") == "structure":
            structure = _json.loads(c.get("content") or "[]")
    html = {c.get("filepath", "").strip("/"): c for c in contents if c.get("filename") == "index.html"}
    chapters = []
    for ch in structure:
        entry = html.get(str(ch.get("href", "")).split("/")[0])
        body = client.download_file(entry["fileurl"]).decode("utf-8", "replace") if entry else None
        chapters.append({"id": ch.get("href"), "title": ch.get("title"), "content_html": body, "hidden": bool(ch.get("hidden"))})
    return chapters


@_niche
def get_my_feedback_responses(feedback_id: int, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    data = get_instance(instance).call("mod_feedback_get_finished_responses", feedbackid=int(feedback_id))
    return [{"question": a.get("name"), "your_response": a.get("printval")}
            for r in data.get("responses", []) for a in r.get("answers")]


# --- Moodle token expiry probe ----------------------------------------------
#
# Named `probe_moodle_token` (snake_case), not the originating spec's
# `probeMoodleToken` — this file has no camelCase anywhere else, and matching
# the surrounding code matters more than matching a spec written without
# looking at it. Returns a plain JSON-able dict, not a dataclass, per this
# module's own stated convention ("Returns JSON-able dicts") — a
# `TokenProbeResult` dataclass would be the one non-dict return type in the
# whole file.
#
# One correction to the spec's own assumption: Moodle's REST endpoint
# (webservice/rest/server.php) does not return HTTP 401 for a bad/expired
# token — `moodle_client.py`'s `call()` always does `resp.raise_for_status()`
# then separately checks the JSON body for an `exception` key (see
# TOKEN_EXPIRY_ERRORCODES). A genuinely bad token still gets HTTP 200 with an
# error body. So `httpStatus` here reflects the real HTTP status Moodle sent
# (normally 200, even on an expired token) or `None` if the request never
# got a response at all (DNS/connection failure) — it is not a reliable
# signal for "expired" the way the spec implied; `status` is.

TOKEN_PROBE_INTERVAL_SECONDS = 60


def _token_state_path() -> Path:
    raw = os.environ.get("MOODLE_TOKEN_STATE_PATH")
    return Path(raw).expanduser() if raw else Path.home() / ".config" / "lectern" / "moodle-token-state.json"


def _load_token_state() -> dict[str, dict[str, Any]]:
    """{instance_name: probe_result}, or {} if the file is missing/unreadable.
    Corrupt-but-present is treated the same as missing — a probe will
    naturally overwrite it — rather than raising and blocking startup."""
    try:
        return json.loads(_token_state_path().read_text())
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def _save_token_state(state: dict[str, dict[str, Any]]) -> None:
    path = _token_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2))
    os.chmod(path, 0o600)


def _do_probe_moodle_token(instance: str) -> dict[str, Any]:
    """The actual network call, uncached, unpersisted. Called by
    `probe_moodle_token` — never call this directly from a route or a tool,
    it does not rate-limit itself.

    Uses `client.call()` (the same public method every other function in
    this file uses) rather than reaching into `MoodleClient`'s internals for
    a raw status code: as the module comment above explains, Moodle sends
    HTTP 200 even for an expired token, so a raw status code wouldn't add a
    real signal here anyway. `httpStatus` is therefore just "200 if Moodle
    answered at all, None if the request never got a response" — accurate,
    not a layering violation, and exactly as informative as the real
    Moodle behavior allows."""
    now = datetime.now(timezone.utc).isoformat()
    try:
        client = get_instance(instance)
    except ValueError as exc:
        return {"status": "missing", "lastCheckedAt": now, "details": str(exc), "httpStatus": None}

    try:
        info = client.call("core_webservice_get_site_info")
    except MoodleError as exc:
        status = "expired" if exc.errorcode in TOKEN_EXPIRY_ERRORCODES else "unknown"
        # Only the errorcode (a short token like "invalidtoken") goes into
        # `details`, never exc.message — defense in depth against that
        # message ever containing something we don't want surfaced.
        return {"status": status, "lastCheckedAt": now, "details": f"GET site_info returned 200 {exc.errorcode}", "httpStatus": 200}
    except Exception as exc:
        return {"status": "unknown", "lastCheckedAt": now, "details": f"{type(exc).__name__} reaching Moodle.", "httpStatus": None}

    if not isinstance(info, dict) or "sitename" not in info:
        return {"status": "unknown", "lastCheckedAt": now, "details": "Unexpected site_info response shape.", "httpStatus": 200}

    return {"status": "ok", "lastCheckedAt": now, "details": "GET site_info returned 200", "httpStatus": 200}


def probe_moodle_token(instance: str = DEFAULT_INSTANCE, *, force: bool = False) -> dict[str, Any]:
    """Probes `instance`'s token, at most once every
    TOKEN_PROBE_INTERVAL_SECONDS unless `force=True`. Reads/writes the
    persisted state file (`_token_state_path()`) so the result survives a
    process restart and is shared across processes (the web app, the
    background prober, any future script) — the in-memory nature of a plain
    `ttl_cache` wouldn't give either property, which is why this doesn't
    just use `util.ttl_cache` despite the same 60s-window shape."""
    state = _load_token_state()
    revision = connection_revision(instance)
    cached = state.get(instance)
    if not force and cached and cached.get("connectionRevision") == revision:
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(cached["lastCheckedAt"])).total_seconds()
        except (KeyError, ValueError):
            age = TOKEN_PROBE_INTERVAL_SECONDS  # corrupt entry -> treat as stale, reprobe
        if age < TOKEN_PROBE_INTERVAL_SECONDS:
            return cached

    result = _do_probe_moodle_token(instance)
    if revision is not None:
        result["connectionRevision"] = revision
    state[instance] = result
    _save_token_state(state)
    return result


# ---------------------------------------------------------------------------
# Dashboard surfaces added 2026-10-20
#
# Three read-only views the web dashboard needs that nothing else provides:
# a per-assignment status line (due date + submission + mark), the CONTENT
# of a single activity, and the course/category navigation tree.
#
# Verified live against school + college (Moodle 4.5.8) on 2026-10-20.
# The facts that shape this code, so nobody has to re-derive them:
#
# - `mod_*_view_*` are EVENT TRIGGERS, not content getters. They answer
#   {"status": true, "warnings": []} and nothing else, so an activity's
#   content has to come from the matching `mod_*_get_*_by_courses` call.
# - Moodle 4.5 renamed the mod_assign parameter from `assignmentid` to
#   `assignid`: `mod_assign_view_assign(assignmentid=...)` fails validation.
# - `mod_assign_get_submissions` and `mod_assign_get_grades` reject EVERY
#   parameter shape on this site (including the documented ones), so the
#   submission and mark state comes from `mod_assign_get_submission_status`
#   instead — the only student-reachable assign call that carries the mark.
# - The gradebook's `assign` columns are EMPTY here: `graderaw` is null
#   even for assignments Moodle has already graded. So the gradebook is
#   NOT a fallback for an assignment mark, and is not consulted here.
# - `core_course_get_categories` spells the parent field `parent`, and
#   exposes neither `coursenumber` nor `visible`.
# - `core_course_get_enrolled_courses_by_timeline_classification` only
#   returns courses that are NOT hidden (`hidden: false`); on this account
#   that is 5 of the 10 enrolled courses. It is a timeline view, not the
#   enrolled list.
# ---------------------------------------------------------------------------


def _assignment_submission_state(client: Any, assignid: Any) -> dict[str, Any]:
    """One assignment's own submission state and mark, as Moodle reports it.

    `mod_assign_get_submission_status` is the only assign call a student can
    use that carries the MARK: `feedback.grade.grade` is a numeric string
    ("82.00000"), while `feedback.gradefordisplay` is the lecturer's own
    label for it ("Not satisfactory", "75%").
    """
    data = client.call("mod_assign_get_submission_status", assignid=int(assignid))
    last = data.get("lastattempt") or {}
    submission = last.get("submission") or {}
    feedback = data.get("feedback") or {}

    texts: list[str] = []
    for plugin in feedback.get("plugins") or []:
        if plugin.get("type") != "comments":
            continue
        for field in plugin.get("editorfields") or []:
            if field.get("text"):
                texts.append(html_to_text(field.get("text")))

    raw_grade = (feedback.get("grade") or {}).get("grade")
    try:
        grade = float(raw_grade) if raw_grade not in (None, "") else None
    except (TypeError, ValueError):
        grade = None

    status = submission.get("status") or "new"
    return {
        "status": status,
        # Moodle reports the status ("new"/"draft"/"submitted"/"uploaded");
        # some builds also carry an explicit `submitted` flag. Either one
        # says the work was handed in.
        "submitted": status in ("submitted", "uploaded") or submission.get("submitted") is True,
        # `timemodified` is when the submission was last touched, which for a
        # submitted assignment is the submit time. Moodle creates an empty
        # record with status "new" for everything, so "new" has no timestamp.
        "submitted_at": (
            (submission.get("timemodified") or submission.get("timecreated") or None)
            if status != "new"
            else None
        ),
        # `graded` is Moodle's own verdict. It can be true while the numeric
        # grade is absent (a pass/fail scale the lecturer marked with words),
        # so the two are tracked separately.
        "graded": bool(last.get("graded")) or grade is not None,
        "grade": grade,
        "feedback": "\n\n".join(t for t in texts if t) or None,
        "gradefordisplay": feedback.get("gradefordisplay"),
    }


def _assignment_row(
    client: Any, assignment: dict[str, Any], names: dict[int, str], state: dict[str, Any]
) -> dict[str, Any]:
    """One assignment, flattened into the dashboard's row shape."""
    cmid = assignment.get("cmid")
    instance = assignment.get("id")
    courseid = assignment.get("course")
    due = assignment.get("duedate") or None

    # Moodle's `assign.grade` is the maximum mark, and is negative when the
    # assignment carries no marks at all (-1 "not set", -5 "pass/fail",
    # 0 "no marks"). Verified against the gradebook's `grademax`: 20 there,
    # 20 here; null there, 0/-5 here. Some builds spell it `maxgrade`.
    raw_max = assignment.get("maxgrade")
    if raw_max in (None, ""):
        raw_max = assignment.get("grade")
    try:
        maxgrade = float(raw_max) if raw_max not in (None, "") and float(raw_max) > 0 else None
    except (TypeError, ValueError):
        maxgrade = None

    if state["graded"]:
        row_state = "graded"
    elif state["submitted"]:
        row_state = "submitted"
    elif state["status"] == "draft":
        row_state = "draft"
    else:
        row_state = "not_submitted"

    return {
        "cmid": int(cmid) if cmid is not None else None,
        "instance": int(instance) if instance is not None else None,
        "name": html_to_text(assignment.get("name")),
        "course": names.get(courseid),
        "courseid": courseid,
        "due": int(due) if due else None,
        "submitted": bool(state["submitted"]),
        "submitted_at": state["submitted_at"],
        "grade": state["grade"],
        "maxgrade": maxgrade,
        "feedback": state["feedback"],
        "state": row_state,
        "url": f"{client.base_url}/mod/assign/view.php?id={cmid}" if cmid is not None else None,
    }


def list_assignments_detailed(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Every assignment in every enrolled course with the due date, the
    user's own submission state and the mark — one flat list, sorted by due
    date (undated last).

    `list_assignments` gives the due date and the brief; this gives the
    STATE: has it been handed in, is it graded, what did it score, is there
    feedback. One entry per assignment:

        {cmid, instance, name, course, courseid, due, submitted,
         submitted_at, grade, maxgrade, feedback, state, url}

    - `cmid` is the course-module id (the `id` in get_course_contents);
      `instance` is the assignment's own id.
    - `due` is epoch seconds (null when Moodle has no due date).
    - `state` is "graded" (Moodle has marked it), "submitted" (handed in,
      not marked yet), "draft" (saved but not handed in) or "not_submitted".
    - `grade` is the numeric mark, `maxgrade` the maximum it is marked out
      of. Both are null when Moodle does not say — a pass/fail assignment
      carries a mark but no maximum.

    A course or assignment Moodle refuses is SKIPPED, never fatal: one
    inaccessible assignment must not empty the list.
    """
    try:
        client = get_instance(instance)
        names = course_names(client)
        data = client.call("mod_assign_get_assignments", courseids=list(names))
        assignments: list[dict[str, Any]] = []
        for course in data.get("courses", []):
            for assignment in course.get("assignments", []):
                assignments.append(assignment)

        # One submission call per assignment, in parallel: 12 assignments
        # took 2.2s serially vs 0.4s at 8 workers.
        states = parallel_map(
            lambda a: _assignment_submission_state(client, a.get("id")), assignments
        )

        rows: list[dict[str, Any]] = []
        for assignment, state in zip(assignments, states):
            if isinstance(state, Exception):
                logger.warning(
                    "assignment %s: skipping, Moodle refused (%s)", assignment.get("id"), state
                )
                continue
            rows.append(_assignment_row(client, assignment, names, state))
        rows.sort(key=lambda r: (r["due"] is None, r["due"] or 0, (r["name"] or "").lower()))
        return {"assignments": rows}
    except Exception as exc:  # noqa: BLE001 - tools report, never raise
        return _error(exc)


# modname -> (wsfunction, collection key). A collection key of None means the
# call answers a bare list; "assignments" means the records are nested two
# levels deep under {"courses": [{"assignments": [...]}]}.
_ACTIVITY_CONTENT_SOURCES: dict[str, tuple[str, str | None]] = {
    "page": ("mod_page_get_pages_by_courses", "pages"),
    "url": ("mod_url_get_urls_by_courses", "urls"),
    "book": ("mod_book_get_books_by_courses", "books"),
    "resource": ("mod_resource_get_resources_by_courses", "resources"),
    "label": ("mod_label_get_labels_by_courses", "labels"),
    "forum": ("mod_forum_get_forums_by_courses", None),
    "wiki": ("mod_wiki_get_wikis_by_courses", "wikis"),
    "data": ("mod_data_get_databases_by_courses", "databases"),
    "lesson": ("mod_lesson_get_lessons_by_courses", "lessons"),
    "assign": ("mod_assign_get_assignments", "assignments"),
    "choice": ("mod_choice_get_choices_by_courses", "choices"),
    "scorm": ("mod_scorm_get_scorms_by_courses", "scorms"),
    "workshop": ("mod_workshop_get_workshops_by_courses", "workshops"),
    "h5pactivity": ("mod_h5pactivity_get_h5pactivities_by_courses", "h5pactivities"),
    "journal": ("mod_journal_get_entry", None),
}

# The field on the activity record that holds the activity's own HTML, most
# specific first. Verified: pages carry `content`, everything else carries
# `intro` (wiki/data/h5p call theirs `description`).
_ACTIVITY_HTML_FIELDS: dict[str, tuple[str, ...]] = {
    "page": ("content", "intro"),
    "url": ("intro", "description"),
    "book": ("intro", "description"),
    "resource": ("intro", "description"),
    "label": ("intro", "description"),
    "forum": ("intro", "description"),
    "wiki": ("summary", "intro", "description"),
    "data": ("description", "intro"),
    "lesson": ("intro", "description"),
    "assign": ("intro", "description"),
    "choice": ("intro", "description"),
    "scorm": ("intro", "description"),
    "workshop": ("intro", "description"),
    "h5pactivity": ("description", "intro"),
    "journal": ("text", "entry", "content"),
}


def _activity_entries(payload: Any, collection: str | None) -> list[dict[str, Any]]:
    """Pull the activity records out of a Moodle WS response.

    The shapes are not uniform: most `mod_*_get_*_by_courses` calls answer
    {"<plural>": [...]}, `mod_forum_get_forums_by_courses` answers a bare
    list, and `mod_assign_get_assignments` nests its records under
    {"courses": [{"assignments": [...]}]}.
    """
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []
    if collection == "assignments":
        out: list[dict[str, Any]] = []
        for course in payload.get("courses") or []:
            for assignment in (course or {}).get("assignments") or []:
                out.append(assignment)
        return out
    entries = payload.get(collection) if collection else None
    if isinstance(entries, list):
        return [x for x in entries if isinstance(x, dict)]
    return []


def _course_module(client: Any, cmid: int) -> dict[str, Any]:
    """The course module behind a cmid, as Moodle reports it.

    `core_course_get_course_module` is the authoritative cmid -> activity
    instance mapping. (`core_course_get_contents` carries `instance` too,
    but only for the modules of the course it was asked about.)
    """
    cm = (client.call("core_course_get_course_module", cmid=int(cmid)).get("cm") or {})
    return cm


def resolve_activity_module(client: Any, cmid: int) -> dict[str, Any]:
    """Find the module behind a cmid: its course, its type and its instance.

    `core_course_get_course_module` answers this in one call. When Moodle
    will not resolve the id that way, the enrolled courses' contents are
    scanned instead — the same source the dashboard's own course view is
    built from.

    Raises when the activity cannot be resolved at all: an activity the
    dashboard cannot even identify is an error, not an empty page.
    """
    cm = _course_module(client, cmid)
    if cm.get("modname"):
        return {
            "course": cm.get("course"),
            "modname": cm.get("modname"),
            "instance": cm.get("instance"),
            "name": cm.get("name"),
            "url": None,
            "description": None,
            "module": {},
        }

    first_error: Exception | None = None
    for course_id in course_names(client):
        try:
            sections = course_sections(int(course_id), client.name)
        except Exception as exc:  # noqa: BLE001 - try the next course
            first_error = first_error or exc
            continue
        for section in sections:
            for module in section.get("modules", []):
                if module.get("id") == cmid:
                    return {
                        "course": course_id,
                        "modname": module.get("modname"),
                        "instance": module.get("instance", module.get("modinstance")),
                        "name": module.get("name"),
                        "url": module.get("url"),
                        "description": module.get("description"),
                        "module": module,
                    }
    if first_error is not None:
        raise first_error
    raise ValueError(f"Activity {cmid} not found")


def _raw_course_module(client: Any, course_id: Any, cmid: int) -> dict[str, Any]:
    """The module as it appears in the course contents: its real URL, its
    description and its attached files. Optional detail — a course whose
    contents Moodle refuses still yields an activity."""
    if course_id is None:
        return {}
    try:
        for section in course_sections(int(course_id), client.name):
            for module in section.get("modules", []):
                if module.get("id") == cmid:
                    return module
    except Exception as exc:  # noqa: BLE001 - this is optional detail
        logger.warning("course %s: could not read contents (%s)", course_id, exc)
    return {}


def _module_files(module: dict[str, Any]) -> list[dict[str, Any]]:
    """The files attached to a course module."""
    return [
        {
            "filename": f.get("filename"),
            "fileurl": f.get("fileurl"),
            "mimetype": f.get("mimetype"),
            "filesize": f.get("filesize"),
        }
        for f in module.get("contents") or []
        if f.get("fileurl")
    ]


def _journal_entry(client: Any, cmid: Any) -> dict[str, Any]:
    """The user's own journal entry.

    `mod_journal_get_entry` wants the journal's COURSE MODULE id, not the
    journal's own instance id. Passing the instance id answers
    `[invalidparameter] Invalid parameter value detected`, which reads
    exactly like a missing parameter — the call is fine, the id space is
    wrong.

    The parameter is spelled `journalid` in current Moodle and `id` in older
    builds, so try both rather than losing the activity to a validation
    error.

    Note: `mod/journal` is NOT in Moodle core (it is a third-party plugin,
    `elearningsoftware/moodle-mod_journal`), so its parameter names cannot
    be read off Moodle's own source. The cmid semantics were established
    live on 2026-10-20.
    """
    last: Exception | None = None
    for param in ("journalid", "id"):
        try:
            return client.call("mod_journal_get_entry", **{param: int(cmid)})
        except Exception as exc:  # noqa: BLE001
            last = exc
    raise last or ValueError(f"journal activity {cmid} not found")


def _activity_meta(
    modname: str, entry: dict[str, Any], module: dict[str, Any], client: Any, instance: Any
) -> dict[str, Any]:
    """The modname-specific extras: the fields that make each activity type
    useful and that do not fit in the fixed eight keys."""
    meta: dict[str, Any] = {}
    if modname == "page":
        meta = {"revision": entry.get("revision"), "timemodified": entry.get("timemodified")}
    elif modname == "url":
        meta = {"externalurl": entry.get("externalurl"), "display": entry.get("display")}
    elif modname == "book":
        meta = {"navstyle": entry.get("navstyle"), "numbering": entry.get("numbering")}
    elif modname == "resource":
        meta = {"files": _module_files(module)}
    elif modname == "forum":
        meta = {
            "type": entry.get("type"),
            "numdiscussions": entry.get("numdiscussions"),
            "duedate": entry.get("duedate") or None,
        }
    elif modname == "wiki":
        summary = entry.get("summary")
        meta = {"summary": html_to_text(summary) if summary else None}
    elif modname == "data":
        meta = {"summary": html_to_text(entry.get("summary")) if entry.get("summary") else None}
    elif modname == "lesson":
        meta = {"sections": len(entry.get("sections") or [])}
    elif modname == "assign":
        raw_max = entry.get("maxgrade")
        if raw_max in (None, ""):
            raw_max = entry.get("grade")
        try:
            maxgrade = float(raw_max) if raw_max not in (None, "") and float(raw_max) > 0 else None
        except (TypeError, ValueError):
            maxgrade = None
        meta = {
            "due": entry.get("duedate") or None,
            "cutoff": entry.get("cutoffdate") or None,
            "maxgrade": maxgrade,
            "files": _module_files(module),
        }
    elif modname == "choice":
        meta = {
            "allowmultiple": entry.get("allowmultiple"),
            "timeopen": entry.get("timeopen") or None,
            "timeclose": entry.get("timeclose") or None,
        }
        try:
            options = client.call(
                "mod_choice_get_choice_options", choiceid=int(instance)
            ).get("options") or []
            meta["options"] = [
                {
                    "id": o.get("id"),
                    "text": html_to_text(o.get("text")),
                    "countanswers": o.get("countanswers"),
                }
                for o in options
            ]
        except Exception as exc:  # noqa: BLE001 - options are a bonus
            logger.warning("choice %s: options unavailable (%s)", instance, exc)
            meta["options"] = []
    elif modname == "scorm":
        meta = {
            "launch": entry.get("launch"),
            "packageurl": entry.get("packageurl"),
            "scormtype": entry.get("scormtype"),
        }
    elif modname == "workshop":
        meta = {
            "phase": entry.get("phase"),
            "submissionstart": entry.get("submissionstart") or None,
            "submissionend": entry.get("submissionend") or None,
        }
    elif modname == "h5pactivity":
        meta = {}
    elif modname == "journal":
        text = entry.get("text")
        meta = {
            "text": html_to_text(text) if text else None,
            "modified": entry.get("modified"),
            "timemodified": entry.get("timemodified"),
        }
    return meta


def get_activity_content(cmid: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The CONTENT of one activity, so the dashboard can open Moodle's tabs
    (Pages, Books, URLs, Resources, Labels, Forums, Wikis, Databases,
    Lessons, Assignments, Choices, SCORM, Workshops, H5P, Journals).

    `cmid` is the COURSE-MODULE id — the `id` of a module in
    get_course_contents — not the activity's own id. The activity instance
    is resolved from it.

        {cmid, modname, name, url, instance, content_html, text, meta}

    - `content_html` is MOODLE'S OWN MARKUP. Render it inside a sandboxed
      container (an iframe with srcdoc), not by injecting it into the page.
      `text` is the same content flattened to plain text, and is always
      present when there is any content at all.
    - `meta` holds the modname-specific extras (a choice's options, a
      resource's files, an assignment's due date).

    Only the modnames in `_ACTIVITY_CONTENT_SOURCES` are supported; any
    other activity answers {"status": "error", "reason": "Unsupported
    activity type '<modname>'"}. Content that Moodle refuses is not fatal —
    the activity still comes back, with a note in `meta`.
    """
    try:
        client = get_instance(instance)
        cmid = int(cmid)
        resolved = resolve_activity_module(client, cmid)
        modname = str(resolved.get("modname") or "")
        if modname not in _ACTIVITY_CONTENT_SOURCES:
            return {"status": "error", "reason": f"Unsupported activity type '{modname}'"}

        activity_instance = resolved.get("instance")
        course_id = resolved.get("course")
        module = resolved.get("module") or _raw_course_module(client, course_id, cmid)
        description = resolved.get("description") or module.get("description")

        entry: dict[str, Any] = {}
        notes: list[str] = []
        try:
            function, collection = _ACTIVITY_CONTENT_SOURCES[modname]
            if modname == "journal":
                # The journal plugin wants the COURSE MODULE id, not the
                # journal's own instance id — see _journal_entry.
                entry = _journal_entry(client, cmid)
            else:
                payload = client.call(function, courseids=[int(course_id)])
                for candidate in _activity_entries(payload, collection):
                    if candidate.get("id") == activity_instance:
                        entry = candidate
                        break
                if not entry:
                    notes.append(f"Moodle returned no record for {modname} {activity_instance}")
        except Exception as exc:  # noqa: BLE001 - content is best-effort
            logger.warning("%s %s: content unavailable (%s)", modname, cmid, exc)
            notes.append(f"{exc}")

        content_html: str | None = None
        for field in _ACTIVITY_HTML_FIELDS.get(modname, ()):
            value = entry.get(field)
            if value:
                content_html = value
                break
        if content_html is None and description:
            # A label's text lives in the course contents' description.
            content_html = description

        text = html_to_text(content_html or description) if (content_html or description) else None

        meta = _activity_meta(modname, entry, module, client, activity_instance)
        if notes:
            meta["notes"] = notes

        return {
            "cmid": cmid,
            "modname": modname,
            "name": html_to_text(resolved.get("name") or module.get("name")),
            "url": resolved.get("url") or module.get("url"),
            "instance": activity_instance,
            "content_html": content_html,
            "text": text,
            "meta": meta,
        }
    except Exception as exc:  # noqa: BLE001 - tools report, never raise
        return _error(exc)


def get_course_navigation(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The navigation tree the dashboard needs: every Moodle category, the
    recently-used courses, and the enrolled courses on Moodle's own timeline.

        {categories: [...], recent: [...], timeline: {"all": [...]}}

    - `categories` is every category on the site, flat, each with its
      `parentid` so the caller can rebuild the tree. Moodle calls the
      parent field `parent`, and exposes neither a course number nor a
      visibility flag for a category, so `coursenumber` is "" and `visible`
      is True unless Moodle says otherwise.
    - `recent` is Moodle's own "recently accessed" list.
    - `timeline.all` is the enrolled courses Moodle puts on its timeline.
      That is NOT the enrolled list: Moodle leaves hidden courses off it
      (5 of 10 enrolled courses on this account). Use list_courses for the
      full enrolled list.
    """
    try:
        client = get_instance(instance)

        raw_categories = client.call("core_course_get_categories")
        if isinstance(raw_categories, dict):
            raw_categories = raw_categories.get("categories") or []
        categories = [
            {
                "id": c.get("id"),
                "name": html_to_text(c.get("name")),
                "parentid": c.get("parent", c.get("parentid", 0)),
                "sortorder": c.get("sortorder"),
                "coursenumber": c.get("coursenumber") or "",
                "visible": bool(c.get("visible", True)),
            }
            for c in (raw_categories or [])
        ]

        raw_recent = client.call("core_course_get_recent_courses")
        if isinstance(raw_recent, dict):
            raw_recent = raw_recent.get("courses") or []
        # Moodle's own recently-accessed list can be empty (nothing browsed
        # yet, or the site does not keep one). Fall back to the enrolled
        # courses so the panel still shows something useful.
        if not raw_recent:
            raw_recent = enrolled_courses(instance)
        recent = [
            {
                "id": c.get("id"),
                "fullname": html_to_text(c.get("fullname")),
                "shortname": html_to_text(c.get("shortname")),
                # Moodle exposes the category id as `category` (a STRING).
                # The Courses view groups by category, so normalise it.
                "categoryid": as_int(c.get("category")),
            }
            for c in (raw_recent or [])
        ]

        timeline: list[dict[str, Any]] = []
        offset = 0
        for _ in range(20):  # hard stop; Moodle's nextoffset must advance
            data = client.call(
                "core_course_get_enrolled_courses_by_timeline_classification",
                classification="all",
                offset=offset,
                limit=100,
            )
            courses = data.get("courses") or []
            timeline.extend(
                {
                    "id": c.get("id"),
                    "fullname": html_to_text(c.get("fullname")),
                    "shortname": html_to_text(c.get("shortname")),
                    "categoryid": as_int(c.get("category")),
                }
                for c in courses
            )
            nextoffset = data.get("nextoffset")
            if not courses or nextoffset is None or nextoffset == offset:
                break
            offset = nextoffset

        return {"categories": categories, "recent": recent, "timeline": {"all": timeline}}
    except Exception as exc:  # noqa: BLE001 - tools report, never raise
        return _error(exc)
