import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from time import perf_counter
from typing import Annotated, Literal, NotRequired, Protocol, TypedDict
from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, Send, interrupt
from pydantic import ValidationError

from agentmesh.policy import MAX_HANDOFF_ARTIFACT_BYTES, PolicyFailure, require_text_size
from agentmesh.registry.loader import DefinitionRegistry
from agentmesh.registry.models import AgentDefinition, WorkflowDefinition

from .events import ExecutionProgress, ProgressObserver, elapsed_ms, notify_progress, observe_model_usage
from .handoffs import HandoffRejected, checkpoint_lineage, deliver_handoffs, issue_handoffs, run_correlation_id
from .models import (
    MAX_PLAN_TASKS,
    Plan,
    PlannedTask,
    RunError,
    RunResult,
    TaskResult,
    TransientExecutionError,
    WorkerFailure,
)

ATTEMPT_TIMEOUT_SECONDS = 12
RETRY_BACKOFF_SECONDS = 0.2


class Planner(Protocol):
    async def __call__(
        self, *, agent: AgentDefinition, workflow: WorkflowDefinition, request: str
    ) -> object: ...


class Worker(Protocol):
    async def __call__(
        self,
        *,
        agent: AgentDefinition,
        task: PlannedTask,
        request: str,
        previous_results: tuple[TaskResult, ...],
    ) -> str: ...


@dataclass(frozen=True)
class _ExecutionContext:
    registry: DefinitionRegistry
    workflow: WorkflowDefinition
    planner: Planner
    worker: Worker
    observe: ProgressObserver | None
    correlation_id: UUID
    restored_lineage: dict[str, tuple[int, tuple[str, ...]]]

    async def emit(self, event: ExecutionProgress) -> None:
        await notify_progress(self.observe, event)

    def restore_artifact_lineage(self, result: TaskResult) -> TaskResult:
        if result.handoff_depth == 0 and not result.ancestor_task_ids:
            depth, ancestors = self.restored_lineage.get(result.task_id, (0, ()))
            if depth:
                return replace(result, handoff_depth=depth, ancestor_task_ids=ancestors)
        return result


def _merge_outcomes(
    previous: dict[str, TaskResult | RunError], updates: dict[str, TaskResult | RunError]
) -> dict[str, TaskResult | RunError]:
    return previous | updates


class _RunState(TypedDict):
    request: str
    tasks: tuple[PlannedTask, ...]
    completed_tasks: tuple[TaskResult, ...]
    error: RunError | None
    outcomes: Annotated[dict[str, TaskResult | RunError], _merge_outcomes]
    require_approval: NotRequired[bool]


class _BranchInput(TypedDict):
    request: str
    task: PlannedTask
    previous_results: tuple[TaskResult, ...]


async def _attempt[Result](operation: Callable[[], Awaitable[Result]], max_attempts: int) -> Result:
    for attempt in range(1, max_attempts + 1):
        try:
            async with asyncio.timeout(ATTEMPT_TIMEOUT_SECONDS):
                return await operation()
        except (TimeoutError, TransientExecutionError):
            if attempt == max_attempts:
                raise
            await asyncio.sleep(RETRY_BACKOFF_SECONDS * 2 ** (attempt - 1))
    raise AssertionError("An execution attempt is required.")


async def _plan(state: _RunState, runtime: Runtime[_ExecutionContext]) -> dict[str, object]:
    context = runtime.context
    planner = context.registry.agents[context.workflow.planner_agent_id]
    await context.emit(ExecutionProgress("plan_started", agent_id=planner.id))
    started = perf_counter()
    plan = await _read_plan(state, context, planner)
    await context.emit(ExecutionProgress(
        "plan_failed" if isinstance(plan, RunError) else "plan_completed", agent_id=planner.id,
        duration_ms=elapsed_ms(started), error_code=plan.code if isinstance(plan, RunError) else None,
    ))
    return {"error": plan} if isinstance(plan, RunError) else {"tasks": plan.tasks}


async def _read_plan(state: _RunState, context: _ExecutionContext, planner: AgentDefinition) -> Plan | RunError:
    try:
        with observe_model_usage(context.observe, planner.id):
            proposal = await _attempt(
                lambda: context.planner(agent=planner, workflow=context.workflow, request=state["request"]),
                context.workflow.max_attempts,
            )
    except PolicyFailure as exc:
        return RunError(exc.code, str(exc), agent_id=planner.id)
    except TimeoutError:
        return RunError("planner_timeout", "The planner timed out.", agent_id=planner.id)
    except TransientExecutionError:
        return RunError("planner_unavailable", "The planner is unavailable.", agent_id=planner.id)
    except Exception:
        return RunError("planner_failed", "The planner failed.", agent_id=planner.id)

    try:
        plan = Plan.model_validate(proposal)
    except ValidationError:
        return RunError(
            "invalid_plan", f"Provide 1 to {MAX_PLAN_TASKS} tasks with unique IDs and dependencies on earlier tasks.",
            agent_id=planner.id,
        )

    allowed_capabilities = set(context.workflow.task_capability_ids)
    for task in plan.tasks:
        if task.capability_id not in allowed_capabilities:
            return RunError(
                "unsupported_capability", "The task requires a capability outside this workflow.", task_id=task.id,
            )
    return plan


def _supervise(state: _RunState) -> Literal["execute", "approval", "__end__"]:
    if state["error"] is not None:
        return END
    if len(state["completed_tasks"]) >= len(state["tasks"]):
        return "approval" if state.get("require_approval") else END
    return "execute"


def _after_plan(state: _RunState, runtime: Runtime[_ExecutionContext]) -> Literal["execute", "approval", "__end__"] | list[Send]:
    if runtime.context.workflow.max_parallel_tasks > 1 or any(task.depends_on is not None for task in state["tasks"]):
        return _dispatch(state, runtime)
    return _supervise(state)


def _dispatch(state: _RunState, runtime: Runtime[_ExecutionContext]) -> Literal["approval", "__end__"] | list[Send]:
    if state["error"] is not None:
        return END
    completed = {result.task_id: result for result in state["completed_tasks"]}
    ready: list[Send] = []
    preceding: list[str] = []
    for task in state["tasks"]:
        dependencies = preceding if task.depends_on is None else task.depends_on
        if task.id not in completed and completed.keys() >= set(dependencies):
            ready.append(Send("execute_branch", _BranchInput(
                request=state["request"],
                task=task,
                previous_results=tuple(completed[task_id] for task_id in preceding if task_id in dependencies),
            )))
        preceding.append(task.id)
    if ready:
        return ready[:runtime.context.workflow.max_parallel_tasks]
    return "approval" if state.get("require_approval") else END


def eligible_workers(
    task: PlannedTask, registry: DefinitionRegistry, worker_agent_ids: tuple[str, ...],
) -> list[AgentDefinition]:
    workers = (registry.agents[agent_id] for agent_id in worker_agent_ids)
    required_tools = set(task.required_tool_ids)
    candidates = (
        worker
        for worker in workers
        if task.capability_id in worker.capability_ids
        and required_tools.issubset(worker.allowed_tool_ids)
    )
    return sorted(candidates, key=lambda worker: (-worker.priority, worker.id))


async def _execute_task(
    task: PlannedTask, request: str, previous: tuple[TaskResult, ...], context: _ExecutionContext
) -> TaskResult | RunError:
    candidates = eligible_workers(task, context.registry, context.workflow.worker_agent_ids)
    if not candidates:
        return RunError(
            "no_eligible_agent", "No worker has both the required capability and tool permissions.", task_id=task.id
        )

    agent = candidates[0]
    previous = tuple(context.restore_artifact_lineage(result) for result in previous)
    try:
        messages = issue_handoffs(previous, task_id=task.id, receiver=agent.id, correlation_id=context.correlation_id)
        delivery = deliver_handoffs(
            messages, previous, task=task, receiver=agent.id,
            correlation_id=context.correlation_id, worker_ids=context.workflow.worker_agent_ids,
        )
        for artifact in delivery.artifacts:
            require_text_size(artifact.output, MAX_HANDOFF_ARTIFACT_BYTES, "handoff artifact")
    except (HandoffRejected, PolicyFailure) as exc:
        code = exc.code if isinstance(exc, PolicyFailure) else "handoff_rejected"
        await context.emit(ExecutionProgress(
            "task_failed", task_id=task.id, capability_id=task.capability_id, agent_id=agent.id,
            error_code=code,
        ))
        return RunError(code, str(exc), task.id, agent.id)
    await context.emit(ExecutionProgress(
        "task_started",
        task_id=task.id,
        capability_id=task.capability_id,
        agent_id=agent.id,
        eligible_agent_ids=tuple(worker.id for worker in candidates),
        handoffs=delivery.envelopes,
    ))
    started = perf_counter()
    outcome = await _call_worker(task, request, delivery.artifacts, context, agent)
    await context.emit(ExecutionProgress(
        "task_failed" if isinstance(outcome, RunError) else "task_completed",
        task_id=task.id, capability_id=task.capability_id, agent_id=agent.id,
        duration_ms=elapsed_ms(started), error_code=outcome.code if isinstance(outcome, RunError) else None,
    ))
    return outcome if isinstance(outcome, RunError) else replace(
        outcome, handoff_depth=delivery.depth, ancestor_task_ids=delivery.ancestors,
    )


async def _call_worker(
    task: PlannedTask, request: str, previous: tuple[TaskResult, ...], context: _ExecutionContext, agent: AgentDefinition
) -> TaskResult | RunError:
    try:
        with observe_model_usage(context.observe, agent.id, task.id):
            output = await _attempt(
                lambda: context.worker(agent=agent, task=task, request=request, previous_results=previous),
                context.workflow.max_attempts,
            )
    except (WorkerFailure, PolicyFailure) as exc:
        return RunError(exc.code, str(exc), task.id, agent.id)
    except TimeoutError:
        return RunError("worker_timeout", "The worker timed out.", task.id, agent.id)
    except TransientExecutionError:
        return RunError("worker_unavailable", "The worker is unavailable.", task.id, agent.id)
    except Exception:
        return RunError("worker_failed", "The worker failed.", task.id, agent.id)

    if not isinstance(output, str) or not output.strip():
        return RunError("invalid_worker_output", "The worker must return nonempty text.", task.id, agent.id)

    try:
        require_text_size(output, MAX_HANDOFF_ARTIFACT_BYTES, "task artifact")
    except PolicyFailure as exc:
        return RunError(exc.code, str(exc), task.id, agent.id)
    return TaskResult(task.id, task.capability_id, agent.id, output)


async def _execute(state: _RunState, runtime: Runtime[_ExecutionContext]) -> dict[str, object]:
    completed = state["completed_tasks"]
    task = state["tasks"][len(completed)]
    outcome = await _execute_task(task, state["request"], completed, runtime.context)
    if isinstance(outcome, RunError):
        return {"error": outcome}
    return {"completed_tasks": (*completed, outcome)}


async def _execute_branch(state: _BranchInput, runtime: Runtime[_ExecutionContext]) -> dict[str, object]:
    task = state["task"]
    outcome = await _execute_task(task, state["request"], state["previous_results"], runtime.context)
    return {"outcomes": {task.id: outcome}}


def _join(state: _RunState) -> dict[str, object]:
    outcomes = state["outcomes"]
    ordered = [outcomes[task.id] for task in state["tasks"] if task.id in outcomes]
    return {
        "completed_tasks": tuple(outcome for outcome in ordered if isinstance(outcome, TaskResult)),
        "error": next((outcome for outcome in ordered if isinstance(outcome, RunError)), None),
    }


def _approval(state: _RunState) -> dict[str, object]:
    if interrupt({"action": "publish_brief"}) is not True:
        return {"error": RunError("approval_checkpoint_missing", "An approved decision is required.")}
    return {}


_graph = StateGraph(_RunState, context_schema=_ExecutionContext)
_graph.add_node("plan", _plan)
_graph.add_node("execute", _execute)
_graph.add_node("execute_branch", _execute_branch, input_schema=_BranchInput)
_graph.add_node("join", _join)
_graph.add_node("approval", _approval)
_graph.add_edge(START, "plan")
_graph.add_conditional_edges("plan", _after_plan, ["execute", "execute_branch", "approval", END])
_graph.add_conditional_edges("execute", _supervise)
_graph.add_edge("execute_branch", "join")
_graph.add_conditional_edges("join", _dispatch, ["execute_branch", "approval", END])
_graph.add_edge("approval", END)


def compile_workflow_graph(checkpointer: BaseCheckpointSaver | None = None) -> CompiledStateGraph:
    return _graph.compile(checkpointer=checkpointer)


_compiled_graph = compile_workflow_graph()


async def run_workflow(
    registry: DefinitionRegistry,
    *,
    workflow_id: str,
    workflow_version: int,
    request: str,
    planner: Planner,
    worker: Worker,
    observe: ProgressObserver | None = None,
    graph: CompiledStateGraph | None = None,
    thread_id: str | None = None,
    resume: bool = False,
    require_approval: bool = False,
    approved: bool = False,
) -> RunResult:
    """Run one versioned workflow with caller-supplied planning and execution."""
    workflow = registry.workflows.get((workflow_id, workflow_version))
    if workflow is None:
        return RunResult(
            workflow_id,
            workflow_version,
            error=RunError("workflow_not_found", "The requested workflow version was not found."),
        )

    config = RunnableConfig(recursion_limit=MAX_PLAN_TASKS * 2 + 3)
    if thread_id is not None:
        config["configurable"] = {"thread_id": thread_id}

    inputs: dict[str, object] | Command | None = {
        "request": request, "tasks": (), "completed_tasks": (), "error": None, "require_approval": require_approval,
    }
    restored_lineage: dict[str, tuple[int, tuple[str, ...]]] = {}
    if resume or require_approval:
        if graph is None or thread_id is None:
            raise ValueError("Resuming or waiting for approval requires a checkpoint graph and thread ID.")
    if resume:
        stored = await graph.aget_state(config)
        if stored.interrupts:
            if not approved:
                return RunResult(workflow_id, workflow_version, stored.values["completed_tasks"], awaiting_approval=True)
            inputs = Command(resume=True)
        elif stored.next:
            inputs = None
            restored_lineage = checkpoint_lineage(stored.values.get("tasks", ()))
        elif "error" in stored.values:
            return RunResult(workflow_id, workflow_version, stored.values["completed_tasks"], stored.values["error"])
        elif approved:
            return RunResult(workflow_id, workflow_version, error=RunError(
                "approval_checkpoint_missing", "The approved workflow checkpoint was unavailable.",
            ))

    try:
        state = await (graph if graph is not None else _compiled_graph).ainvoke(
            inputs,
            context=_ExecutionContext(
                registry, workflow, planner, worker, observe, run_correlation_id(thread_id), restored_lineage,
            ),
            config=config,
            durability="sync" if graph is not None else None,
        )
    except GraphRecursionError:
        return RunResult(
            workflow_id,
            workflow_version,
            error=RunError("graph_limit_exceeded", "The graph exceeded its execution step limit."),
        )

    return RunResult(
        workflow_id, workflow_version, state["completed_tasks"], state["error"], bool(state.get("__interrupt__")),
    )
