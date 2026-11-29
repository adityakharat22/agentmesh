from dataclasses import dataclass, field
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agentmesh.registry.models import Identifier, IdList, Text, unique_ids

MAX_PLAN_TASKS = 8

_PLAN_MODEL_CONFIG = ConfigDict(
    extra="forbid",
    frozen=True,
    hide_input_in_errors=True,
    revalidate_instances="always",
)


class PlannedTask(BaseModel):
    model_config = _PLAN_MODEL_CONFIG

    id: Identifier
    capability_id: Identifier
    instruction: Text = Field(repr=False)
    required_tool_ids: IdList = ()


class Plan(BaseModel):
    model_config = _PLAN_MODEL_CONFIG

    tasks: tuple[PlannedTask, ...] = Field(min_length=1, max_length=MAX_PLAN_TASKS)

    @model_validator(mode="after")
    def validate_unique_task_ids(self) -> Self:
        unique_ids(tuple(task.id for task in self.tasks))
        return self


@dataclass(frozen=True)
class TaskResult:
    task_id: str
    capability_id: str
    agent_id: str
    output: str = field(repr=False)


WorkerErrorCode = Literal["tool_rejected", "no_evidence", "invalid_citations", "review_rejected"]


class WorkerFailure(Exception):
    """An expected worker failure with a safe message for the run result."""

    def __init__(self, code: WorkerErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


RunErrorCode = Literal[
    WorkerErrorCode,
    "workflow_not_found",
    "planner_failed",
    "invalid_plan",
    "unsupported_capability",
    "no_eligible_agent",
    "worker_failed",
    "invalid_worker_output",
    "graph_limit_exceeded",
]


@dataclass(frozen=True)
class RunError:
    code: RunErrorCode
    message: str
    task_id: str | None = None
    agent_id: str | None = None


@dataclass(frozen=True)
class RunResult:
    workflow_id: str
    workflow_version: int
    completed_tasks: tuple[TaskResult, ...] = ()
    error: RunError | None = None

    @property
    def status(self) -> Literal["succeeded", "failed"]:
        return "failed" if self.error is not None else "succeeded"
