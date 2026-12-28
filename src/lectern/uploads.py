"""One-time upload links, for handing files to the remote (streamable-HTTP) mode.

A remote server can't see the student's files, and a file attached to a chat
never reaches an MCP tool. So the assistant asks for a link and sends the
attached file to it with curl, from the sandbox where the chat keeps its files.
If the sandbox can't reach this server, the student opens the same link and
picks the file. Either way it is saved to that one assignment only.

The link is the only key to the page, so it is random, short-lived, works for
one successful upload, and can do nothing else. State is in memory, like
auth.py: a restart cancels open links.
"""
from __future__ import annotations

import html
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import HTMLResponse, PlainTextResponse, Response

from . import moodle_service
from .moodle_client import MoodleError
from .moodle_service import DEFAULT_INSTANCE
from .util import html_to_text
from .web.errors import explain

logger = logging.getLogger(__name__)

LINK_TTL_SECONDS = 15 * 60
MAX_OPEN_LINKS = 50
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_FORM_OVERHEAD_BYTES = 64 * 1024

_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Robots-Tag": "noindex",
}

INSTRUCTIONS = """

- Submitting a file, such as one attached to the chat ->
  get_assignment_upload_link, then send the file yourself by running its
  upload_command. Only if that can't connect, give the user the url to open."""


@dataclass
class _Link:
    assignment_id: int
    instance: str
    target: dict[str, Any]
    created_at: float = field(default_factory=time.time)


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(f"""\
<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{html.escape(title)} - Lectern</title>
<style>
  body {{ font: 1rem/1.5 system-ui, sans-serif; max-width: 30rem; margin: 2rem auto; padding: 0 1rem; color: #222; background: #fff; }}
  input[type=file] {{ width: 100%; box-sizing: border-box; padding: 1rem; border: 1px solid #767676; border-radius: .5rem; }}
  button {{ font: inherit; margin-top: 1rem; padding: .75rem 1.25rem; border: 0; border-radius: .5rem; background: #1d4ed8; color: #fff; }}
  label.check {{ display: block; margin-top: 1rem; }}
  .note {{ padding: .75rem 1rem; border-left: 4px solid #b45309; background: #fef3c7; }}
  .statement {{ white-space: pre-line; padding: .75rem 1rem; background: #f3f4f6; }}
</style></head>
<body><h1>{html.escape(title)}</h1>
{body}
</body></html>
""", status_code=status, headers=_HEADERS)


def _gone() -> HTMLResponse:
    return _page("Link not available", "<p>This upload link has expired, was already used, or is being used now. "
                 "Ask your assistant for a new one.</p>", 404)


def _form(link: _Link, error: str | None = None, status: int = 200) -> HTMLResponse:
    target = link.target
    parts = []
    if error:
        parts.append(f'<p class="note" role="alert">{html.escape(error)}</p>')
    limit = min(target["max_bytes"] or MAX_UPLOAD_BYTES, MAX_UPLOAD_BYTES)
    size = f"{limit / 1024 ** 2:.3g} MB" if limit >= 1024 ** 2 else f"{limit / 1024:.3g} KB"
    parts.append(f"<p>One file, up to {size}.</p>")
    if target["file_types"]:
        parts.append(f"<p>Allowed types: {html.escape(', '.join(target['file_types']))}</p>")
    if target["replaces_file"]:
        parts.append('<p class="note">This assignment takes one file, so this replaces any file already there.</p>')
    checks = ""
    if target["hands_in"]:
        parts.append('<p class="note"><strong>This assignment has no drafts.</strong> '
                     "Uploading hands your file in straight away.</p>")
        if target["statement"]:
            checks += (f'<p class="statement">{html.escape(target["statement"])}</p>'
                       '<label class="check"><input type="checkbox" name="statement" value="yes" required> '
                       "I agree to this statement</label>")
        checks += ('<label class="check"><input type="checkbox" name="hand_in" value="yes" required> '
                   "Hand this file in now</label>")
        button = "Upload and hand in"
    else:
        parts.append("<p>It is saved as a draft. It is not handed in.</p>")
        button = "Save as draft"
    parts.append(f'<form method="post" enctype="multipart/form-data">'
                 f'<label>File<br><input type="file" name="file" required></label>{checks}'
                 f'<button type="submit">{button}</button></form>')
    return _page(target["name"], "\n".join(parts), status)


def _reason(exc: Exception) -> str:
    if isinstance(exc, ValueError):
        return str(exc)
    if isinstance(exc, MoodleError):
        return explain(exc)
    return "Lost the connection to Moodle. Check the assignment in Moodle before you try again."


class UploadLinks:
    def __init__(self, base_url: str) -> None:
        self._base_url = base_url.rstrip("/")
        self._links: dict[str, _Link] = {}

    def _live(self, token: str) -> _Link | None:
        now = time.time()
        for key in [k for k, v in self._links.items() if now - v.created_at > LINK_TTL_SECONDS]:
            del self._links[key]
        return self._links.get(token)

    def get_assignment_upload_link(self, assignment_id: int, instance: str = DEFAULT_INSTANCE) -> dict[str, Any]:
        """Submit a file, such as one the user attached to this chat (WRITES to
        Moodle; only on an explicit request). assignment_id is the 'id' from
        list_assignments. This makes a private link that takes one file within 15
        minutes. Then run upload_command in your code sandbox, with the real path
        of the user's file, unchanged. If you have no sandbox, or it can't reach
        the server, give the user the url instead: they can pick the file there.
        The file is saved as a DRAFT, and hand_in_assignment hands it in. But if
        hands_in is true the assignment has no drafts and uploading hands it in:
        first ask the user to confirm that, and show them any statement, which
        only they can agree to. Then add confirm_options to the command. The reply
        says what was saved; tell the user."""
        target = moodle_service.upload_target(assignment_id, instance=instance)
        self._live("")
        while len(self._links) >= MAX_OPEN_LINKS:
            del self._links[next(iter(self._links))]
        token = secrets.token_urlsafe(32)
        self._links[token] = _Link(int(assignment_id), instance, target)
        url = f"{self._base_url}/upload/{token}"
        result = {
            "url": url,
            "upload_command": f"curl -sS -F 'file=@/path/to/file' {url}",
            "assignment": target["name"],
            "expires_in_minutes": LINK_TTL_SECONDS // 60,
            "hands_in": target["hands_in"],
        }
        if target["hands_in"]:
            result["statement"] = target["statement"]
            result["confirm_options"] = "-F hand_in=yes" + (" -F statement=yes" if target["statement"] else "")
        return result

    async def handle(self, request: Request) -> Response:
        page = await self._handle(request)
        if "text/html" in request.headers.get("accept", ""):
            return page
        # curl: the same words without the page around them.
        text = bytes(page.body).decode().split("<body>", 1)[1]
        return PlainTextResponse((html_to_text(text) or "") + "\n", page.status_code, _HEADERS)

    async def _handle(self, request: Request) -> HTMLResponse:
        token = request.path_params["token"]
        link = self._live(token)
        if link is None:
            return _gone()
        if request.method != "POST":
            return _form(link)

        length = request.headers.get("content-length", "")
        if not length.isdigit():
            return _form(link, "Your browser didn't say how large the file is. Try another browser.", 411)
        if int(length) > MAX_UPLOAD_BYTES + _FORM_OVERHEAD_BYTES:
            return _form(link, f"That file is over the {MAX_UPLOAD_BYTES // 1024 ** 2} MB limit.", 413)

        # Taken before the first await, so two uploads can't both use it. It goes
        # back unless the file was saved, so a wrong file type can be corrected.
        del self._links[token]
        saved = False
        try:
            async with request.form(max_files=1, max_fields=4) as form:
                upload = form.get("file")
                if not isinstance(upload, UploadFile) or not upload.filename:
                    return _form(link, "Choose a file first.", 400)
                agreed = form.get("statement") == "yes"
                if link.target["hands_in"] and (form.get("hand_in") != "yes" or (link.target["statement"] and not agreed)):
                    return _form(link, "Nothing was sent. Tick the boxes to hand this file in.", 400)
                name, content = upload.filename, await upload.read()
            result = await run_in_threadpool(
                moodle_service.submit_assignment_content, link.assignment_id, name, content,
                finalize=link.target["hands_in"], instance=link.instance, accept_statement=agreed,
            )
            saved = result["status"] in ("draft", "submitted")
        except (ValueError, MoodleError, httpx.HTTPError) as exc:
            logger.warning("assignment %s: upload failed: %s", link.assignment_id, type(exc).__name__)
            return _form(link, _reason(exc), 400)
        finally:
            if not saved:
                self._links[token] = link

        if not saved:
            warnings = [w if isinstance(w, str) else str(w.get("message") or "") for w in result.get("warnings") or []]
            return _form(link, " ".join(w for w in warnings if w) or "Moodle didn't save the file.", 400)
        notes = "".join(f'<p class="note">{html.escape(str(w))}</p>' for w in result.get("warnings") or [])
        if result["status"] == "submitted":
            return _page("Handed in", f"<p>{html.escape(name)} is handed in for {html.escape(link.target['name'])}.</p>{notes}")
        return _page("Saved as a draft", f"<p>{html.escape(name)} is saved to {html.escape(link.target['name'])}. "
                     f"<strong>It is not handed in yet.</strong></p>{notes}<p>You can close this page.</p>")


def use_upload_links(mcp: Any, base_url: str) -> None:
    """Swap submit_assignment_file for upload links. On a remote server its
    file_path would name a file on the server, not the student's. Does nothing
    when the chosen toolsets leave submit_assignment_file out."""
    if not any(t.name == "submit_assignment_file" for t in mcp._tool_manager.list_tools()):
        return
    links = UploadLinks(base_url)
    mcp.remove_tool("submit_assignment_file")
    mcp.add_tool(links.get_assignment_upload_link)
    mcp.custom_route("/upload/{token}", methods=["GET", "POST"])(links.handle)
    mcp._mcp_server.instructions = (mcp._mcp_server.instructions or "") + INSTRUCTIONS
