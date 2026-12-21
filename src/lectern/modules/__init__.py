"""Per-module-family service modules.

`lectern.moodle_service` is the original monolith and still holds the core
surface (courses, assignments, quizzes, forums, grades). It is ~4000 lines
and growing, so the newer, narrower surfaces live here instead — one module
per Moodle module family, each with its own hermetic test file.

Rules for a module in this package:

- It imports from `..moodle_service` (helpers such as `resolve_activity_module`,
  `resolve_course`, `module_titles`, `course_names`) and from `..instances`
  (`get_instance`). It does NOT import `..web` or `..server`.
- It never imports this package's `__init__` (no import cycles).
- Every function that talks to Moodle takes `instance: str = DEFAULT_INSTANCE`.
- Every function that can fail with a Moodle refusal returns a dict with a
  `status` key ("ok" / "error") and a `reason` string rather than raising,
  so a single inaccessible activity never empties a list.

The integration point is `__init__.py`: `from . import <name>` for each
module, so `lectern.modules.<name>.<fn>` is the stable import path.
"""

from . import (
    annotations,
    contributions,
    feedback,
    messaging,
    polls,
    progress,
    quiz_extras,
    social,
    submissions,
)
from . import overview

__all__ = [
    "annotations",
    "contributions",
    "feedback",
    "messaging",
    "overview",
    "polls",
    "progress",
    "quiz_extras",
    "social",
    "submissions",
]
