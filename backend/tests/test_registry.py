import asyncio
import re
from functools import partial
from pathlib import Path

import pytest

from agentmesh import main
from agentmesh.registry.loader import RegistryConfigurationError, load_registry

VALID_DEFINITIONS = """\
capabilities = [
    { id = "compose", description = "Write the brief." },
    { id = "verify", description = "Verify the brief." },
]
tools = [{ id = "catalog", description = "Find source material." }]
agents = [
    { id = "planner", role = "planner", prompt = "Plan.", capability_ids = ["compose"] },
    { id = "supervisor", role = "supervisor", prompt = "Supervise.", capability_ids = ["compose"] },
    { id = "writer", role = "worker", prompt = "Write.", capability_ids = ["compose"], allowed_tool_ids = ["catalog"] },
]

[[workflows]]
id = "brief"
version = 1
description = "Write a brief."
planner_agent_id = "planner"
supervisor_agent_id = "supervisor"
worker_agent_ids = ["writer"]
task_capability_ids = ["compose"]
"""


def test_startup_loads_bundled_workflow() -> None:
    async def inspect_startup() -> None:
        async with main.app.router.lifespan_context(main.app):
            registry = main.app.state.registry
            workflow = registry.workflows[("technical-decision-brief", 1)]
            assert registry.agents[workflow.planner_agent_id].role == "planner"
            assert registry.agents[workflow.supervisor_agent_id].role == "supervisor"
            assert registry.agents["brief-writer"].allowed_tool_ids == ()
            assert registry.tools["search-catalog"].id == "search-catalog"

            researchers = {
                agent_id
                for agent_id in workflow.worker_agent_ids
                if "research-catalog" in registry.agents[agent_id].capability_ids
            }
            assert researchers == {"catalog-researcher", "secondary-researcher"}

    asyncio.run(inspect_startup())


def test_workflow_versions_have_separate_registry_entries(tmp_path: Path) -> None:
    _, workflow = VALID_DEFINITIONS.split("[[workflows]]", maxsplit=1)
    config_path = tmp_path / "registry.toml"
    config_path.write_text(
        VALID_DEFINITIONS + "\n[[workflows]]" + workflow.replace("version = 1", "version = 2"),
        encoding="utf-8",
    )

    registry = load_registry(config_path)

    assert registry.workflows[("brief", 1)].version == 1
    assert registry.workflows[("brief", 2)].version == 2


@pytest.mark.parametrize(
    ("original", "replacement", "message"),
    [
        ('id = "writer"', 'id = "planner"', "Duplicate agent ID: 'planner'"),
        ('id = "verify"', 'id = "compose"', "Duplicate capability ID: 'compose'"),
        ('allowed_tool_ids = ["catalog"]', 'allowed_tool_ids = ["missing"]',
         "agent 'writer' allowed_tool_ids contains unknown IDs: missing"),
        ('capability_ids = ["compose"]', 'capability_ids = ["missing"]',
         "agent 'planner' capability_ids contains unknown IDs: missing"),
        ('planner_agent_id = "planner"', 'planner_agent_id = "missing"',
         "workflow 'brief' version 1 references unknown planner agent 'missing'"),
        ('planner_agent_id = "planner"', 'planner_agent_id = "writer"',
         "expects 'writer' to be a planner, but its role is 'worker'"),
        ('task_capability_ids = ["compose"]', 'task_capability_ids = ["verify"]',
         "workflow 'brief' version 1 has no worker for task capabilities: verify"),
        ('worker_agent_ids = ["writer"]', 'worker_agent_ids = ["writer", "writer"]',
         "IDs must be unique"),
        ("version = 1", 'version = "1"', "Input should be a valid integer"),
        ('prompt = "Write."', 'prompt = "  "', "String should have at least 1 character"),
        ('prompt = "Write."', 'prompt = "Write.", unexpected = true',
         "Extra inputs are not permitted"),
    ],
)
def test_invalid_definitions_identify_the_problem(
    tmp_path: Path, original: str, replacement: str, message: str
) -> None:
    config_path = tmp_path / "registry.toml"
    config_path.write_text(
        VALID_DEFINITIONS.replace(original, replacement, 1),
        encoding="utf-8",
    )

    with pytest.raises(RegistryConfigurationError, match=re.escape(message)) as error:
        load_registry(config_path)

    assert str(config_path) in str(error.value)


def test_duplicate_workflow_version_is_rejected(tmp_path: Path) -> None:
    _, workflow = VALID_DEFINITIONS.split("[[workflows]]", maxsplit=1)
    config_path = tmp_path / "registry.toml"
    config_path.write_text(VALID_DEFINITIONS + "\n[[workflows]]" + workflow, encoding="utf-8")

    with pytest.raises(RegistryConfigurationError, match="Duplicate workflow ID and version"):
        load_registry(config_path)


def test_invalid_registry_prevents_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "registry.toml"
    config_path.write_text("[[agents", encoding="utf-8")
    monkeypatch.setattr(main, "load_registry", partial(load_registry, config_path))

    async def start_app() -> None:
        async with main.app.router.lifespan_context(main.app):
            pytest.fail("Startup completed with an invalid registry")

    with pytest.raises(RegistryConfigurationError, match="Invalid registry file"):
        asyncio.run(start_app())
