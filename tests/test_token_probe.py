"""Moodle token-expiry probe: happy/expired/missing/unknown, caching, state
file format + mode, banner health endpoint, and the background-task loop.
Never touches a real Moodle instance."""
from __future__ import annotations

import asyncio
import json
import os

import pytest
from starlette.testclient import TestClient

from lectern import moodle_service as svc
from lectern.moodle_client import MoodleError
from lectern.web import app as web


class _FakeClient:
    def __init__(self, error: Exception | None = None, info: dict | None = None):
        self.error = error
        self.info = info if info is not None else {"sitename": "Test University"}

    def call(self, wsfunction: str):
        if self.error:
            raise self.error
        return self.info


@pytest.fixture(autouse=True)
def _state_path(monkeypatch, tmp_path):
    """Isolate health state and connection revisions from local accounts."""
    path = tmp_path / "moodle-token-state.json"
    monkeypatch.setenv("MOODLE_TOKEN_STATE_PATH", str(path))
    monkeypatch.setenv("LECTERN_SITES_DIR", str(tmp_path / "sites"))
    return path


# --- happy / expired / missing / unknown ------------------------------------


def test_probe_ok(monkeypatch):
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient())
    result = svc.probe_moodle_token("school", force=True)
    assert result["status"] == "ok"
    assert result["httpStatus"] == 200
    assert "lastCheckedAt" in result


def test_probe_expired(monkeypatch):
    err = MoodleError("invalidtoken", "The token is invalid.")
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient(error=err))
    result = svc.probe_moodle_token("school", force=True)
    assert result["status"] == "expired"
    assert "invalidtoken" in result["details"]


def test_probe_never_echoes_the_underlying_error_message(monkeypatch):
    # Only exc.errorcode (a short code like "invalidtoken") goes into
    # `details`, never exc.message / str(exc) — defense in depth against
    # that message ever containing something we don't want surfaced.
    err = MoodleError("invalidtoken", "SECRET_LOOKING_TOKEN_VALUE_ABC123 was rejected")
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient(error=err))
    result = svc.probe_moodle_token("school", force=True)
    assert "SECRET_LOOKING_TOKEN_VALUE_ABC123" not in result["details"]
    assert result["status"] == "expired"


def test_probe_missing_when_instance_unconfigured(monkeypatch):
    def raise_value_error(name):
        raise ValueError(f"Unknown or unconfigured instance '{name}'. Available: school")

    monkeypatch.setattr(svc, "get_instance", raise_value_error)
    result = svc.probe_moodle_token("ghost", force=True)
    assert result["status"] == "missing"


def test_probe_unknown_on_network_error(monkeypatch):
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient(error=ConnectionError("dns failure")))
    result = svc.probe_moodle_token("school", force=True)
    assert result["status"] == "unknown"
    assert result["httpStatus"] is None


def test_probe_unknown_on_other_moodle_error(monkeypatch):
    err = MoodleError("somethingelse", "a different Moodle error")
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient(error=err))
    result = svc.probe_moodle_token("school", force=True)
    assert result["status"] == "unknown"


def test_probe_unknown_on_unexpected_response_shape(monkeypatch):
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient(info={"nope": "no sitename field"}))
    result = svc.probe_moodle_token("school", force=True)
    assert result["status"] == "unknown"


# --- caching ------------------------------------------------------------


def test_two_probes_within_60s_are_cached(monkeypatch):
    calls = {"n": 0}

    def fake_get_instance(name):
        calls["n"] += 1
        return _FakeClient()

    monkeypatch.setattr(svc, "get_instance", fake_get_instance)
    first = svc.probe_moodle_token("school")
    second = svc.probe_moodle_token("school")
    assert first == second
    assert calls["n"] == 1  # second call served from the state file


def test_force_bypasses_cache(monkeypatch):
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient())
    first = svc.probe_moodle_token("school", force=True)
    second = svc.probe_moodle_token("school", force=True)
    assert first["lastCheckedAt"] != second["lastCheckedAt"]


# --- state file ---------------------------------------------------------


def test_state_file_is_mode_0600(monkeypatch, _state_path):
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient())
    svc.probe_moodle_token("school", force=True)
    assert oct(os.stat(_state_path).st_mode)[-3:] == "600"


def test_state_file_format(monkeypatch, _state_path):
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient())
    svc.probe_moodle_token("school", force=True)
    data = json.loads(_state_path.read_text())
    assert set(data.keys()) == {"school"}
    assert set(data["school"].keys()) == {"status", "lastCheckedAt", "details", "httpStatus"}


def test_state_persists_per_instance(monkeypatch, _state_path):
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient())
    svc.probe_moodle_token("school", force=True)
    svc.probe_moodle_token("college", force=True)
    data = json.loads(_state_path.read_text())
    assert set(data.keys()) == {"school", "college"}


def test_corrupt_state_file_is_treated_as_empty(monkeypatch, _state_path):
    _state_path.parent.mkdir(parents=True, exist_ok=True)
    _state_path.write_text("not json{{{")
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient())
    result = svc.probe_moodle_token("school")  # force=False, but a corrupt file can't serve a cache hit
    assert result["status"] == "ok"


# --- background task (app.py) --------------------------------------------


def test_probe_all_instances_once_covers_every_configured_instance(monkeypatch):
    seen = []
    monkeypatch.setattr(web, "list_instance_names", lambda: ["school", "college"])
    monkeypatch.setattr(web.svc, "probe_moodle_token", lambda name, force: seen.append(name))
    asyncio.run(web._probe_all_instances_once())
    assert seen == ["school", "college"]


def test_probe_all_instances_once_continues_after_one_instance_errors(monkeypatch):
    seen = []

    def fake_probe(name, force):
        if name == "bad":
            raise RuntimeError("boom")
        seen.append(name)

    monkeypatch.setattr(web, "list_instance_names", lambda: ["bad", "school"])
    monkeypatch.setattr(web.svc, "probe_moodle_token", fake_probe)
    asyncio.run(web._probe_all_instances_once())  # must not raise
    assert seen == ["school"]


# --- /api/health/token route (banner reads from here) ---------------------


def test_health_token_route_returns_unknown_when_no_probe_has_run(monkeypatch):
    client = TestClient(web.app)
    r = client.get("/api/health/token?instance=school")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "unknown"
    assert body["instance"] == "school"
    assert body["lastCheckedAt"] is None


def test_health_token_route_reflects_a_fresh_probe(monkeypatch):
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient())
    svc.probe_moodle_token("school", force=True)
    client = TestClient(web.app)
    r = client.get("/api/health/token?instance=school")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["instance"] == "school"
    assert body["httpStatus"] == 200


def test_health_token_route_surfaces_expired_state(monkeypatch):
    err = MoodleError("invalidtoken", "no longer works")
    monkeypatch.setattr(svc, "get_instance", lambda name: _FakeClient(error=err))
    svc.probe_moodle_token("school", force=True)
    client = TestClient(web.app)
    r = client.get("/api/health/token?instance=school")
    body = r.json()
    assert body["status"] == "expired"


def test_health_token_route_defaults_to_school(monkeypatch):
    # No ?instance= → uses the route's default; the banner logic in the
    # frontend always passes an explicit instance, but the route should
    # not 400 just because the query param is missing.
    client = TestClient(web.app)
    r = client.get("/api/health/token")
    assert r.status_code == 200
    assert r.json()["instance"] == "school"
