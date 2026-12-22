#!/usr/bin/env python3
"""Show which of the Moodle functions Lectern uses are enabled for you.

A function only works if it is installed on the Moodle site *and* enabled for
the service your token belongs to. `core_webservice_get_site_info` returns the
exact list for your token, and the list of what Lectern uses is read from its
source code, so neither side needs updating by hand.

Usage:
    python scripts/check_wsfunctions.py [instance ...]
    (with no args, checks every connected site)
"""
import ast
import re
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

# Web-service names have at least three parts: component, plugin, action.
_NAME = re.compile(r"(?:block|core|enrol|gradereport|message|mod|report|tool)_[a-z0-9]+_[a-z0-9_]+")


def used_functions(src: Path = SRC) -> list[str]:
    """Every web-service name written as a whole string in the source.

    Whole strings rather than `call("…")` arguments, because many names reach
    `client.call` through a variable. Names in comments and docstrings don't count.
    """
    names = set()
    for path in src.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and _NAME.fullmatch(node.value):
                names.add(node.value)
    return sorted(names)


def check_instance(name: str, wanted: list[str]) -> None:
    from lectern.instances import get_instance

    client = get_instance(name)
    try:
        info = client.call("core_webservice_get_site_info")
    except Exception as exc:  # one unreachable site must not hide the others
        print(f"[{name}] Could not fetch site info: {exc}")
        return

    available = {f["name"] for f in info.get("functions", [])}
    missing = [fn for fn in wanted if fn not in available]
    print(f"\n=== {name} ({info.get('sitename', client.base_url)}), Moodle {info.get('release')} ===")
    print(f"{len(wanted) - len(missing)} of the {len(wanted)} functions Lectern uses are enabled.")
    if missing:
        print("Not enabled, so the features that need them won't work here:")
        for fn in missing:
            print(f"  {fn}")


def main() -> None:
    from lectern.instances import list_instance_names

    targets = sys.argv[1:] or list_instance_names()
    if not targets:
        print("No Moodle site is connected yet. Open the dashboard's /setup page to connect one.", file=sys.stderr)
        sys.exit(1)
    wanted = used_functions()
    for name in targets:
        check_instance(name, wanted)


if __name__ == "__main__":
    main()
