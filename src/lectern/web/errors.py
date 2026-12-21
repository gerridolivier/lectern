"""Human-readable text for Moodle and transport failures.

This module exists because `_error_response` used to emit `str(exc)`
verbatim — i.e. literally `[attempterror] You are not allowed to attempt
this quiz at this time because: {$a}` straight into the DOM. Two bugs
came out of that single gap:

  - `#/messages` showed `[disabled] Messaging is disabled on this site`,
    because messaging is switched off on both instances and nothing
    translated it.
  - `#/discussions/999999/posts` showed a raw PHP fatal, `Call to a
    member function get_forum_id() on null`.

There is now ONE table here, used by every route. The rules are
deliberately blunt:

  - a disabled feature is a normal state, not an error to explain
  - a missing record is the user's problem to fix by picking another
  - anything unmapped still gets a sentence, never a Moodle code
  - **never claim a permission problem without checking**. `[nopermissions]`
    on a quiz attempt is far more often "the call went to the wrong
    Moodle" than "you are not allowed", and telling a student their
    account lacks permission when it does not is the kind of error that
    costs them a mark.
"""
from __future__ import annotations

import re

# Moodle features that are simply switched off. These are states, not
# failures — the copy should say so plainly and move on.
_DISABLED_FEATURES = {
    "messaging": "Messaging isn't switched on for this Moodle site.",
    "messages": "Messaging isn't switched on for this Moodle site.",
    "mail": "Email isn't switched on for this Moodle site.",
    "mobile": "The mobile app service isn't available on this Moodle site.",
    "my": "",
}

# Code -> sentence. Matched against the errorcode, case-insensitively.
_MOODLE_CODES: dict[str, str] = {
    # --- attempt lifecycle -------------------------------------------------
    "attemptstillinprogress": (
        "You already have an attempt in progress on this quiz. Resume it "
        "rather than starting another."
    ),
    "attemptalreadyclosed": "This attempt has already been submitted.",
    "attempterror": (
        "This quiz isn't open right now. Moodle only serves the live "
        "attempt page while the quiz window is open — your saved answers "
        "are safe."
    ),
    "stateoverdue": "This attempt timed out and is no longer open.",
    # --- review ------------------------------------------------------------
    "noreview": (
        "Your lecturer has turned off review for this quiz, so the "
        "questions and per-question marks can't be shown. If a mark was "
        "recorded it will show on the Grades page."
    ),
    "nopermissions": (
        "You're not allowed to do that on this quiz. If you expected to "
        "see a result here, check the Grades page."
    ),
    # --- access ------------------------------------------------------------
    "requireloginerror": "You don't have access to that. Check the instance selector.",
    "invalidrecord": "That item no longer exists on this Moodle.",
    "invalidcourseid": "That course no longer exists on this Moodle.",
    "invalidrecordnotfound": "That item no longer exists on this Moodle.",
    "notfound": "That item couldn't be found on this Moodle.",
    # --- shape -------------------------------------------------------------
    "invalidparameter": "Moodle rejected the request — it was built wrong.",
    "invalidtoken": "Your Moodle session has expired. Reconnect and try again.",
    "invalidtokenexception": "Your Moodle session has expired. Reconnect and try again.",
    "accessexception": "You don't have access to that.",
    "usernotloggedin": "Your Moodle session has expired. Reconnect and try again.",
    # --- misc --------------------------------------------------------------
    "disabledfeature": "",
    "nopermissiontoshowmessage": "You can't read that message.",
    "guestcannotaccess": "You need to be signed in to Moodle to see this.",
}

# Raw PHP text Moodle leaks through `[unknown]`. Strip the jargon.
_PHP_FATAL = re.compile(
    r"Call to a member function\s+([A-Za-z_][A-Za-z0-9_]*)\(\)\s+on (null|array|bool|string|object)",
    re.I,
)
_UNDEFINED_CALL = re.compile(r"undefined (?:function|method)[:\s]+([A-Za-z_][A-Za-z0-9_]*)", re.I)

_GENERIC = "Something went wrong talking to Moodle. Try again in a moment."


def _split(exc: object) -> tuple[str, str]:
    """(errorcode, message) from a MoodleError or a raw string."""
    code = getattr(exc, "errorcode", "") or ""
    raw = str(exc)
    if not code and raw.startswith("["):
        close = raw.find("]")
        if close != -1:
            code = raw[1:close].strip()
    if code or not raw:
        message = str(getattr(exc, "message", raw))
    else:
        message = raw
    # MoodleError.__str__ renders "[code] message"; drop the prefix.
    message = re.sub(r"^\[[^\]]+\]\s*", "", message).strip()
    return code.strip().lower(), message


def explain(exc: object) -> str:
    """A sentence a student can act on. Never returns a Moodle code."""
    code, message = _split(exc)

    if code in _DISABLED_FEATURES:
        copy = _DISABLED_FEATURES[code]
        if copy:
            return copy
        return f"That Moodle feature isn't switched on here."

    if code in _MOODLE_CODES:
        return _MOODLE_CODES[code]

    # A disabled feature usually arrives as prose with no usable code.
    # Take the subject straight from it — Moodle says "Messaging is
    # disabled on this site", so "Messaging" is the subject and the
    # sentence is already almost what we want.
    low = message.lower()
    if " is disabled" in low:
        subject = message[: low.index(" is disabled")].strip().rstrip(".")
        if subject:
            return f"{subject} isn't switched on for this Moodle site."
        return "That feature isn't switched on for this Moodle site."
    if " is not enabled" in low or " not available" in low:
        subject = message[: low.index(" is not enabled" if " is not enabled" in low
                                      else " not available")].strip().rstrip(".")
        if subject:
            return f"{subject} isn't available on this Moodle site."

    # PHP fatals leaking through [unknown].
    m = _PHP_FATAL.search(message) or _UNDEFINED_CALL.search(message)
    if m:
        return (
            "That item couldn't be read — it's probably been deleted. "
            "Go back and pick another."
        )

    if message and not message.startswith("["):
        # Already a sentence someone wrote; keep it, just cap the length.
        return message if len(message) <= 200 else message[:200] + "…"

    return _GENERIC


def is_disabled_feature(exc: object) -> bool:
    """True when Moodle says a feature is switched off (not a real error)."""
    code, message = _split(exc)
    if code in _DISABLED_FEATURES:
        return True
    low = message.lower()
    return "is disabled on this site" in low or "is disabled" in low

# --- review: permission vs. misrouting ------------------------------------
#
# `nopermissions` on a quiz attempt has two very different causes and the
# user must never be told the wrong one:
#   1. the call went to the WRONG Moodle, or
#   2. the token's role genuinely lacks mod/quiz:reviewmyattempts.
#
# These are indistinguishable from the error alone, so the caller must
# resolve it (see quiz_attempt_review's cross-instance check) and only
# then produce copy. `review_denied_message(resolved_elsewhere=True)`
# never mentions permissions.

def review_denied_message(quiz_elsewhere: str | None = None) -> str:
    """Copy for a refused attempt review.

    `quiz_elsewhere` is the instance that actually owns the quiz, when we
    found it. That means this was a routing failure, not a permission one,
    and saying "your account can't review" would be a lie that costs the
    student their result.
    """
    if quiz_elsewhere:
        return (
            f"That attempt is on {quiz_elsewhere}, not this Moodle — switch the "
            f"instance selector and try again. This is a routing problem, not a "
            f"permissions one."
        )
    return (
        "You're not allowed to review attempts on this quiz. That is set on the "
        "quiz itself (or by your course role), not by the dashboard. Any mark "
        "that was recorded still shows on the Grades page."
    )


def route_error_message(exc: object) -> str:
    """Copy for "we asked the wrong Moodle"."""
    code, _ = _split(exc)
    if code == "requireloginerror":
        return (
            "That looks like it belongs to a different Moodle. Check the instance "
            "selector at the top right."
        )
    return explain(exc)
