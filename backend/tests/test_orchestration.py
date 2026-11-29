import asyncio
from dataclasses import replace

import pytest

from agentmesh.orchestration.engine import Planner, Worker, run_workflow
from agentmesh.orchestration.models import MAX_PLAN_TASKS, PlannedTask, RunResult, TaskResult
from agentmesh.registry.loader import DefinitionRegistry, load_registry
from agentmesh.registry.models import AgentDefinition, WorkflowDefinition

WORKFLOW_ID = "technical-decision-brief"
REQUEST = "Compare two cache designs for a read-heavy workload."


@pytest.fixture
def registry() -> DefinitionRegistry:
    return load_registry()


def task(
    task_id: str, capability: str, *, required_tools: tuple[str, ...] = ()
) -> dict[str, object]:
    return {
        "id": task_id,
        "capability_id": capability,
        "instruction": f"Complete the {task_id} task.",
        "required_tool_ids": required_tools,
    }


def planner_returning(proposal: object) -> Planner:
    async def plan(
        *, agent: AgentDefinition, workflow: WorkflowDefinition, request: str
    ) -> object:
        assert agent.id == "brief-planner"
        assert workflow.id == WORKFLOW_ID
        assert request == REQUEST
        return proposal

    return plan


async def fake_worker(
    *,
    agent: AgentDefinition,
    task: PlannedTask,
    request: str,
    previous_results: tuple[TaskResult, ...],
) -> str:
    return f"{agent.id} completed {task.id}"


async def unexpected_worker(
    *,
    agent: AgentDefinition,
    task: PlannedTask,
    request: str,
    previous_results: tuple[TaskResult, ...],
) -> str:
    pytest.fail(f"Unexpected execution of {task.id} by {agent.id}")


def run(
    registry: DefinitionRegistry,
    planner: Planner,
    worker: Worker = fake_worker,
    *,
    workflow_version: int = 1,
) -> RunResult:
    return asyncio.run(
        run_workflow(
            registry,
            workflow_id=WORKFLOW_ID,
            workflow_version=workflow_version,
            request=REQUEST,
            planner=planner,
            worker=worker,
        )
    )


def test_routes_tasks_in_sequence_and_passes_previous_results(registry: DefinitionRegistry) -> None:
    tasks = [
        task("research", "research-catalog", required_tools=("search-catalog",)),
        task("draft", "draft-brief"),
        task("review", "review-brief"),
    ]
    history: list[tuple[str, tuple[str, ...]]] = []

    async def record(
        *,
        agent: AgentDefinition,
        task: PlannedTask,
        request: str,
        previous_results: tuple[TaskResult, ...],
    ) -> str:
        assert request == REQUEST
        history.append((task.id, tuple(result.output for result in previous_results)))
        return f"{task.id} complete"

    result = run(registry, planner_returning({"tasks": tasks}), record)

    assert result.status == "succeeded"
    assert result.error is None
    assert history == [
        ("research", ()),
        ("draft", ("research complete",)),
        ("review", ("research complete", "draft complete")),
    ]
    assert [step.agent_id for step in result.completed_tasks] == [
        "catalog-researcher",
        "brief-writer",
        "brief-reviewer",
    ]


def test_equal_priorities_use_agent_id_within_the_workflow(registry: DefinitionRegistry) -> None:
    primary = registry.agents["catalog-researcher"]
    secondary = registry.agents["secondary-researcher"].model_copy(
        update={"priority": primary.priority}
    )
    outside_pool = primary.model_copy(update={"id": "outside-pool", "priority": 99})
    key = (WORKFLOW_ID, 1)
    workflow = registry.workflows[key].model_copy(
        update={"worker_agent_ids": (secondary.id, primary.id, "brief-writer", "brief-reviewer")}
    )
    registry = replace(
        registry,
        agents={**registry.agents, secondary.id: secondary, outside_pool.id: outside_pool},
        workflows={**registry.workflows, key: workflow},
    )

    result = run(registry, planner_returning({"tasks": [task("research", "research-catalog")]}))

    assert result.completed_tasks[0].agent_id == "catalog-researcher"


def test_tool_permission_can_exclude_the_higher_priority_worker(registry: DefinitionRegistry) -> None:
    primary = registry.agents["catalog-researcher"].model_copy(update={"allowed_tool_ids": ()})
    registry = replace(registry, agents={**registry.agents, primary.id: primary})
    research = task("research", "research-catalog", required_tools=("search-catalog",))

    result = run(registry, planner_returning({"tasks": [research]}))

    assert result.completed_tasks[0].agent_id == "secondary-researcher"


def test_higher_priority_wins_before_agent_id(registry: DefinitionRegistry) -> None:
    primary = registry.agents["catalog-researcher"]
    secondary = registry.agents["secondary-researcher"].model_copy(
        update={"priority": primary.priority + 1}
    )
    registry = replace(registry, agents={**registry.agents, secondary.id: secondary})
    research = task("research", "research-catalog", required_tools=("search-catalog",))

    result = run(registry, planner_returning({"tasks": [research]}))

    assert result.completed_tasks[0].agent_id == secondary.id


def test_missing_permissions_fail_without_executing_the_task(registry: DefinitionRegistry) -> None:
    restricted_task = task("draft", "draft-brief", required_tools=("search-catalog",))

    result = run(registry, planner_returning({"tasks": [restricted_task]}), unexpected_worker)

    assert result.status == "failed"
    assert result.error is not None
    assert result.error.code == "no_eligible_agent"
    assert result.error.task_id == "draft"
    assert result.completed_tasks == ()


@pytest.mark.parametrize("capability", ["unknown", "plan-tasks"])
def test_capabilities_outside_the_workflow_invalidate_the_plan_before_execution(
    registry: DefinitionRegistry, capability: str
) -> None:
    tasks = [task("draft", "draft-brief"), task("unsupported", capability)]

    result = run(registry, planner_returning({"tasks": tasks}), unexpected_worker)

    assert result.error is not None
    assert result.error.code == "unsupported_capability"
    assert result.error.task_id == "unsupported"
    assert result.completed_tasks == ()


@pytest.mark.parametrize(
    "proposal",
    [
        None,
        {"tasks": []},
        {"tasks": [{"id": "incomplete"}]},
        {"tasks": [task("duplicate", "draft-brief"), task("duplicate", "review-brief")]},
        {"tasks": [task(f"draft-{index}", "draft-brief") for index in range(MAX_PLAN_TASKS + 1)]},
    ],
)
def test_rejects_malformed_or_oversized_plans(
    registry: DefinitionRegistry, proposal: object
) -> None:
    result = run(registry, planner_returning(proposal), unexpected_worker)

    assert result.status == "failed"
    assert result.error is not None
    assert result.error.code == "invalid_plan"
    assert result.completed_tasks == ()


def test_graph_finishes_a_maximum_length_plan_and_can_be_reused(registry: DefinitionRegistry) -> None:
    tasks = [task(f"draft-{index}", "draft-brief") for index in range(MAX_PLAN_TASKS)]

    result = run(registry, planner_returning({"tasks": tasks}))
    next_result = run(registry, planner_returning({"tasks": [task("review", "review-brief")]}))

    assert result.status == "succeeded"
    assert [step.task_id for step in result.completed_tasks] == [entry["id"] for entry in tasks]
    assert [step.task_id for step in next_result.completed_tasks] == ["review"]


def test_failure_keeps_prior_results_and_stops_execution(registry: DefinitionRegistry) -> None:
    tasks = [
        task("research", "research-catalog"),
        task("draft", "draft-brief"),
        task("review", "review-brief"),
    ]
    calls: list[str] = []

    async def fail_on_draft(
        *,
        agent: AgentDefinition,
        task: PlannedTask,
        request: str,
        previous_results: tuple[TaskResult, ...],
    ) -> str:
        calls.append(task.id)
        if task.id == "draft":
            raise RuntimeError("private adapter details")
        return "Research completed"

    result = run(registry, planner_returning({"tasks": tasks}), fail_on_draft)

    assert result.status == "failed"
    assert calls == ["research", "draft"]
    assert [step.task_id for step in result.completed_tasks] == ["research"]
    assert result.error is not None
    assert (result.error.code, result.error.task_id, result.error.agent_id) == (
        "worker_failed",
        "draft",
        "brief-writer",
    )
    assert "private adapter details" not in result.error.message


def test_planner_error_stops_the_run_without_a_worker_call(registry: DefinitionRegistry) -> None:
    async def failing_planner(
        *, agent: AgentDefinition, workflow: WorkflowDefinition, request: str
    ) -> object:
        raise RuntimeError("private planner details")

    result = run(registry, failing_planner, unexpected_worker)

    assert result.status == "failed"
    assert result.completed_tasks == ()
    assert result.error is not None
    assert result.error.code == "planner_failed"
    assert result.error.agent_id == "brief-planner"
    assert "private planner details" not in result.error.message


def test_worker_must_return_nonempty_text(registry: DefinitionRegistry) -> None:
    async def blank_worker(
        *,
        agent: AgentDefinition,
        task: PlannedTask,
        request: str,
        previous_results: tuple[TaskResult, ...],
    ) -> str:
        return " "

    result = run(registry, planner_returning({"tasks": [task("draft", "draft-brief")]}), blank_worker)

    assert result.status == "failed"
    assert result.completed_tasks == ()
    assert result.error is not None
    assert result.error.code == "invalid_worker_output"


def test_unknown_workflow_version_does_not_invoke_adapters(registry: DefinitionRegistry) -> None:
    async def unexpected_planner(
        *, agent: AgentDefinition, workflow: WorkflowDefinition, request: str
    ) -> object:
        pytest.fail(f"Unexpected planning of {workflow.id} by {agent.id}")

    result = run(registry, unexpected_planner, unexpected_worker, workflow_version=99)

    assert result.workflow_version == 99
    assert result.error is not None
    assert result.error.code == "workflow_not_found"
