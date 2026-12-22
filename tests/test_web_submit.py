"""/api/assignments/<id>/submit with the service mocked (never touches Moodle)."""
from starlette.testclient import TestClient

from lectern.web import app as web


def _client():
    return TestClient(web.app)


def test_text_submit(monkeypatch):
    seen = {}
    def fake(aid, text, finalize, instance, accept_statement):
        seen.update(aid=aid, text=text, finalize=finalize, instance=instance, accept=accept_statement)
        return {"status": "submitted", "submission_id": 4, "warnings": []}
    monkeypatch.setattr(web.svc, "submit_assignment_text", fake)
    r = _client().post("/api/assignments/12/submit?instance=school", json={"text": "hi"})
    assert r.status_code == 200 and r.json()["status"] == "submitted"
    assert seen == dict(aid=12, text="hi", finalize=False, instance="school", accept=False)


def test_file_submit_uses_temp_file_and_cleans_up(monkeypatch):
    seen = {}
    def fake(aid, path, filename, finalize, instance, accept_statement):
        from pathlib import Path
        seen.update(aid=aid, path=path, filename=filename, data=Path(path).read_bytes(), finalize=finalize)
        return {"status": "draft", "submission_id": 5, "warnings": []}
    monkeypatch.setattr(web.svc, "submit_assignment_file", fake)
    r = _client().post("/api/assignments/3/submit?filename=../evil.txt&finalize=false", content=b"abc",
                       headers={"content-type": "application/octet-stream"})
    assert r.status_code == 200
    assert seen["filename"] == "evil.txt" and seen["data"] == b"abc" and seen["finalize"] is False
    from pathlib import Path
    assert not Path(seen["path"]).exists()


def test_bad_requests(monkeypatch):
    monkeypatch.setattr(web.svc, "submit_assignment_text", lambda *a: (_ for _ in ()).throw(AssertionError))
    c = _client()
    assert c.post("/api/assignments/x/submit", json={"text": "a"}).status_code == 400
    assert c.post("/api/assignments/1/submit", json={"nope": 1}).status_code == 400
    assert c.post("/api/assignments/1/submit", content=b"abc").status_code == 400  # no filename
    assert c.get("/api/assignments/1/submit").status_code in (404, 405)


def test_message_routes(monkeypatch):
    monkeypatch.setattr(web.svc, "list_conversations", lambda instance, limit: [{"id": 1}])
    monkeypatch.setattr(web.svc, "get_messages", lambda conversation_id, limit, instance: [{"id": conversation_id}])
    monkeypatch.setattr(web.svc, "mark_message_read", lambda message_id, instance: True)
    c = _client()
    assert c.get("/api/messages/conversations").json() == [{"id": 1}]
    assert c.get("/api/messages/conversations/7?limit=3").json() == [{"id": 7}]
    assert c.post("/api/messages/9/read").json() == {"ok": True}
    assert c.get("/api/messages/conversations/x").status_code == 400


# ---- NoCacheStaticMiddleware (added 2026-09-24) ------------------------


def test_static_responses_get_no_store_cache_control():
    """Static files (index.html, app.js, style.css) must come back
    with Cache-Control: no-store so a freshly-restarted lectern-web
    actually delivers new code to a browser holding a stale disk
    cache. Without this the user can pull + restart and still see
    the old UI."""
    r = _client().get("/app.js")
    assert r.status_code == 200
    assert r.headers.get("cache-control") == "no-store"


def test_static_index_gets_no_store():
    r = _client().get("/")
    assert r.status_code == 200
    assert r.headers.get("cache-control") == "no-store"


def test_api_responses_keep_their_own_cache_control():
    """The middleware must NOT clobber Cache-Control on API responses
    — the iCal feed legitimately sets max-age=900 and other API
    responses may want different cache policies."""
    from lectern.web import app as web
    import inspect
    from starlette.testclient import TestClient
    # /api/calendar.ics is the known case — see tests/test_ical.py.
    # We just verify the middleware doesn't touch /api/ paths.
    r = TestClient(web.app).get("/api/instances")
    assert r.status_code == 200
    # No explicit Cache-Control was set on this endpoint, so the
    # header should be absent (the default, which browsers may or
    # may not cache). The important property is that the middleware
    # didn't add no-store here.
    assert r.headers.get("cache-control") is None


# ---- NoCacheStaticMiddleware (added 2026-09-24) ------------------------


def test_static_responses_get_no_store_cache_control():
    """Static files (index.html, app.js, style.css) must come back
    with Cache-Control: no-store so a freshly-restarted lectern-web
    actually delivers new code to a browser holding a stale disk
    cache. Without this the user can pull + restart and still see
    the old UI."""
    r = _client().get("/app.js")
    assert r.status_code == 200
    assert r.headers.get("cache-control") == "no-store"


def test_static_index_gets_no_store():
    r = _client().get("/")
    assert r.status_code == 200
    assert r.headers.get("cache-control") == "no-store"


def test_api_responses_keep_their_own_cache_control():
    """The middleware must NOT clobber Cache-Control on API responses
    — the iCal feed legitimately sets max-age=900 and other API
    responses may want different cache policies."""
    r = _client().get("/api/instances")
    assert r.status_code == 200
    # No explicit Cache-Control was set on this endpoint, so the
    # header should be absent (the default, which browsers may or
    # may not cache). The important property is that the middleware
    # didn't add no-store here.
    assert r.headers.get("cache-control") is None
