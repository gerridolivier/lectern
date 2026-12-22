"""Local web dashboard backend for Lectern.

A small Starlette app: /api/* is a near 1:1 JSON mirror of `moodle_service`, and
the frontend in web/static/ is served from the same origin (so no CORS). Handlers
are plain sync functions; Starlette runs them in a threadpool, which is what the
sync httpx client in `moodle_client` wants.

Local-only by design: binds 127.0.0.1 and has no auth. Every route takes
`?instance=` (default "school").

The wstoken never leaves the server. Files are streamed through
/api/files/proxy, which relies on `MoodleClient.download_file` for the
origin/scheme/port check and for appending the token server-side.
"""
from __future__ import annotations

import asyncio
import contextlib
import functools
import hmac
import io
import json
import logging
import mimetypes
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, unquote, urlencode, urlparse

import httpx
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .. import modules
from .. import moodle_service as svc
from ..instances import canonical_instance, get_instance, list_instance_names
from ..moodle_client import MoodleError
from ..sites import connection_revision
from . import health
from . import login_link
from ..moodle_client import MoodleClient, MoodleError
from .ical import format_ical_feed

STATIC_DIR = Path(__file__).parent / "static"
logger = logging.getLogger(__name__)


def _error_response(exc: Exception) -> Response:
    """{"error": ...} with a 4xx/5xx so the frontend can show the message.

    httpx errors and unexpected exceptions get a generic message on purpose:
    their text can include request URLs, and those can carry the wstoken."""
    if isinstance(exc, HTTPException):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
    if isinstance(exc, (ValueError, MoodleError)):
        # Human copy, not `str(exc)` — see web/errors.py for why this one
        # funnel matters: every unmapped Moodle code used to reach the DOM
        # as "[code] raw text".
        from .errors import explain
        return JSONResponse({"error": explain(exc), "error_code": getattr(exc, "errorcode", None)},
                            status_code=400)
    if isinstance(exc, httpx.HTTPError):
        return JSONResponse({"error": "Could not reach Moodle."}, status_code=502)
    return JSONResponse({"error": "Internal error."}, status_code=500)


def api(fn: Callable[[Request], Any]) -> Callable[[Request], Response]:
    """Wrap a sync handler: return its value as JSON, map errors via _error_response."""

    @functools.wraps(fn)
    def wrapper(request: Request) -> Response:
        try:
            result = fn(request)
            return result if isinstance(result, Response) else JSONResponse(result)
        except Exception as exc:
            return _error_response(exc)

    return wrapper


def async_api(fn: Callable[[Request], Any]) -> Callable[[Request], Response]:
    """Wrap an async handler: return its response, map errors via _error_response.

    The async twin of `api`. A handler that raises ValueError for a bad
    body must answer 400, not become an unhandled exception — and in an
    async handler an unhandled exception is a 500, because there is no
    `api` wrapper to catch it.
    """

    @functools.wraps(fn)
    async def wrapper(request: Request) -> Response:
        try:
            return await fn(request)
        except Exception as exc:
            return _error_response(exc)

    return wrapper


def _instance(request: Request) -> str:
    name = request.query_params.get("instance") or svc.DEFAULT_INSTANCE
    try:
        return canonical_instance(name)
    except ValueError:
        return name


def _explicit_instance(request: Request) -> str | None:
    """The instance the caller named, or None when it fell back.

    Falling back silently is the trap: a quiz id that only means something
    on college gets sent to school and fails with "not accessible",
    which reads exactly like a permission problem.
    """
    return request.query_params.get("instance") or None


def _int(request: Request, name: str, default: int) -> int:
    raw = request.query_params.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"Query parameter '{name}' must be an integer.") from None


def _bool(request: Request, name: str, default: bool) -> bool:
    raw = request.query_params.get(name)
    return default if raw is None else raw.lower() in ("1", "true", "yes")


def _path_id(request: Request, name: str) -> int:
    try:
        return int(request.path_params[name])
    except ValueError:
        raise ValueError(f"'{name}' must be an integer.") from None


def _activity_cmid(request: Request) -> int:
    """The cmid of the activity to read.

    `cmid` is a QUERY parameter on /api/courses/activity (the route is
    `/api/courses/activity?cmid=N`); the same handler also accepts it as
    a PATH parameter, so `/api/courses/{cmid}/activity` resolves to the
    same thing. The value is the module id from /api/courses/{id}/contents
    — a module's `id` field, which is what Moodle calls a cmid.
    """
    raw = request.query_params.get("cmid") or request.path_params.get("cmid")
    if raw is None or raw == "":
        raise ValueError("Query parameter 'cmid' is required.")
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ValueError("Query parameter 'cmid' must be an integer.") from None


@api
def instances(request: Request) -> Any:
    return svc.list_instances()


# ---------- site-info (saved sites + env-var fallback) ----------

@api
def site_info(request: Request) -> Any:
    """Site + user info for the connected instance — used by the
    frontend's brand-name update (page title + nav header).

    Tries the on-disk saved sites first; falls back to the .env-derived
    instance so dev workflows still work. Returns the same shape both
    ways so the frontend doesn't have to branch.
    """
    inst = request.query_params.get("instance") or request.query_params.get("i")
    if inst:
        # Per-instance lookup in the saved-sites store (multi-site).
        try:
            from .. import sites as _sites
            saved = _sites.get_site(inst)
        except Exception:
            saved = None
        if saved and saved.baseUrl and saved.token:
            return {
                "siteName": saved.siteName or saved.label,
                "userFullName": saved.userFullName,
                "userEmail": saved.userEmail,
                "id": saved.id,
                "label": saved.label,
            }
        # Fallback to env-var instance for the same id. We only need
        # to validate the instance is configured (get_instance raises
        # ValueError for unknown names); the url+token come from .env,
        # not from the MoodleClient object, so don't try to unpack it.
        # Return immediately with the instance name as siteName — the
        # env-var workflow doesn't store the fetched siteName from
        # Moodle (only the saved-sites flow does), so the instance
        # identifier is the best we have.
        try:
            get_instance(inst)
            return {"siteName": inst or "", "userFullName": "", "userEmail": "", "id": inst, "label": inst}
        except Exception:
            return {"siteName": "", "id": inst}
    else:
        url = token = None
    if not url or not token:
        # Last-resort: any default site.
        try:
            from .. import sites as _sites
            default = _sites.default_site()
            if default:
                return {
                    "siteName": default.siteName or default.label,
                    "userFullName": default.userFullName,
                    "userEmail": default.userEmail,
                    "id": default.id,
                    "label": default.label,
                }
        except Exception:
            pass
        return {"siteName": ""}
    # Don't make a remote call here — keep this endpoint pure local
    # metadata. The frontend already has /api/todo and friends that
    # exercise the live token; if those work, the saved site is valid.
    return {"siteName": inst or "", "userFullName": "", "userEmail": ""}


# ---------- setup (multi-site configuration UI) ----------

@api
def setup_list(request: Request) -> Any:
    """List all saved sites (labels + ids; never the tokens)."""
    from .. import sites as _sites
    return {
        "sites": [
            {"id": s.id, "label": s.label, "siteName": s.siteName, "userFullName": s.userFullName,
             "savedAt": s.savedAt, "baseUrl": s.baseUrl if _sites.is_verified(s) else None}
            for s in _sites.list_sites()
        ]
    }


def setup_page(request: Request) -> Response:
    """Serve the setup UI (HTML, same origin, no auth — local-only)."""
    page = (STATIC_DIR / "login.html").read_text()
    return HTMLResponse(page)


def index_redirect(request: Request) -> Response:
    """Serve the dashboard when usable connections exist, or setup on first run."""
    if not svc.list_instances():
        return Response(status_code=302, headers={"Location": "/setup"})
    return HTMLResponse((STATIC_DIR / "index.html").read_text())


@api
def instance_base_url_get(request: Request) -> Any:
    """Return the Moodle base URL for the current instance (used by
    the dashboard's iframe renderer to build a `<base href>` so the
    iframe's relative CSS/JS/image paths resolve against Moodle
    instead of lectern-web)."""
    url = svc.instance_base_url(_instance(request))
    if not url:
        raise ValueError(f"No base URL configured for instance '{_instance(request)}'.")
    return {"base_url": url}


@api
def todo(request: Request) -> Any:
    return svc.get_todo(
        days_ahead=_int(request, "days_ahead", 14),
        include_overdue_days=_int(request, "include_overdue_days", 14),
        instance=_instance(request),
    )


@api
def deadlines(request: Request) -> Any:
    return svc.get_upcoming_deadlines(days_ahead=_int(request, "days_ahead", 14), instance=_instance(request))


@api
def calendar(request: Request) -> Any:
    raw = request.query_params.get("course_ids", "")
    try:
        course_ids = [int(x) for x in raw.split(",") if x.strip()] or None
    except ValueError:
        raise ValueError("Query parameter 'course_ids' must be comma-separated integers.") from None
    start = _int(request, "start", 0) or None
    end = _int(request, "end", 0) or None
    return svc.get_calendar_events(start=start, end=end, course_ids=course_ids, instance=_instance(request))


@api
def grades(request: Request) -> Any:
    return svc.get_grades(
        course_id=request.query_params.get("course_id"),
        graded_only=_bool(request, "graded_only", False),
        check_quizzes=_bool(request, "check_quizzes", True),
        instance=_instance(request),
    )


@api
def courses(request: Request) -> Any:
    return svc.list_courses(instance=_instance(request))


@api
def course_contents(request: Request) -> Any:
    return svc.get_course_contents(request.path_params["id"], instance=_instance(request))


@api
def course_activity(request: Request) -> Any:
    """GET /api/courses/activity?cmid=N — one activity's content.

    `cmid` is the module id from /api/courses/{id}/contents (a module's
    `id` field). Read-only: it renders the activity's own text so the
    dashboard can show it without bouncing the student over to Moodle.

    404 + {"error": "<reason>"} when the activity cannot be shown
    (unsupported module type, or Moodle refused). That 404 is
    legitimate: "we can't render this one" is the answer, not a fault.
    """
    result = svc.get_activity_content(cmid=_activity_cmid(request), instance=_instance(request))
    if isinstance(result, dict) and result.get("status") == "error":
        reason = str(result.get("reason") or "").strip()
        # A Moodle code ("[invalidrecord] …") becomes a sentence; a
        # service-written reason is already prose and is passed through.
        from .errors import explain
        copy = explain(reason) if reason.startswith("[") else (reason or "This activity can't be shown.")
        return JSONResponse({"error": copy, "reason": reason, "status": "error"}, status_code=404)
    return result


@api
def course_navigation(request: Request) -> Any:
    """GET /api/courses/nav — categories, recently-used courses and the
    full course timeline, for the dashboard's course picker.

    200 always; a service failure comes back as the service's own
    {"status": "error", "reason": ...} body — the same convention as
    /api/assignments/detail.
    """
    return svc.get_course_navigation(instance=_instance(request))


@api
def course_progress(request: Request) -> Any:
    return svc.get_course_progress(request.path_params["id"], instance=_instance(request))


@api
def course_announcements(request: Request) -> Any:
    return svc.get_announcements(_path_id(request, "id"), instance=_instance(request))


@api
def course_forums(request: Request) -> Any:
    return svc.list_forums(_path_id(request, "id"), instance=_instance(request))


@api
def forum_discussions(request: Request) -> Any:
    return svc.get_forum_discussions(_path_id(request, "id"), instance=_instance(request))


@api
def discussion_posts(request: Request) -> Any:
    return svc.get_discussion_posts(_path_id(request, "id"), instance=_instance(request))


def _mute(request: Request, subscribed: bool) -> Any:
    # A write, so POST only; forum_id is required by Moodle's subscription call.
    return svc.set_discussion_subscription(
        _path_id(request, "id"), _int(request, "forum_id", 0), subscribed, _instance(request)
    )


@api
def discussion_mute(request: Request) -> Any:
    return _mute(request, False)


@api
def discussion_unmute(request: Request) -> Any:
    return _mute(request, True)


async def forum_add_discussion(request: Request) -> Response:
    """Start a new forum discussion topic. WRITES to Moodle.

    Body: {"subject": str, "message": str}. Returns the service's
    {status, discussion_id, warnings} or {status: "error", reason: ...}.
    """
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("Body must be a JSON object.")
        subject = body.get("subject", "")
        message = body.get("message", "")
        result = await run_in_threadpool(
            svc.add_forum_discussion,
            _path_id(request, "id"),
            subject,
            message,
            _instance(request),
        )
        # Surface the service's error reason as 403 (permission denied) or
        # 400 (validation); a successful create returns 201 with the new id.
        if isinstance(result, dict) and result.get("status") == "error":
            reason = (result.get("reason") or "").lower()
            status_code = 403 if "permission" in reason or "refused" in reason else 400
            return JSONResponse(result, status_code=status_code)
        return JSONResponse(result, status_code=201)
    except Exception as exc:
        return _error_response(exc)


async def discussion_add_post(request: Request) -> Response:
    """Reply to a forum discussion (or to a specific post). WRITES to Moodle.

    Body: {"message": str, "parent_post_id": int (optional)}. Returns the
    service's {status, post_id, warnings} or {status: "error", reason: ...}.
    """
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("Body must be a JSON object.")
        message = body.get("message", "")
        parent_post_id = int(body.get("parent_post_id", 0) or 0)
        result = await run_in_threadpool(
            svc.add_forum_post,
            _path_id(request, "id"),
            message,
            parent_post_id,
            _instance(request),
        )
        if isinstance(result, dict) and result.get("status") == "error":
            reason = (result.get("reason") or "").lower()
            status_code = 403 if "permission" in reason or "refused" in reason else 400
            return JSONResponse(result, status_code=status_code)
        return JSONResponse(result, status_code=201)
    except Exception as exc:
        return _error_response(exc)


async def course_set_favourite(request: Request) -> Response:
    """Toggle a course's "favourite" star. WRITES to Moodle.

    Body: {"favourite": bool} (default true = star on; pass false to unstar).
    Idempotent on the Moodle side. Returns the service's
    {course_id, favourited}.
    """
    try:
        body = await request.json()
        favourite = True if not isinstance(body, dict) else bool(body.get("favourite", True))
        result = await run_in_threadpool(
            svc.set_course_favourite,
            _path_id(request, "id"),
            favourite,
            _instance(request),
        )
        return JSONResponse(result)
    except Exception as exc:
        return _error_response(exc)


async def notifications_mark_all_read(request: Request) -> Response:
    """Mark every notification as read. WRITES to Moodle. Idempotent."""
    try:
        result = await run_in_threadpool(svc.mark_all_notifications_read, _instance(request))
        return JSONResponse(result)
    except Exception as exc:
        return _error_response(exc)


@api
def resolve_quiz_instance_route(request: Request) -> Any:
    """GET /api/resolve-quiz-instance?id=N -> {"instance": "college"}

    Which configured instance owns this quiz id. The attempt page calls
    this when the hash carries no `i=`, because `currentInstance()` then
    falls back to school and an college quiz posts to the wrong
    Moodle. A stale hash from before the instance was ever in the URL is
    enough to trigger it.
    """
    qid = request.query_params.get("id")
    return {"instance": svc.resolve_quiz_instance(qid)}


@api
def quizzes(request: Request) -> Any:
    return svc.list_quizzes(
        course_id=request.query_params.get("course_id"),
        include_grades=_bool(request, "include_grades", False),
        instance=_instance(request),
    )


# ---------------------------------------------------------------------------
# Per-activity state (wave 2). Moodle's generic completion tracking is off
# for most of these courses, so "what have I actually done in this activity?"
# is answered per module family. These routes join those families.
# ---------------------------------------------------------------------------


@api
def course_activity_state(request: Request) -> Any:
    """GET /api/courses/{id}/state — what the student has done in every
    activity of one course.

    Returns {status, course_id, activities: [...], counts: {...}, notes: [...]}.
    Each activity is {cmid, name, modname, state, detail, source}, where
    `state` is one of "graded", "submitted", "completed", "in_progress",
    "not_started" or "unknown".

    "unknown" is a real answer: there is no per-activity API for every
    activity type, and Moodle's own completion tracking is off for most of
    these courses."""
    return modules.overview.course_activity_state(
        request.path_params["id"], instance=_instance(request)
    )


@api
def quiz_states(request: Request) -> Any:
    """GET /api/quizzes/state — every quiz with the student's best grade and
    whether it is open.

    Returns {status, quizzes: [...], notes: [...]}. Each quiz carries
    {cmid, instance, course_id, course, name, best_grade, max_grade,
    attempts_used, open, access_summary, review_allowed}."""
    return modules.overview.quiz_states(instance=_instance(request))


@api
def quiz_access(request: Request) -> Any:
    """GET /api/quizzes/access?quiz_id=N — WHY a quiz is or is not open.

    `quiz_id` may be a course-module id or the quiz's own id. Returns
    {status, cmid, instance, access: {...}, summary: "<one sentence>"}.

    `preventaccessreasons` means the quiz is unreachable;
    `preventnewattemptreasons` means you cannot start ANOTHER attempt. The
    attempt limit does not appear in the first list."""
    quiz_id = request.query_params.get("quiz_id")
    if not quiz_id:
        raise ValueError("Query parameter 'quiz_id' is required.")
    return modules.quiz_extras.quiz_access(quiz_id, instance=_instance(request))


@api
def quiz_attempt_view(request: Request) -> Any:
    """GET /api/quizzes/attempts/{attemptid}/view — a read-only view of a
    finished attempt: the grade, the feedback and the per-question state.

    `stateclass` is not a correctness signal; the per-question `mark` is the
    truth. Roughly one finished attempt in seven has no retrievable mark,
    because the lecturer disabled review for that quiz."""
    return modules.quiz_extras.quiz_attempt_view(
        _path_id(request, "attemptid"), instance=_instance(request)
    )


@api
def activity_progress(request: Request) -> Any:
    """GET /api/progress/activity?cmid=N — how far through ONE activity the
    student is (a lesson, an H5P activity, a SCORM package).

    `cmid` is the course-module id — the `id` of a module in
    /api/courses/{id}/contents — not the activity's own id."""
    cmid = request.query_params.get("cmid")
    if cmid is None or cmid == "":
        raise ValueError("Query parameter 'cmid' is required.")
    try:
        cmid_int = int(cmid)
    except (TypeError, ValueError):
        raise ValueError("Query parameter 'cmid' must be an integer.") from None
    return modules.progress.activity_progress(cmid_int, instance=_instance(request))


@api
def feedback_overview(request: Request) -> Any:
    """GET /api/feedback/course?course_id=N — the feedback (survey)
    activities in a course and how far the student got with each.

    No `mod_feedback` activity exists on these two instances, so this
    answers "none" rather than failing."""
    course_id = request.query_params.get("course_id")
    if not course_id:
        raise ValueError("Query parameter 'course_id' is required.")
    return modules.feedback.feedback_overview(course_id, instance=_instance(request))


@api
def submissions_overview(request: Request) -> Any:
    """GET /api/submissions/course?course_id=N — every activity in a course
    the student has produced something in (workshops, databases, journals,
    glossaries, wikis)."""
    course_id = request.query_params.get("course_id")
    if not course_id:
        raise ValueError("Query parameter 'course_id' is required.")
    return modules.submissions.submissions_overview(course_id, instance=_instance(request))


@api
def social_overview(request: Request) -> Any:
    """GET /api/social/course?course_id=N — the social layer of a course:
    comments, ratings and notes per activity."""
    course_id = request.query_params.get("course_id")
    if not course_id:
        raise ValueError("Query parameter 'course_id' is required.")
    return modules.social.social_overview(course_id, instance=_instance(request))


@api
def quiz_results(request: Request) -> Any:
    quiz = request.query_params.get("quiz")
    if not quiz:
        raise ValueError("Query parameter 'quiz' (id or name fragment) is required.")
    return svc.get_quiz_results(
        quiz,
        course_id=request.query_params.get("course_id"),
        include_questions=_bool(request, "include_questions", True),
        instance=_instance(request),
    )


# ---------------------------------------------------------------------------
# The write surface (wave 3). Every handler here WRITES to Moodle.
#
# The rules the AGENTS.md "Write actions" section already sets apply:
# the service layer does the Moodle call, errors come back as a status
# rather than an exception, and the body is a small JSON object.
#
# These are the only routes that change anything on the institution's
# servers. The UI puts a confirmation in front of the consequential ones
# (voting in a class poll, withdrawing a submission, sending a message).
# ---------------------------------------------------------------------------


async def _write_body(request: Request) -> dict[str, Any]:
    """The JSON body of a write request, as a dict (empty when there is none)."""
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


@api
def poll_choices(request: Request) -> Any:
    """GET /api/polls/course?course_id=N — every poll in a course, its
    options, and whether the student has voted."""
    course_id = request.query_params.get("course_id")
    if not course_id:
        raise ValueError("Query parameter 'course_id' is required.")
    return modules.polls.polls_overview(course_id, instance=_instance(request))


@api
def poll_options(request: Request) -> Any:
    """GET /api/polls/{cmid} — one poll's options and the student's vote."""
    return modules.polls.poll_choices(_path_id(request, "cmid"), instance=_instance(request))


@async_api
async def poll_vote(request: Request) -> Response:
    """POST /api/polls/{cmid}/vote — cast the student's vote. WRITES to Moodle.

    Body: {"option_id": N}. The option must belong to this poll; the
    service refuses before calling Moodle if it does not."""
    body = await _write_body(request)
    option_id = body.get("option_id")
    if option_id is None:
        raise ValueError('JSON body must be like {"option_id": 12}.')
    result = await run_in_threadpool(
        modules.polls.submit_vote,
        _path_id(request, "cmid"),
        int(option_id),
        _instance(request),
    )
    return JSONResponse(result)


@api
def annotation_overview(request: Request) -> Any:
    """GET /api/activities/{cmid}/annotations — what the student has
    already done in one activity: completion, comment, rating, note."""
    return modules.annotations.annotation_overview(
        _path_id(request, "cmid"), instance=_instance(request)
    )


@async_api
async def activity_complete(request: Request) -> Response:
    """POST /api/activities/{cmid}/complete — mark (or unmark) an activity
    complete. WRITES to Moodle. Body: {"completed": true|false}."""
    body = await _write_body(request)
    completed = bool(body.get("completed", True))
    result = await run_in_threadpool(
        modules.annotations.mark_complete,
        _path_id(request, "cmid"),
        completed,
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def activity_comment(request: Request) -> Response:
    """POST /api/activities/{cmid}/comments — comment on an activity.
    WRITES to Moodle, and a comment is visible to the class.

    Body: {"text": "..."}."""
    body = await _write_body(request)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError('JSON body must be like {"text": "..."}.')
    result = await run_in_threadpool(
        modules.annotations.add_comment,
        _path_id(request, "cmid"),
        text,
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def activity_rating(request: Request) -> Response:
    """POST /api/activities/{cmid}/rating — rate an activity. WRITES to
    Moodle, and a rating is visible to the class.

    Body: {"rating": 1..N}."""
    body = await _write_body(request)
    rating = body.get("rating")
    if rating is None:
        raise ValueError('JSON body must be like {"rating": 3}.')
    result = await run_in_threadpool(
        modules.annotations.add_rating,
        _path_id(request, "cmid"),
        int(rating),
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def course_note(request: Request) -> Response:
    """POST /api/notes — pin a personal note to a course page. WRITES to
    Moodle. Body: {"course_id": N, "text": "...", "published": false}."""
    body = await _write_body(request)
    course_id = body.get("course_id")
    text = body.get("text")
    if course_id is None:
        raise ValueError('JSON body must be like {"course_id": 1, "text": "..."}.')
    if not isinstance(text, str) or not text.strip():
        raise ValueError("A note needs some text.")
    result = await run_in_threadpool(
        modules.annotations.create_note,
        course_id,
        text,
        bool(body.get("published", False)),
        str(body.get("page", "")),
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def forum_post_favourite(request: Request) -> Response:
    """POST /api/forums/posts/{postid}/favourite — star or unstar one
    forum post. WRITES to Moodle. Body: {"favourite": true|false}."""
    body = await _write_body(request)
    result = await run_in_threadpool(
        modules.annotations.toggle_forum_favourite,
        _path_id(request, "postid"),
        bool(body.get("favourite", True)),
        _instance(request),
    )
    return JSONResponse(result)


@api
def contribution_status(request: Request) -> Any:
    """GET /api/activities/{cmid}/contributions — what the student has
    already contributed in one activity (workshop, journal, database,
    glossary, wiki, assignment, questionnaire)."""
    return modules.contributions.contribution_status(
        _path_id(request, "cmid"), instance=_instance(request)
    )


@async_api
async def workshop_submit(request: Request) -> Response:
    """POST /api/workshops/{cmid}/submit — submit the student's own
    workshop work. WRITES to Moodle. Body: {"title": "...", "text": "..."}."""
    body = await _write_body(request)
    title = body.get("title") or ""
    text = body.get("text") or ""
    if not isinstance(text, str) or not text.strip():
        raise ValueError('JSON body must be like {"title": "...", "text": "..."}.')
    result = await run_in_threadpool(
        modules.contributions.submit_workshop,
        _path_id(request, "cmid"),
        title,
        text,
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def journal_entry(request: Request) -> Response:
    """POST /api/journals/{cmid}/entry — write or replace the student's
    journal entry. WRITES to Moodle. Body: {"text": "..."}."""
    body = await _write_body(request)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError('JSON body must be like {"text": "..."}.')
    result = await run_in_threadpool(
        modules.contributions.set_journal_entry,
        _path_id(request, "cmid"),
        text,
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def database_entry(request: Request) -> Response:
    """POST /api/databases/{cmid}/entries — add an entry to a database
    activity. WRITES to Moodle. Body: {"fields": [{"fieldid": N, "value": "..."}]}."""
    body = await _write_body(request)
    fields = body.get("fields")
    if not isinstance(fields, list) or not fields:
        raise ValueError('JSON body must be like {"fields": [{"fieldid": 1, "value": "..."}]}.')
    result = await run_in_threadpool(
        modules.contributions.add_database_entry,
        _path_id(request, "cmid"),
        fields,
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def glossary_entry(request: Request) -> Response:
    """POST /api/glossaries/{cmid}/entries — add a glossary entry.
    WRITES to Moodle. Body: {"term": "...", "definition": "..."}."""
    body = await _write_body(request)
    term = body.get("term")
    definition = body.get("definition")
    if not isinstance(term, str) or not isinstance(definition, str):
        raise ValueError('JSON body must be like {"term": "...", "definition": "..."}.')
    result = await run_in_threadpool(
        modules.contributions.add_glossary_entry,
        _path_id(request, "cmid"),
        term,
        definition,
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def wiki_page(request: Request) -> Response:
    """POST /api/wikis/{cmid}/pages — create a page in a wiki. WRITES to
    Moodle. Body: {"title": "...", "text": "..."}."""
    body = await _write_body(request)
    title = body.get("title") or ""
    text = body.get("text") or ""
    if not isinstance(text, str) or not text.strip():
        raise ValueError('JSON body must be like {"title": "...", "text": "..."}.')
    result = await run_in_threadpool(
        modules.contributions.create_wiki_page,
        _path_id(request, "cmid"),
        title,
        text,
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def assignment_withdraw(request: Request) -> Response:
    """POST /api/assignments/{cmid}/withdraw — withdraw the student's
    submission so they can start again. WRITES to Moodle and DISCARDS THE
    WORK PERMANENTLY. Body: {"confirm": true} — the UI must ask first."""
    body = await _write_body(request)
    if not body.get("confirm"):
        raise ValueError(
            "Withdrawing a submission discards it permanently. "
            'Send {"confirm": true} once the user has agreed.'
        )
    result = await run_in_threadpool(
        modules.contributions.withdraw_assignment,
        _path_id(request, "cmid"),
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def questionnaire_submit(request: Request) -> Response:
    """POST /api/questionnaires/{cmid}/submit — submit questionnaire
    answers. WRITES to Moodle. Body: {"responses": [...]}."""
    body = await _write_body(request)
    responses = body.get("responses")
    if not isinstance(responses, list):
        raise ValueError('JSON body must be like {"responses": [...]}.')
    result = await run_in_threadpool(
        modules.contributions.submit_questionnaire,
        _path_id(request, "cmid"),
        responses,
        _instance(request),
    )
    return JSONResponse(result)


@api
def messaging_overview(request: Request) -> Any:
    """GET /api/messages/overview — whether this Moodle has messaging
    enabled at all, how many conversations exist, and why not if it does
    not. The dashboard uses it to decide whether to offer a compose
    button."""
    return modules.messaging.messaging_overview(instance=_instance(request))


@api
def message_people(request: Request) -> Any:
    """GET /api/messages/people?q= — the people this student can write
    to. Backed by core_enrol_search_users, which returns an id and a
    fullname and nothing else on this Moodle."""
    query = request.query_params.get("q") or request.query_params.get("query") or ""
    return modules.messaging.find_recipient(query, instance=_instance(request))


@async_api
async def message_conversation(request: Request) -> Response:
    """POST /api/messages/conversations/{id} — reply in a conversation.
    WRITES to Moodle, and a message reaches a real person.

    Body: {"text": "..."}."""
    body = await _write_body(request)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError('JSON body must be like {"text": "..."}.')
    result = await run_in_threadpool(
        modules.messaging.send_to_conversation,
        _path_id(request, "id"),
        text,
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def message_direct(request: Request) -> Response:
    """POST /api/messages/direct — start a direct-message conversation.
    WRITES to Moodle, and a message reaches a real person.

    Body: {"user_id": N, "text": "...", "subject": "..."}."""
    body = await _write_body(request)
    user_id = body.get("user_id")
    text = body.get("text")
    if user_id is None or not isinstance(text, str) or not text.strip():
        raise ValueError('JSON body must be like {"user_id": 1, "text": "..."}.')
    result = await run_in_threadpool(
        modules.messaging.send_instant_message,
        int(user_id),
        text,
        str(body.get("subject", "")),
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def message_contact(request: Request) -> Response:
    """POST /api/messages/contacts — ask someone to be a contact.
    WRITES to Moodle. Body: {"user_id": N}."""
    body = await _write_body(request)
    user_id = body.get("user_id")
    if user_id is None:
        raise ValueError('JSON body must be like {"user_id": 1}.')
    result = await run_in_threadpool(
        modules.messaging.request_contact,
        int(user_id),
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def message_favourite(request: Request) -> Response:
    """POST /api/messages/conversations/{id}/favourite — star or unstar a
    conversation. WRITES to Moodle, privately. Body: {"favourite": true}."""
    body = await _write_body(request)
    result = await run_in_threadpool(
        modules.messaging.favourite_conversation,
        _path_id(request, "id"),
        bool(body.get("favourite", True)),
        _instance(request),
    )
    return JSONResponse(result)


@async_api
async def discussion_reply(request: Request) -> Response:
    """POST /api/discussions/{id}/reply — reply to a forum discussion.
    WRITES to Moodle, and a forum post reaches a real class.

    Body: {"text": "...", "parent_post_id": 0}."""
    body = await _write_body(request)
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError('JSON body must be like {"text": "..."}.')
    result = await run_in_threadpool(
        modules.messaging.reply_to_discussion,
        _path_id(request, "id"),
        text,
        int(body.get("parent_post_id", 0)),
        _instance(request),
    )
    return JSONResponse(result)


async def quiz_start_attempt(request: Request) -> Response:
    """Start a new attempt on a quiz. WRITES to Moodle.

    POST /api/quizzes/{id}/attempts → returns the new attempt data
    ({attemptid, questions, ...}) as 201 on success. A service error
    (e.g. attempts_exceeded) maps to 403; validation to 400.
    """
    try:
        instance = _explicit_instance(request)
        if instance is None:
            # No instance named: ask which Moodle owns this quiz rather
            # than assuming school. Cheap relative to being wrong.
            instance = await run_in_threadpool(
                svc.resolve_quiz_instance, _path_id(request, "id")
            ) or _instance(request)
        result = await run_in_threadpool(svc.start_quiz_attempt, _path_id(request, "id"), instance)
        if isinstance(result, dict) and result.get("status") == "error":
            reason = (result.get("reason") or "").lower()
            status_code = 403 if "attempt" in reason or "permission" in reason else 400
            # A "not accessible" refusal on a quiz id is nearly always the
            # wrong Moodle: ids are only meaningful on their own instance
            # and the ranges overlap between sites. Name the owner.
            if "not accessible" in reason or "requirelogin" in reason:
                elsewhere = await run_in_threadpool(
                    svc.find_quiz_elsewhere, _path_id(request, "id"), instance
                )
                if elsewhere:
                    result = {
                        "status": "error",
                        "reason": f"That quiz belongs to {elsewhere['instance']}, "
                                  f"not {instance}. Switch the instance selector and try again.",
                        "right_instance": elsewhere["instance"],
                    }
                    status_code = 409
            return _service_error_response(result, status_code)
        _rewrite_question_images(result.get("questions") or [], instance, str(request.base_url))
        return JSONResponse(result, status_code=201)
    except Exception as exc:
        return _error_response(exc)


async def quiz_save_attempt(request: Request) -> Response:
    """Save (or save+finish) answers on an in-progress attempt. WRITES.

    PATCH /api/quizzes/attempts/{attemptid} with body {answers, finish}
    — `finish: true` finalises the answers but does NOT grade (that's
    submit's job). Returns the service's {status, attempt_id, warnings}.
    """
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("Body must be a JSON object.")
        answers = body.get("answers", [])
        finish = bool(body.get("finish", False))
        result = await run_in_threadpool(
            svc.save_quiz_answers, _path_id(request, "attemptid"), answers, finish, _instance(request)
        )
        if isinstance(result, dict) and result.get("status") == "error":
            reason = (result.get("reason") or "").lower()
            status_code = 403 if "permission" in reason or "refused" in reason else 400
            return _service_error_response(result, status_code)
        return JSONResponse(result)
    except Exception as exc:
        return _error_response(exc)


async def quiz_submit_attempt(request: Request) -> Response:
    """Finalise + grade an in-progress attempt. WRITES; irreversible.

    POST /api/quizzes/attempts/{attemptid}/submit — the UI MUST show a
    confirmation dialog before calling this. Returns the graded attempt
    ({attempt_id, state, grade, warnings}).
    """
    try:
        result = await run_in_threadpool(
            svc.submit_quiz_attempt, _path_id(request, "attemptid"), _instance(request)
        )
        if isinstance(result, dict) and result.get("status") == "error":
            reason = (result.get("reason") or "").lower()
            status_code = 403 if "permission" in reason or "refused" in reason else 400
            return _service_error_response(result, status_code)
        return JSONResponse(result)
    except Exception as exc:
        return _error_response(exc)


@api
def quiz_get_attempt(request: Request) -> Any:
    """Resume an attempt. GET /api/quizzes/attempts/{attemptid}.

    For in-progress attempts this returns the current draft so the UI
    can rehydrate. For finished attempts this is the graded review.
    """
    instance = _instance(request)
    result = svc.get_quiz_attempt(_path_id(request, "attemptid"), instance)
    if isinstance(result, dict) and result.get("status") != "error":
        _rewrite_question_images(result.get("questions") or [], instance, str(request.base_url))
    return result


async def quiz_attempt_review(request: Request) -> Response:
    """The graded review of a finished attempt.

    GET /api/quizzes/attempts/{id}/review — this is the ONLY per-attempt
    call that keeps working once the attempt is closed, so it is also the
    fallback when resuming a submitted attempt fails with
    `[attemptalreadyclosed]`. Without it the dashboard showed "already
    submitted" and a dead end, with no way to see what you actually
    scored. include_html defaults to True here (the review IS the
    question markup — that is the whole point of opening it).
    """
    instance = _instance(request)
    attempt_id = _path_id(request, "attemptid")
    result = svc.get_quiz_attempt_review(
        attempt_id,
        include_questions=True,
        include_html=_bool(request, "include_html", True),
        instance=instance,
    )
    if isinstance(result, dict) and result.get("status") != "error":
        _rewrite_question_images(result.get("questions") or [], instance, str(request.base_url))
        return JSONResponse(result)

    # A refused review has two possible causes and the copy must not pick
    # wrongly: the attempt may live on the OTHER Moodle, or the token may
    # genuinely lack mod/quiz:reviewmyattempts. Resolve it before saying
    # anything — telling a student their account can't review, when the
    # real problem is that we asked the wrong server, costs them a mark.
    from .errors import explain, review_denied_message
    reason = str((result or {}).get("reason") or "")
    low = reason.lower()
    if "nopermission" in low or "review your own attempts" in low or "not accessible" in low:
        elsewhere = await run_in_threadpool(_attempt_quiz_elsewhere, attempt_id, instance)
        if elsewhere:
            # The attempt was FOUND on another instance, so this was
            # misrouting — whatever code the wrong server happened to
            # return. Use the routing copy; never the permission one.
            return JSONResponse(
                {"status": "error", "routing": True, "right_instance": elsewhere,
                 "error": review_denied_message(elsewhere),
                 "reason": reason},
                status_code=409,
            )
        return JSONResponse(
            {"status": "error", "reason": reason,
             "error": review_denied_message(None)},
            status_code=403,
        )
    if isinstance(result, dict) and result.get("status") == "error":
        result["error"] = explain(reason)
    return JSONResponse(result)


@api
def quiz_attempt_summary(request: Request) -> Any:
    """How much of an attempt is left. GET /api/quizzes/attempts/{id}/summary.

    Wraps mod_quiz_get_attempt_summary so the attempt page can show a
    live "N unanswered" counter instead of asking the user to scroll the
    whole form. Same open-window caveat as the attempt data: once the
    quiz closes Moodle answers [attempterror] and this returns
    {"status": "error", ...} like every other service error.
    """
    # `instance` MUST be keyword. Positional, it landed in
    # `include_html` and the call silently fell back to the default
    # instance — which is why the "N unanswered" progress bar was always
    # dead and always queried the wrong Moodle.
    return svc.get_quiz_attempt_summary(
        _path_id(request, "attemptid"), instance=_instance(request)
    )


def _service_error_response(result: dict[str, Any], status_code: int) -> JSONResponse:
    """Return a service's {"status":"error","reason":...} as an HTTP error.

    The body needs BOTH keys. The SPA's `api()` reads `body.error` and
    otherwise shows a bare "Request failed (400)" — so omitting it hid
    Moodle's actual reason (e.g. `[requireloginerror] Course or activity
    not accessible.`) behind a meaningless status code. Keep `reason`
    too so the frontend's `quizErrorText` can pattern-match it.
    """
    reason = result.get("reason") or "Unknown error."
    from .errors import explain
    # `reason` stays raw for programmatic checks; `error` is what the UI
    # shows. A service reason that is itself a Moodle string gets mapped.
    friendly = reason if reason[0:1] == "[" else explain(reason)
    return JSONResponse({"error": friendly, "reason": reason, "status": "error"},
                        status_code=status_code)


# --- question images -----------------------------------------------------
#
# Moodle question HTML points its <img> at /pluginfile.php/..., which
# authenticates off the browser's MoodleSession cookie. The iframe that
# renders the question has no such session (it is deliberately
# sandboxed to an opaque origin), so every image 401s and the question
# renders with its diagram missing — which for a data/geometry question
# means the question itself is unreadable.
#
# The fix is to rewrite those srcs to this local proxy and let the
# SERVER fetch them with the token it already holds. The token never
# reaches the browser, which is what the credential rules in AGENTS.md
# require.

_PLUGINFILE_PREFIX = "pluginfile.php/"


def _rewrite_question_images(questions: list[Any], instance: str, proxy_base: str) -> None:
    """Point pluginfile <img src> at /api/moodle-file, in place.

    Moodle emits these ABSOLUTE — `https://<host>/pluginfile.php/...` —
    so match against the instance's own base URL rather than assuming a
    relative path. Anything on a different host (a MathJax CDN, say) is
    left alone: this is a file proxy, not a general fetcher, and
    rewriting more than files would quietly widen what the browser can
    pull through the server's token.

    `proxy_base` must be an ABSOLUTE lectern-web URL, not a root-relative
    one. The question iframe carries `<base href="https://<moodle>">` so
    Moodle's own CSS resolves, and a src beginning with "/" is resolved
    against the BASE's origin — so `/api/moodle-file?...` would be
    fetched from Moodle and 404. Spelling out the full origin sidesteps
    the base tag entirely.
    """
    base = (svc.instance_base_url(instance) or "").rstrip("/")
    for q in questions:
        html = q.get("html") if isinstance(q, dict) else None
        if not html or _PLUGINFILE_PREFIX not in html:
            continue

        def _sub(match: re.Match[str]) -> str:
            src = match.group(1)
            if base and src.startswith(base + "/"):
                path = src[len(base) + 1:]
            elif "://" in src:
                return match.group(0)
            else:
                path = src.lstrip("/")
            if not path.startswith(_PLUGINFILE_PREFIX):
                return match.group(0)
            qs = urlencode({"path": path, "instance": instance})
            return f'src="{proxy_base.rstrip("/")}/api/moodle-file?{qs}"'

        q["html"] = re.sub(r'src="([^"]+)"', _sub, html)


def _attempt_quiz_elsewhere(attempt_id: Any, not_instance: str) -> str | None:
    """Which other instance owns this attempt, if any.

    Tries the attempt's own review call on each remaining instance: the
    one that can read it is the owner. Used to tell "you cannot review"
    apart from "you asked the wrong Moodle".
    """
    try:
        not_instance = canonical_instance(not_instance)
    except ValueError:
        pass
    for name in svc.list_instance_names():
        if name == not_instance:
            continue
        try:
            client = get_instance(name)
            client.call("mod_quiz_get_attempt_review", attemptid=int(attempt_id))
            return name
        except Exception:  # noqa: BLE001 - diagnostic only; never fail on it
            continue
    return None


async def moodle_file(request: Request) -> Response:
    """GET /api/moodle-file?path=pluginfile.php/...&instance=...

    Streams one Moodle file to the browser, authenticated with the
    server-held web-service token. Exists so question images render
    inside the sandboxed question iframe, which has no Moodle session
    cookie and therefore 401s on plain /pluginfile.php.

    Deliberately narrow — it is a file proxy, not a general fetcher:
      - `path` MUST start with `pluginfile.php/`, else 400
      - a leading `/` is tolerated and stripped
      - anything that looks like a scheme or authority (`://`, `..`) is
        rejected, so this cannot be turned into SSRF against another host
    The token is added server-side and never appears in any response.
    """
    raw = request.query_params.get("path") or ""
    instance = _instance(request)
    path = raw[1:] if raw.startswith("/") else raw
    if not path.startswith(_PLUGINFILE_PREFIX):
        return JSONResponse({"error": "path must be a pluginfile.php/ path"}, status_code=400)
    if ".." in path or "://" in path:
        return JSONResponse({"error": "invalid path"}, status_code=400)

    client = get_instance(instance)
    # A token does NOT authenticate plain /pluginfile.php — that 303s to
    # the login form. The web-service variant is the one that accepts it.
    url = f"{client.base_url}/webservice/pluginfile.php/{path[len(_PLUGINFILE_PREFIX):]}"
    try:
        upstream = await run_in_threadpool(
            lambda: httpx.get(url, params={"token": client.token}, timeout=20.0)
        )
    except httpx.HTTPError as exc:
        return JSONResponse({"error": f"upstream fetch failed: {exc}"}, status_code=502)
    if upstream.status_code != 200:
        return JSONResponse(
            {"error": f"Moodle returned {upstream.status_code}"},
            status_code=upstream.status_code,
        )
    return Response(
        content=upstream.content,
        media_type=upstream.headers.get("content-type", "application/octet-stream"),
        headers={"Cache-Control": "private, max-age=3600"},
    )


@api
def notifications(request: Request) -> Any:
    return svc.get_notifications(limit=_int(request, "limit", 20), instance=_instance(request))


@api
def assignments(request: Request) -> Any:
    return svc.list_assignments(course_id=request.query_params.get("course_id"), instance=_instance(request))


@api
def assignments_detail(request: Request) -> Any:
    """GET /api/assignments/detail — every assignment across every
    enrolled course, with the state of the student's own submission.

    /api/assignments is course-scoped metadata only (name, due date,
    intro). A dashboard row needs more: was it submitted, when, what did
    it score, is there feedback.

    ALWAYS 200. The service never raises — a failure comes back as
    {"status": "error", "reason": ...} and that body is passed through
    UNCHANGED, so the frontend tells "Moodle said no" apart from "the
    request failed" by looking at `status`, exactly like the other GET
    routes (quiz attempt / summary). On success the body is
    {"assignments": [...]}; on error there is NO `assignments` key.
    """
    return svc.list_assignments_detailed(instance=_instance(request))


@api
def search(request: Request) -> Any:
    query = request.query_params.get("q")
    if not query:
        raise ValueError("Query parameter 'q' is required.")
    return svc.search_courses(
        query,
        course=request.query_params.get("course"),
        limit=_int(request, "limit", 25),
        instance=_instance(request),
    )


@api
def calendar_ics(request: Request) -> Any:
    """Subscribable iCal feed. Calendar apps cannot log in, so access is a
    bearer token (LECTERN_ICAL_TOKEN) in the URL: treat the URL like a password.
    401 on a missing/wrong token (also when the feed is not configured)."""
    expected = os.environ.get("LECTERN_ICAL_TOKEN", "")
    given = request.query_params.get("token", "")
    if not expected or not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(401, "Invalid or missing calendar token.")
    instance = _instance(request)
    now = int(time.time())
    events = svc.get_calendar_events(start=now - 30 * 86400, end=now + 180 * 86400, instance=instance)
    body = format_ical_feed(events, instance)
    return Response(
        body,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="lectern-{instance}.ics"',
            "Cache-Control": "max-age=900",
        },
    )


@api
def calendar_subscription(request: Request) -> Any:
    """The feed URL for the dashboard's Subscribe button (this app is local-only,
    so handing the feed token to its own frontend is fine)."""
    token = os.environ.get("LECTERN_ICAL_TOKEN", "")
    if not token:
        return {"configured": False, "url": None}
    qs = urlencode({"instance": _instance(request), "token": token})
    return {"configured": True, "url": f"{request.base_url}api/calendar.ics?{qs}"}


@api
def preferences_get(request: Request) -> Any:
    return svc.get_user_preferences(instance=_instance(request))


async def preferences_post(request: Request) -> Response:
    """Body: {"preferences": [{"name": ..., "value": ...}]}. Returns the service's
    applied/rejected split unchanged."""
    try:
        body = await request.json()
        prefs = body["preferences"]
        if not isinstance(prefs, list) or not all(
            isinstance(p, dict) and "name" in p and "value" in p for p in prefs
        ):
            raise ValueError
    except Exception:
        return JSONResponse(
            {"error": 'Body must be JSON like {"preferences": [{"name": "...", "value": "..."}]}.'},
            status_code=400,
        )
    try:
        result = await run_in_threadpool(svc.update_user_preferences, prefs, _instance(request))
    except Exception as exc:
        return _error_response(exc)
    return JSONResponse(result)


MAX_UPLOAD_BYTES = 50 * 1024 * 1024


async def assignment_submit(request: Request) -> Response:
    """Turn in an assignment (WRITES to Moodle). Two body shapes, no multipart
    parser needed:
      - JSON  {"text": "...", "finalize": true}            -> online-text submission
      - any other Content-Type: the raw file bytes as the body, with
        ?filename=<name>&finalize=<bool>                    -> file submission
    Without finalize it is saved as a draft. accept_statement=true agrees to the
    assignment's statement, which comes back as status "statement_required".
    Returns the service's {status, submission_id, warnings} unchanged."""
    try:
        assignment_id = _path_id(request, "id")
        instance = _instance(request)
        if request.headers.get("content-type", "").split(";")[0].strip() == "application/json":
            body = await request.json()
            text = body.get("text") if isinstance(body, dict) else None
            if not isinstance(text, str):
                raise ValueError('JSON body must be like {"text": "...", "finalize": true}.')
            finalize = body.get("finalize") is True
            result = await run_in_threadpool(svc.submit_assignment_text, assignment_id, text, finalize, instance, body.get("accept_statement") is True)
            return JSONResponse(result)
        filename = Path(request.query_params.get("filename", "")).name
        if not filename:
            raise ValueError("Query parameter 'filename' is required for file uploads.")
        declared = int(request.headers.get("content-length") or 0)
        if declared > MAX_UPLOAD_BYTES:
            return JSONResponse({"error": "File is larger than the 50 MB limit."}, status_code=413)
        data = await request.body()
        if not data:
            raise ValueError("Empty file.")
        if len(data) > MAX_UPLOAD_BYTES:
            return JSONResponse({"error": "File is larger than the 50 MB limit."}, status_code=413)
        finalize = _bool(request, "finalize", False)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / filename
            path.write_bytes(data)
            result = await run_in_threadpool(svc.submit_assignment_file, assignment_id, str(path), filename, finalize, instance,
                                             _bool(request, "accept_statement", False))
        return JSONResponse(result)
    except Exception as exc:
        return _error_response(exc)


@api
def message_conversations(request: Request) -> Any:
    """GET /api/messages/conversations

    Messaging is switched off on both instances, so Moodle answers
    `[disabled]`. That is a STATE, not a failure: return 200 with an
    `enabled: false` so the view can say so and stop, rather than a 400
    that renders as an error banner on a nav item that can never work.
    """
    try:
        return svc.list_conversations(instance=_instance(request),
                                      limit=_int(request, "limit", 50))
    except MoodleError as exc:
        from .errors import explain, is_disabled_feature
        if is_disabled_feature(exc):
            return JSONResponse({"conversations": [], "enabled": False,
                                 "message": explain(exc)})
        raise


@api
def conversation_messages(request: Request) -> Any:
    return svc.get_messages(
        conversation_id=_path_id(request, "id"), limit=_int(request, "limit", 50), instance=_instance(request)
    )


@api
def message_read(request: Request) -> Any:
    return {"ok": svc.mark_message_read(message_id=_path_id(request, "id"), instance=_instance(request))}


@api
def healthz(request: Request) -> Any:
    payload = health.get_health(_instance(request))
    status_code = 503 if payload["status"] == "unhealthy" else 200
    return JSONResponse(payload, status_code=status_code)


def health_page(request: Request) -> Response:
    """Keep the old URL while sharing the dashboard shell."""
    if not svc.list_instances():
        return HTMLResponse((STATIC_DIR / "index.html").read_text())
    instance = request.query_params.get("instance")
    query = "?" + urlencode({"i": instance}) if instance else ""
    return Response(status_code=302, headers={"Location": "/#/health" + query})


@api
def health_overview(request: Request) -> Response:
    """Return health data even for an unhealthy status so the page can explain it."""
    try:
        return JSONResponse(health.get_health(_instance(request)), headers={"Cache-Control": "no-store"})
    except Exception:
        return JSONResponse({"error": "Unable to load health checks."}, status_code=500)


@api
def file_proxy(request: Request) -> Any:
    file_url = request.query_params.get("file_url")
    if not file_url:
        raise ValueError("Query parameter 'file_url' is required.")
    # download_file validates that file_url points at this instance's origin and
    # appends the token itself; nothing about the token is visible here.
    content = get_instance(_instance(request)).download_file(file_url)

    name = unquote(Path(urlparse(file_url).path).name) or "file"
    guessed = mimetypes.guess_type(name)[0]
    is_pdf = guessed == "application/pdf" or content[:4] == b"%PDF"
    media_type = "application/pdf" if is_pdf else (guessed or "application/octet-stream")
    return Response(
        content,
        media_type=media_type,
        headers={
            # Inline only for PDFs so the browser viewer opens them; everything
            # else downloads rather than rendering in this origin.
            "Content-Disposition": f"{'inline' if is_pdf else 'attachment'}; filename*=UTF-8''{quote(name)}",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, no-store",
        },
    )


# --- Token-probe health endpoint -------------------------------------------
#
# Lightweight reader of the Moodle token state file written by
# `moodle_service.probe_moodle_token` (refreshed by the background task
# in app.py's lifespan). The lectern UI's expiry banner calls this on
# every navigation; `/healthz` reads from
# the same file — keeping the probe logic
# in one place (`moodle_service.probe_moodle_token`) and the readers in
# two: this endpoint for the dashboard, /healthz for uptime monitoring.
#
# 200 always: a missing probe state file isn't an error — it just means
# the background task hasn't run yet (or this instance was never
# configured). The banner logic checks `status` itself.
@api
def health_token(request: Request) -> Any:
    state = svc._load_token_state()  # module-private reader; intentional
    instance = _instance(request)
    entry = state.get(instance)
    if entry is None or entry.get("connectionRevision") != connection_revision(instance):
        return {"status": "unknown", "lastCheckedAt": None, "details": "No probe has run yet.", "httpStatus": None, "instance": instance}
    return {**entry, "instance": instance}


routes = [
    Route("/", index_redirect),
    Route("/api/instances", instances),
    Route("/api/instance-base-url", instance_base_url_get),
    Route("/api/site-info", site_info),
    Route("/api/setup/list", setup_list),
    Route("/api/setup/sign-out", async_api(login_link.sign_out), methods=["POST"]),
    Route("/api/setup/login-link/start", async_api(login_link.start), methods=["POST"]),
    Route("/api/setup/login-link/connect", async_api(login_link.connect), methods=["POST"]),
    Route("/setup", setup_page),
    Route("/api/todo", todo),
    Route("/api/deadlines", deadlines),
    Route("/api/calendar", calendar),
    Route("/api/calendar.ics", calendar_ics),
    Route("/api/calendar/subscription", calendar_subscription),
    Route("/api/grades", grades),
    Route("/api/courses", courses),
    Route("/api/courses/activity", course_activity),
    Route("/api/courses/{cmid}/activity", course_activity),
    Route("/api/courses/nav", course_navigation),
    Route("/api/courses/{id}/favourite", course_set_favourite, methods=["POST"]),
    Route("/api/courses/{id}/contents", course_contents),
    Route("/api/courses/{id}/progress", course_progress),
    Route("/api/courses/{id}/state", course_activity_state),
    Route("/api/courses/{id}/announcements", course_announcements),
    Route("/api/courses/{id}/forums", course_forums),
    Route("/api/forums/{id}/discussions", forum_discussions),
    Route("/api/forums/{id}/discussions", forum_add_discussion, methods=["POST"]),
    Route("/api/discussions/{id}/posts", discussion_posts),
    Route("/api/discussions/{id}/posts", discussion_add_post, methods=["POST"]),
    Route("/api/discussions/{id}/mute", discussion_mute, methods=["POST"]),
    Route("/api/discussions/{id}/unmute", discussion_unmute, methods=["POST"]),
    Route("/api/resolve-quiz-instance", resolve_quiz_instance_route),
    Route("/api/quizzes", quizzes),
    Route("/api/quizzes/results", quiz_results),
    Route("/api/quizzes/state", quiz_states),
    Route("/api/quizzes/access", quiz_access),
    Route("/api/quizzes/{id}/attempts", quiz_start_attempt, methods=["POST"]),
    Route("/api/quizzes/attempts/{attemptid}", quiz_save_attempt, methods=["PATCH"]),
    Route("/api/quizzes/attempts/{attemptid}", quiz_get_attempt),
    Route("/api/quizzes/attempts/{attemptid}/summary", quiz_attempt_summary),
    Route("/api/quizzes/attempts/{attemptid}/review", quiz_attempt_review),
    Route("/api/quizzes/attempts/{attemptid}/view", quiz_attempt_view),
    Route("/api/progress/activity", activity_progress),
    Route("/api/feedback/course", feedback_overview),
    Route("/api/submissions/course", submissions_overview),
    Route("/api/social/course", social_overview),
    # --- the write surface (wave 3) ---
    Route("/api/polls/course", poll_choices),
    Route("/api/polls/{cmid}", poll_options),
    Route("/api/polls/{cmid}/vote", poll_vote, methods=["POST"]),
    Route("/api/activities/{cmid}/annotations", annotation_overview),
    Route("/api/activities/{cmid}/complete", activity_complete, methods=["POST"]),
    Route("/api/activities/{cmid}/comments", activity_comment, methods=["POST"]),
    Route("/api/activities/{cmid}/rating", activity_rating, methods=["POST"]),
    Route("/api/activities/{cmid}/contributions", contribution_status),
    Route("/api/notes", course_note, methods=["POST"]),
    Route("/api/forums/posts/{postid}/favourite", forum_post_favourite, methods=["POST"]),
    Route("/api/workshops/{cmid}/submit", workshop_submit, methods=["POST"]),
    Route("/api/journals/{cmid}/entry", journal_entry, methods=["POST"]),
    Route("/api/databases/{cmid}/entries", database_entry, methods=["POST"]),
    Route("/api/glossaries/{cmid}/entries", glossary_entry, methods=["POST"]),
    Route("/api/wikis/{cmid}/pages", wiki_page, methods=["POST"]),
    Route("/api/assignments/{cmid}/withdraw", assignment_withdraw, methods=["POST"]),
    Route("/api/questionnaires/{cmid}/submit", questionnaire_submit, methods=["POST"]),
    Route("/api/messages/overview", messaging_overview),
    Route("/api/messages/people", message_people),
    Route("/api/messages/direct", message_direct, methods=["POST"]),
    Route("/api/messages/contacts", message_contact, methods=["POST"]),
    Route("/api/messages/conversations/{id}", message_conversation, methods=["POST"]),
    Route("/api/messages/conversations/{id}/favourite", message_favourite, methods=["POST"]),
    Route("/api/discussions/{id}/reply", discussion_reply, methods=["POST"]),
    Route("/api/moodle-file", moodle_file),
    Route("/api/quizzes/attempts/{attemptid}/submit", quiz_submit_attempt, methods=["POST"]),
    Route("/api/notifications", notifications),
    Route("/api/notifications/mark-all-read", notifications_mark_all_read, methods=["POST"]),
    Route("/api/messages/conversations", message_conversations),
    Route("/api/messages/conversations/{id}", conversation_messages),
    Route("/api/messages/{id}/read", message_read, methods=["POST"]),
    Route("/api/assignments", assignments),
    Route("/api/assignments/detail", assignments_detail),
    Route("/api/assignments/{id}/submit", assignment_submit, methods=["POST"]),
    Route("/api/search", search),
    Route("/api/preferences", preferences_get, methods=["GET"]),
    Route("/api/preferences", preferences_post, methods=["POST"]),
    Route("/api/files/proxy", file_proxy),
    Route("/healthz", healthz),
    Route("/health", health_page),
    Route("/api/health", health_overview),
    Route("/api/health/token", health_token),
    Mount("/static", app=StaticFiles(directory=STATIC_DIR), name="static"),
    Mount("/", app=StaticFiles(directory=STATIC_DIR, html=True), name="index"),
]


class NoCacheStaticMiddleware:
    """Strip the browser's default cache for static-asset responses so
    a freshly-restarted lectern-web always serves the latest JS/CSS/HTML.
    Without this, a user who pulled + restarted would still see stale
    UI from their browser's disk cache (Chromium aggressively caches
    static assets even without explicit headers), and the new code
    wouldn't take effect until a hard refresh. The dashboard is
    local-only and the static assets are tiny, so no-cache is fine.

    Scoped to non-`/api/` paths so API routes that legitimately set
    Cache-Control (e.g. /api/calendar.ics with max-age=900) keep their
    header.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                # Drop any existing Cache-Control so we don't conflict.
                headers = [(k, v) for (k, v) in headers if k.lower() != b"cache-control"]
                # Always no-store so every page load re-fetches the
                # static assets. This trades a few KB of re-download
                # per refresh for guaranteed-fresh code.
                headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


app = Starlette(routes=routes)
app.add_middleware(NoCacheStaticMiddleware)


# --- Background Moodle token probe -----------------------------------------
#
# The dashboard's expiry banner (and `/api/health/token` for /healthz to read)
# need an up-to-date answer to "is the token for instance X still valid?",
# without waiting for a user request to discover a 401. Probing every
# request would be wasteful (~5 req/s sustained); running it on startup +
# every 5 minutes is plenty given the existing 60s in-memory/file cache in
# `moodle_service.probe_moodle_token`. A dedicated task thread is enough —
# no extra process needed — and survives a web app restart because the
# probe persists its result to `~/.config/lectern/moodle-token-state.json`.

BACKGROUND_PROBE_INTERVAL_SECONDS = 5 * 60


async def _probe_all_instances_once() -> None:
    # run_in_threadpool because probe_moodle_token does a blocking httpx
    # call — same reasoning as every sync route handler in this file, just
    # invoked from the async lifespan/background-task context instead of a
    # request handler.
    for name in list_instance_names():
        try:
            await run_in_threadpool(svc.probe_moodle_token, name, force=True)
        except Exception:
            # A probe failure is itself recorded as a result (status
            # "unknown"/"missing") by probe_moodle_token's own error
            # handling; this except is only for something going wrong
            # outside that (e.g. the state file's directory isn't
            # writable) — don't let one bad instance kill the loop for
            # the others, or crash the whole background task.
            logger.exception("Background probe of instance %r failed unexpectedly.", name)


async def _background_token_prober() -> None:
    while True:
        await asyncio.sleep(BACKGROUND_PROBE_INTERVAL_SECONDS)
        await _probe_all_instances_once()


@contextlib.asynccontextmanager
async def _token_probe_lifespan(app: Starlette):
    await _probe_all_instances_once()  # probe once at startup, before serving
    task = asyncio.create_task(_background_token_prober())
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


app.router.lifespan_context = _token_probe_lifespan


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("LECTERN_WEB_PORT", "8812")))


if __name__ == "__main__":
    main()
