"""Resolves saved Moodle connections and environment-variable fallbacks.

Add a new instance (e.g. college) just by adding two env vars:
    COLLEGE_BASE_URL=https://college.example.edu
    COLLEGE_TOKEN=...
No code changes needed.
"""
from __future__ import annotations

import hashlib
import os
from threading import Lock
from urllib.parse import urlsplit

from dotenv import load_dotenv

from .moodle_client import MoodleClient
from . import sites

load_dotenv()


def _discover() -> dict[str, MoodleClient]:
    instances: dict[str, MoodleClient] = {}
    base_url_keys = [k for k in os.environ if k.endswith("_BASE_URL")]
    for key in base_url_keys:
        prefix = key[: -len("_BASE_URL")]
        token_key = f"{prefix}_TOKEN"
        private_token_key = f"{prefix}_PRIVATE_TOKEN"
        base_url = os.environ.get(key)
        token = os.environ.get(token_key)
        if not base_url or not token:
            continue
        name = prefix.lower()
        instances[name] = MoodleClient(
            name=name, base_url=base_url, token=token, private_token=os.environ.get(private_token_key)
        )
    return instances


_INSTANCES = _discover()
_CONNECTED: dict[str, MoodleClient] = {}
_CONNECTION_LOCK = Lock()


DEFAULT_ALIAS = "default"


def canonical_instance(name: str) -> str:
    """Resolve the "default" alias to a real configured instance name.

    "default" means LECTERN_DEFAULT_INSTANCE when that names a configured
    instance, otherwise the first configured instance (alphabetical). Any
    other name is returned lower-cased and unchanged.
    """
    key = (name or DEFAULT_ALIAS).lower()
    if key != DEFAULT_ALIAS:
        return key
    names = list_instance_names()
    preferred = os.environ.get("LECTERN_DEFAULT_INSTANCE", "").lower()
    if preferred in names:
        return preferred
    if names:
        return names[0]
    raise ValueError("No Moodle site is connected yet. Open the dashboard's /setup page to connect one.")


def get_instance(name: str) -> MoodleClient:
    key = canonical_instance(name)
    with _CONNECTION_LOCK:
        site = sites.connected_site(key)
        if site:
            client = _CONNECTED.get(key)
            if not (
                client and client.base_url == site.baseUrl and client.token == site.token and
                client.private_token == site.privateToken
            ):
                # Keep existing in-flight users of a replaced client alive.
                client = MoodleClient(key, site.baseUrl, site.token, site.privateToken)
                _CONNECTED[key] = client
            return client
        _CONNECTED.pop(key, None)
        client = _INSTANCES.get(key)
        if client is not None and sites.is_signed_out(key):
            client = None
    if client is None:
        available = ", ".join(list_instance_names()) or "(none configured)"
        raise ValueError(f"Unknown or unconfigured instance '{name}'. Available: {available}")
    return client


def list_instance_names() -> list[str]:
    saved = {site.id for site in sites.list_sites() if sites.is_verified(site)}
    fallback = {name for name in _INSTANCES if not sites.is_signed_out(name)}
    return sorted(saved | fallback)


def sign_out_instance(name: str) -> None:
    with _CONNECTION_LOCK:
        if sites.is_signed_out(name):
            return
        site = sites.connected_site(name)
        client = _INSTANCES.get(name)
        if not site and not client:
            raise ValueError("This Moodle instance is not configured.")
        sites.mark_signed_out(name, site.baseUrl if site else client.base_url)
        # Existing requests may finish with their own reference to the client.
        _CONNECTED.pop(name, None)


def save_verified_connection(site: sites.Site) -> str:
    """Reuse the site's local ID so renewal keeps per-instance settings."""
    with _CONNECTION_LOCK:
        base = site.baseUrl
        existing = sites.saved_id_for_url(base)
        aliases = sorted(name for name, client in _INSTANCES.items() if client.base_url == base)
        if existing or aliases:
            site.id = existing or aliases[0]
        else:
            host = sites.slugify_label(urlsplit(base).hostname or "")[:30] or "moodle"
            digest = hashlib.sha256(base.encode()).hexdigest()[:16]
            site.id = f"{host}-{digest}"
        sites.upsert_site(site)
        return site.id
