import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from pydantic import ValidationError

from .models import (
    AgentDefinition,
    AgentRole,
    CapabilityDefinition,
    RegistryConfig,
    ToolReference,
    WorkflowDefinition,
)

DEFAULT_DEFINITIONS_PATH = Path(__file__).with_name("definitions.toml")


class RegistryConfigurationError(ValueError):
    """A registry file could not be loaded or contains invalid definitions."""


@dataclass(frozen=True)
class DefinitionRegistry:
    capabilities: Mapping[str, CapabilityDefinition]
    tools: Mapping[str, ToolReference]
    agents: Mapping[str, AgentDefinition]
    workflows: Mapping[tuple[str, int], WorkflowDefinition]


def load_registry(path: Path = DEFAULT_DEFINITIONS_PATH) -> DefinitionRegistry:
    """Read and validate a complete registry before making it available."""
    try:
        config = RegistryConfig.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
        return _build_registry(config)
    except (
        OSError,
        UnicodeError,
        tomllib.TOMLDecodeError,
        ValidationError,
        RegistryConfigurationError,
    ) as exc:
        raise RegistryConfigurationError(f"Invalid registry file {path}: {exc}") from exc


def _build_registry(config: RegistryConfig) -> DefinitionRegistry:
    capabilities = _index_unique(config.capabilities, lambda capability: capability.id, "capability ID")
    tools = _index_unique(config.tools, lambda tool: tool.id, "tool ID")
    agents = _index_unique(config.agents, lambda agent: agent.id, "agent ID")
    workflows = _index_unique(
        config.workflows,
        lambda workflow: (workflow.id, workflow.version),
        "workflow ID and version",
    )

    for agent in agents.values():
        _require_known_ids(agent.capability_ids, capabilities, f"agent '{agent.id}' capability_ids")
        _require_known_ids(agent.allowed_tool_ids, tools, f"agent '{agent.id}' allowed_tool_ids")

    for workflow in workflows.values():
        _validate_workflow(workflow, agents, capabilities)

    return DefinitionRegistry(capabilities=capabilities, tools=tools, agents=agents, workflows=workflows)


def _index_unique[Key, Item](
    definitions: Iterable[Item],
    key_for: Callable[[Item], Key],
    label: str,
) -> Mapping[Key, Item]:
    index: dict[Key, Item] = {}
    for definition in definitions:
        key = key_for(definition)
        if key in index:
            raise RegistryConfigurationError(f"Duplicate {label}: {key!r}")
        index[key] = definition
    return MappingProxyType(index)


def _require_known_ids(ids: Iterable[str], known: Iterable[str], field: str) -> None:
    unknown = sorted(set(ids).difference(known))
    if unknown:
        raise RegistryConfigurationError(f"{field} contains unknown IDs: {', '.join(unknown)}")


def _validate_workflow(
    workflow: WorkflowDefinition,
    agents: Mapping[str, AgentDefinition],
    capabilities: Mapping[str, CapabilityDefinition],
) -> None:
    context = f"workflow '{workflow.id}' version {workflow.version}"
    _require_known_ids(workflow.task_capability_ids, capabilities, f"{context} task_capability_ids")
    _require_agent_role(workflow.planner_agent_id, "planner", agents, context)
    _require_agent_role(workflow.supervisor_agent_id, "supervisor", agents, context)

    worker_capabilities: set[str] = set()
    for worker_id in workflow.worker_agent_ids:
        worker = _require_agent_role(worker_id, "worker", agents, context)
        worker_capabilities.update(worker.capability_ids)

    uncovered = sorted(set(workflow.task_capability_ids).difference(worker_capabilities))
    if uncovered:
        raise RegistryConfigurationError(
            f"{context} has no worker for task capabilities: {', '.join(uncovered)}"
        )


def _require_agent_role(
    agent_id: str,
    role: AgentRole,
    agents: Mapping[str, AgentDefinition],
    context: str,
) -> AgentDefinition:
    agent = agents.get(agent_id)
    if agent is None:
        raise RegistryConfigurationError(f"{context} references unknown {role} agent '{agent_id}'")
    if agent.role != role:
        raise RegistryConfigurationError(
            f"{context} expects '{agent_id}' to be a {role}, but its role is '{agent.role}'"
        )
    return agent
