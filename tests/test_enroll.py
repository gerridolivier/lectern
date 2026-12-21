"""Self-enrolment tools, with the Moodle client mocked (no network)."""
import pytest

from lectern import moodle_service as svc
from lectern.moodle_client import MoodleError


class FakeClient:
    def __init__(self, methods=None, required=True, enrol=None):
        self.calls = []
        self.methods = methods if methods is not None else [
            {"id": 5, "courseid": 42, "type": "self", "name": "Self", "status": True},
            {"id": 6, "courseid": 42, "type": "manual", "name": "Manual", "status": True},
        ]
        self.required = required
        self.enrol = enrol

    def call(self, fn, **params):
        self.calls.append((fn, params))
        if fn == "core_enrol_get_course_enrolment_methods":
            return self.methods
        if fn == "enrol_self_get_instance_info":
            return {"enrolpassword": "1" if self.required else ""}
        if fn == "enrol_self_enrol_user":
            if isinstance(self.enrol, Exception):
                raise self.enrol
            return self.enrol or {"status": True, "warnings": []}
        raise AssertionError(fn)


@pytest.fixture
def use(monkeypatch):
    def _use(client):
        monkeypatch.setattr(svc, "get_instance", lambda name: client)
        return client
    return _use


def test_methods_filters_non_self(use):
    use(FakeClient())
    r = svc.get_enrollment_methods(42)
    assert [m["id"] for m in r] == [5] and r[0]["required_key"] is True


def test_enroll_ok(use):
    c = use(FakeClient())
    assert svc.self_enroll_in_course(42, "key") == {"status": "enrolled", "course_id": 42}
    assert c.calls[-1][1] == {"courseid": 42, "password": "key", "instanceid": 5}


def test_enroll_missing_key_not_sent(use):
    c = use(FakeClient())
    r = svc.self_enroll_in_course(42)
    assert r["status"] == "error" and "key is required" in r["reason"]
    assert all(fn != "enrol_self_enrol_user" for fn, _ in c.calls)


def test_enroll_wrong_key(use):
    use(FakeClient(enrol={"status": False, "warnings": [{"message": "Incorrect enrolment key"}]}))
    assert svc.self_enroll_in_course(42, "bad") == {"status": "error", "reason": "Incorrect enrolment key"}
    use(FakeClient(enrol={"status": False, "warnings": []}))
    assert svc.self_enroll_in_course(42, "bad")["reason"] == "invalid enrollment key"


def test_enroll_closed_and_moodle_error(use):
    use(FakeClient(methods=[{"id": 6, "type": "manual", "status": True}]))
    assert "closed" in svc.self_enroll_in_course(42)["reason"]
    use(FakeClient(required=False, enrol=MoodleError("x", "Enrolment is disabled")))
    r = svc.self_enroll_in_course(42)
    assert r["status"] == "error" and "disabled" in r["reason"]
