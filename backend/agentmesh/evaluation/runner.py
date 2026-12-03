import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from statistics import median
from time import perf_counter
from typing import Any, Literal

from langchain_core.messages import AIMessage, BaseMessage
from pydantic import BaseModel

from agentmesh.models.groq import RunScopedModel, WorkflowModel
from agentmesh.orchestration.events import ExecutionProgress, observe_model_usage
from agentmesh.orchestration.models import PlannedTask, TransientExecutionError, WorkerFailure
from agentmesh.policy import PolicyFailure
from agentmesh.registry.loader import DefinitionRegistry
from agentmesh.registry.models import AgentDefinition
from agentmesh.tools.catalog import CATALOG_TOOL_ID, local_catalog_tools
from agentmesh.workflows.decision_brief import DecisionBriefSteps, run_decision_brief

from .dataset import EvaluationCase

type Variant = Literal["agentmesh", "single_agent"]
VARIANTS: tuple[Variant, Variant] = ("agentmesh", "single_agent")
CASE_TIMEOUT_SECONDS = 60

_BASELINE_AGENT = AgentDefinition(
    id="baseline-brief-agent", role="worker", prompt="Produce a technical decision brief grounded in catalog evidence.",
    capability_ids=("research-catalog", "draft-brief"), allowed_tool_ids=(CATALOG_TOOL_ID,),
)
_BASELINE_RESEARCH = PlannedTask(
    id="research", capability_id="research-catalog", instruction="Find evidence for the requested comparison.",
    required_tool_ids=(CATALOG_TOOL_ID,),
)
_BASELINE_DRAFT = PlannedTask(
    id="draft", capability_id="draft-brief", instruction="Compare the tradeoffs and recommend an approach.",
)


class MeasuredModel:
    def __init__(self, model: WorkflowModel) -> None:
        self._model = model.for_run() if isinstance(model, RunScopedModel) else model
        self.calls = 0

    async def structured[Output: BaseModel](
        self, messages: Sequence[BaseMessage], schema: type[Output],
    ) -> Output:
        self.calls += 1
        return await self._model.structured(messages, schema)

    async def select_tool(self, messages: Sequence[BaseMessage], tools: list[dict[str, Any]]) -> AIMessage:
        self.calls += 1
        return await self._model.select_tool(messages, tools)


@dataclass(frozen=True)
class Outcome:
    error_code: str | None
    evidence_ids: tuple[str, ...] = ()
    cited_ids: tuple[str, ...] = ()


async def _single_agent(
    request: str, model: MeasuredModel, events: list[ExecutionProgress],
) -> Outcome:
    steps = DecisionBriefSteps(model, local_catalog_tools(), events.append)
    evidence_ids: tuple[str, ...] = ()
    try:
        with observe_model_usage(events.append, _BASELINE_AGENT.id, _BASELINE_RESEARCH.id):
            evidence = await steps.research(_BASELINE_AGENT, _BASELINE_RESEARCH, request)
        evidence_ids = tuple(entry.source_id for entry in evidence.excerpts)
        with observe_model_usage(events.append, _BASELINE_AGENT.id, _BASELINE_DRAFT.id):
            brief = await steps.draft(_BASELINE_AGENT, _BASELINE_DRAFT, request, evidence)
    except (PolicyFailure, WorkerFailure) as exc:
        return Outcome(exc.code, evidence_ids)
    except TransientExecutionError:
        return Outcome("model_unavailable", evidence_ids)
    except TimeoutError:
        return Outcome("model_timeout", evidence_ids)
    except ValueError:
        return Outcome("model_response_error", evidence_ids)
    return Outcome(None, evidence_ids, brief.cited_source_ids)


async def _run_variant(
    case: EvaluationCase, variant: Variant, model: MeasuredModel,
    registry: DefinitionRegistry, events: list[ExecutionProgress],
) -> Outcome:
    try:
        async with asyncio.timeout(CASE_TIMEOUT_SECONDS):
            if variant == "single_agent":
                return await _single_agent(case.request, model, events)
            result = await run_decision_brief(
                registry, request=case.request, model=model, tools=local_catalog_tools(), observe=events.append,
            )
    except TimeoutError:
        return Outcome("case_timeout")

    return Outcome(
        result.run.error.code if result.run.error is not None else None,
        tuple(entry.source_id for entry in result.evidence),
        result.brief.cited_source_ids if result.brief is not None else (),
    )


def _usage_coverage(calls: int, responses: int) -> str:
    if not responses:
        return "unavailable"
    return "complete" if responses == calls else "partial"


def _observed_usage(calls: int, events: list[ExecutionProgress]) -> dict[str, object]:
    usage = [event for event in events if event.type == "model_usage" and event.total_tokens is not None]
    return {
        "coverage": _usage_coverage(calls, len(usage)),
        "responses": len(usage),
        "input_tokens": sum(event.input_tokens or 0 for event in usage) if usage else None,
        "output_tokens": sum(event.output_tokens or 0 for event in usage) if usage else None,
        "total_tokens": sum(event.total_tokens for event in usage) if usage else None,
    }


async def _measure(
    case: EvaluationCase, trial: int, variant: Variant, registry: DefinitionRegistry, model: WorkflowModel,
) -> dict[str, Any]:
    measured = MeasuredModel(model)
    events: list[ExecutionProgress] = []
    started = perf_counter()
    outcome = await _run_variant(case, variant, measured, registry, events)
    elapsed_ms = round((perf_counter() - started) * 1000, 3)

    route = [event.agent_id for event in events if event.type == "task_started"] if variant == "agentmesh" else None
    tools = [{
        "type": event.type, "tool_id": event.tool_id, "source_count": event.source_count, "error_code": event.error_code,
    } for event in events if event.type in {"tool_completed", "tool_failed"}]
    checks = {
        "outcome": outcome.error_code == case.error_code,
        "routing": route == list(case.routed_agents) if route is not None else None,
        "tools": tools == [case.tool.model_dump()],
        "evidence": sorted(outcome.evidence_ids) == sorted(case.evidence_ids),
        "citations": sorted(outcome.cited_ids) == sorted(case.cited_ids),
    }
    return {
        "case_id": case.id, "trial": trial, "variant": variant,
        "passed": all(check for check in checks.values() if check is not None),
        "checks": checks,
        "expected_error_code": case.error_code,
        "error_code": outcome.error_code, "elapsed_ms": elapsed_ms,
        "model_calls": measured.calls, "observed_provider_usage": _observed_usage(measured.calls, events),
        "routed_agents": route, "tools": tools, "evidence_ids": outcome.evidence_ids, "cited_ids": outcome.cited_ids,
    }


async def benchmark(
    cases: tuple[EvaluationCase, ...], registry: DefinitionRegistry,
    model_for_case: Callable[[EvaluationCase], WorkflowModel], repeats: int,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for trial in range(1, repeats + 1):
        for index, case in enumerate(cases):
            variants = VARIANTS if (trial + index) % 2 else tuple(reversed(VARIANTS))
            for variant in variants:
                results.append(await _measure(case, trial, variant, registry, model_for_case(case)))
    return results


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    summaries = {}
    for variant in VARIANTS:
        runs = [result for result in results if result["variant"] == variant]
        calls = sum(run["model_calls"] for run in runs)
        observations = [run["observed_provider_usage"] for run in runs]
        reported = sum(usage["responses"] for usage in observations)
        summaries[variant] = {
            "samples": len(runs),
            "passed": sum(run["passed"] for run in runs),
            "expectation_misses": sum(not run["passed"] for run in runs),
            "runs_with_error": sum(run["error_code"] is not None for run in runs),
            "model_calls": calls,
            "median_elapsed_ms": round(median(run["elapsed_ms"] for run in runs), 3),
            "observed_provider_usage": {
                "coverage": _usage_coverage(calls, reported),
                "responses": reported,
                "input_tokens": sum(usage["input_tokens"] or 0 for usage in observations) if reported else None,
                "output_tokens": sum(usage["output_tokens"] or 0 for usage in observations) if reported else None,
                "total_tokens": sum(usage["total_tokens"] or 0 for usage in observations) if reported else None,
            },
        }
    return summaries
