from unittest.mock import Mock, call

import pytest

from lectern import moodle_service as service


@pytest.fixture
def client(monkeypatch):
    client = Mock()
    monkeypatch.setattr(service, "get_instance", lambda instance: client)
    return client


def test_deadlines_keep_tied_events_and_skip_overlap(client):
    # The last event in time order need not have the largest id.
    page = [{"id": i, "timesort": 1704067200} for i in range(100, 50, -1)]
    extra = {"id": 101, "timesort": 1704067200, "name": "Lab report"}
    client.call.side_effect = [
        {"events": page, "lastid": 51},
        {"events": [page[-1], extra], "lastid": 101},
    ]

    deadlines = service.get_upcoming_deadlines(days_ahead=7)

    assert [e["id"] for e in deadlines] == [*range(100, 50, -1), 101]
    assert deadlines[-1]["name"] == "Lab report"
    first, second = client.call.call_args_list
    assert first.kwargs["timesortto"] - first.kwargs["timesortfrom"] == 7 * 86400
    assert "aftereventid" not in first.kwargs
    assert second == call(*first.args, **first.kwargs, aftereventid=51)


@pytest.mark.parametrize("count", [0, 1, 49, 50, 100, 101])
def test_deadlines_stop_at_first_short_page(client, count):
    events = [{"id": i + 1} for i in range(count)]

    def fetch(method, *, aftereventid=0, limitnum, **kwargs):
        assert method == "core_calendar_get_action_events_by_timesort"
        return {"events": events[aftereventid:aftereventid + limitnum]}

    client.call.side_effect = fetch
    assert [e["id"] for e in service.get_upcoming_deadlines()] == list(range(1, count + 1))
    assert client.call.call_count == count // 50 + 1


def test_repeated_full_page_reports_incomplete_results(client):
    page = {"events": [{"id": i} for i in range(1, 51)], "lastid": 50}
    client.call.side_effect = [page, page]
    with pytest.raises(service.MoodleError, match="pagination"):
        service.get_upcoming_deadlines()
    assert client.call.call_count == 2
