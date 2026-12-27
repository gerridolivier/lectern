"""MCP server exposing read access to Moodle sites."""
from __future__ import annotations

import base64
import io
import os
from typing import Any, Optional

from mcp.server.fastmcp import FastMCP
from mcp.types import Icon, ImageContent

from . import moodle_service
from . import modules
from .instances import get_instance
from .moodle_service import DEFAULT_INSTANCE
from .util import html_to_text

_BOOKS_ICON = Icon(
    src="data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAxMDAgMTAwIj48dGV4dCB4PSI1MCIgeT0iNzUiIGZvbnQtc2l6ZT0iODAiIHRleHQtYW5jaG9yPSJtaWRkbGUiPvCfk5o8L3RleHQ+PC9zdmc+",
    mimeType="image/svg+xml",
)

# Surfaced to the model once per session as the server's instructions. Tool
# docstrings alone don't answer "which tool do I reach for", and the answer is
# genuinely non-obvious here (see the gradebook note). Keep this short — it is
# paid on every session forever.
INSTRUCTIONS = """\
Read/write access to the user's Moodle site.

Routing — pick by what is being asked, not by Moodle's own vocabulary:

- Any mark, score, result, "how did I do", "did I pass" -> get_grades.
  The gradebook is where ALL marks live. Most are manually-entered columns
  (tutorial tests, tuts, practicals, semester marks) that are NOT quiz or
  assignment activities, so list_quizzes and list_assignments will not find
  them. Lecturers name them inconsistently — "TT2", "Tut Test 4 (out of 10)",
  "Tutorial test 1", "Tut 2 (2024)" are all the same kind of thing. Fetch the
  gradebook and match loosely rather than guessing an activity type.
  Never report a missing mark as "not marked yet" — that is an inference and
  often wrong. A mark can be absent because the lecturer hid it, because it
  was dropped from the total, or because Moodle failed to render it, while
  the mark itself exists. get_grades already chases quizzes into their
  attempt review; rows it recovered carry `grade_source`, and rows still
  empty carry `grade_status` stating where it looked and what it found. Say
  what `grade_status` says.
- "What do I still have to do / what's due" -> get_todo (outstanding only).
- "Where is X explained / where do I find X" -> search_courses, then
  read_course_file on a result. Course material only, not marks.
- Quiz open/close dates, attempts remaining -> list_quizzes.
- One attempt in depth -> get_quiz_attempt_data (what's saved, while the
  quiz is still open), get_quiz_attempt_summary (what's left to answer,
  also open-only), get_quiz_attempt_review (the graded review — the only
  one of the three that still works after the quiz closes). These take an
  `attempt_id`, or a `quiz` name plus an optional `attempt` number.
  view_quiz_attempt marks an attempt viewed, so treat it as a write.
- Notification settings, muting a forum thread -> update_user_preferences /
  mute_forum_discussion.
- "All announcements", across courses -> get_all_announcements.
- "Bookmark / star this course" -> set_course_favourite.
- "csv grades" -> export_grades_csv (the export from a live gradebook, not a
  snapshot).
- "My calendar event" (add, change, remove) -> add_calendar_event /
  update_calendar_event (new id) / delete_calendar_event.
- "My completion" across courses -> get_completion_overview.
- "Mark notification as read" -> mark_notification_read /
  mark_all_notifications_read; forum posts -> mark_discussion_read /
  mark_forum_read.
- "Rubric" -> get_assignment_rubric.
- "Search my messages" -> search_messages.
- "Subscribe to a forum" -> set_forum_subscription.
- "What feedback did I get" on an assignment -> get_submission_status.
- "Is this assignment handed in / graded / what did I score" across every
  course -> list_assignments_detailed (due date, submitted, mark, feedback
  per assignment, due-date sorted). For one assignment use
  get_submission_status.
- "What does this Page/Book/Forum/Choice say" -> get_activity_content, with
  the course-module id (the `id` of a module in get_course_contents, NOT the
  activity's own id).
- "How is the site organised / what courses exist" -> get_course_navigation
  (every category, the recent courses, Moodle's timeline). It is not the
  enrolled list — use list_courses for that.

course_id accepts a course code or name fragment ("CS101", "Computer
Science") as well as a numeric id; ambiguous input lists the candidates.
get_grades, list_assignments, list_quizzes and get_quiz_results cover all
enrolled courses when it is omitted; get_course_contents, get_course_progress,
list_forums and get_announcements need one course and must be called per
course.

Often disabled on Moodle sites (when a call is refused, say so rather than
retrying): Moodle global search
(search_courses is a client-side substitute), messaging, and completion
tracking for students — `core_completion_get_course_completion_status` answers
[cannotviewreport] / [nocriteriaset], so there is no reliable "have I done
this activity" signal. get_activity_content covers only page, url, book,
resource, label, forum, wiki, data, lesson, assign, choice, scorm, workshop,
h5pactivity and journal; quiz, folder, lti and questionnaire are not
supported and answer "Unsupported activity type".
"""

# Local usage (Claude Desktop, Claude Code, other MCP clients) runs stdio and
# never sets this. Only the remote mode sets LECTERN_TRANSPORT=streamable-http,
# which is also the only case that needs OAuth.
_TRANSPORT = os.environ.get("LECTERN_TRANSPORT", "stdio")

_auth_provider = None
_auth_settings = None
if _TRANSPORT == "streamable-http":
    from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions

    from .auth import LecternAuthProvider

    _issuer_url = os.environ["LECTERN_ISSUER_URL"]
    _resource_url = os.environ.get("LECTERN_RESOURCE_URL", _issuer_url.rstrip("/") + "/mcp")
    _auth_provider = LecternAuthProvider()
    _auth_settings = AuthSettings(
        issuer_url=_issuer_url,
        resource_server_url=_resource_url,
        required_scopes=["lectern"],
        client_registration_options=ClientRegistrationOptions(
            enabled=True,
            valid_scopes=["lectern"],
            default_scopes=["lectern"],
        ),
        revocation_options=RevocationOptions(enabled=True),
    )

mcp = FastMCP(
    "Lectern",
    instructions=INSTRUCTIONS,
    website_url="https://school.example.edu",
    icons=[_BOOKS_ICON],
    host=os.environ.get("LECTERN_HOST", "127.0.0.1"),
    port=int(os.environ.get("LECTERN_PORT", "8811")),
    auth_server_provider=_auth_provider,
    auth=_auth_settings,
)

if _auth_provider is not None:
    mcp.custom_route("/login", methods=["GET", "POST"])(_auth_provider.handle_login)


@mcp.tool()
def list_instances() -> list[str]:
    """List the configured Moodle instance names (e.g. 'school', 'college')."""
    return moodle_service.list_instances()


@mcp.tool()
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
    return moodle_service.mute_forum_discussion(discussion_id=discussion_id, forum_id=forum_id, instance=instance)


@mcp.tool()
def unmute_forum_discussion(
    discussion_id: int, forum_id: int, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Unmute a forum discussion thread previously muted with
    mute_forum_discussion — resume notifications for new posts/replies."""
    return moodle_service.unmute_forum_discussion(discussion_id=discussion_id, forum_id=forum_id, instance=instance)


@mcp.tool()
def get_enrollment_methods(course: Any, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """List the self-enrolment methods open on a course (by numeric id, code or
    name fragment): [{id, type, name, required_key, sortorder}]. required_key
    is true when an enrolment key is needed, null if the site did not say.
    Empty list = self-enrolment is not available. Read-only."""
    return moodle_service.get_enrollment_methods(course=course, instance=instance)


@mcp.tool()
def self_enroll_in_course(course: Any, password: Optional[str] = None, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Enrol the logged-in user in a course via self-enrolment, with the
    enrolment key if one is required. This action enrolls you in the course
    immediately. To leave, use the standard Moodle UI; there's no `unenroll`
    tool yet. Only on an explicit user request. Never raises: returns
    {"status": "enrolled", "course_id": N} or {"status": "error", "reason": ...}."""
    return moodle_service.self_enroll_in_course(course=course, password=password, instance=instance)


@mcp.tool()
def get_user_profile(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Get the logged-in user's profile (name, email, city, country, ...) plus
    'editable_fields', the fields update_user_profile will accept for this
    instance's auth plugin. Read-only and safe."""
    return moodle_service.get_user_profile(instance=instance)


@mcp.tool()
def update_user_profile(updates: dict[str, Any], instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Change the logged-in user's profile fields, e.g. {"city": "Springfield"}.
    WRITES to Moodle immediately and cannot be undone from here. Only on an
    explicit user request. Call get_user_profile first: only its
    'editable_fields' are accepted (never username or idnumber).

    Returns 'applied' (field names sent) and 'rejected' ([{field, reason}]) —
    always check 'rejected' before telling the user it worked."""
    return moodle_service.update_user_profile(updates=updates, instance=instance)


@mcp.tool()
def get_user_preferences(instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Get the logged-in user's Moodle preferences (notification settings,
    message processor toggles, etc.). Use this before update_user_preferences
    to see current keys/values."""
    return moodle_service.get_user_preferences(instance=instance)


@mcp.tool()
def update_user_preferences(preferences: list[dict[str, str]], instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Update one or more of the logged-in user's Moodle preferences, e.g. to
    quiet down notifications. Each item is {"name": <preference key>, "value":
    <new value>}. Call get_user_preferences first to see valid keys/current
    values — preference names follow Moodle's internal notification-provider
    naming (e.g. 'message_provider_mod_forum_posts_enabled').

    Returns 'applied' (confirmed written), 'unchanged' (already had that value)
    and 'rejected' (silently dropped by Moodle) — always check 'rejected' before telling the user it worked."""
    return moodle_service.update_user_preferences(preferences=preferences, instance=instance)


@mcp.tool()
def list_courses(instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """List the courses the logged-in user is enrolled in on a given instance."""
    return moodle_service.list_courses(instance=instance)


@mcp.tool()
def get_course_contents(course_id: Any, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Get the section/module structure of a course: topics, resources, links, and files."""
    return moodle_service.get_course_contents(course_id=course_id, instance=instance)


MAX_TEXT_PAGES = 30
MAX_TEXT_CHARS = 60_000


def _capped(text: str, hint: str) -> str:
    if len(text) <= MAX_TEXT_CHARS:
        return text
    return f"{text[:MAX_TEXT_CHARS]}\n\n[Truncated at {MAX_TEXT_CHARS} characters. {hint}]"


@mcp.tool()
def read_course_file(
    file_url: str, start_page: int = 1, max_pages: int = 20, instance: str = DEFAULT_INSTANCE
) -> str:
    """Download and read the text content of a course file (PDF or plain text),
    e.g. a tutorial sheet or lecture note. Get the file_url from get_course_contents'
    'files' field on a module.

    Long PDFs come back in parts: start_page is 1-indexed, at most 30 pages per
    call. The text ends with a note naming the next start_page when there is more.

    Note: PDFs come back as plain extracted text (via pypdf), which loses
    layout/formulas/diagrams. For math-heavy or diagram-heavy files, use
    read_course_file_as_images instead, which renders pages as images the
    model can actually read visually."""
    client = get_instance(instance)
    content = client.download_file(file_url)

    if file_url.lower().split("?")[0].endswith(".pdf") or content[:4] == b"%PDF":
        from pypdf import PdfReader
        import io

        reader = PdfReader(io.BytesIO(content))
        total = len(reader.pages)
        first = max(start_page, 1) - 1
        if total and first >= total:
            return f"[This file has {total} pages; there is no page {start_page}.]"
        last = min(first + min(max(max_pages, 1), MAX_TEXT_PAGES), total)
        parts: list[str] = []
        size = 0
        for i in range(first, last):
            part = f"[Page {i + 1}]\n{reader.pages[i].extract_text() or ''}"
            if parts and size + len(part) > MAX_TEXT_CHARS:
                last = i
                break
            size += len(part)
            parts.append(_capped(part, "The rest of this page is left out; read_course_file_as_images can show it."))
        if last < total:
            parts.append(f"[Pages {first + 1}-{last} of {total}. Call again with start_page={last + 1} for more.]")
        return "\n\n".join(parts)

    try:
        return _capped(content.decode("utf-8"), "The rest of this file is left out.")
    except UnicodeDecodeError:
        return f"[Unsupported binary file, {len(content)} bytes, cannot extract text]"


MAX_RENDERED_PAGES = 8


@mcp.tool()
def read_course_file_as_images(
    file_url: str, instance: str = DEFAULT_INSTANCE, start_page: int = 1, max_pages: int = MAX_RENDERED_PAGES
) -> list[ImageContent]:
    """Render a PDF course file's pages as images (one per page) so the model can
    read layout, formulas, and diagrams directly, instead of lossy extracted text.
    Use this over read_course_file for math-heavy or diagram-heavy documents.

    start_page is 1-indexed. Capped at MAX_RENDERED_PAGES per call (default 8) to
    avoid blowing up context on long documents — call again with a later
    start_page for more."""
    client = get_instance(instance)
    content = client.download_file(file_url)

    try:
        import pypdfium2 as pdfium
    except ImportError as e:
        raise RuntimeError(
            "PDF image rendering is not installed on this deployment; use "
            "read_course_file for text instead."
        ) from e

    doc = pdfium.PdfDocument(content)
    try:
        first = max(start_page - 1, 0)
        # MAX_RENDERED_PAGES is the ceiling, not just the default — max_pages
        # is caller-supplied, and honouring max_pages=200 would deliver exactly
        # the context blow-up this cap exists to prevent.
        last = min(first + min(max_pages, MAX_RENDERED_PAGES), len(doc))
        images = []
        for i in range(first, last):
            page = doc[i]
            bitmap = page.render(scale=150 / 72)
            try:
                buf = io.BytesIO()
                bitmap.to_pil().save(buf, format="PNG")
                images.append(ImageContent(type="image", data=base64.b64encode(buf.getvalue()).decode("ascii"), mimeType="image/png"))
            finally:
                bitmap.close()
                page.close()
        return images
    finally:
        doc.close()


@mcp.tool()
def list_assignments(course_id: Any = None, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """List assignments (with due dates) for one course, or all enrolled courses
    if course_id is omitted. Accepts a numeric id or part of a course code/name."""
    return moodle_service.list_assignments(course_id=course_id, instance=instance)


@mcp.tool()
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
    return moodle_service.get_grades(course_id=course_id, graded_only=graded_only, check_quizzes=check_quizzes, instance=instance)


@mcp.tool()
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
    return moodle_service.get_todo(days_ahead=days_ahead, include_overdue_days=include_overdue_days, instance=instance)


@mcp.tool()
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
    use read_course_file. Moodle's own global search is often disabled,
    so this is a client-side index."""
    return moodle_service.search_courses(query=query, course=course, limit=limit, instance=instance)


@mcp.tool()
def get_upcoming_deadlines(days_ahead: int = 14, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Get upcoming calendar deadlines/events (assignments, quizzes, etc.) across all courses."""
    return moodle_service.get_upcoming_deadlines(days_ahead=days_ahead, instance=instance)


@mcp.tool()
def get_calendar_events(
    start: Optional[int] = None,
    end: Optional[int] = None,
    course_ids: Optional[list[int]] = None,
    instance: str = DEFAULT_INSTANCE,
) -> list[dict[str, Any]]:
    """Get calendar events (assignment due dates, quiz open/close, course, user
    and site events) between two epoch-second timestamps, sorted by start time.
    Defaults: start = now - 7 days, end = now + 60 days, course_ids = all enrolled.
    Example: get_calendar_events() for the next two months of everything."""
    return moodle_service.get_calendar_events(start=start, end=end, course_ids=course_ids, instance=instance)


@mcp.tool()
def submit_assignment_text(
    assignment_id: int, text: str, finalize: bool = False, accept_statement: bool = False,
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Save a plain-text assignment answer as a DRAFT (WRITES to Moodle; only on
    an explicit request). Replaces the earlier typed answer. assignment_id is the
    'id' from list_assignments. finalize=True hands it in, which usually can't be
    undone: only when the user clearly asked to hand it in. accept_statement=True
    only after the user has read and agreed to the statement returned as
    status 'statement_required'. Returns {status: draft|submitted|failed|
    statement_required, submission_id, warnings}, as Moodle reports it."""
    return moodle_service.submit_assignment_text(
        assignment_id=assignment_id, text=text, finalize=finalize, accept_statement=accept_statement, instance=instance
    )


@mcp.tool()
def submit_assignment_file(
    assignment_id: int,
    file_path: str,
    filename: Optional[str] = None,
    finalize: bool = False,
    accept_statement: bool = False,
    instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """Save a local file as a DRAFT assignment submission (WRITES to Moodle; only
    on an explicit request). Other files stay, but one with the same name is
    replaced, as is the only file when just one is allowed. finalize,
    accept_statement and the result work as in submit_assignment_text."""
    return moodle_service.submit_assignment_file(
        assignment_id=assignment_id, file_path=file_path, filename=filename, finalize=finalize,
        accept_statement=accept_statement, instance=instance
    )


@mcp.tool()
def hand_in_assignment(
    assignment_id: int, accept_statement: bool = False, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Hand in the draft already saved in Moodle, as it is (WRITES to Moodle).
    Usually can't be undone: only when the user clearly asked to hand it in.
    accept_statement and the result work as in submit_assignment_text."""
    return moodle_service.hand_in_assignment(
        assignment_id=assignment_id, accept_statement=accept_statement, instance=instance
    )


@mcp.tool()
def list_conversations(instance: str = DEFAULT_INSTANCE, limit: int = 50) -> list[dict[str, Any]]:
    """List the user's recent direct-message conversations (newest first), with
    the other party, last message and unread count. 'id' is what get_messages takes."""
    return moodle_service.list_conversations(instance=instance, limit=limit)


@mcp.tool()
def get_messages(conversation_id: int, limit: int = 50, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Get messages in a conversation (from list_conversations), oldest first,
    up to the `limit` most recent. Message ids feed mark_message_read."""
    return moodle_service.get_messages(conversation_id=conversation_id, limit=limit, instance=instance)


@mcp.tool()
def mark_message_read(message_id: int, instance: str = DEFAULT_INSTANCE) -> bool:
    """Mark a received direct message as read (only when the user asks).
    Returns True on success. There is no send or delete tool."""
    return moodle_service.mark_message_read(message_id=message_id, instance=instance)


@mcp.tool()
def list_forums(course_id: int, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """List forums in a course, including the announcements forum (type 'news')."""
    return moodle_service.list_forums(course_id=course_id, instance=instance)


@mcp.tool()
def get_forum_discussions(forum_id: int, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """List discussion threads in a forum. The returned 'id' and 'forum_id'
    are what mute_forum_discussion / unmute_forum_discussion take."""
    return moodle_service.get_forum_discussions(forum_id=forum_id, instance=instance)


@mcp.tool()
def get_discussion_posts(
    discussion_id: int, limit: int = 20, instance: str = DEFAULT_INSTANCE
) -> list[dict[str, Any]]:
    """Get the newest posts in a forum discussion thread, newest first, including
    message text. Exactly `limit` posts back means there may be older ones,
    including the opening post: call again with a higher limit."""
    return moodle_service.get_discussion_posts(discussion_id=discussion_id, limit=limit, instance=instance)


@mcp.tool()
def get_announcements(course_id: int, limit: int = 20, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Get a course's newest announcements, newest first (shortcut for the course's
    'news' forum discussions). Exactly `limit` back means there may be older ones:
    call again with a higher limit."""
    return moodle_service.get_announcements(course_id=course_id, limit=limit, instance=instance)


@mcp.tool()
def get_notifications(limit: int = 20, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Get the logged-in user's recent notifications (assignment reminders,
    forum digests, grading notices, etc.)."""
    return moodle_service.get_notifications(limit=limit, instance=instance)


@mcp.tool()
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
    return moodle_service.list_quizzes(course_id=course_id, include_grades=include_grades, instance=instance)


@mcp.tool()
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
    return moodle_service.get_quiz_results(quiz=quiz, course_id=course_id, include_questions=include_questions, instance=instance)


@mcp.tool()
def get_quiz_attempt_data(
    attempt_id: Any = None, quiz: Any = None, attempt: Any = None,
    include_html: bool = False, instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """mod_quiz_get_attempt_data — the live state of ONE quiz attempt: every
    question and what the user has saved so far.

    Needs the quiz window to be OPEN. After it closes Moodle refuses the
    call ("not allowed to attempt this quiz at this time") — that is Moodle
    gating the attempt screen, not a bad id. For a closed quiz use
    get_quiz_attempt_review instead.

    Identify the attempt by `attempt_id`, or by `quiz` (an id or a name
    fragment like "Week 11") plus optionally `attempt` (1-based number,
    default the latest). Question HTML is omitted unless include_html=True
    because each question carries 5-31 KB of rendered form markup.
    """
    return moodle_service.get_quiz_attempt_data(
        attempt_id=attempt_id, quiz=quiz, attempt=attempt,
        include_html=include_html, instance=instance,
    )


@mcp.tool()
def view_quiz_attempt(attempt_id: Any, page: int = 0, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """mod_quiz_view_attempt — tell Moodle the user has opened this attempt.

    WRITES: this is the call the quiz page makes when a learner opens an
    attempt. It fires the attempt-viewed event and sets the attempt's
    current page to `page` — passing a page you haven't unlocked on a
    sequential quiz raises "Out of sequence access". It does not touch
    answers, marks, or timemodified.

    Moodle returns only {status, warnings} from it — it is an event
    trigger, not a state read. For the attempt's actual state use
    get_quiz_attempt_data (which returns the `attempt` block) or
    list_quizzes. `page` is required by Moodle's validator; it defaults
    to the first page here.
    """
    return moodle_service.view_quiz_attempt(attempt_id=attempt_id, page=page, instance=instance)


@mcp.tool()
def get_quiz_attempt_review(
    attempt_id: Any, include_questions: bool = True,
    include_html: bool = False, instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """mod_quiz_get_attempt_review — the graded review of a FINISHED attempt:
    the mark, a per-question correct/partial/incorrect breakdown, and the
    overall feedback text.

    This keeps working after the quiz closes (unlike get_quiz_attempt_data
    and get_quiz_attempt_summary), so it is the call for "what did I score".
    Moodle refuses it on an attempt that is not yet finished.

    The mark frequently exists ONLY here — `sumgrades` stays null and the
    gradebook row stays empty — which is why get_grades chases it too.
    """
    return moodle_service.get_quiz_attempt_review(
        attempt_id=attempt_id, include_questions=include_questions,
        include_html=include_html, instance=instance,
    )


@mcp.tool()
def get_quiz_attempt_summary(
    attempt_id: Any, include_html: bool = False, instance: str = DEFAULT_INSTANCE,
) -> dict[str, Any]:
    """mod_quiz_get_attempt_summary — what is still outstanding on an attempt
    the user is still writing: per-question status plus `totalunanswered`.

    Needs the quiz window to be OPEN, like get_quiz_attempt_data. For a
    finished attempt use get_quiz_attempt_review instead.

    Read `totalunanswered` for "how much is left"; it is absent on some
    quizzes, where a null means the quiz has no such notion rather than
    that nothing is outstanding.
    """
    return moodle_service.get_quiz_attempt_summary(
        attempt_id=attempt_id, include_html=include_html, instance=instance,
    )


@mcp.tool()
def get_course_progress(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Activity completion for one course — which activities are ticked off and
    which are still outstanding, as Moodle's own progress tracking sees it.

    course_id accepts a numeric id or part of a course code/name. Note this
    reflects completion tracking, which lecturers must enable; a course with it
    switched off returns no activities rather than an error."""
    return moodle_service.get_course_progress(course_id=course_id, instance=instance)


# ---- HIGH-priority tools added 2026-09-22 ----

@mcp.tool()
def add_calendar_event(name: str, timestart: Any, timeduration: int = 0, description: str = "", instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Create a personal calendar event. WRITES to Moodle; only on an explicit
    request. timestart is an ISO-8601 string or epoch seconds; timeduration is
    seconds. Returns {"status": "created", "event_id"} or {"status": "error"}."""
    return moodle_service.add_calendar_event(name=name, timestart=timestart, timeduration=timeduration, description=description, instance=instance)


@mcp.tool()
def update_calendar_event(event_id: int, name: str, timestart: Any, timeduration: int = 0, description: str = "", instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Change a personal calendar event (only events you created). Moodle has
    no in-place update, so the event is recreated and gets a NEW id, which is
    returned. WRITES; only on an explicit request."""
    return moodle_service.update_calendar_event(event_id=event_id, name=name, timestart=timestart, timeduration=timeduration, description=description, instance=instance)


@mcp.tool()
def delete_calendar_event(event_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Delete a personal calendar event (id from get_calendar_events). WRITES;
    cannot be undone; only on an explicit request."""
    return moodle_service.delete_calendar_event(event_id=event_id, instance=instance)


@mcp.tool()
def get_submission_status(assignment_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Your own submission for an assignment plus grade and feedback: status
    ("not submitted" if none), submission_text, files, grading_status, grade,
    feedback_text, feedback_files. Missing fields are null."""
    return moodle_service.get_submission_status(assignment_id=assignment_id, instance=instance)


@mcp.tool()
def get_assignment_rubric(assignment_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The marking rubric for an assignment: criteria with their levels and
    scores. criteria is empty when the assignment has no rubric."""
    return moodle_service.get_assignment_rubric(assignment_id=assignment_id, instance=instance)


@mcp.tool()
def export_grades_csv(course_id: Any = None, instance: str = DEFAULT_INSTANCE) -> str:
    """Grades as a CSV string (columns: course_name, item_name, item_type,
    grade, max_grade, percentage, feedback_short, status). Read from the live
    gradebook at call time, not a snapshot. All courses when course_id is omitted."""
    return moodle_service.export_grades_csv(course_id=course_id, instance=instance)


@mcp.tool()
def set_forum_subscription(forum_id: int, subscribe: bool, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Subscribe to or unsubscribe from a forum's current discussions. WRITES;
    only on an explicit request. Moodle only supports this per discussion, so
    threads started later are not covered; check 'failed' in the result."""
    return moodle_service.set_forum_subscription(forum_id=forum_id, subscribe=subscribe, instance=instance)


@mcp.tool()
def mark_discussion_read(discussion_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Mark all posts in a forum discussion as read. Idempotent."""
    return moodle_service.mark_discussion_read(discussion_id=discussion_id, instance=instance)


@mcp.tool()
def mark_forum_read(forum_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Mark all posts in a forum as read. Idempotent."""
    return moodle_service.mark_forum_read(forum_id=forum_id, instance=instance)


@mcp.tool()
def mark_notification_read(notification_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Mark one notification (id from get_notifications) as read."""
    return moodle_service.mark_notification_read(notification_id=notification_id, instance=instance)


@mcp.tool()
def mark_all_notifications_read(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Mark all notifications as read. Returns {"marked": how many were unread}."""
    return moodle_service.mark_all_notifications_read(instance=instance)


@mcp.tool()
def search_messages(query: str, limit: int = 20, instance: str = DEFAULT_INSTANCE) -> Any:
    """Search your direct messages, newest first. Returns a list, or an error
    dict for an empty query. Messaging is disabled on some sites."""
    return moodle_service.search_messages(query=query, limit=limit, instance=instance)


@mcp.tool()
def set_course_favourite(course_id: int, favourite: bool = True, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Star (or un-star) a course so it is pinned in Moodle's course overview.
    Only on an explicit request. Numeric course id."""
    return moodle_service.set_course_favourite(course_id=course_id, favourite=favourite, instance=instance)


@mcp.tool()
def get_completion_overview(instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Activity completion across all enrolled courses, one row per tracked
    activity, most recently completed first. For one course use get_course_progress."""
    return moodle_service.get_completion_overview(instance=instance)


@mcp.tool()
def get_all_announcements(max_per_course: int = 5, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Announcements from every enrolled course in one list, newest first, at
    most max_per_course from each."""
    return moodle_service.get_all_announcements(max_per_course=max_per_course, instance=instance)


@mcp.tool()
def list_assignments_detailed(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Every assignment in every enrolled course with its due date, your own
    submission state and your mark — one flat list, sorted by due date
    (undated last).

    list_assignments gives the due date and the brief; this gives the
    STATE: handed in or not, graded or not, what it scored, what the
    lecturer said. Each entry is {cmid, instance, name, course, courseid,
    due, submitted, submitted_at, grade, maxgrade, feedback, state, url}.

    - `due` is epoch seconds (null when Moodle has no due date).
    - `state` is "graded" (Moodle has marked it), "submitted" (handed in,
      not marked yet), "draft" (saved, not handed in) or "not_submitted".
    - `grade` and `maxgrade` are null when Moodle does not say — a pass/fail
      assignment carries a mark but no maximum.
    - `cmid` is the course-module id; `instance` is the assignment's own id.

    An assignment Moodle refuses is skipped, not fatal: one inaccessible
    assignment never empties the list."""
    return moodle_service.list_assignments_detailed(instance=instance)


@mcp.tool()
def get_activity_content(
    cmid: int, instance: str = DEFAULT_INSTANCE, include_html: bool = False
) -> dict[str, Any]:
    """The CONTENT of one activity — the text of a Page, the brief of an
    Assignment, the options of a Choice, the intro of a Forum or Workshop.

    `cmid` is the COURSE-MODULE id (the `id` of a module in
    get_course_contents), NOT the activity's own id.

    Returns {cmid, modname, name, url, instance, content_html, text, meta}.
    `text` is the content flattened to plain text and is present whenever
    there is any content at all; `content_html` is Moodle's own markup.

    Only these activity types are supported: page, url, book, resource,
    label, forum, wiki, data, lesson, assign, choice, scorm, workshop,
    h5pactivity, journal. Anything else (quiz, folder, lti, questionnaire)
    answers {"status": "error", "reason": "Unsupported activity type ..."}.

    Moodle's markup is large, so `content_html` is omitted unless
    include_html=True; `text` is returned instead."""
    result = moodle_service.get_activity_content(cmid=cmid, instance=instance)
    if include_html or not isinstance(result, dict) or "content_html" not in result:
        return result
    result = dict(result)
    html = result.get("content_html")
    if html:
        result["text"] = result.get("text") or html_to_text(html)
    result["content_html"] = None
    return result


@mcp.tool()
def get_course_navigation(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The navigation tree: every Moodle category on the site, the recently
    used courses, and the enrolled courses on Moodle's own timeline.

    Returns {categories: [...], recent: [...], timeline: {"all": [...]}}.

    - `categories` is every category, flat, each with its `parentid` so the
      caller can rebuild the tree. Moodle exposes no course number and no
      visibility flag for a category, so `coursenumber` is "" and `visible`
      is True.
    - `recent` is Moodle's own recently-accessed list.
    - `timeline.all` is NOT the enrolled list: Moodle leaves hidden courses
      off the timeline (5 of the 10 enrolled courses on this account). Use
      list_courses for every enrolled course.

    Global search is often disabled and completion tracking often
    unusable for students, so this is often the only way to browse the site's
    course structure."""
    return moodle_service.get_course_navigation(instance=instance)


# ---------------------------------------------------------------------------
# Per-activity state (wave 2). Moodle's generic completion tracking is
# switched off for most of these courses, so "what have I actually done in
# this activity?" has to be answered per module family. These tools are the
# read-only surfaces for that.
# ---------------------------------------------------------------------------


@mcp.tool()
def get_course_activity_state(
    course_id: str, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """What the student has actually done in every activity of one course.

    Returns {status, course_id, activities: [...], counts: {...}, notes: [...]}.

    Each activity is {cmid, name, modname, state, detail, source}, where
    `state` is one of:

    - "graded" — Moodle has a mark for it
    - "submitted" — handed in, not marked yet
    - "completed" — finished, and no mark is expected
    - "in_progress" — started, not finished
    - "not_started" — nothing done yet
    - "unknown" — Moodle would not say

    `counts` tallies the six states, so "3 of 12 done" needs no counting on
    the caller's side. `detail` is one short human sentence (the mark, the
    pages viewed, the comments) and may be empty.

    "unknown" is a real answer, not a failure: there is no per-activity API
    for every activity type, and Moodle's own completion tracking is off for
    most of these courses."""
    return modules.overview.course_activity_state(course_id, instance=instance)


@mcp.tool()
def get_quiz_states(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Every quiz on the site with your best grade and whether it is open.

    Returns {status, quizzes: [...], notes: [...]}. Each quiz is
    {cmid, instance, course_id, course, name, best_grade, max_grade,
    attempts_used, open, access_summary, review_allowed}.

    `best_grade` is null when you have never attempted it, or when Moodle
    has no mark to give (a review the lecturer disabled has no retrievable
    mark — that is expected, roughly one finished attempt in seven).

    `access_summary` is one plain sentence: "Open until 12 Mar 2026",
    "Closed — the quiz window has passed", "No more attempts are allowed"."""
    return modules.overview.quiz_states(instance=instance)


@mcp.tool()
def get_quiz_access(quiz_id: str, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """WHY a quiz is or is not open to this student.

    `quiz_id` may be a course-module id or the quiz's own id.

    Returns {status, cmid, instance, access: {...}, summary: "<one sentence>"}.
    `access` carries canattempt, canreviewmyattempts, accessrules,
    preventaccessreasons, timeopen, timeclose, and an `attempt` block with
    isfinished and preventnewattemptreasons.

    Two different lists, two different meanings: `preventaccessreasons` means
    the quiz is unreachable, while `preventnewattemptreasons` means you
    cannot start ANOTHER attempt (the attempt limit). The attempt limit does
    not appear in the first list."""
    return modules.quiz_extras.quiz_access(quiz_id, instance=instance)


@mcp.tool()
def get_quiz_attempt_view(
    attempt_id: int, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """A read-only view of a finished attempt: the grade, the feedback and
    the per-question state.

    Returns {status, attempt_id, summary: {...}, review: {...},
    questions: [...], notes: [...]}. Each question is
    {slot, stateclass, status, mark, max_mark}.

    `stateclass` is NOT a correctness signal — Moodle reports "notyetanswered"
    for every question on an unsubmitted attempt, and "complete" for most
    graded ones. The per-question `mark` is the truth.

    Roughly one finished attempt in seven has no retrievable mark, because
    the lecturer disabled review for that quiz or the role lacks
    `mod/quiz:reviewmyattempts`. That is not a bug; the Grades page is the
    place to look."""
    return modules.quiz_extras.quiz_attempt_view(attempt_id, instance=instance)


@mcp.tool()
def get_activity_progress(cmid: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """How far through ONE activity the student is — a lesson, an H5P
    activity or a SCORM package.

    `cmid` is the course-module id (the `id` of a module in
    get_course_contents), NOT the activity's own id.

    Returns {status, cmid, modname, ...} with the family's own fields
    (pages viewed, attempt status, grade, or SCORM data). An activity type
    with no per-activity progress API answers
    {"status": "error", "reason": "No per-activity progress API for '<modname>'"}."""
    return modules.progress.activity_progress(cmid, instance=instance)


@mcp.tool()
def get_feedback_overview(
    course_id: str, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """The feedback (survey) activities in a course and how far the student
    got with each.

    Returns {status, course_id, feedbacks: [...], notes: [...]}. Each entry
    is {cmid, name, completed, completed_at, answered, total}.

    Note: no `mod_feedback` activity exists on these two instances — the
    survey-looking activities there are `mod_questionnaire`, a different
    plugin, whose read API is not enabled for our token. So this answers
    "no feedback activities" rather than failing."""
    return modules.feedback.feedback_overview(course_id, instance=instance)


@mcp.tool()
def get_submissions_overview(
    course_id: str, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """Every activity in a course the student has produced something in —
    workshops, databases, journals, glossaries, wikis.

    Returns {status, course_id, activities: [...], notes: [...]}. Each
    activity is {cmid, name, modname, state, detail}, where `state` is one
    of "submitted" / "not_submitted" / "unknown"."""
    return modules.submissions.submissions_overview(course_id, instance=instance)


@mcp.tool()
def get_social_overview(
    course_id: str, instance: str = DEFAULT_INSTANCE
) -> dict[str, Any]:
    """The social layer of a course: comments, ratings and notes per
    activity.

    Returns {status, course_id, activities: [...], notes: [...]}. Each
    activity is {cmid, name, comment_count, rating_average, has_note}."""
    return modules.social.social_overview(course_id, instance=instance)


def main() -> None:
    from .toolsets import configure

    try:
        configure(mcp)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    if _auth_provider is not None:
        from .uploads import use_upload_links

        use_upload_links(mcp, _issuer_url)
    mcp.run(transport=_TRANSPORT)


if __name__ == "__main__":
    main()
