"""Selectable toolsets: load only the tools a client actually wants.

The three servers register 104 tools between them (server.py 63,
extended_server.py 31, niche_server.py 10). Loading all of them costs
context on every call and makes tool choice worse, so a client can pick
groups instead:

    LECTERN_TOOLSETS=grades,quizzes python -m lectern.server
    python -m lectern.server --toolsets grades,quizzes
    python -m lectern.server --toolsets all

`core` is always included. With no selection, server.py behaves exactly as
before (its own 63 tools). Every tool belongs to exactly one set; a test
fails if a new tool is added without one. The remote mode then swaps
submit_assignment_file for get_assignment_upload_link; see uploads.py.
"""
from __future__ import annotations

import os
import sys
from typing import Iterable

TOOLSETS: dict[str, tuple[str, ...]] = {
    "core": (
        "list_instances", "list_courses", "get_todo", "search_courses",
        "get_course_contents", "get_course_navigation",
    ),
    "content": (
        "read_course_file", "read_course_file_as_images", "get_activity_content",
        "get_lesson_status", "get_book_chapters", "get_wiki_pages",
        "get_glossary_entries", "get_database_entries", "get_choice_results",
        "get_my_survey_responses", "get_my_feedback_responses",
    ),
    "grades": (
        "get_grades", "export_grades_csv", "predict_course_mark", "summarize_feedback",
    ),
    "assignments": (
        "list_assignments", "list_assignments_detailed", "get_submission_status",
        "get_assignment_rubric", "submit_assignment_text", "submit_assignment_file",
        "hand_in_assignment", "save_assignment_draft", "withdraw_assignment", "submit_workshop_work",
        "set_journal_entry", "get_contribution_status", "get_submissions_overview",
        "get_workshop_status",
    ),
    "quizzes": (
        "list_quizzes", "get_quiz_results", "get_quiz_attempt_data", "view_quiz_attempt",
        "get_quiz_attempt_review", "get_quiz_attempt_summary", "get_quiz_states",
        "get_quiz_access", "get_quiz_attempt_view",
    ),
    "community": (
        "list_forums", "get_forum_discussions", "get_discussion_posts",
        "mute_forum_discussion", "unmute_forum_discussion", "set_forum_subscription",
        "mark_discussion_read", "mark_forum_read", "add_forum_discussion",
        "add_forum_post", "reply_to_discussion", "update_forum_post",
        "delete_forum_post", "favourite_forum_post", "get_polls", "vote_in_poll",
        "comment_on_activity", "rate_activity", "get_social_overview",
    ),
    "calendar": (
        "get_upcoming_deadlines", "get_calendar_events", "add_calendar_event",
        "update_calendar_event", "delete_calendar_event", "get_calendar_ics_url",
        "get_study_load",
    ),
    "inbox": (
        "get_notifications", "mark_notification_read", "mark_all_notifications_read",
        "get_announcements", "get_all_announcements", "get_recent_changes",
        "list_conversations", "get_messages", "mark_message_read", "search_messages",
        "get_messaging_overview", "find_message_recipient", "send_message",
        "send_direct_message",
    ),
    "progress": (
        "get_course_progress", "get_completion_overview", "get_course_activity_state",
        "get_activity_progress", "get_feedback_overview", "get_scorm_status",
        "get_my_attendance", "mark_activity_complete",
    ),
    "account": (
        "get_user_profile", "update_user_profile", "get_user_preferences",
        "update_user_preferences", "get_enrollment_methods", "self_enroll_in_course",
        "set_course_favourite", "request_data_export", "get_my_groups",
        "get_group_members", "get_user_badges", "create_course_note",
    ),
}

ENV_VAR = "LECTERN_TOOLSETS"


def resolve(spec: str | None) -> list[str] | None:
    """Turn "grades,quizzes" into ["core", "grades", "quizzes"].

    None or blank means no selection (keep the old behaviour). "all" selects
    every set. An unknown name raises ValueError naming the valid ones, so a
    typo in a client config fails loudly instead of silently loading less.
    """
    if spec is None or not spec.strip():
        return None
    names = [n.strip().lower() for n in spec.split(",") if n.strip()]
    if "all" in names:
        return list(TOOLSETS)
    unknown = sorted(set(names) - set(TOOLSETS))
    if unknown:
        raise ValueError(
            f"Unknown toolset(s): {', '.join(unknown)}. "
            f"Choose from: all, {', '.join(TOOLSETS)}."
        )
    return ["core"] + [n for n in TOOLSETS if n in names and n != "core"]


def selection_from(argv: list[str], environ: dict[str, str] | os._Environ) -> str | None:
    """`--toolsets X` / `--toolsets=X` beats the environment variable."""
    for i, arg in enumerate(argv):
        if arg == "--toolsets" and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--toolsets="):
            return arg.split("=", 1)[1]
    return environ.get(ENV_VAR)


def allowed_tools(selected: Iterable[str]) -> set[str]:
    return {tool for name in selected for tool in TOOLSETS[name]}


def _instructions(base: str, selected: list[str]) -> str:
    missing = [n for n in TOOLSETS if n not in selected]
    if not missing:
        return base
    return (
        base
        + f"\n\nLoaded toolsets: {', '.join(selected)}. Tools named above that are "
        "not loaded are unavailable in this session; if the user needs one, say "
        f"which toolset provides it (others: {', '.join(missing)}) and that it is "
        f"enabled with {ENV_VAR} or --toolsets."
    )


def apply(mcp, selected: list[str]) -> None:
    """Merge the extended and niche tools into `mcp`, then drop the rest."""
    from . import extended_server, niche_server

    allowed = allowed_tools(selected)
    present = {t.name for t in mcp._tool_manager.list_tools()}
    for module in (extended_server, niche_server):
        for tool in module.mcp._tool_manager.list_tools():
            if tool.name in allowed and tool.name not in present:
                mcp.add_tool(
                    tool.fn, name=tool.name, title=tool.title,
                    description=tool.description, annotations=tool.annotations,
                )
    for tool in list(mcp._tool_manager.list_tools()):
        if tool.name not in allowed:
            mcp.remove_tool(tool.name)
    # FastMCP exposes instructions read-only; the low-level server holds them.
    mcp._mcp_server.instructions = _instructions(mcp._mcp_server.instructions or "", selected)


def configure(mcp, argv: list[str] | None = None, environ=None) -> list[str] | None:
    """Apply the selection from argv/env to `mcp`. Returns the sets loaded."""
    argv = sys.argv[1:] if argv is None else argv
    environ = os.environ if environ is None else environ
    selected = resolve(selection_from(argv, environ))
    if selected is not None:
        apply(mcp, selected)
    return selected
