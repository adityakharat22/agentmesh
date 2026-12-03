from dataclasses import dataclass
from typing import Literal, Self
from uuid import UUID, NAMESPACE_URL, uuid4, uuid5

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agentmesh.registry.models import Identifier

from .models import MAX_PLAN_TASKS, PlannedTask, TaskResult

MAX_HANDOFF_HOPS = MAX_PLAN_TASKS - 1


class HandoffRejected(ValueError):
    """An envelope could not deliver a committed dependency result."""


class AgentHandoff(BaseModel):
    """A versioned reference to an artifact already committed in this run."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True, revalidate_instances="always")

    version: Literal["1"]
    correlation_id: UUID
    message_id: UUID
    sender_agent_id: Identifier
    receiver_agent_id: Identifier
    source_task_id: Identifier
    task_id: Identifier
    hop: int = Field(strict=True, ge=1, le=MAX_HANDOFF_HOPS)

    @model_validator(mode="after")
    def validate_endpoints(self) -> Self:
        if self.source_task_id == self.task_id:
            raise ValueError("A task cannot hand an artifact to itself")
        return self


@dataclass(frozen=True)
class HandoffDelivery:
    artifacts: tuple[TaskResult, ...]
    envelopes: tuple[AgentHandoff, ...]
    depth: int
    ancestors: tuple[str, ...]


def run_correlation_id(thread_id: str | None) -> UUID:
    if thread_id is None:
        return uuid4()
    try:
        return UUID(thread_id)
    except ValueError:
        return uuid5(NAMESPACE_URL, f"agentmesh/thread/{thread_id}")


def checkpoint_lineage(tasks: tuple[PlannedTask, ...]) -> dict[str, tuple[int, tuple[str, ...]]]:
    """Recover lineage from the validated plan saved by older checkpoints."""
    lineage: dict[str, tuple[int, tuple[str, ...]]] = {}
    for task in tasks:
        dependencies = task.depends_on if task.depends_on is not None else tuple(lineage)
        ancestors = set(dependencies)
        depth = 0
        for dependency in dependencies:
            parent_depth, parent_ancestors = lineage[dependency]
            depth = max(depth, parent_depth + 1)
            ancestors.update(parent_ancestors)
        lineage[task.id] = depth, tuple(sorted(ancestors))
    return lineage


def _message_id(correlation_id: UUID, source: str, target: str, sender: str, receiver: str) -> UUID:
    return uuid5(correlation_id, f"handoff/1/{source}/{target}/{sender}/{receiver}")


def issue_handoffs(
    results: tuple[TaskResult, ...], *, task_id: str, receiver: str, correlation_id: UUID,
) -> tuple[AgentHandoff, ...]:
    try:
        return tuple(AgentHandoff(
            version="1", correlation_id=correlation_id,
            message_id=_message_id(correlation_id, result.task_id, task_id, result.agent_id, receiver),
            sender_agent_id=result.agent_id, receiver_agent_id=receiver, source_task_id=result.task_id,
            task_id=task_id, hop=result.handoff_depth + 1,
        ) for result in results)
    except ValidationError:
        raise HandoffRejected("The outbound handoff exceeded its bounds or was malformed.") from None


def deliver_handoffs(
    messages: tuple[object, ...], completed: tuple[TaskResult, ...], *, task: PlannedTask,
    receiver: str, correlation_id: UUID, worker_ids: tuple[str, ...],
) -> HandoffDelivery:
    sources = {result.task_id: result for result in completed}
    dependencies = sources.keys() if task.depends_on is None else set(task.depends_on)
    if (
        receiver not in worker_ids or len(sources) != len(completed) or len(messages) != len(sources)
        or len(messages) > MAX_HANDOFF_HOPS or dependencies != sources.keys()
    ):
        raise HandoffRejected("The handoffs do not match the scheduled dependencies.")

    accepted: dict[str, AgentHandoff] = {}
    ancestors: set[str] = set()
    for payload in messages:
        try:
            message = AgentHandoff.model_validate(payload)
        except ValidationError:
            raise HandoffRejected("A handoff envelope failed protocol validation.") from None
        source = sources.get(message.source_task_id)
        if source is None or source.task_id in accepted or source.agent_id not in worker_ids:
            raise HandoffRejected("The handoff has an unknown or duplicate sender artifact.")
        expected_id = _message_id(correlation_id, source.task_id, task.id, source.agent_id, receiver)
        if (
            message.correlation_id != correlation_id or message.message_id != expected_id
            or message.sender_agent_id != source.agent_id or message.receiver_agent_id != receiver
            or message.task_id != task.id or message.hop != source.handoff_depth + 1
        ):
            raise HandoffRejected("The handoff identity, correlation, or hop did not match its artifact.")
        if task.id in source.ancestor_task_ids:
            raise HandoffRejected("The handoff would create a cycle in the task lineage.")
        accepted[source.task_id] = message
        ancestors.update(source.ancestor_task_ids)
        ancestors.add(source.task_id)

    # Preserve the scheduler's artifact order even if the envelopes arrive in another order.
    ordered = tuple(accepted[result.task_id] for result in completed)
    artifacts = tuple(sources[message.source_task_id] for message in ordered)
    return HandoffDelivery(artifacts, ordered, max((message.hop for message in ordered), default=0), tuple(sorted(ancestors)))
