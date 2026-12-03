from dataclasses import dataclass, field
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agentmesh.policy import PolicyCode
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
    depends_on: IdList | None = None


class Plan(BaseModel):
    model_config = _PLAN_MODEL_CONFIG

    tasks: tuple[PlannedTask, ...] = Field(min_length=1, max_length=MAX_PLAN_TASKS)

    @model_validator(mode="after")
    def validate_unique_task_ids(self) -> Self:
        unique_ids(tuple(task.id for task in self.tasks))
        preceding: set[str] = set()
        for task in self.tasks:
            if task.depends_on is not None and not preceding.issuperset(task.depends_on):
                raise ValueError("Task dependencies must refer to earlier tasks in the plan")
            preceding.add(task.id)
        return self


@dataclass(frozen=True)
class TaskResult:
    task_id: str
    capability_id: str
    agent_id: str
    output: str = field(repr=False)
    handoff_depth: int = 0
    ancestor_task_ids: tuple[str, ...] = ()


ToolFailureCode = Literal["tool_timeout", "tool_unavailable"]
WorkerErrorCode = Literal[ToolFailureCode, "tool_rejected", "no_evidence", "invalid_citations", "review_rejected"]


class WorkerFailure(Exception):
    """An expected worker failure with a safe message for the run result."""

    def __init__(self, code: WorkerErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class TransientExecutionError(Exception):
    """An adapter failure eligible for retry when the workflow permits replay."""


RunErrorCode = Literal[
    PolicyCode,
    WorkerErrorCode,
    "workflow_not_found",
    "planner_failed",
    "planner_timeout",
    "planner_unavailable",
    "invalid_plan",
    "unsupported_capability",
    "no_eligible_agent",
    "worker_failed",
    "worker_timeout",
    "worker_unavailable",
    "invalid_worker_output",
    "graph_limit_exceeded",
    "approval_checkpoint_missing",
    "handoff_rejected",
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
    awaiting_approval: bool = False

    @property
    def status(self) -> Literal["succeeded", "failed", "awaiting_approval"]:
        if self.awaiting_approval:
            return "awaiting_approval"
        return "failed" if self.error is not None else "succeeded"
