import asyncio
from dataclasses import replace

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from agentmesh.orchestration import engine
from agentmesh.orchestration.engine import Planner, Worker, compile_workflow_graph, run_workflow
from agentmesh.orchestration.events import ExecutionProgress
from agentmesh.orchestration.models import (
    MAX_PLAN_TASKS, PlannedTask, RunResult, TaskResult, TransientExecutionError, WorkerFailure,
)
from agentmesh.policy import MAX_HANDOFF_ARTIFACT_BYTES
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


def configured(registry: DefinitionRegistry, **options: int) -> DefinitionRegistry:
    key = (WORKFLOW_ID, 1)
    workflow = registry.workflows[key].model_copy(update=options)
    return replace(registry, workflows={**registry.workflows, key: workflow})


def test_invalid_handoff_stops_execution_before_downstream_worker(
    registry: DefinitionRegistry, monkeypatch: pytest.MonkeyPatch,
) -> None:
    issue = engine.issue_handoffs

    def forge(*args, **kwargs):
        return tuple(message.model_copy(update={"receiver_agent_id": "forged-agent"})
                     for message in issue(*args, **kwargs))

    async def worker(
        *, agent: AgentDefinition, task: PlannedTask, request: str, previous_results: tuple[TaskResult, ...],
    ) -> str:
        assert task.id == "first"
        return "Sensitive artifact"

    monkeypatch.setattr(engine, "issue_handoffs", forge)
    proposal = {"tasks": [task("first", "draft-brief"), task("next", "review-brief")]}
    result = run(registry, planner_returning(proposal), worker)
    assert [item.task_id for item in result.completed_tasks] == ["first"]
    assert result.error is not None
    assert result.error.code == "handoff_rejected"
    assert result.error.task_id == "next"
    assert "forged-agent" not in result.error.message and "Sensitive artifact" not in result.error.message


def test_oversized_legacy_artifact_is_denied_before_delivery(
    registry: DefinitionRegistry, monkeypatch: pytest.MonkeyPatch,
) -> None:
    execute = engine._execute_task
    calls: list[str] = []

    async def restore_oversized_output(*args, **kwargs):
        result = await execute(*args, **kwargs)
        if isinstance(result, TaskResult) and result.task_id == "first":
            return replace(result, output="界" * (MAX_HANDOFF_ARTIFACT_BYTES // 2))
        return result

    async def worker(
        *, agent: AgentDefinition, task: PlannedTask, request: str, previous_results: tuple[TaskResult, ...],
    ) -> str:
        calls.append(task.id)
        return "Small artifact"

    monkeypatch.setattr(engine, "_execute_task", restore_oversized_output)
    plan = {"tasks": [task("first", "draft-brief"), task("next", "review-brief")]}
    result = run(configured(registry, max_attempts=3), planner_returning(plan), worker)
    assert calls == ["first"]
    assert result.error is not None and result.error.code == "policy_denied" and result.error.task_id == "next"
    assert "界" not in result.error.message


def test_parallel_batches_are_bounded_and_merge_in_plan_order(registry: DefinitionRegistry) -> None:
    proposal = {"tasks": [
        {**task("alpha", "draft-brief"), "depends_on": []},
        {**task("beta", "draft-brief"), "depends_on": []},
        {**task("gamma", "draft-brief"), "depends_on": []},
        {**task("result", "review-brief"), "depends_on": ["gamma", "alpha"]},
    ]}
    beta_finished = asyncio.Event()
    active: set[str] = set()
    finished: list[str] = []

    async def worker(
        *, agent: AgentDefinition, task: PlannedTask, request: str, previous_results: tuple[TaskResult, ...]
    ) -> str:
        active.add(task.id)
        assert len(active) <= 2
        if task.id == "alpha":
            await beta_finished.wait()
        if task.id == "beta":
            assert active == {"alpha", "beta"}
            beta_finished.set()
        if task.id == "result":
            assert [result.task_id for result in previous_results] == ["alpha", "gamma"]
        finished.append(task.id)
        active.remove(task.id)
        return task.id

    result = run(configured(registry, max_parallel_tasks=2), planner_returning(proposal), worker)
    assert result.error is None
    assert finished == ["beta", "alpha", "gamma", "result"]
    assert [item.task_id for item in result.completed_tasks] == ["alpha", "beta", "gamma", "result"]


def test_plan_rejects_forward_dependency(registry: DefinitionRegistry) -> None:
    proposal = {"tasks": [
        {**task("alpha", "draft-brief"), "depends_on": ["beta"]},
        task("beta", "draft-brief"),
    ]}
    result = run(registry, planner_returning(proposal), unexpected_worker)
    assert result.error is not None and result.error.code == "invalid_plan"


def test_parallel_fan_in_keeps_independent_hop_counts_and_hides_artifact_content(
    registry: DefinitionRegistry,
) -> None:
    events: list[ExecutionProgress] = []
    proposal = {"tasks": [
        {**task("alpha", "draft-brief"), "depends_on": []},
        {**task("beta", "draft-brief"), "depends_on": []},
        {**task("middle", "draft-brief"), "depends_on": ["alpha"]},
        {**task("final", "review-brief"), "depends_on": ["beta", "middle"]},
    ]}

    async def worker(
        *, agent: AgentDefinition, task: PlannedTask, request: str, previous_results: tuple[TaskResult, ...],
    ) -> str:
        if task.id == "final":
            assert [result.task_id for result in previous_results] == ["beta", "middle"]
        return f"private artifact for {task.id}"

    result = asyncio.run(run_workflow(
        configured(registry, max_parallel_tasks=2), workflow_id=WORKFLOW_ID, workflow_version=1,
        request=REQUEST, planner=planner_returning(proposal), worker=worker, observe=events.append,
    ))
    assert result.status == "succeeded"
    assert result.completed_tasks[-1].ancestor_task_ids == ("alpha", "beta", "middle")
    event = next(item for item in events if item.type == "task_started" and item.task_id == "final")
    assert [(item.source_task_id, item.hop) for item in event.handoffs] == [("beta", 1), ("middle", 2)]
    assert all("private artifact" not in item.model_dump_json() for item in event.handoffs)


def test_transient_retry_keeps_sibling_work_and_does_not_retry_rejection(
    registry: DefinitionRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine, "RETRY_BACKOFF_SECONDS", 0)
    proposal = {"tasks": [
        {**task("transient", "draft-brief"), "depends_on": []},
        {**task("permanent", "review-brief"), "depends_on": []},
        task("downstream", "draft-brief"),
    ]}
    calls: list[str] = []

    async def worker(
        *, agent: AgentDefinition, task: PlannedTask, request: str, previous_results: tuple[TaskResult, ...]
    ) -> str:
        calls.append(task.id)
        if task.id == "permanent":
            raise WorkerFailure("review_rejected", "The reviewer did not approve.")
        if calls.count("transient") == 1:
            raise TransientExecutionError("Try again.")
        return task.id

    result = run(configured(registry, max_parallel_tasks=2, max_attempts=3), planner_returning(proposal), worker)
    assert result.error is not None and result.error.code == "review_rejected"
    assert [item.task_id for item in result.completed_tasks] == ["transient"]
    assert sorted(calls) == ["permanent", "transient", "transient"]


def test_worker_timeouts_exhaust_the_configured_attempts(
    registry: DefinitionRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine, "ATTEMPT_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(engine, "RETRY_BACKOFF_SECONDS", 0)
    starts = 0
    cancels = 0

    async def worker(**kwargs) -> str:
        nonlocal starts, cancels
        starts += 1
        try:
            await asyncio.Event().wait()
        finally:
            cancels += 1
        return "unreachable"

    result = run(configured(registry, max_attempts=2), planner_returning({"tasks": [task("slow", "draft-brief")]}), worker)
    assert result.error is not None and result.error.code == "worker_timeout"
    assert starts == cancels == 2


def test_resume_reuses_completed_parallel_branch(registry: DefinitionRegistry) -> None:
    async def check() -> None:
        alpha_saved = asyncio.Event()
        effects: list[str] = []
        interrupt = True

        class ObservedSaver(InMemorySaver):
            async def aput_writes(self, config, writes, task_id, task_path="") -> None:
                await super().aput_writes(config, writes, task_id, task_path)
                if any(channel == "outcomes" and "alpha" in value for channel, value in writes):
                    alpha_saved.set()

        async def observer(event: ExecutionProgress) -> None:
            if interrupt and event.type == "task_started" and event.task_id == "beta":
                await alpha_saved.wait()
                raise RuntimeError("Simulated interruption after the other branch commits.")

        async def worker(
            *, agent: AgentDefinition, task: PlannedTask, request: str, previous_results: tuple[TaskResult, ...]
        ) -> str:
            effects.append(task.id)
            return task.id

        graph = compile_workflow_graph(ObservedSaver())
        inputs = {
            "workflow_id": WORKFLOW_ID,
            "workflow_version": 1,
            "request": REQUEST,
            "planner": planner_returning({"tasks": [
                {**task("alpha", "draft-brief"), "depends_on": []},
                {**task("beta", "draft-brief"), "depends_on": []},
            ]}),
            "worker": worker,
            "observe": observer,
            "graph": graph,
            "thread_id": "parallel-replay",
        }
        parallel = configured(registry, max_parallel_tasks=2)
        async with asyncio.timeout(3):
            with pytest.raises(RuntimeError, match="Simulated interruption"):
                await run_workflow(parallel, **inputs)
            assert effects == ["alpha"]
            interrupt = False
            result = await run_workflow(parallel, **inputs, resume=True)

        assert result.error is None
        assert effects == ["alpha", "beta"]
        assert [item.task_id for item in result.completed_tasks] == ["alpha", "beta"]

    asyncio.run(check())


@pytest.mark.parametrize("explicit_dependencies", [False, True])
def test_resume_recovers_hops_from_checkpoint_without_lineage(
    registry: DefinitionRegistry, monkeypatch: pytest.MonkeyPatch, explicit_dependencies: bool,
) -> None:
    execute = engine._execute_task

    async def pre_protocol_execute(*args, **kwargs):
        outcome = await execute(*args, **kwargs)
        if isinstance(outcome, TaskResult):
            return TaskResult(outcome.task_id, outcome.capability_id, outcome.agent_id, outcome.output)
        return outcome

    async def check() -> None:
        effects: list[str] = []
        events: list[ExecutionProgress] = []
        tasks = [task("research", "draft-brief"), task("draft", "draft-brief"), task("review", "review-brief")]
        if explicit_dependencies:
            tasks[0]["depends_on"] = []
            tasks[1]["depends_on"] = ["research"]
            tasks[2]["depends_on"] = ["draft"]

        async def worker(
            *, agent: AgentDefinition, task: PlannedTask, request: str, previous_results: tuple[TaskResult, ...],
        ) -> str:
            effects.append(task.id)
            return task.id

        async def interrupt_before_review(event: ExecutionProgress) -> None:
            if event.type == "task_started" and event.task_id == "review":
                raise RuntimeError("Simulated shutdown")

        async def capture(event: ExecutionProgress) -> None:
            events.append(event)

        inputs = {
            "workflow_id": WORKFLOW_ID, "workflow_version": 1, "request": REQUEST,
            "planner": planner_returning({"tasks": tasks}), "worker": worker,
            "graph": compile_workflow_graph(InMemorySaver()), "thread_id": "legacy-lineage",
        }
        with monkeypatch.context() as prior:
            prior.setattr(engine, "_execute_task", pre_protocol_execute)
            with pytest.raises(RuntimeError, match="Simulated shutdown"):
                await run_workflow(registry, **inputs, observe=interrupt_before_review)

        result = await run_workflow(registry, **inputs, observe=capture, resume=True)
        assert result.status == "succeeded"
        assert effects == ["research", "draft", "review"]
        review = next(event for event in events if event.type == "task_started")
        assert review.handoffs is not None
        assert {m.source_task_id: m.hop for m in review.handoffs} == (
            {"draft": 2} if explicit_dependencies else {"research": 1, "draft": 2}
        )
        assert result.completed_tasks[-1].ancestor_task_ids == ("draft", "research")

    asyncio.run(check())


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
