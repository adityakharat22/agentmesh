from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
AgentRole = Literal["planner", "supervisor", "worker"]


def unique_ids(ids: tuple[str, ...]) -> tuple[str, ...]:
    if len(set(ids)) != len(ids):
        raise ValueError("IDs must be unique")
    return ids


IdList = Annotated[tuple[Identifier, ...], AfterValidator(unique_ids)]


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class CapabilityDefinition(Definition):
    id: Identifier
    description: Text


class ToolReference(Definition):
    id: Identifier
    description: Text


class AgentDefinition(Definition):
    id: Identifier
    role: AgentRole
    prompt: Text = Field(repr=False)
    capability_ids: IdList = Field(min_length=1)
    allowed_tool_ids: IdList = ()
    priority: int = Field(default=0, strict=True)


class WorkflowDefinition(Definition):
    id: Identifier
    version: int = Field(strict=True, ge=1)
    description: Text
    planner_agent_id: Identifier
    supervisor_agent_id: Identifier
    worker_agent_ids: IdList = Field(min_length=1)
    task_capability_ids: IdList = Field(min_length=1)
    max_parallel_tasks: int = Field(default=1, strict=True, ge=1, le=4)
    max_attempts: int = Field(default=1, strict=True, ge=1, le=3)


class RegistryConfig(Definition):
    capabilities: tuple[CapabilityDefinition, ...] = Field(min_length=1)
    tools: tuple[ToolReference, ...] = ()
    agents: tuple[AgentDefinition, ...] = Field(min_length=1)
    workflows: tuple[WorkflowDefinition, ...] = Field(min_length=1)
