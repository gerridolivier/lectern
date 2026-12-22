"""Thin client for Moodle's web services REST API.

Works against any Moodle site that has web services + a REST-capable
service (typically 'moodle_mobile_app') enabled, given a wstoken.
"""
from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

# httpx logs every request at INFO as "HTTP Request: GET <full url> ...".
# download_file has to pass the wstoken as a query parameter (Moodle's
# pluginfile.php accepts it no other way), so leaving this at INFO writes the
# live token into the MCP host's stderr log on disk — verified. Redacting our
# own error strings is not enough while this channel is open.
logging.getLogger("httpx").setLevel(logging.WARNING)


TOKEN_EXPIRY_ERRORCODES = {"invalidtoken", "accessexception", "invalidtokenempty"}


# Large enough for lecture slides and scans, small enough to hold in memory.
MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024

_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(parts: Any) -> tuple[str, str, Any]:
    """(scheme, host, port) with the port defaulted, so an explicit ':443' on
    an https URL still compares equal to the same URL without it."""
    scheme = parts.scheme.lower()
    return scheme, (parts.hostname or "").lower(), parts.port or _DEFAULT_PORTS.get(scheme)


def _redact(url: str) -> str:
    """Drop the query string, which is where the wstoken travels."""
    parts = urlparse(url)
    return urlunparse(parts._replace(query="", fragment="", params=""))


class MoodleError(RuntimeError):
    def __init__(self, errorcode: str, message: str):
        self.errorcode = errorcode
        self.message = message
        super().__init__(f"[{errorcode}] {message}")


def _flatten(params: dict[str, Any], parent_key: str = "") -> dict[str, Any]:
    """Flatten nested dicts/lists into Moodle's bracketed form-field format.

    e.g. {"courseids": [1, 2]} -> {"courseids[0]": 1, "courseids[1]": 2}

    Booleans are encoded as "1"/"0", never "True"/"False". This is not
    cosmetic: httpx form-encodes Python `True` as the literal string
    "True", and Moodle's PARAM_BOOL rejects that outright — the call comes
    back `[invalidparameter] Invalid parameter value detected`, which reads
    exactly like a missing/unexpected parameter and sends you hunting for
    the wrong bug. Live-verified on college 2026-10-13 against
    `mod_quiz_process_attempt(finishattempt=...)` and
    `mod_quiz_start_attempt(forcenew=...)`: True -> invalidparameter,
    "1" -> accepted. Coercing here means no call site has to remember it.
    """
    items: dict[str, Any] = {}
    for key, value in params.items():
        full_key = f"{parent_key}[{key}]" if parent_key else str(key)
        if isinstance(value, dict):
            items.update(_flatten(value, full_key))
        elif isinstance(value, (list, tuple)):
            for i, item in enumerate(value):
                idx_key = f"{full_key}[{i}]"
                if isinstance(item, dict):
                    items.update(_flatten(item, idx_key))
                else:
                    items[idx_key] = "1" if item is True else "0" if item is False else item
        elif value is not None:
            items[full_key] = "1" if value is True else "0" if value is False else value
    return items


class MoodleClient:
    def __init__(self, name: str, base_url: str, token: str, private_token: str | None = None):
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.private_token = private_token
        # One Client per MoodleClient instance, and one MoodleClient
        # per configured instance (instances._INSTANCES is built once
        # at module load). httpx.Client pools connections, so reusing
        # the same client across every wsfunction call avoids a fresh
        # TLS handshake per request — that's ~50-200ms saved per call
        # on a typical instance. The pool limit is bumped from httpx's
        # default (10) to match MAX_WORKERS so a fan-out doesn't have to
        # wait for a connection slot.
        self._http = httpx.Client(
            timeout=30,
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=16),
        )
        self._userid: int | None = None

    def close(self) -> None:
        """Release the underlying httpx connection pool.

        Currently unused — the process owns the _INSTANCES registry for
        its entire lifetime — but exposed so a future FastAPI lifespan
        hook (or a graceful shutdown handler) can call it. Without
        this, httpx emits a 'unclosed client' warning on interpreter
        teardown.
        """
        self._http.close()

    def call(self, wsfunction: str, _headers: dict[str, str] | None = None, **params: Any) -> Any:
        """Call a Moodle wsfunction. `_headers` adds request headers for the few
        functions that gate on them (e.g. tool_mobile_* wants an app user-agent)."""
        data = {
            "wstoken": self.token,
            "wsfunction": wsfunction,
            "moodlewsrestformat": "json",
            **_flatten(params),
        }
        resp = self._http.post(f"{self.base_url}/webservice/rest/server.php", data=data, headers=_headers)
        resp.raise_for_status()
        result = resp.json()
        if isinstance(result, dict) and "exception" in result:
            errorcode = result.get("errorcode", "unknown")
            message = result.get("message", str(result))
            if errorcode in TOKEN_EXPIRY_ERRORCODES:
                message = (
                    f"{message} — the token for '{self.name}' looks expired or invalid. "
                    f"Re-run `python scripts/get_token.py {self.name}` to get a fresh one."
                )
            raise MoodleError(errorcode, message)
        return result

    @property
    def userid(self) -> int:
        if self._userid is None:
            info = self.call("core_webservice_get_site_info")
            self._userid = info["userid"]
        return self._userid

    def upload_file(self, filename: str, content: bytes, itemid: int = 0) -> int:
        """Upload bytes to the user's draft area via webservice/upload.php and
        return the draft itemid (what mod_assign_save_submission's
        files_filemanager takes). Pass that itemid back to add another file. Errors never echo the request URL."""
        try:
            resp = self._http.post(
                f"{self.base_url}/webservice/upload.php",
                data={"token": self.token, "filearea": "draft", "itemid": itemid},
                files={"file_1": (filename, content)},
                timeout=120,
            )
            resp.raise_for_status()
            result = resp.json()
        except httpx.HTTPError as exc:
            raise MoodleError("uploadfailed", f"{type(exc).__name__} uploading {filename!r}") from None
        if isinstance(result, dict) and "exception" in result:
            raise MoodleError(result.get("errorcode", "unknown"), result.get("message", str(result)))
        if not isinstance(result, list) or not result or "itemid" not in result[0]:
            raise MoodleError("uploadfailed", f"Unexpected upload response for {filename!r}")
        return int(result[0]["itemid"])

    def download_file(self, file_url: str) -> bytes:
        """Download a file referenced by a Moodle pluginfile URL (from course contents).

        `file_url` is model-supplied text and reaches us from places a hostile
        string can be planted (forum posts and announcements are ingested into
        the model's context verbatim), so the origin is compared by parsed
        host, not by prefix. A prefix test passes
        "https://<base>.evil.example/x" and, worse,
        "https://<base>@evil.example/x", whose real host is evil.example —
        and Moodle's pluginfile.php only accepts the token as a query
        parameter, so a mismatch would hand the live token to that host.

        Scheme and port must match base_url too, not merely be "some web
        scheme": against an https site, a planted http:// URL on the right
        host would otherwise send the wstoken in cleartext to anyone on the
        user's network.
        """
        want, got = urlparse(self.base_url), urlparse(file_url)
        if _origin(got) != _origin(want):
            raise ValueError(
                f"Refusing to download from {got.scheme}://{got.hostname}"
                f"{f':{got.port}' if got.port else ''}; "
                f"expected {want.scheme}://{want.hostname}"
                f"{f':{want.port}' if want.port else ''}."
            )
        try:
            with self._http.stream("GET", file_url, params={"token": self.token}, timeout=60) as resp:
                resp.raise_for_status()
                # Counted as it arrives: Content-Length can be absent or wrong.
                content = bytearray()
                for chunk in resp.iter_bytes():
                    content += chunk
                    if len(content) > MAX_DOWNLOAD_BYTES:
                        raise MoodleError(
                            "filetoolarge",
                            f"{_redact(file_url)} is larger than {MAX_DOWNLOAD_BYTES // 1024 ** 2} MB. Open it in Moodle instead.",
                        )
        except httpx.HTTPStatusError as exc:
            # httpx puts the full request URL in the message, and the token is
            # a query param — so the default error text leaks it into the
            # model's context and the host's transcript on any dead link.
            raise MoodleError(
                "downloadfailed",
                f"HTTP {exc.response.status_code} downloading {_redact(file_url)}",
            ) from None
        except httpx.HTTPError as exc:
            raise MoodleError("downloadfailed", f"{type(exc).__name__} downloading {_redact(file_url)}") from None
        return bytes(content)
