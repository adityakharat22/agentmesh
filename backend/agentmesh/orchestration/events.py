from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from time import perf_counter
from typing import Literal

from .handoffs import AgentHandoff

ProgressType = Literal[
    "plan_started", "plan_completed", "plan_failed", "task_started", "task_completed", "task_failed",
    "tool_completed", "tool_failed", "model_usage", "model_fallback",
]


@dataclass(frozen=True)
class ExecutionProgress:
    type: ProgressType
    task_id: str | None = None
    capability_id: str | None = None
    agent_id: str | None = None
    eligible_agent_ids: tuple[str, ...] = ()
    tool_id: str | None = None
    source_count: int | None = None
    duration_ms: float | None = None
    error_code: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    handoffs: tuple[AgentHandoff, ...] = ()
    model_id: str | None = None


type ProgressObserver = Callable[[ExecutionProgress], Awaitable[None] | None]

_usage_context: ContextVar[tuple[ProgressObserver | None, str, str | None] | None] = ContextVar(
    "agentmesh_model_usage", default=None
)


@contextmanager
def observe_model_usage(observe: ProgressObserver | None, agent_id: str, task_id: str | None = None):
    context = _usage_context.set((observe, agent_id, task_id))
    try:
        yield
    finally:
        _usage_context.reset(context)


async def report_model_usage(input_tokens: int, output_tokens: int, total_tokens: int, *, model_id: str) -> None:
    context = _usage_context.get()
    if context is not None:
        observe, agent_id, task_id = context
        await notify_progress(observe, ExecutionProgress(
            "model_usage", task_id=task_id, agent_id=agent_id, input_tokens=input_tokens,
            output_tokens=output_tokens, total_tokens=total_tokens, model_id=model_id,
        ))


async def report_model_fallback(model_id: str) -> None:
    context = _usage_context.get()
    if context is not None:
        observe, agent_id, task_id = context
        await notify_progress(observe, ExecutionProgress(
            "model_fallback", task_id=task_id, agent_id=agent_id, model_id=model_id,
        ))


def elapsed_ms(started_at: float) -> float:
    return round((perf_counter() - started_at) * 1000, 1)


async def notify_progress(observer: ProgressObserver | None, progress: ExecutionProgress) -> None:
    if observer is None:
        return
    pending = observer(progress)
    if pending is not None:
        await pending
