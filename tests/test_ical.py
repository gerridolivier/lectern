"""iCal formatting and the /api/calendar.ics route (Moodle mocked)."""
from datetime import datetime, timezone

import pytest
from starlette.testclient import TestClient

from lectern import moodle_service as svc
from lectern.web import app as web_app
from lectern.web.ical import fold, format_ical_event, format_ical_feed

NOW = datetime(2026, 9, 22, 12, 0, tzinfo=timezone.utc)


def ev(**kw):
    base = {"id": 7, "name": "Quiz 1", "description": "", "timestart": {"epoch": 1790000000},
            "timeduration": 1800, "course": "CS 101", "url": "https://x/y"}
    base.update(kw)
    return base


def test_simple_event():
    out = format_ical_event(ev(), "school", NOW)
    lines = out.split("\r\n")
    assert lines[0] == "BEGIN:VEVENT" and lines[-1] == "END:VEVENT"
    assert "UID:event-7-school@lectern.local" in lines
    assert "DTSTART:20260921T141320Z" in lines and "DTEND:20260921T144320Z" in lines
    assert "SUMMARY:Quiz 1" in lines and "DTSTAMP:20260922T120000Z" in lines


def test_escaping():
    out = format_ical_event(ev(description="a;b,c\\d\nline2"), "s", NOW)
    assert "DESCRIPTION:a\;b\\,c\\\\d\\nline2" in out


def test_zero_duration_gets_one_hour():
    out = format_ical_event(ev(timeduration=0), "s", NOW)
    assert "DTSTART:20260921T141320Z" in out and "DTEND:20260921T151320Z" in out


def test_missing_optionals_omitted():
    out = format_ical_event(ev(url=None, description="", course=None), "s", NOW)
    for key in ("LOCATION:", "URL:", "DESCRIPTION:", "CATEGORIES:"):
        assert key not in out


def test_fold_limits_octets():
    folded = fold("SUMMARY:" + "é" * 100)
    assert all(len(l.encode()) <= 75 for l in folded.split("\r\n"))
    assert folded.replace("\r\n ", "") == "SUMMARY:" + "é" * 100


def test_feed_wrapper_and_crlf():
    feed = format_ical_feed([ev(), ev(id=8, timestart=None)], "s", NOW)
    assert feed.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n") and feed.endswith("END:VCALENDAR\r\n")
    assert feed.count("BEGIN:VEVENT") == 1  # event without a start time is skipped
    assert "\n" not in feed.replace("\r\n", "")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("LECTERN_ICAL_TOKEN", "sekret")
    monkeypatch.setattr(svc, "get_calendar_events", lambda **kw: [ev()])
    return TestClient(web_app.app)


def test_route_ok(client):
    r = client.get("/api/calendar.ics?instance=school&token=sekret")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/calendar")
    assert "BEGIN:VCALENDAR" in r.text and r.headers["cache-control"] == "max-age=900"


@pytest.mark.parametrize("qs", ["?token=wrong", "", "?token="])
def test_route_bad_token_401(client, qs):
    assert client.get("/api/calendar.ics" + qs).status_code == 401


def test_route_unconfigured_401(monkeypatch):
    monkeypatch.delenv("LECTERN_ICAL_TOKEN", raising=False)
    assert TestClient(web_app.app).get("/api/calendar.ics?token=").status_code == 401


def test_subscription_url(client):
    d = client.get("/api/calendar/subscription").json()
    assert d["configured"] and "token=sekret" in d["url"] and "/api/calendar.ics" in d["url"]
