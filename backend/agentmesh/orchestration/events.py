from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

ProgressType = Literal["plan_started", "plan_completed", "task_started", "task_completed", "tool_completed"]


@dataclass(frozen=True)
class ExecutionProgress:
    type: ProgressType
    task_id: str | None = None
    capability_id: str | None = None
    agent_id: str | None = None
    eligible_agent_ids: tuple[str, ...] = ()
    tool_id: str | None = None
    source_count: int | None = None


type ProgressObserver = Callable[[ExecutionProgress], None]
