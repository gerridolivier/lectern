"""The "default" instance alias (instances.canonical_instance). No network."""
import pytest

from lectern import instances
from lectern.moodle_client import MoodleClient


@pytest.fixture
def two_sites(monkeypatch):
    monkeypatch.setattr(instances, "_INSTANCES", {
        "beta": MoodleClient("beta", "https://beta.example.edu", "0" * 32),
        "alpha": MoodleClient("alpha", "https://alpha.example.edu", "1" * 32),
    })


def test_default_is_the_first_connected_site(two_sites, monkeypatch):
    monkeypatch.delenv("LECTERN_DEFAULT_INSTANCE", raising=False)
    assert instances.canonical_instance("default") == "alpha"
    assert instances.get_instance("default").base_url == "https://alpha.example.edu"


def test_env_var_picks_the_default(two_sites, monkeypatch):
    monkeypatch.setenv("LECTERN_DEFAULT_INSTANCE", "Beta")
    assert instances.canonical_instance("DEFAULT") == "beta"


def test_env_var_naming_a_missing_site_falls_back(two_sites, monkeypatch):
    monkeypatch.setenv("LECTERN_DEFAULT_INSTANCE", "gone")
    assert instances.canonical_instance("default") == "alpha"


def test_named_instances_pass_through(two_sites):
    assert instances.canonical_instance("Beta") == "beta"


def test_no_sites_explains_how_to_connect(monkeypatch):
    monkeypatch.setattr(instances, "_INSTANCES", {})
    with pytest.raises(ValueError, match="/setup"):
        instances.canonical_instance("default")
