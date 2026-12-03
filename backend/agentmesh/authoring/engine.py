from dataclasses import dataclass, replace
from heapq import heapify, heappop, heappush
from time import perf_counter

from langgraph.graph.state import CompiledStateGraph

from agentmesh.orchestration.engine import eligible_workers, run_workflow
from agentmesh.orchestration.events import ExecutionProgress, ProgressObserver, elapsed_ms, notify_progress
from agentmesh.orchestration.models import Plan, PlannedTask, RunResult, TaskResult, WorkerFailure
from agentmesh.registry.loader import DefinitionRegistry
from agentmesh.registry.models import AgentDefinition, WorkflowDefinition
from agentmesh.tools.catalog import CATALOG_TOOL_ID, CATALOG_VERSION, CatalogExcerpt, CatalogQuery, CatalogResult
from agentmesh.tools.registry import ToolCallFailed, ToolCallRejected, ToolRegistry
from agentmesh.workflows.decision_brief import WORKFLOW_ID, WORKFLOW_VERSION

from .models import WorkflowDraft, WorkflowVersion


class GraphValidationError(ValueError):
    """A draft cannot be executed under the builder's graph and registry rules."""


@dataclass(frozen=True)
class AuthoredExecution:
    version: WorkflowVersion
    inputs: CatalogQuery


def compile_plan(
    draft: WorkflowDraft, registry: DefinitionRegistry, tools: ToolRegistry, version: int,
) -> tuple[WorkflowDefinition, Plan]:
    if any(key[0] == draft.workflow_id for key in registry.workflows):
        raise GraphValidationError("Use a workflow ID different from the bundled workflow IDs.")
    nodes = {node.id: node for node in draft.nodes}
    if not nodes or len(nodes) != len(draft.nodes):
        raise GraphValidationError("The graph needs at least one node and unique node IDs.")

    dependencies: dict[str, set[str]] = {key: set() for key in nodes}
    successors: dict[str, list[str]] = {key: [] for key in nodes}
    for edge in draft.edges:
        if edge.source not in nodes or edge.target not in nodes:
            raise GraphValidationError("Each edge must connect two existing nodes.")
        if edge.source == edge.target or edge.source in dependencies[edge.target]:
            raise GraphValidationError("Self connections and duplicate edges are invalid.")
        dependencies[edge.target].add(edge.source)
        successors[edge.source].append(edge.target)

    remaining = {key: len(parents) for key, parents in dependencies.items()}
    ready = [key for key in nodes if remaining[key] == 0]
    heapify(ready)
    order: list[str] = []
    while ready:
        current = heappop(ready)
        order.append(current)
        for successor in successors[current]:
            remaining[successor] -= 1
            if remaining[successor] == 0:
                heappush(ready, successor)
    if len(order) != len(nodes):
        raise GraphValidationError("The graph contains a cycle. Remove an edge from the cycle.")
    if sum(not outgoing for outgoing in successors.values()) != 1:
        raise GraphValidationError("The graph must have one output node. Connect all branches to one output.")

    base = registry.workflows.get((WORKFLOW_ID, WORKFLOW_VERSION))
    if base is None:
        raise GraphValidationError("The bundled worker policy is unavailable.")
    tasks: list[PlannedTask] = []
    for key in order:
        node = nodes[key]
        is_search = node.kind == "catalog-search"
        if not is_search and (not dependencies[key] or node.query_override is not None):
            raise GraphValidationError("Collect evidence needs an incoming dependency and accepts no search override.")
        task = PlannedTask(
            id=key, instruction=node.kind,
            capability_id="research-catalog" if is_search else "draft-brief",
            required_tool_ids=(CATALOG_TOOL_ID,) if is_search else (), depends_on=tuple(sorted(dependencies[key])),
        )
        candidates = eligible_workers(task, registry, base.worker_agent_ids)
        if not candidates:
            raise GraphValidationError(f"Node '{key}' has no worker with the required capability and tool permissions.")
        try:
            tools.specs(candidates[0], task)
        except ToolCallRejected:
            raise GraphValidationError(f"Node '{key}' requires a tool unavailable under the worker policy.") from None
        tasks.append(task)

    definition = base.model_copy(update={
        "id": draft.workflow_id, "version": version, "description": draft.title,
        "task_capability_ids": tuple(dict.fromkeys(task.capability_id for task in tasks)),
        "max_parallel_tasks": draft.max_parallel_tasks,
    })
    return definition, Plan(tasks=tuple(tasks))


async def execute_authored(
    execution: AuthoredExecution, registry: DefinitionRegistry, tools: ToolRegistry, *,
    observe: ProgressObserver, graph: CompiledStateGraph, thread_id: str, resume: bool,
) -> tuple[RunResult, CatalogResult | None]:
    draft = execution.version.graph
    definition, plan = compile_plan(draft, registry, tools, execution.version.version)
    definitions = replace(registry, workflows={**registry.workflows, (definition.id, definition.version): definition})
    nodes = {node.id: node for node in draft.nodes}

    async def planner(*, agent: AgentDefinition, workflow: WorkflowDefinition, request: str) -> Plan:
        return plan

    async def worker(
        *, agent: AgentDefinition, task: PlannedTask, request: str, previous_results: tuple[TaskResult, ...],
    ) -> str:
        node = nodes[task.id]
        if node.kind == "collect-evidence":
            found: dict[str, CatalogExcerpt] = {}
            for previous in previous_results:
                for entry in CatalogResult.model_validate_json(previous.output).excerpts:
                    found.setdefault(entry.source_id, entry)
            return CatalogResult(catalog_version=CATALOG_VERSION, excerpts=tuple(found.values())).model_dump_json()

        started = perf_counter()
        query = node.query_override or execution.inputs.query
        try:
            result = await tools.aexecute(agent, task, CATALOG_TOOL_ID, {"query": query, "limit": execution.inputs.limit})
            if not isinstance(result, CatalogResult):
                raise ToolCallRejected("The catalog returned an unexpected result.")
        except (ToolCallRejected, ToolCallFailed) as exc:
            code = exc.code if isinstance(exc, ToolCallFailed) else "tool_rejected"
            await notify_progress(observe, ExecutionProgress(
                "tool_failed", task_id=task.id, agent_id=agent.id, capability_id=task.capability_id,
                tool_id=CATALOG_TOOL_ID, duration_ms=elapsed_ms(started), error_code=code,
            ))
            raise WorkerFailure(code, str(exc)) from None
        await notify_progress(observe, ExecutionProgress(
            "tool_completed", task_id=task.id, agent_id=agent.id, capability_id=task.capability_id,
            tool_id=CATALOG_TOOL_ID, duration_ms=elapsed_ms(started), source_count=len(result.excerpts),
        ))
        return result.model_dump_json()

    run = await run_workflow(
        definitions, workflow_id=definition.id, workflow_version=definition.version, request="",
        planner=planner, worker=worker, observe=observe, graph=graph, thread_id=thread_id, resume=resume,
    )
    return run, CatalogResult.model_validate_json(run.completed_tasks[-1].output) if run.error is None else None
