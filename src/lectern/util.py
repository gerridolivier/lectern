"""Shared helpers: concurrent fan-out, timestamps, caching, HTML flattening."""
from __future__ import annotations

import functools
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
from typing import Any, Callable, Iterable, TypeVar

T = TypeVar("T")
R = TypeVar("R")

MAX_WORKERS = 8


def parallel_map(fn: Callable[[T], R], items: Iterable[T], max_workers: int = MAX_WORKERS) -> list[Any]:
    """Run `fn` over `items` concurrently, preserving input order.

    Moodle needs one request per assignment/quiz to get per-user state, which
    is painfully slow sequentially (measured: 12 calls took 2.2s serial vs
    0.4s at 8 workers). A failure is returned in place as the exception
    instead of aborting the batch, so one inaccessible activity can't blank
    out the whole result.
    """
    items = list(items)
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=min(max_workers, len(items))) as pool:
        futures = [pool.submit(fn, item) for item in items]
        results: list[Any] = []
        for future in futures:
            try:
                results.append(future.result())
            except Exception as exc:  # surfaced per-item by the caller
                results.append(exc)
        return results


def _relative(delta: int) -> str:
    future = delta >= 0
    d = abs(delta)
    if d < 60:
        return "now"
    if d < 3600:
        n, unit = d // 60, "minute"
    elif d < 86400:
        n, unit = d // 3600, "hour"
    elif d < 86400 * 14:
        n, unit = d // 86400, "day"
    elif d < 86400 * 60:
        n, unit = d // (86400 * 7), "week"
    else:
        n, unit = d // (86400 * 30), "month"
    plural = "" if n == 1 else "s"
    return f"in {n} {unit}{plural}" if future else f"{n} {unit}{plural} ago"


def fmt_time(epoch: Any) -> dict[str, Any] | None:
    """Turn a raw Moodle unix timestamp into something the model can reason
    about without doing date arithmetic (which is where deadlines get
    misreported). Returns None for 0/absent, which Moodle uses for "unset"."""
    if not epoch:
        return None
    epoch = int(epoch)
    return {
        "epoch": epoch,
        "iso": datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="minutes"),
        "relative": _relative(epoch - int(time.time())),
    }


def ttl_cache(seconds: int, *, scope: Callable | None = None) -> Callable:
    """Cache a function's result per argument tuple for `seconds`.

    Course lists and course contents change rarely but are refetched by nearly
    every aggregate tool (and repeatedly by search), so a short TTL turns
    repeated exploration from network-bound into instant.
    """

    def decorate(fn):
        store: dict[tuple, tuple[float, Any]] = {}

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            # Keyword args are part of the key, not a TypeError: a positional-only
            # wrapper silently breaks the first call site that uses one.
            key = (args, tuple(sorted(kwargs.items())), scope(*args, **kwargs) if scope else None)
            now = time.time()
            hit = store.get(key)
            if hit is not None and now - hit[0] < seconds:
                return hit[1]
            value = fn(*args, **kwargs)
            store[key] = (now, value)
            return value

        wrapper.cache_clear = store.clear  # type: ignore[attr-defined]
        return wrapper

    return decorate


_BLOCK_TAGS = {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(value: Any) -> Any:
    """Flatten Moodle's HTML fields to plain text.

    Announcement and forum bodies come back as full HTML; for a course with 40+
    announcements that is mostly markup burning context for no benefit. Left
    non-strings untouched so it is safe to map over mixed fields.
    """
    if not value or not isinstance(value, str):
        return value
    if "<" not in value:
        # Still unescape: Moodle returns entity-encoded names ("Linux &amp; Git")
        # with no tags at all, and the parser path below is what usually does this.
        return unescape(value).strip()
    parser = _TextExtractor()
    try:
        parser.feed(value)
        parser.close()
    except Exception:
        return value.strip()
    text = "".join(parser.parts)
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return "\n".join(line.strip() for line in text.splitlines()).strip()
