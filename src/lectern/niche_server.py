"""LOW-priority, read-only tools for rarely used activity types (Lesson,
Workshop, Database, Glossary, Choice, Survey, Wiki, Attendance, Book, Feedback).

    claude mcp add lectern-niche -- python -m lectern.niche_server
"""
from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from . import moodle_service
from .moodle_service import DEFAULT_INSTANCE

INSTRUCTIONS = """\
Read-only views for activity types a course may use occasionally. For everyday
tools use the core or extended lectern servers. If a call is refused (e.g. a
teacher-only activity) you get {"status": "error", "reason": ...}. Ids are the
activity *instance* ids.

- lesson -> get_lesson_status; workshop -> get_workshop_status
- database -> get_database_entries; glossary -> get_glossary_entries
- choice -> get_choice_results; survey -> get_my_survey_responses (answers
  are not exposed by Moodle; only the questions)
- wiki -> get_wiki_pages (rendered HTML); book -> get_book_chapters (HTML)
- attendance -> get_my_attendance ({"error": "no attendance access"} if the
  site has no attendance plugin access); feedback -> get_my_feedback_responses
"""

mcp = FastMCP("lectern-niche", instructions=INSTRUCTIONS)


@mcp.tool()
def get_lesson_status(lesson_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Lesson name, intro and its pages. Read-only; attempt progress is not exposed."""
    return moodle_service.get_lesson_status(lesson_id=lesson_id, instance=instance)


@mcp.tool()
def get_workshop_status(workshop_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Workshop phase, your own submission and the peer assessments you have been assigned."""
    return moodle_service.get_workshop_status(workshop_id=workshop_id, instance=instance)


@mcp.tool()
def get_database_entries(database_id: int, instance: str = DEFAULT_INSTANCE) -> Any:
    """Records of a Database activity as {id, fields: {fieldid: value}}; [] when none."""
    return moodle_service.get_database_entries(database_id=database_id, instance=instance)


@mcp.tool()
def get_glossary_entries(glossary_id: int, instance: str = DEFAULT_INSTANCE) -> Any:
    """Glossary entries (first 50): id, concept, definition, author."""
    return moodle_service.get_glossary_entries(glossary_id=glossary_id, instance=instance)


@mcp.tool()
def get_choice_results(choice_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Choice results: options with counts, your vote, total responses. Read-only (does not vote)."""
    return moodle_service.get_choice_results(choice_id=choice_id, instance=instance)


@mcp.tool()
def get_my_survey_responses(survey_id: int, instance: str = DEFAULT_INSTANCE) -> Any:
    """Survey questions. Moodle does not return a student's own answers, so this reports that
    as an error alongside the questions."""
    return moodle_service.get_my_survey_responses(survey_id=survey_id, instance=instance)


@mcp.tool()
def get_wiki_pages(wiki_id: int, instance: str = DEFAULT_INSTANCE) -> Any:
    """Wiki pages: id, title, html_content (rendered Moodle HTML, not sanitised), last_modified."""
    return moodle_service.get_wiki_pages(wiki_id=wiki_id, instance=instance)


@mcp.tool()
def get_my_attendance(attendance_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
    """Your attendance sessions and a present/absent/late/excused summary, or
    {"error": "no attendance access"}."""
    return moodle_service.get_my_attendance(attendance_id=attendance_id, instance=instance)


@mcp.tool()
def get_book_chapters(book_id: int, instance: str = DEFAULT_INSTANCE) -> Any:
    """Book chapters: id, title, content_html (rendered HTML), hidden (flagged, not stripped)."""
    return moodle_service.get_book_chapters(book_id=book_id, instance=instance)


@mcp.tool()
def get_my_feedback_responses(feedback_id: int, instance: str = DEFAULT_INSTANCE) -> Any:
    """Your own answers to a Feedback activity as {question, your_response}; [] if not completed."""
    return moodle_service.get_my_feedback_responses(feedback_id=feedback_id, instance=instance)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
