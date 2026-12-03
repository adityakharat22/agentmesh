import asyncio
import json
from dataclasses import replace
from functools import partial
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage
from langchain_groq import ChatGroq

from agentmesh.evaluation import __main__ as evaluation
from agentmesh.evaluation.dataset import load_dataset
from agentmesh.evaluation.fixtures import EvaluationFixture
from agentmesh.evaluation.runner import benchmark
from agentmesh.models import groq
from agentmesh.registry.loader import load_registry
from agentmesh.workflows.decision_brief import BriefPlan, BriefReview, DecisionBrief
from agentmesh.workflows.fixtures import FixtureModel


def test_fixture_cli_evaluates_the_same_cases_with_both_variants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(evaluation, "create_groq_model", lambda **_: pytest.fail("Fixture mode opened the provider."))
    output = tmp_path / "fixture.json"
    assert evaluation.main(["--repeat", "2", "--output", str(output)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["dataset"]["version"] == 1
    assert len(report["dataset"]["sha256"]) == 64
    assert report["mode"] == "fixture"
    assert report["settings"]["seed"] is None
    assert len(report["workload"]["case_ids"]) == 6
    summaries = report["summary"]
    assert summaries["agentmesh"]["model_calls"] == 38
    assert summaries["single_agent"]["model_calls"] == 20
    for summary in summaries.values():
        assert summary["samples"] == summary["passed"] == 12
        assert summary["runs_with_error"] == 6
        assert summary["observed_provider_usage"]["coverage"] == "unavailable"
        assert summary["observed_provider_usage"]["total_tokens"] is None
    cases = [row for row in report["runs"] if row["case_id"] == "cache-strategies"]
    assert [(row["trial"], row["variant"]) for row in cases] == [
        (1, "agentmesh"), (1, "single_agent"), (2, "single_agent"), (2, "agentmesh"),
    ]
    assert cases[0]["checks"]["routing"] is True
    assert cases[1]["checks"]["routing"] is None


def test_benchmark_catches_misrouting_and_wrong_retrieval() -> None:
    dataset, _ = load_dataset()
    case = dataset.cases[0]
    registry = load_registry()
    alternate = registry.agents["secondary-researcher"].model_copy(update={"priority": 999})
    changed_registry = replace(registry, agents={**registry.agents, alternate.id: alternate})

    class WrongQuery(EvaluationFixture):
        async def select_tool(self, messages, tools):
            await super().select_tool(messages, tools)
            return AIMessage(content="", tool_calls=[{
                "name": "search-catalog", "args": {"query": "bloom filters"}, "id": "wrong-query",
            }])

    agentmesh, baseline = asyncio.run(benchmark((case,), changed_registry, WrongQuery, 1))
    assert agentmesh["routed_agents"] == ["secondary-researcher"]
    assert agentmesh["checks"] == dict.fromkeys(("outcome", "routing", "tools", "evidence", "citations"), False)
    assert baseline["checks"]["routing"] is None
    assert not agentmesh["passed"] and not baseline["passed"]


def test_cli_emits_report_and_returns_nonzero_on_an_expectation_miss(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    dataset, fingerprint = load_dataset()
    baseline_case = dataset.cases[0]
    changed = baseline_case.model_copy(update={"routed_agents": ("wrong-agent",)})
    monkeypatch.setattr(evaluation, "load_dataset", lambda: (dataset.model_copy(update={"cases": (changed,)}), fingerprint))
    assert evaluation.main([]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["summary"]["agentmesh"]["expectation_misses"] == 1
    assert report["summary"]["single_agent"]["expectation_misses"] == 0


@pytest.mark.parametrize("args", [[], ["--case", "unlisted-tool"], ["--case", "cache-strategies", "--repeat", "2"]])
def test_live_cli_rejects_unbounded_or_fixture_only_selections(
    args: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(evaluation, "create_groq_model", lambda **_: pytest.fail("Invalid selection opened the provider."))
    with pytest.raises(SystemExit) as exit_info:
        evaluation.main(["--live", *args])
    assert exit_info.value.code == 2
    assert "--live requires one live-enabled --case" in capsys.readouterr().err


def test_live_cli_records_real_adapter_observations_and_marks_partial_usage(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "local-mock-key")
    monkeypatch.setenv("GROQ_MODEL", groq.DEFAULT_GROQ_MODEL)
    monkeypatch.setenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-120b")
    requests: list[str] = []
    schemas = {schema.__name__: schema for schema in (BriefPlan, DecisionBrief, BriefReview)}

    async def reply(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body["model"])
        fixture = FixtureModel()
        usage = {"usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}}
        if "tools" in body:
            tool = (await fixture.select_tool([], [])).tool_calls[0]
            message = {"content": None, "tool_calls": [{
                "id": "test-call", "type": "function",
                "function": {"name": tool["name"], "arguments": json.dumps(tool["args"])},
            }]}
            finish = "tool_calls"
        else:
            schema = schemas[body["response_format"]["json_schema"]["name"]]
            message = {"content": (await fixture.structured([], schema)).model_dump_json()}
            finish = "stop"
            if schema is BriefReview:
                usage = {}
        return httpx.Response(200, json={
            "id": "mock-response", "object": "chat.completion", "created": 1, "model": body["model"],
            "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", **message}}],
            **usage,
        })

    client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    monkeypatch.setattr(groq, "ChatGroq", partial(ChatGroq, http_async_client=client))
    try:
        assert evaluation.main(["--live", "--case", "cache-strategies"]) == 0
    finally:
        asyncio.run(client.aclose())
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "live"
    assert report["settings"]["model_id"] == groq.DEFAULT_GROQ_MODEL
    assert report["settings"]["fallback"] is False
    assert requests == [groq.DEFAULT_GROQ_MODEL] * 6
    agentmesh, baseline = report["runs"]
    assert agentmesh["observed_provider_usage"] == {
        "coverage": "partial", "responses": 3, "input_tokens": 30, "output_tokens": 6, "total_tokens": 36,
    }
    assert baseline["observed_provider_usage"] == {
        "coverage": "complete", "responses": 2, "input_tokens": 20, "output_tokens": 4, "total_tokens": 24,
    }
