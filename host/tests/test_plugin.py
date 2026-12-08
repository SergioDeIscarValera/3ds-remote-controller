"""The Claude Code plugin stays true to the package: its manifests agree, its MCP command
names this package, and every tool call its skills show exists with those parameters."""

import json
import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from rc3ds.mcp_server import server

REPOSITORY = Path(__file__).resolve().parents[2]
PLUGIN = REPOSITORY / "plugin"
HOST = REPOSITORY / "host"
SKILLS = sorted((PLUGIN / "skills").glob("*/SKILL.md"))
TOOL_CALL = re.compile(r"`([a-z_]+)\(([^`]*)\)`")
ARGUMENT = re.compile(r"\b([a-z_]+)=(?!=)")
GIT_SOURCE = re.compile(r"git\+https://[^\s\"`]+")


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _frontmatter(skill: Path) -> dict[str, str]:
    text = skill.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{skill} has no frontmatter"
    block = text.split("---\n", 2)[1]
    return dict(line.split(": ", 1) for line in block.strip().splitlines())


def test_the_marketplace_offers_the_plugin_by_its_own_name() -> None:
    marketplace = _json(REPOSITORY / ".claude-plugin" / "marketplace.json")
    manifest = _json(PLUGIN / ".claude-plugin" / "plugin.json")

    [entry] = marketplace["plugins"]
    assert entry["name"] == manifest["name"]
    assert (REPOSITORY / entry["source"]).resolve() == PLUGIN


def test_the_mcp_command_installs_this_package_and_its_server() -> None:
    project = tomllib.loads((HOST / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    manifest = _json(PLUGIN / ".claude-plugin" / "plugin.json")
    command = _json(PLUGIN / ".mcp.json")["mcpServers"]["rc3ds"]

    assert command["command"] == "uvx"
    flag, requirement, script = command["args"]
    package, source = requirement.split(" @ ")
    assert flag == "--from"
    assert package == f"{project['name']}[mcp]"
    assert "mcp" in project["optional-dependencies"]
    assert script in project["scripts"]
    assert source == f"git+{manifest['repository']}@v{manifest['version']}#subdirectory={HOST.name}"


@pytest.mark.parametrize(
    "document",
    [*SKILLS, REPOSITORY / "README.md"],
    ids=lambda path: path.parent.name if path.name == "SKILL.md" else path.name,
)
def test_a_document_installs_the_same_release_as_the_plugin(document: Path) -> None:
    command = _json(PLUGIN / ".mcp.json")["mcpServers"]["rc3ds"]
    source = command["args"][1].split(" @ ")[1]

    for mentioned in GIT_SOURCE.findall(document.read_text(encoding="utf-8")):
        assert mentioned == source


def test_there_are_four_skills() -> None:
    assert [skill.parent.name for skill in SKILLS] == [
        "build-and-deploy",
        "debug-a-crash",
        "measure-performance",
        "test-with-scenarios",
    ]


@pytest.mark.parametrize("skill", SKILLS, ids=lambda skill: skill.parent.name)
def test_each_skill_is_named_after_its_directory_and_says_when_to_use_it(skill: Path) -> None:
    frontmatter = _frontmatter(skill)

    assert frontmatter["name"] == skill.parent.name
    assert "Use when" in frontmatter["description"]


@pytest.mark.parametrize("skill", SKILLS, ids=lambda skill: skill.parent.name)
async def test_each_tool_call_in_a_skill_exists_with_its_parameters(skill: Path) -> None:
    async with Client(server) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    calls = TOOL_CALL.findall(skill.read_text(encoding="utf-8"))

    assert calls, f"{skill} shows no tool call"
    for name, arguments in calls:
        assert name in tools, f"{skill.parent.name} calls {name}, which the server lacks"
        accepted = set(tools[name].input_schema.get("properties", {}))
        unknown = set(ARGUMENT.findall(arguments)) - accepted
        assert not unknown, f"{skill.parent.name}: {name} takes no {sorted(unknown)}"
