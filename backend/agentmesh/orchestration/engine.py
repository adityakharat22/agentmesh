from dataclasses import dataclass
from typing import Literal, Protocol, TypedDict

from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from pydantic import ValidationError

from agentmesh.registry.loader import DefinitionRegistry
from agentmesh.registry.models import AgentDefinition, WorkflowDefinition

from .events import ExecutionProgress, ProgressObserver
from .models import MAX_PLAN_TASKS, Plan, PlannedTask, RunError, RunResult, TaskResult, WorkerFailure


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

    def emit(self, event: ExecutionProgress) -> None:
        if self.observe is not None:
            self.observe(event)


class _RunState(TypedDict):
    request: str
    tasks: tuple[PlannedTask, ...]
    completed_tasks: tuple[TaskResult, ...]
    error: RunError | None


async def _plan(state: _RunState, runtime: Runtime[_ExecutionContext]) -> dict[str, object]:
    context = runtime.context
    planner = context.registry.agents[context.workflow.planner_agent_id]
    context.emit(ExecutionProgress("plan_started", agent_id=planner.id))
    try:
        proposal = await context.planner(
            agent=planner, workflow=context.workflow, request=state["request"]
        )
    except Exception:
        return {"error": RunError("planner_failed", "The planner failed.", agent_id=planner.id)}

    try:
        plan = Plan.model_validate(proposal)
    except ValidationError:
        return {
            "error": RunError(
                "invalid_plan",
                f"The planner must return 1 to {MAX_PLAN_TASKS} valid tasks with unique IDs.",
                agent_id=planner.id,
            )
        }

    allowed_capabilities = set(context.workflow.task_capability_ids)
    for task in plan.tasks:
        if task.capability_id not in allowed_capabilities:
            return {
                "error": RunError(
                    "unsupported_capability",
                    "The task requires a capability outside this workflow.",
                    task_id=task.id,
                )
            }
    context.emit(ExecutionProgress("plan_completed", agent_id=planner.id))
    return {"tasks": plan.tasks}


def _supervise(state: _RunState) -> Literal["execute", "__end__"]:
    if state["error"] is not None or len(state["completed_tasks"]) >= len(state["tasks"]):
        return END
    return "execute"


def _eligible_workers(task: PlannedTask, context: _ExecutionContext) -> list[AgentDefinition]:
    workers = (context.registry.agents[agent_id] for agent_id in context.workflow.worker_agent_ids)
    required_tools = set(task.required_tool_ids)
    candidates = (
        worker
        for worker in workers
        if task.capability_id in worker.capability_ids
        and required_tools.issubset(worker.allowed_tool_ids)
    )
    return sorted(candidates, key=lambda worker: (-worker.priority, worker.id))


async def _execute(state: _RunState, runtime: Runtime[_ExecutionContext]) -> dict[str, object]:
    context = runtime.context
    completed = state["completed_tasks"]
    task = state["tasks"][len(completed)]
    candidates = _eligible_workers(task, context)
    if not candidates:
        return {
            "error": RunError(
                "no_eligible_agent",
                "No worker has both the required capability and tool permissions.",
                task_id=task.id,
            )
        }

    agent = candidates[0]
    context.emit(ExecutionProgress(
        "task_started",
        task_id=task.id,
        capability_id=task.capability_id,
        agent_id=agent.id,
        eligible_agent_ids=tuple(worker.id for worker in candidates),
    ))
    try:
        output = await context.worker(
            agent=agent, task=task, request=state["request"], previous_results=completed
        )
    except WorkerFailure as exc:
        return {"error": RunError(exc.code, str(exc), task.id, agent.id)}
    except Exception:
        return {"error": RunError("worker_failed", "The worker failed.", task.id, agent.id)}

    if not isinstance(output, str) or not output.strip():
        return {
            "error": RunError(
                "invalid_worker_output", "The worker must return nonempty text.", task.id, agent.id
            )
        }

    result = TaskResult(task.id, task.capability_id, agent.id, output)
    context.emit(ExecutionProgress(
        "task_completed", task_id=task.id, capability_id=task.capability_id, agent_id=agent.id
    ))
    return {"completed_tasks": (*completed, result)}


_graph = StateGraph(_RunState, context_schema=_ExecutionContext)
_graph.add_node("plan", _plan)
_graph.add_node("execute", _execute)
_graph.add_edge(START, "plan")
_graph.add_conditional_edges("plan", _supervise)
_graph.add_conditional_edges("execute", _supervise)
_compiled_graph = _graph.compile()


async def run_workflow(
    registry: DefinitionRegistry,
    *,
    workflow_id: str,
    workflow_version: int,
    request: str,
    planner: Planner,
    worker: Worker,
    observe: ProgressObserver | None = None,
) -> RunResult:
    """Run one versioned workflow with caller-supplied planning and execution."""
    workflow = registry.workflows.get((workflow_id, workflow_version))
    if workflow is None:
        return RunResult(
            workflow_id,
            workflow_version,
            error=RunError("workflow_not_found", "The requested workflow version was not found."),
        )

    try:
        state = await _compiled_graph.ainvoke(
            {"request": request, "tasks": (), "completed_tasks": (), "error": None},
            context=_ExecutionContext(registry, workflow, planner, worker, observe),
            config={"recursion_limit": MAX_PLAN_TASKS + 2},
        )
    except GraphRecursionError:
        return RunResult(
            workflow_id,
            workflow_version,
            error=RunError("graph_limit_exceeded", "The graph exceeded its execution step limit."),
        )

    return RunResult(workflow_id, workflow_version, state["completed_tasks"], state["error"])
