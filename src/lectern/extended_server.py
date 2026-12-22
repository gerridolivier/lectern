"""MEDIUM-priority tools (the optional 'extended' MCP server).

Loaded only when registered, so the core server's context stays small:

    claude mcp add lectern-extended -- python -m lectern.extended_server

Everything here calls the shared `moodle_service`; the split is only about
which tools are registered.
"""
from __future__ import annotations

from typing import Any, Optional

from mcp.server.fastmcp import FastMCP

from . import moodle_service
from . import modules
from .moodle_service import DEFAULT_INSTANCE

INSTRUCTIONS = """\
Extra Lectern tools for occasional questions (the core lectern server has the everyday ones).

- "How busy am I / what's my workload" -> get_study_load.
- "What changed / what did I miss" -> get_recent_changes.
- "Where will I end up in course X" -> predict_course_mark (own arithmetic,
  not official; say so when reporting it).
- "What has my feedback said" -> summarize_feedback.
- Forum posts I wrote -> update_forum_post / delete_forum_post (own posts only).
- Save a draft without submitting -> save_assignment_draft.
- Badges -> get_user_badges. Groups -> get_my_groups, get_group_members.
- SCORM progress -> get_scorm_status. Calendar app subscription ->
  get_calendar_ics_url (the URL is a secret; do not paste it anywhere else).
- Data export request -> request_data_export (institution may refuse).
Write tools only on an explicit user request. They return {"status": "error",
"reason": ...} instead of raising.
"""

mcp = FastMCP("lectern-extended", instructions=INSTRUCTIONS)


@mcp.tool()
def update_forum_post(post_id: int, subject: str, message: str, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Edit one of your own forum posts. WRITES; only on an explicit request. Others' posts are refused."""
    return moodle_service.update_forum_post(post_id=post_id, subject=subject, message=message, instance=instance)


@mcp.tool()
def delete_forum_post(post_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Delete one of your own forum posts. WRITES; cannot be undone; only on an explicit request."""
    return moodle_service.delete_forum_post(post_id=post_id, instance=instance)


@mcp.tool()
def add_forum_discussion(forum_id: int, subject: str, message: str, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Start a new topic in a forum where the user has permission. WRITES to Moodle."""
    return moodle_service.add_forum_discussion(forum_id=forum_id, subject=subject, message=message, instance=instance)


@mcp.tool()
def add_forum_post(discussion_id: int, message: str, parent_post_id: int = 0, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Reply to an existing forum discussion (or to a specific post). WRITES to Moodle."""
    return moodle_service.add_forum_post(discussion_id=discussion_id, message=message, parent_post_id=parent_post_id, instance=instance)


@mcp.tool()
def get_scorm_status(sco_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """SCORM tracking for one SCO: status, score, completion_status, total_time, attempts ({} if none)."""
    return moodle_service.get_scorm_status(sco_id=sco_id, instance=instance)


@mcp.tool()
def get_user_badges(instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Badges you have earned (empty list when none)."""
    return moodle_service.get_user_badges(instance=instance)


@mcp.tool()
def request_data_export(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """File a request with the institution to export your own data. Returns Moodle's raw
    response; students are often refused. Only on an explicit request."""
    return moodle_service.request_data_export(instance=instance)


@mcp.tool()
def get_my_groups(instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Groups you belong to across courses (empty when none)."""
    return moodle_service.get_my_groups(instance=instance)


@mcp.tool()
def get_group_members(group_id: int, instance: str = DEFAULT_INSTANCE) -> list[dict[str, Any]]:
    """Members of a group (id from get_my_groups)."""
    return moodle_service.get_group_members(group_id=group_id, instance=instance)


@mcp.tool()
def save_assignment_draft(assignment_id: int, text: str = "", files: Optional[list[str]] = None, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Save a DRAFT for your own assignment without handing it in. Text replaces the earlier
    typed answer. files: at most one existing local path. WRITES; only on an explicit request."""
    return moodle_service.save_assignment_draft(assignment_id=assignment_id, text=text, files=files, instance=instance)


@mcp.tool()
def get_calendar_ics_url(course_id: Any = None, instance: str = DEFAULT_INSTANCE) -> str:
    """A private .ics subscription URL for your Moodle calendar. It is a secret credential;
    show it only to the user. course_id is ignored (Moodle exports per user)."""
    return moodle_service.get_calendar_ics_url(course_id=course_id, instance=instance)


@mcp.tool()
def get_study_load(days: int = 14, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Workload overview: overdue, due in 7/14 days, ungraded items per course, and loadScore
    (0-1; 0.5*min(overdue,3)/3 + 0.5*min(due in 7 days,5)/5)."""
    return moodle_service.get_study_load(days=days, instance=instance)


@mcp.tool()
def get_recent_changes(since_days: int = 7, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """New announcements plus grading / assignment notifications from the last N days, newest first."""
    return moodle_service.get_recent_changes(since_days=since_days, instance=instance)


@mcp.tool()
def predict_course_mark(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The user's own projection for a course from the gradebook. NOT an official result:
    weights by 'out of' only, and assumes remaining items go like graded ones. Always
    relay the 'disclaimer' field."""
    return moodle_service.predict_course_mark(course_id=course_id, instance=instance)


@mcp.tool()
def summarize_feedback(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Feedback overview for a course: comment count, top 5 words (plain word count),
    and low-scoring graded items with feedback."""
    return moodle_service.summarize_feedback(course_id=course_id, instance=instance)


# ---------------------------------------------------------------------------
# The write surface (wave 3).
#
# These live in the EXTENDED server on purpose: they change something on
# the institution's servers, so they should only be in a client's context
# when the user asked for them. Every one of them returns
# {"status": "error", "reason": ...} rather than raising.
# ---------------------------------------------------------------------------


@mcp.tool()
def vote_in_poll(cmid: int, option_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Cast your vote in a poll. WRITES to Moodle; the vote is visible to the class.

    `cmid` is the course-module id of the poll (the `id` of a module in
    get_course_contents), not the poll's own id. `option_id` must be one of
    the poll's own options — the call is refused before Moodle is touched
    if it is not."""
    return modules.polls.submit_vote(cmid, option_id, instance=instance)


@mcp.tool()
def get_polls(course_id: Any, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Every poll in a course, its options, and whether you have voted."""
    return modules.polls.polls_overview(course_id, instance=instance)


@mcp.tool()
def mark_activity_complete(cmid: int, completed: bool = True, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Mark an activity complete (or clear it). WRITES to Moodle; private to you.

    Moodle's generic completion tracking is switched off for most of these
    courses, so this may record a state that Moodle's own UI does not
    display. The response says what actually happened."""
    return modules.annotations.mark_complete(cmid, completed, instance=instance)


@mcp.tool()
def comment_on_activity(cmid: int, text: str, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Comment on a course activity. WRITES to Moodle; the comment is visible
    to the class.

    On these two instances no activity type declares FEATURE_COMMENT, so
    Moodle refuses this with [invalidcommentparam]. The refusal is
    reported, not raised."""
    return modules.annotations.add_comment(cmid, text, instance=instance)


@mcp.tool()
def rate_activity(cmid: int, rating: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Rate a course activity on its 1..N scale. WRITES to Moodle; the rating
    is visible to the class.

    Every forum on these instances has assessed=0, so Moodle refuses this
    with [noviewrate]."""
    return modules.annotations.add_rating(cmid, rating, instance=instance)


@mcp.tool()
def create_course_note(course_id: Any, text: str, published: bool = False, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Pin a personal note to a course page. WRITES to Moodle.

    `published=false` keeps the note private to you."""
    return modules.annotations.create_note(course_id, text, published, instance=instance)


@mcp.tool()
def favourite_forum_post(post_id: int, favourite: bool = True, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Star or unstar one of your own forum posts. WRITES to Moodle; private."""
    return modules.annotations.toggle_forum_favourite(post_id, favourite, instance=instance)


@mcp.tool()
def submit_workshop_work(cmid: int, title: str, text: str, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Submit (or update) your own workshop submission. WRITES to Moodle; this
    is coursework.

    `cmid` is the course-module id of the workshop. An existing submission
    is updated rather than duplicated."""
    return modules.contributions.submit_workshop(cmid, title, text, instance=instance)


@mcp.tool()
def set_journal_entry(cmid: int, text: str, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Write or replace your journal entry. WRITES to Moodle; this is coursework.

    `cmid` is the course-module id of the journal — the journal plugin wants
    the course module id, not the journal's own id."""
    return modules.contributions.set_journal_entry(cmid, text, instance=instance)


@mcp.tool()
def withdraw_assignment(cmid: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Withdraw your assignment submission so you can start again.
    WRITES to Moodle and DISCARDS YOUR WORK PERMANENTLY. Only on an
    explicit request."""
    return modules.contributions.withdraw_assignment(cmid, instance=instance)


@mcp.tool()
def get_contribution_status(cmid: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """What you have already contributed in one activity: workshop work, a
    journal entry, a database or glossary entry, a wiki page, an assignment
    submission."""
    return modules.contributions.contribution_status(cmid, instance=instance)


@mcp.tool()
def get_messaging_overview(instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Whether this Moodle has messaging switched on, how many conversations
    you have, and why not if it does not.

    Many sites disable the messaging plugin; there the
    message-sending tools below answer [disabled] Messaging is disabled on
    this site."""
    return modules.messaging.messaging_overview(instance=instance)


@mcp.tool()
def find_message_recipient(query: str, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """The people you can write to, by name. Backed by
    core_enrol_search_users, which usually returns an id and a
    fullname and nothing else — no e-mail, no roles."""
    return modules.messaging.find_recipient(query, instance=instance)


@mcp.tool()
def send_message(conversation_id: int, text: str, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Reply in an existing message conversation. WRITES to Moodle; the
    message reaches a real person. Only on an explicit request.

    Where a site disables messaging, this answers
    [disabled] Messaging is disabled on this site."""
    return modules.messaging.send_to_conversation(conversation_id, text, instance=instance)


@mcp.tool()
def send_direct_message(user_id: int, text: str, subject: str = "", instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Start a direct-message conversation with one person. WRITES to Moodle;
    the message reaches a real person. Only on an explicit request."""
    return modules.messaging.send_instant_message(user_id, text, subject, instance=instance)


@mcp.tool()
def reply_to_discussion(discussion_id: int, text: str, parent_post_id: int = 0, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Reply to a forum discussion. WRITES to Moodle; the post reaches a real
    class. Only on an explicit request."""
    return modules.messaging.reply_to_discussion(discussion_id, text, parent_post_id, instance=instance)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
