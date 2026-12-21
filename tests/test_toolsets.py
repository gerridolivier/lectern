"""Selectable toolsets (src/lectern/toolsets.py). No network."""
import pytest
from mcp.server.fastmcp import FastMCP

from lectern import extended_server, niche_server, server, toolsets


def _names(m):
    return {t.name for t in m._tool_manager.list_tools()}


ALL_TOOLS = _names(server.mcp) | _names(extended_server.mcp) | _names(niche_server.mcp)


def test_every_tool_is_in_exactly_one_toolset():
    seen = [tool for tools in toolsets.TOOLSETS.values() for tool in tools]
    duplicates = sorted({t for t in seen if seen.count(t) > 1})
    assert not duplicates, f"in more than one toolset: {duplicates}"
    assert not ALL_TOOLS - set(seen), (
        f"registered but in no toolset (add to toolsets.TOOLSETS): {sorted(ALL_TOOLS - set(seen))}"
    )
    assert not set(seen) - ALL_TOOLS, f"listed but not registered: {sorted(set(seen) - ALL_TOOLS)}"
    assert len(ALL_TOOLS) == 103


@pytest.mark.parametrize("spec,expected", [
    (None, None),
    ("  ", None),
    ("grades", ["core", "grades"]),
    ("Quizzes, grades", ["core", "grades", "quizzes"]),
    ("core", ["core"]),
    ("all", list(toolsets.TOOLSETS)),
])
def test_resolve(spec, expected):
    assert toolsets.resolve(spec) == expected


def test_resolve_rejects_a_typo_and_names_the_choices():
    with pytest.raises(ValueError, match="gradez.*Choose from: all, core"):
        toolsets.resolve("gradez")


def test_cli_flag_beats_environment():
    env = {toolsets.ENV_VAR: "inbox"}
    assert toolsets.selection_from(["--toolsets", "grades"], env) == "grades"
    assert toolsets.selection_from(["--toolsets=quizzes"], env) == "quizzes"
    assert toolsets.selection_from([], env) == "inbox"
    assert toolsets.selection_from([], {}) is None


def _fresh_server():
    """A copy of server.py's registry, so apply() never mutates the real one."""
    m = FastMCP("test", instructions="BASE")
    for t in server.mcp._tool_manager.list_tools():
        m.add_tool(t.fn, name=t.name, description=t.description)
    return m


def test_selection_loads_exactly_those_sets_across_all_three_servers():
    m = _fresh_server()
    loaded = toolsets.configure(m, argv=["--toolsets", "grades,content"], environ={})
    assert loaded == ["core", "content", "grades"]
    names = _names(m)
    assert names == toolsets.allowed_tools(loaded)
    # predict_course_mark lives in extended_server, get_book_chapters in niche.
    assert {"predict_course_mark", "get_book_chapters", "get_grades"} <= names
    assert "submit_assignment_text" not in names
    instructions = m._mcp_server.instructions
    assert instructions.startswith("BASE") and "Loaded toolsets: core, content, grades" in instructions


def test_all_loads_every_tool_with_unchanged_instructions():
    m = _fresh_server()
    toolsets.configure(m, argv=["--toolsets", "all"], environ={})
    assert _names(m) == ALL_TOOLS
    assert m._mcp_server.instructions == "BASE"


def test_no_selection_leaves_server_untouched():
    m = _fresh_server()
    assert toolsets.configure(m, argv=[], environ={}) is None
    assert _names(m) == _names(server.mcp)
