"""Exercise the local sign-in flow with synthetic Moodle responses."""

import base64
import hashlib
import json
import stat
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from starlette.testclient import TestClient

from lectern import instances, moodle_service, sites
from lectern.web.app import app
from lectern.web import login_link


ORIGIN = "http://127.0.0.1:8812"
API = "/api/setup/login-link/"
SCHOOL = "https://school.example.edu"
COLLEGE = "https://college.example.edu"
TOKEN = "a" * 32
PRIVATE = "examplePrivateToken"
SIGN_OUT = "/api/setup/sign-out"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("LECTERN_SITES_DIR", str(tmp_path))
    monkeypatch.setenv("MOODLE_TOKEN_STATE_PATH", str(tmp_path / "health"))
    monkeypatch.setattr(instances, "_INSTANCES", {})
    monkeypatch.setattr(instances, "_CONNECTED", {})
    return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})


def start(client, base):
    result = client.post(API + "start", json={"baseUrl": base})
    assert result.status_code == 200
    url = urlsplit(result.json()["url"])
    assert url.netloc == urlsplit(base).netloc
    assert url.path == "/admin/tool/mobile/launch.php"
    params = parse_qs(url.query)
    assert params["service"] == ["moodle_mobile_app"]
    assert params["urlscheme"] == ["lectern"]
    assert "HttpOnly" in result.headers["set-cookie"]
    return params["passport"][0]


def handoff(base, passport, token=TOKEN, private=None):
    fields = [hashlib.md5((base + passport).encode()).hexdigest(), token]
    if private:
        fields.append(private)
    return "lectern://token=" + base64.b64encode(":::".join(fields).encode()).decode()


def mock_moodle(monkeypatch, handle, *, mode=3, enabled=1):
    client_type = httpx.Client

    def send(request):
        suffix = "/lib/ajax/service-nologin.php"
        if request.url.path.endswith(suffix):
            base = str(request.url).split(suffix)[0]
            return httpx.Response(200, json=[{"error": False, "data": {
                "wwwroot": base, "enablewebservices": enabled,
                "enablemobilewebservice": enabled, "typeoflogin": mode,
                "launchurl": base + "/admin/tool/mobile/launch.php",
            }}])
        return handle(request)

    monkeypatch.setattr(login_link.httpx, "Client", lambda **kw: client_type(
        transport=httpx.MockTransport(send), **kw,
    ))


def test_first_run_to_college_dashboard(client, monkeypatch, tmp_path):
    assert client.get("/", follow_redirects=False).headers["location"] == "/setup"
    setup = client.get("/setup")
    assert "Moodle site address" in setup.text
    assert "School" not in setup.text and "College" not in setup.text
    assert setup.text.count("Coming soon") == 2
    assert "Copy link address" in setup.text

    def moodle(request):
        form = parse_qs(request.content.decode())
        assert str(request.url) == COLLEGE + "/webservice/rest/server.php"
        assert form["wstoken"] == [TOKEN]
        if form["wsfunction"] == ["core_enrol_get_users_courses"]:
            assert form["userid"] == ["7"]
            return httpx.Response(200, json=[{"id": 42, "shortname": "QA101", "fullname": "Test course"}])
        assert form["wsfunction"] == ["core_webservice_get_site_info"]
        assert PRIVATE.encode() not in request.content
        return httpx.Response(200, json={"userid": 7, "siteurl": COLLEGE + "/", "sitename": "College"})

    mock_moodle(monkeypatch, moodle)
    passport = start(client, COLLEGE)
    result = client.post(API + "connect", json={"baseUrl": COLLEGE, "handoff": handoff(COLLEGE, passport, private=PRIVATE)})
    assert result.status_code == 200
    instance = result.json()["id"]
    assert stat.S_IMODE((tmp_path / f"{instance}.json").stat().st_mode) == 0o600
    assert client.get("/", follow_redirects=False).status_code == 200
    assert client.get("/api/instances").json() == [instance]
    assert "Test course" in client.get("/api/courses", params={"instance": instance}).text
    instances._CONNECTED.clear()
    assert instances.get_instance(instance).private_token == PRIVATE


def test_invalid_and_cross_origin_links_leave_existing_connection(client, monkeypatch):
    sites.upsert_site(sites.Site("school", "School", SCHOOL, "b" * 32, userId=2))
    with pytest.MonkeyPatch.context() as no_calls:
        mock_moodle(no_calls, lambda request: pytest.fail("Unexpected Moodle request"))
        passport = start(client, SCHOOL)
        data = {"baseUrl": SCHOOL, "handoff": handoff(SCHOOL, passport)}
        assert client.post(API + "connect", json=data, headers={"Origin": "https://elsewhere.invalid"}).status_code == 403
        for link in [handoff(COLLEGE, passport), handoff(SCHOOL, "previous"), "lectern://token=!!"]:
            assert client.post(API + "connect", json={**data, "handoff": link}).status_code == 400
        assert client.post(API + "connect", json={**data, "baseUrl": COLLEGE}).status_code == 400

    mock_moodle(monkeypatch, lambda request: httpx.Response(200, json={"exception": "invalidtoken", "message": TOKEN}))
    result = client.post(API + "connect", json=data)
    assert result.status_code == 401
    assert TOKEN not in result.text
    assert instances.get_instance("school").token == "b" * 32


def test_renewal_replaces_old_private_token_and_ignores_old_cache(client, monkeypatch):
    def moodle(request):
        form = parse_qs(request.content.decode())
        userid = 2 if form["wstoken"] == [TOKEN] else 1
        if form["wsfunction"] == ["core_enrol_get_users_courses"]:
            return httpx.Response(200, json=[{"id": userid}])
        return httpx.Response(200, json={"userid": userid, "siteurl": SCHOOL})

    mock_moodle(monkeypatch, moodle)
    sites.upsert_site(sites.Site("school", "School", SCHOOL, "b" * 32, privateToken=PRIVATE, userId=1))
    assert moodle_service.enrolled_courses("school") == [{"id": 1}]
    passport = start(client, SCHOOL)
    result = client.post(API + "connect", json={"baseUrl": SCHOOL, "handoff": handoff(SCHOOL, passport)})
    assert result.status_code == 200
    assert instances.get_instance("school").private_token is None
    assert moodle_service.enrolled_courses("school") == [{"id": 2}]


def test_sign_out_removes_saved_token_and_blocks_env_fallback(client, monkeypatch, tmp_path):
    def moodle(request):
        fn = parse_qs(request.content.decode())["wsfunction"][0]
        if fn == "core_enrol_get_users_courses":
            return httpx.Response(200, json=[{"id": 9, "shortname": "QA", "fullname": "Cached course"}])
        return httpx.Response(200, json={"userid": 7, "siteurl": SCHOOL, "sitename": "School"})

    mock_moodle(monkeypatch, moodle)
    instances._INSTANCES["school"] = instances.MoodleClient("school", SCHOOL, "b" * 32)
    instances._INSTANCES["other"] = instances.MoodleClient("other", "https://moodle.example", "c" * 32)
    sites.upsert_site(sites.Site("school", "School", SCHOOL, TOKEN, privateToken=PRIVATE, userId=7))
    assert "Cached course" in client.get("/api/courses?instance=school").text

    result = client.post(SIGN_OUT, json={"site": "school"}, headers={"Origin": "https://elsewhere.invalid"})
    assert result.status_code == 403
    assert "school" in instances.list_instance_names()
    result = client.post(SIGN_OUT, json={"site": "school"})
    assert result.json() == {"instances": ["other"]}
    record = tmp_path / "school.json"
    assert TOKEN not in record.read_text() and PRIVATE not in record.read_text()
    assert stat.S_IMODE(record.stat().st_mode) == 0o600
    assert sites.list_sites() == []
    assert client.get("/api/courses?instance=school").status_code == 400
    assert client.post(SIGN_OUT, json={"site": "other"}).json() == {"instances": []}
    assert client.get("/", follow_redirects=False).headers["location"] == "/setup"

    # A verified reconnection replaces the marker and becomes usable again.
    passport = start(client, SCHOOL)
    result = client.post(API + "connect", json={"baseUrl": SCHOOL, "handoff": handoff(SCHOOL, passport)})
    assert result.status_code == 200
    assert client.get("/api/instances").json() == ["school"]
    assert instances.get_instance("school").token == TOKEN


def test_direct_login_at_another_moodle_base_with_subdirectory(client, monkeypatch, tmp_path):
    base = "https://learning.example.edu/moodle"
    seen = []

    def moodle(request):
        form = parse_qs(request.content.decode())
        seen.append(str(request.url))
        if str(request.url) == base + "/login/token.php":
            assert form == {
                "username": ["example-user"], "password": ["fake-password"],
                "service": ["moodle_mobile_app"],
            }
            return httpx.Response(200, json={"token": TOKEN, "privatetoken": PRIVATE})
        assert str(request.url) == base + "/webservice/rest/server.php"
        assert form["wstoken"] == [TOKEN] and "password" not in form
        return httpx.Response(200, json={"userid": 9, "siteurl": base, "sitename": "Example Moodle"})

    mock_moodle(monkeypatch, moodle, mode=1)
    result = client.post(API + "start", json={"baseUrl": "LEARNING.example.edu/moodle/"})
    assert result.json() == {"mode": "direct", "baseUrl": base}
    credentials = {"baseUrl": base, "username": "example-user", "password": "fake-password"}
    assert client.post(API + "connect", json={**credentials, "baseUrl": SCHOOL}).status_code == 400
    assert seen == []
    result = client.post(API + "connect", json=credentials)
    assert result.status_code == 200
    instance = result.json()["id"]
    assert seen == [base + "/login/token.php", base + "/webservice/rest/server.php"]
    record = (tmp_path / f"{instance}.json").read_text()
    assert "fake-password" not in record
    assert json.loads(record)["label"] == "Example Moodle"
    assert client.get("/api/instances").json() == [instance]
    assert client.post(API + "connect", json=credentials).status_code == 400

    assert client.post(SIGN_OUT, json={"site": instance}).json() == {"instances": []}
    assert client.post(API + "start", json={"baseUrl": base}).status_code == 200
    assert client.post(API + "connect", json=credentials).json() == {"id": instance}


def test_discovery_rejects_disabled_services_and_unsafe_urls(client, monkeypatch):
    mock_moodle(monkeypatch, lambda request: pytest.fail("Unexpected credential request"), enabled=0)
    assert client.post(API + "start", json={"baseUrl": SCHOOL}).status_code == 409
    for url in ["http://example.edu", "https://u:p@example.edu", "https://example.edu/#my", "https://example.edu/a/%2e%2e/b"]:
        assert client.post(API + "start", json={"baseUrl": url}).status_code == 400
