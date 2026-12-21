"""Profile tools, with the Moodle client mocked (no network)."""
import pytest

from lectern import moodle_service as svc
from lectern.moodle_client import MoodleError

USER = {"id": 9, "username": "u1", "firstname": "A", "lastname": "B", "email": "a@b.c", "city": "X", "auth": "manual"}


class FakeClient:
    userid = 9

    def __init__(self, warnings=None, fail=False):
        self.calls = []
        self.warnings = warnings or []
        self.fail = fail

    def call(self, fn, **params):
        self.calls.append((fn, params))
        if fn == "core_user_get_users_by_field":
            return [dict(USER)]
        if fn == "core_user_update_users":
            if self.fail:
                raise MoodleError("invalidparameter", "Invalid parameter value detected")
            return self.warnings
        raise AssertionError(fn)


@pytest.fixture
def use(monkeypatch):
    def _use(client):
        monkeypatch.setattr(svc, "get_instance", lambda name: client)
        return client
    return _use


def test_get_profile(use):
    use(FakeClient())
    r = svc.get_user_profile()
    assert r["user"]["email"] == "a@b.c"
    assert "city" in r["editable_fields"] and "username" not in r["editable_fields"]


def test_update_applied(use):
    c = use(FakeClient())
    r = svc.update_user_profile({"city": "Springfield", "country": "GB"})
    assert r == {"applied": ["city", "country"], "rejected": []}
    assert c.calls[-1][1]["users"] == [{"id": 9, "city": "Springfield", "country": "GB"}]


def test_update_rejects_username_without_sending(use):
    c = use(FakeClient())
    r = svc.update_user_profile({"username": "new"})
    assert r["rejected"] == [{"field": "username", "reason": "not editable"}]
    assert r["applied"] == []
    assert all(fn != "core_user_update_users" for fn, _ in c.calls)


def test_update_invalid_email_and_moodle_error(use):
    use(FakeClient())
    r = svc.update_user_profile({"email": "nope"})
    assert r["rejected"][0]["reason"] == "invalid email address"
    use(FakeClient(fail=True))
    r = svc.update_user_profile({"city": "Y"})
    assert r["applied"] == [] and "Invalid parameter" in r["rejected"][0]["reason"]


def test_update_warnings_rejected(use):
    use(FakeClient(warnings=[{"message": "Not allowed"}]))
    r = svc.update_user_profile({"city": "Y"})
    assert r["applied"] == [] and r["rejected"][0]["reason"] == "Not allowed"
