"""Health checks for the dashboard and the /healthz monitoring endpoint.

An expired or missing Moodle token makes the instance unhealthy. An unknown
Moodle status makes it degraded.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from ..instances import get_instance
from ..moodle_client import MoodleError, TOKEN_EXPIRY_ERRORCODES
from ..sites import connection_revision

PROBE_INTERVAL_SECONDS = 60

CheckStatus = Literal["ok", "expired", "missing", "unknown"]
OverallStatus = Literal["healthy", "degraded", "unhealthy"]

# Per-instance cache, keyed by the current connection revision.
# A plain module-level dict is enough here — this is a single local process
# with no auth, same pattern as the rest of web/app.py's simplicity.
_cache: dict[str, dict[str, Any]] = {}


def _iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc).isoformat()


def _check_moodle_token(instance: str) -> dict[str, Any]:
    now = _iso()
    try:
        client = get_instance(instance)
    except ValueError:
        return {"status": "missing", "lastCheckedAt": now, "details": "No Moodle connection is configured for this site."}
    try:
        client.call("core_webservice_get_site_info")
        return {"status": "ok", "lastCheckedAt": now, "details": "GET site_info succeeded"}
    except MoodleError as exc:
        status = "expired" if exc.errorcode in TOKEN_EXPIRY_ERRORCODES else "unknown"
        details = "Moodle rejected the connection token." if status == "expired" else "Moodle did not complete the token check."
        return {"status": status, "lastCheckedAt": now, "details": details}
    except Exception as exc:
        # Network/transport error reaching Moodle at all — not necessarily a
        # bad token, so "unknown" rather than "expired".
        return {"status": "unknown", "lastCheckedAt": now, "details": f"{type(exc).__name__} reaching Moodle."}


def _overall_status(checks: dict[str, dict[str, Any]]) -> OverallStatus:
    if checks["moodle_token"]["status"] in ("expired", "missing"):
        return "unhealthy"
    if checks["moodle_token"]["status"] == "unknown":
        return "degraded"
    return "healthy"


def get_health(instance: str, *, force: bool = False) -> dict[str, Any]:
    """Returns the health payload for `instance`, probing at most once per
    `PROBE_INTERVAL_SECONDS` — repeated calls within that window return the
    cached result so a monitoring tool polling `/healthz` every 30s doesn't
    turn into 30 Moodle API calls a minute."""
    cached = _cache.get(instance)
    now = time.time()
    revision = connection_revision(instance)
    if not force and cached and cached["revision"] == revision and (now - cached["checkedAt"]) < PROBE_INTERVAL_SECONDS:
        return cached["result"]

    checks = {
        "moodle_token": _check_moodle_token(instance),
    }
    result = {
        "status": _overall_status(checks),
        "version": _version(),
        "checks": checks,
        "checkedAt": _iso(now),
    }
    _cache[instance] = {"checkedAt": now, "revision": revision, "result": result}
    return result


def _version() -> str:
    """Reads the version straight from pyproject.toml rather than via
    importlib.metadata, since this project isn't pip-installed in every dev
    setup (importlib.metadata.version("lectern") raises PackageNotFoundError
    when run from a plain checkout — verified locally)."""
    try:
        import tomllib

        pyproject = Path(__file__).resolve().parents[3] / "pyproject.toml"
        with pyproject.open("rb") as f:
            return tomllib.load(f)["project"]["version"]
    except Exception:
        return "unknown"
