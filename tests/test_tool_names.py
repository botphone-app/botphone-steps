"""The step names are the tool names of the Bot Phone MCP server (botphone-api, mcp-tools.json).

Point BOTPHONE_API_TOOLS at a copy of `schemas/mcp-tools.json` from the botphone-api repository, or check that
repository out next to this one. Without it the test is skipped.
"""
import json
import os

import pytest

from botphone_steps import vocab

HERE = os.path.dirname(os.path.abspath(__file__))
CANDIDATES = [os.environ.get("BOTPHONE_API_TOOLS"),
              os.path.join(HERE, "..", "..", "botphone-api", "schemas", "mcp-tools.json")]

# Parameters a step takes that the live tool does not have (the step form is richer in these places).
STEP_ONLY = {
    "screen_wait": {"any", "as"},
    "screen_tap": {"label", "raw"},
    "screen_type": {"input"},
    "screen_read": {"date", "optional"},
}
# Steps with no tool of their own in the published list.
NO_PUBLIC_TOOL = {"fill_login"}


@pytest.fixture(scope="module")
def tools():
    for p in CANDIDATES:
        if p and os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return {t["name"]: t for t in json.load(f)["tools"]}
    pytest.skip("mcp-tools.json from botphone-api not available (set BOTPHONE_API_TOOLS)")


def test_every_phone_tool_name_exists(tools):
    names = set(vocab.CORE_TOOLS) | set(vocab.DATA_TOOLS) | set(vocab.NOT_STEPS)
    assert sorted(names - set(tools)) == []


def test_every_step_is_a_tool(tools):
    assert sorted(set(vocab.STEP_PARAMS) - set(tools) - NO_PUBLIC_TOOL) == []


def test_step_parameters_are_the_tools_parameters(tools):
    for step, params in vocab.STEP_PARAMS.items():
        if step in NO_PUBLIC_TOOL:
            continue
        props = set(tools[step]["inputSchema"].get("properties", {}))
        extra = set(params) - props
        assert extra == STEP_ONLY.get(step, set()), (step, sorted(extra))


def test_the_replacement_names_in_old_tool_hints_are_tools(tools):
    for old, hint in vocab.OLD_TOOLS.items():
        assert hint.split()[0].split("{")[0] in tools, (old, hint)
