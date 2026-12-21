"""/healthz + dashboard Health: mocked checks (never touches a real Moodle)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from starlette.testclient import TestClient

from lectern.moodle_client import MoodleError
from lectern.web import app as web
from lectern.web import health


def _client():
    return TestClient(web.app)


@pytest.fixture(autouse=True)
def _clear_cache():
    health._cache.clear()
    yield
    health._cache.clear()


def _ok_check(detail: str = "ok") -> dict:
    return {"status": "ok", "lastCheckedAt": "2026-01-01T00:00:00+00:00", "details": detail}


# --- route-level tests (mock the two check functions) -----------------------


def test_healthz_happy_path(monkeypatch):
    monkeypatch.setattr(web.health, "_check_moodle_token", lambda instance: _ok_check("GET site_info succeeded"))
    r = _client().get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "healthy"
    assert body["checks"]["moodle_token"]["status"] == "ok"
    assert set(body["checks"]) == {"moodle_token"}
    assert "checkedAt" in body and "version" in body


def test_healthz_unhealthy_when_moodle_token_expired(monkeypatch):
    monkeypatch.setattr(
        web.health, "_check_moodle_token", lambda instance: {"status": "expired", "lastCheckedAt": "x", "details": "token expired"}
    )
    r = _client().get("/healthz")
    assert r.status_code == 503
    assert r.json()["status"] == "unhealthy"


def test_healthz_unhealthy_when_moodle_token_missing(monkeypatch):
    monkeypatch.setattr(
        web.health, "_check_moodle_token", lambda instance: {"status": "missing", "lastCheckedAt": "x", "details": "no token configured"}
    )
    r = _client().get("/healthz")
    assert r.status_code == 503
    assert r.json()["status"] == "unhealthy"


def test_healthz_caches_within_interval(monkeypatch):
    calls = {"n": 0}

    def fake_moodle(instance):
        calls["n"] += 1
        return {"status": "ok", "lastCheckedAt": f"call-{calls['n']}", "details": "..."}

    monkeypatch.setattr(web.health, "_check_moodle_token", fake_moodle)
    c = _client()
    first = c.get("/healthz").json()
    second = c.get("/healthz").json()
    assert first["checks"]["moodle_token"]["lastCheckedAt"] == second["checks"]["moodle_token"]["lastCheckedAt"]
    assert calls["n"] == 1


def test_health_page_redirect_preserves_instance(monkeypatch):
    monkeypatch.setattr(web.svc, "list_instances", lambda: ["demo"])
    r = _client().get("/health?instance=demo", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/#/health?i=demo"


def test_health_page_serves_dashboard_shell_without_a_connection(monkeypatch):
    monkeypatch.setattr(web.svc, "list_instances", lambda: [])
    r = _client().get("/health")
    assert r.status_code == 200
    assert 'id="nav"' in r.text
    assert 'data-route="health"' in r.text


def test_health_overview_reports_unhealthy_selected_site(monkeypatch):
    def moodle_check(instance):
        assert instance == "demo"
        return {"status": "expired", "lastCheckedAt": "x", "details": "expired"}

    monkeypatch.setattr(web.health, "_check_moodle_token", moodle_check)
    r = _client().get("/api/health?instance=demo")
    assert r.status_code == 200
    assert r.json()["status"] == "unhealthy"
    assert r.json()["checks"]["moodle_token"]["status"] == "expired"
    assert r.headers["cache-control"] == "no-store"


def test_health_overview_error_never_leaks_detail(monkeypatch):
    def boom(instance):
        raise RuntimeError("boom with a secret token abc123")

    monkeypatch.setattr(web.health, "get_health", boom)
    r = _client().get("/api/health")
    assert r.status_code == 500
    assert r.json() == {"error": "Unable to load health checks."}


# --- check-function unit tests -----------------------------------------------


class _FakeMoodleClient:
    def __init__(self, error: Exception | None = None):
        self._error = error

    def call(self, wsfunction: str):
        if self._error:
            raise self._error
        return {"sitename": "Test"}


def test_check_moodle_token_missing_instance(monkeypatch):
    def fake_get_instance(name):
        raise ValueError(f"Unknown or unconfigured instance '{name}'.")

    monkeypatch.setattr(health, "get_instance", fake_get_instance)
    result = health._check_moodle_token("nope")
    assert result["status"] == "missing"


def test_check_moodle_token_ok(monkeypatch):
    monkeypatch.setattr(health, "get_instance", lambda name: _FakeMoodleClient())
    result = health._check_moodle_token("school")
    assert result["status"] == "ok"


def test_check_moodle_token_expired(monkeypatch):
    err = MoodleError("invalidtoken", "token expired")
    monkeypatch.setattr(health, "get_instance", lambda name: _FakeMoodleClient(error=err))
    result = health._check_moodle_token("school")
    assert result["status"] == "expired"


def test_check_moodle_token_unknown_moodle_error(monkeypatch):
    err = MoodleError("somethingelse", "raw upstream message with a token")
    monkeypatch.setattr(health, "get_instance", lambda name: _FakeMoodleClient(error=err))
    result = health._check_moodle_token("school")
    assert result["status"] == "unknown"
    assert "raw upstream message" not in result["details"]


def test_check_moodle_token_network_error_is_unknown_not_expired(monkeypatch):
    monkeypatch.setattr(health, "get_instance", lambda name: _FakeMoodleClient(error=ConnectionError("no network")))
    result = health._check_moodle_token("school")
    assert result["status"] == "unknown"


# --- overall status matrix ---------------------------------------------------


def _checks(moodle_status: str) -> dict:
    return {"moodle_token": {"status": moodle_status}}


@pytest.mark.parametrize(
    "moodle_status,expected",
    [("ok", "healthy"), ("expired", "unhealthy"), ("missing", "unhealthy"), ("unknown", "degraded")],
)
def test_overall_status_matrix(moodle_status, expected):
    assert health._overall_status(_checks(moodle_status)) == expected
