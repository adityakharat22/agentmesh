import asyncio
import json
from functools import partial

import httpx
import pytest
from langchain_groq import ChatGroq

from agentmesh.models import groq
from agentmesh.registry.loader import load_registry
from agentmesh.tools.catalog import CATALOG_TOOL_ID
from agentmesh.workflows.decision_brief import BriefPlan, BriefReview, DecisionBrief, run_decision_brief
from agentmesh.workflows.fixtures import SAMPLE_REQUEST, FixtureModel


def test_live_mode_requires_a_configured_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    with pytest.raises(groq.GroqConfigurationError, match="Set GROQ_API_KEY"):
        groq.create_groq_model()


def test_sdk_serializes_structured_and_tool_requests_separately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "local-test-key")
    monkeypatch.setenv("GROQ_MODEL", "unit-test-model")
    requests: list[dict] = []

    async def verify_sdk() -> None:
        fixture = FixtureModel()
        plan = await fixture.structured([], BriefPlan)
        draft = await fixture.structured([], DecisionBrief)
        review = await fixture.structured([], BriefReview)
        selection = await fixture.select_tool([], [])
        tool = selection.tool_calls[0]

        def respond(request: httpx.Request) -> httpx.Response:
            assert request.url.path.endswith("/chat/completions")
            body = json.loads(request.content)
            requests.append(body)

            if len(requests) == 2:
                message = {
                    "content": None,
                    "tool_calls": [{
                        "id": "local-call",
                        "type": "function",
                        "function": {"name": tool["name"], "arguments": json.dumps(tool["args"])},
                    }],
                }
                finish_reason = "tool_calls"
            else:
                structured = {1: plan, 3: draft, 4: review}[len(requests)]
                message = {"content": structured.model_dump_json()}
                finish_reason = "stop"

            return httpx.Response(200, json={
                "id": "local-completion",
                "object": "chat.completion",
                "created": 1,
                "model": body["model"],
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", **message},
                    "finish_reason": finish_reason,
                }],
            })

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr(groq, "ChatGroq", partial(ChatGroq, http_async_client=client))
            result = await run_decision_brief(
                load_registry(), request=SAMPLE_REQUEST, model=groq.create_groq_model()
            )

        assert result.run.error is None
        assert result.brief == draft

    asyncio.run(verify_sdk())

    assert len(requests) == 4
    assert all(request["model"] == "unit-test-model" for request in requests)
    assert all(request["max_completion_tokens"] == 1024 for request in requests)
    assert all("max_tokens" not in request for request in requests)
    assert requests[1]["tool_choice"] == "required"
    assert requests[1]["tools"][0]["function"]["name"] == CATALOG_TOOL_ID
    assert "response_format" not in requests[1]
    for index in (0, 2, 3):
        assert requests[index]["response_format"]["type"] == "json_schema"
        assert "tools" not in requests[index]
    writer_input = json.loads(requests[2]["messages"][-1]["content"])
    assert {entry["source_id"] for entry in writer_input["catalog"]["excerpts"]} == {
        "cache-aside",
        "write-through",
    }
