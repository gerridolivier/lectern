"""Sites config store tests — uses tmp_path via LECTERN_SITES_DIR env var.

These tests don't need a real MoodleClient — sites.py is the
on-disk store, pure CRUD plus slug derivation.
"""
import json
import os
import stat

import pytest

from lectern import sites as sites_mod


@pytest.fixture
def sites_dir(tmp_path, monkeypatch):
    """Override the storage location so tests don't touch the real
    ~/.config/lectern/sites/. Each test gets a fresh directory."""
    d = tmp_path / "lectern-sites"
    d.mkdir()
    monkeypatch.setenv("LECTERN_SITES_DIR", str(d))
    return d


def test_slugify_label_basic():
    assert sites_mod.slugify_label("My university") == "my-university"
    assert sites_mod.slugify_label("Example (CS)") == "example-cs"
    assert sites_mod.slugify_label("   spaces   ") == "spaces"
    assert sites_mod.slugify_label("") == ""


def test_slugify_label_dashes_underscores_digits():
    # Underscores are preserved (URL-friendly chars alongside dashes).
    assert sites_mod.slugify_label("mY-school__dev") == "my-school__dev"
    assert sites_mod.slugify_label("course-101_v2") == "course-101_v2"
    # Spaces and punctuation collapse to a single dash; leading/trailing
    # dashes are trimmed.
    assert sites_mod.slugify_label("/leading/slash/") == "leading-slash"
    assert sites_mod.slugify_label("a@b#c$d") == "a-b-c-d"


def test_slugify_label_caps_length():
    long = "a" * 100
    out = sites_mod.slugify_label(long)
    assert len(out) == 48


def test_list_sites_empty(sites_dir):
    assert sites_mod.list_sites() == []


def test_upsert_then_get(sites_dir):
    site = sites_mod.Site(
        id="my-uni",
        label="My university",
        baseUrl="https://m.example.org",
        token="abcdef0123456789" * 2,
    )
    sites_mod.upsert_site(site)
    got = sites_mod.get_site("my-uni")
    assert got is not None
    assert got.id == "my-uni"
    assert got.label == "My university"
    assert got.baseUrl == "https://m.example.org"
    assert got.token == "abcdef0123456789" * 2
    # savedAt is auto-set on dataclass init.
    assert got.savedAt


def test_upsert_writes_mode_0600(sites_dir):
    """The whole point of on-disk storage is file-mode protection.
    Verify the file is created with mode 0600 (read-write owner only)."""
    site = sites_mod.Site(
        id="test", label="t", baseUrl="https://x", token="x" * 32,
    )
    sites_mod.upsert_site(site)
    p = sites_dir / "test.json"
    assert p.exists()
    mode = stat.S_IMODE(p.stat().st_mode)
    assert mode == 0o600, f"expected 0600, got {oct(mode)}"


def test_list_sites_returns_all_sorted_by_saved_at_desc(sites_dir):
    sites = [
        sites_mod.Site(id="a", label="A", baseUrl="https://a", token="x" * 32, savedAt="2026-09-22T10:00:00+00:00"),
        sites_mod.Site(id="b", label="B", baseUrl="https://b", token="x" * 32, savedAt="2026-09-22T12:00:00+00:00"),
        sites_mod.Site(id="c", label="C", baseUrl="https://c", token="x" * 32, savedAt="2026-09-22T11:00:00+00:00"),
    ]
    for s in sites:
        sites_mod.upsert_site(s)
    listed = sites_mod.list_sites()
    ids = [s.id for s in listed]
    assert ids == ["b", "c", "a"]  # newest first


def test_delete_removes_site(sites_dir):
    site = sites_mod.Site(id="x", label="x", baseUrl="https://x", token="x" * 32)
    sites_mod.upsert_site(site)
    assert sites_mod.get_site("x") is not None
    sites_mod.delete_site("x")
    assert sites_mod.get_site("x") is None


def test_delete_missing_is_noop(sites_dir):
    # Should not raise — deleting a non-existent site is silent.
    sites_mod.delete_site("never-existed")


def test_get_missing_returns_none(sites_dir):
    assert sites_mod.get_site("nope") is None


def test_id_exists(sites_dir):
    site = sites_mod.Site(id="check", label="c", baseUrl="https://c", token="x" * 32)
    sites_mod.upsert_site(site)
    assert sites_mod.id_exists("check")
    assert not sites_mod.id_exists("absent")


def test_rejects_invalid_id_in_path(sites_dir):
    """The site id is used as a filename; reject anything that could
    escape the sites directory."""
    with pytest.raises(ValueError):
        sites_mod._site_path("../etc/passwd")
    with pytest.raises(ValueError):
        sites_mod._site_path("a/b")
    with pytest.raises(ValueError):
        sites_mod._site_path("")


def test_default_site_returns_first_when_saved(sites_dir):
    sites_mod.upsert_site(sites_mod.Site(id="first", label="F", baseUrl="https://f", token="x" * 32, savedAt="2026-09-22T10:00:00+00:00"))
    sites_mod.upsert_site(sites_mod.Site(id="second", label="S", baseUrl="https://s", token="x" * 32, savedAt="2026-09-22T11:00:00+00:00"))
    default = sites_mod.default_site()
    assert default is not None
    assert default.id == "second"  # newest savedAt


def test_default_site_returns_none_when_empty(sites_dir):
    assert sites_mod.default_site() is None


def test_corrupted_json_in_sites_dir_is_skipped(sites_dir, tmp_path):
    """If a file in the sites dir is unreadable JSON, list_sites
    silently skips it rather than crashing — see Phase 2 step
    'list_sites reads the directory'. The caller (UI) can do a
    separate scan if it wants to surface corruption."""
    bad = sites_dir / "broken.json"
    bad.write_text("not valid json {{{")
    sites_mod.upsert_site(sites_mod.Site(id="good", label="G", baseUrl="https://g", token="x" * 32))
    listed = sites_mod.list_sites()
    assert len(listed) == 1
    assert listed[0].id == "good"


def test_upsert_overwrites_existing(sites_dir):
    """upsert_site is documented as overwrite-by-default (caller
    confirms the id). Verify the second call replaces the first."""
    s1 = sites_mod.Site(id="dup", label="Old label", baseUrl="https://old", token="x" * 32)
    s2 = sites_mod.Site(id="dup", label="New label", baseUrl="https://new", token="y" * 32)
    sites_mod.upsert_site(s1)
    sites_mod.upsert_site(s2)
    got = sites_mod.get_site("dup")
    assert got.label == "New label"
    assert got.baseUrl == "https://new"
    assert got.token == "y" * 32