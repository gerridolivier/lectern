#!/usr/bin/env python3
"""Check which Moodle web-service functions are actually enabled for each
configured instance's token.

Run this locally (where your real .env lives) before relying on tools that
wrap less-common wsfunctions — a function only works if it's both installed
on the site *and* enabled for the specific service your token belongs to.
`core_webservice_get_site_info` (already used by this server for `userid`)
returns the exact list of functions available to your token, so this script
just calls that and greps it for the ones we care about.

Usage:
    python scripts/check_wsfunctions.py [instance ...]
    (with no args, checks every instance configured in .env)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from lectern.instances import get_instance, list_instance_names  # noqa: E402
from lectern.moodle_client import MoodleError  # noqa: E402

# Exact names we already wrap, plus prefixes to search for when we don't
# know the exact name (e.g. the AI subsystem's externally-callable function).
EXACT_FUNCTIONS = [
    "core_message_get_conversations",
    "core_message_mute_conversations",
    "core_message_unmute_conversations",
    "core_user_get_user_preferences",
    "core_user_update_user_preferences",
    "tool_mobile_get_tokens_for_qr_login",
    "gradereport_user_get_grade_items",
    "message_popup_get_popup_notifications",
    "qtype_coderunner_run_in_sandbox",
    # The quiz-attempt surface (all four verified enabled on school +
    # college, Moodle 4.5.8, 2026-10-12). get_attempt_data and
    # get_attempt_summary additionally require an OPEN quiz window — they
    # answer [attempterror] once it closes, which is a gating error rather
    # than a disabled function. See moodle_service for the wrappers.
    "mod_quiz_get_attempt_data",
    "mod_quiz_view_attempt",
    "mod_quiz_get_attempt_review",
    "mod_quiz_get_attempt_summary",
]
PREFIX_SEARCHES = ["aiplacement", "core_ai", "qtype_coderunner"]


def check_instance(name: str) -> None:
    client = get_instance(name)
    try:
        info = client.call("core_webservice_get_site_info")
    except MoodleError as e:
        print(f"[{name}] Could not fetch site info: {e}")
        return

    available = {f["name"] for f in info.get("functions", [])}
    print(f"\n=== {name} ({info.get('sitename', client.base_url)}) — {len(available)} functions enabled ===")
    print(f"    Moodle release: {info.get('release')}  user: {info.get('fullname')}")

    for fn in EXACT_FUNCTIONS:
        mark = "yes" if fn in available else "NO"
        print(f"  [{mark:>3}] {fn}")

    for prefix in PREFIX_SEARCHES:
        matches = sorted(f for f in available if f.startswith(prefix))
        if matches:
            print(f"  [yes] '{prefix}*': {', '.join(matches)}")
        else:
            print(f"  [ NO] no functions matching '{prefix}*'")


def main() -> None:
    targets = sys.argv[1:] or list_instance_names()
    if not targets:
        print("No instances configured in .env.", file=sys.stderr)
        sys.exit(1)
    for name in targets:
        check_instance(name)


if __name__ == "__main__":
    main()
