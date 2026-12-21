"""iCalendar (RFC 5545) formatting for the calendar feed. Pure functions: a
transport concern, kept out of moodle_service."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

PRODID = "-//lectern//Lectern calendar//EN"
POINT_EVENT_SECONDS = 3600  # zero-duration events get 1h so apps don't show them as instants


def escape_text(value: Any) -> str:
    s = str(value if value is not None else "")
    s = s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return s.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n")


def _utc(epoch: int) -> str:
    return datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def fold(line: str) -> str:
    """Fold to <= 75 octets per line (continuation lines start with a space),
    without splitting a multi-byte character."""
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > (75 if not out else 74):
            out.append(cur)
            cur, size = "", 0
        cur += ch
        size += n
    out.append(cur)
    return "\r\n ".join(out)


def format_ical_event(event: dict[str, Any], instance: str, now: datetime | None = None) -> str:
    """One VEVENT block, lines joined with CRLF, no trailing CRLF."""
    stamp = _utc((now or datetime.now(timezone.utc)).timestamp())
    start = int((event.get("timestart") or {}).get("epoch") or 0)
    duration = int(event.get("timeduration") or 0) or POINT_EVENT_SECONDS
    lines = [
        "BEGIN:VEVENT",
        f"UID:event-{event['id']}-{instance}@lectern.local",
        f"DTSTAMP:{stamp}",
        f"DTSTART:{_utc(start)}",
        f"DTEND:{_utc(start + duration)}",
        f"SUMMARY:{escape_text(event.get('name'))}",
    ]
    if event.get("description"):
        lines.append(f"DESCRIPTION:{escape_text(event['description'])}")
    if event.get("location"):
        lines.append(f"LOCATION:{escape_text(event['location'])}")
    if event.get("url"):
        lines.append(f"URL:{event['url']}")
    if event.get("course"):
        lines.append(f"CATEGORIES:{escape_text(event['course'])}")
    lines += [f"LAST-MODIFIED:{stamp}", "END:VEVENT"]
    return "\r\n".join(fold(line) for line in lines)


def format_ical_feed(events: list[dict[str, Any]], instance: str, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    parts = [f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:{PRODID}\r\nCALSCALE:GREGORIAN\r\n"
             f"X-WR-CALNAME:{escape_text('Lectern ' + instance)}"]
    parts += [format_ical_event(e, instance, now) for e in events if (e.get("timestart") or {}).get("epoch")]
    parts.append("END:VCALENDAR")
    return "\r\n".join(parts) + "\r\n"
