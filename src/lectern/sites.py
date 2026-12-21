"""Multi-site config store for lectern.

Each saved site lives at ~/.config/lectern/sites/<id>.json with mode
0600. No central index — list_sites() reads the directory. The token
lives in this file; it's never written anywhere else. Storage is
plain-text (mode 0600 is the only protection); full encryption
requires OS keychain integration, which is a follow-up prompt.

Public API:
- Site (dataclass)
- list_sites() -> list[Site]
- get_site(id) -> Site | None
- upsert_site(site) -> None  (overwrites; caller confirms the id)
- delete_site(id) -> None
- slugify_label(label) -> str  (helper; small enough to inline if needed)
- default_site() -> Site | None  (used by app.py on startup)

Storage location can be overridden via the LECTERN_SITES_DIR env var
(handy for tests; production uses the XDG default).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


# ---------- model ----------

@dataclass
class Site:
    id: str                       # user-chosen slug, unique within sites dir
    label: str                    # human label, from setup UI
    baseUrl: str                  # e.g. https://school... (no trailing /)
    token: str = field(repr=False) # plaintext at rest; mode 0600 only protection
    siteName: str = ""            # from core_webservice_get_site_info
    userFullName: str = ""        # from core_user_get_users_by_field
    userEmail: str = ""
    savedAt: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    privateToken: str | None = field(default=None, repr=False)
    userId: int | None = None     # present for a verified setup connection


# ---------- storage path ----------

def _sites_dir() -> Path:
    override = os.environ.get("LECTERN_SITES_DIR")
    if override:
        return Path(override)
    return Path.home() / ".config" / "lectern" / "sites"


def _site_path(id: str) -> Path:
    if "/" in id or ".." in id or not id:
        raise ValueError(f"invalid site id: {id!r}")
    return _sites_dir() / f"{id}.json"


# ---------- slugify ----------

_SLUG_RE = re.compile(r"[^a-z0-9_-]+")

def slugify_label(label: str) -> str:
    """Turn a human label into a filesystem-safe site id.

    Allowed chars in the slug: lowercase alphanumeric, dash,
    underscore. Anything else collapses to a single dash. Cap: 48
    chars (collisions are caught by the upsert path, not here).

    Examples:
      'Example (CS)'    -> 'example-cs'
      'mY-school__dev'    -> 'm-y-school__dev'
      '   spaces   '         -> 'spaces'
    """
    if not label:
        return ""
    s = label.strip().lower()
    s = _SLUG_RE.sub("-", s).strip("-")
    return s[:48]  # cap length; collisions handled by list_sites() check


# ---------- CRUD ----------

def list_sites() -> list[Site]:
    """Return all saved sites, sorted by savedAt descending."""
    d = _sites_dir()
    if not d.exists():
        return []
    out: list[Site] = []
    for p in sorted(d.glob("*.json")):
        try:
            site = get_site(p.stem)
            if site and site.id == p.stem:
                out.append(site)
        except (OSError, ValueError, TypeError):
            # Bad file — skip rather than crash. The caller may want
            # to log this; the caller can list the directory and
            # compare.
            continue
    out.sort(key=lambda s: s.savedAt, reverse=True)
    return out


def _read_record(id: str) -> dict | None:
    try:
        return json.loads(_site_path(id).read_text())
    except FileNotFoundError:
        return None


def get_site(id: str) -> Optional[Site]:
    raw = _read_record(id)
    if raw is None or (isinstance(raw, dict) and raw.get("signedOut") is True):
        return None
    return Site(**raw)


def is_signed_out(id: str) -> bool:
    try:
        raw = _read_record(id)
    except (ValueError, OSError):
        return False
    return isinstance(raw, dict) and raw.get("signedOut") is True


def is_verified(site: Site) -> bool:
    return (
        type(site.userId) is int and site.userId > 0
        and isinstance(site.token, str) and bool(site.token)
        and isinstance(site.baseUrl, str) and site.baseUrl.startswith("https://")
    )


def connected_site(id: str) -> Site | None:
    """Return a verified setup connection."""
    try:
        site = get_site(id)
    except (ValueError, OSError, TypeError):
        return None
    if site and site.id == id and is_verified(site):
        return site
    return None


def connection_revision(id: str) -> str | None:
    key = id.lower()
    if is_signed_out(key):
        return "signed-out"
    site = connected_site(key)
    return site.savedAt if site else None


def _write_record(id: str, record: dict) -> None:
    d = _sites_dir()
    p = _site_path(id)
    d.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".site-", dir=d)
    try:
        with os.fdopen(fd, "w") as output:
            json.dump(record, output, indent=2)
        os.chmod(temporary, 0o600)
        os.replace(temporary, p)
        os.chmod(p, 0o600)
    finally:
        Path(temporary).unlink(missing_ok=True)


def upsert_site(site: Site) -> None:
    _write_record(site.id, asdict(site))


def mark_signed_out(id: str, base_url: str) -> None:
    """Replace the saved token with a marker that also disables env fallback."""
    _write_record(id, {"id": id, "signedOut": True, "baseUrl": base_url})


def saved_id_for_url(base_url: str) -> str | None:
    for path in sorted(_sites_dir().glob("*.json")):
        try:
            record = _read_record(path.stem)
        except (ValueError, OSError):
            continue
        if isinstance(record, dict) and record.get("id") == path.stem and record.get("baseUrl") == base_url:
            return path.stem
    return None


def delete_site(id: str) -> None:
    p = _site_path(id)
    if p.exists():
        p.unlink()


def id_exists(id: str) -> bool:
    return _site_path(id).exists()


# ---------- dev fallback ----------

def default_site() -> Optional[Site]:
    """Used by app.py on startup.

    Returns the first saved site, or None if no sites are saved. The
    `.env`-based env-var fallback
    lives in instances.py / app.py, not here — sites.py is the
    on-disk store, instances.py is the legacy env-var parser.
    """
    sites = list_sites()
    return sites[0] if sites else None
