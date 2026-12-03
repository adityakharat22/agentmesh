import asyncio
import json
from functools import partial

import httpx
import pytest
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq

from agentmesh.models import groq
from agentmesh.models.token_budget import COMPLETION_TOKEN_LIMIT, PROMPT_OVERHEAD
from agentmesh.orchestration.events import ExecutionProgress
from agentmesh.policy import PolicyFailure
from agentmesh.registry.loader import load_registry
from agentmesh.tools.catalog import CATALOG_TOOL_ID
from agentmesh.workflows.decision_brief import BriefPlan, BriefReview, DecisionBrief, run_decision_brief
from agentmesh.workflows.fixtures import SAMPLE_REQUEST, FixtureModel


def test_live_mode_requires_a_configured_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    with pytest.raises(groq.GroqConfigurationError, match="Set GROQ_API_KEY"):
        groq.create_groq_model()


def test_provider_rate_limit_is_classified_without_retrying_the_bundled_sample(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "local-test-key")
    monkeypatch.setenv("GROQ_MODEL", groq.DEFAULT_GROQ_MODEL)
    monkeypatch.delenv("GROQ_FALLBACK_MODEL", raising=False)
    requests = 0

    def rate_limited(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(429, json={"error": {"message": "Local quota simulation"}})

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(rate_limited)) as client:
            monkeypatch.setattr(groq, "ChatGroq", partial(ChatGroq, http_async_client=client))
            result = await run_decision_brief(
                load_registry(), request=SAMPLE_REQUEST, model=groq.create_groq_model()
            )
        assert result.run.error is not None and result.run.error.code == "planner_unavailable"

    asyncio.run(check())
    assert requests == 1


@pytest.mark.parametrize("use_fallback", [False, True])
def test_sdk_serializes_structured_and_tool_requests_separately(
    monkeypatch: pytest.MonkeyPatch, use_fallback: bool,
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "local-test-key")
    monkeypatch.setenv("GROQ_MODEL", groq.DEFAULT_GROQ_MODEL)
    fallback = "openai/gpt-oss-120b"
    monkeypatch.setenv("GROQ_FALLBACK_MODEL", fallback if use_fallback else "")
    attempts: list[str] = []
    requests: list[dict] = []
    progress: list[ExecutionProgress] = []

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
            attempts.append(body["model"])
            if use_fallback and body["model"] == groq.DEFAULT_GROQ_MODEL:
                status = (404, 429, 503, 400)[len(requests)]
                return httpx.Response(status, json={"error": {"code": "model_decommissioned"}})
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

            usage = {"usage": {"prompt_tokens": 8, "completion_tokens": 3, "total_tokens": 11}} if len(requests) < 4 else {}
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
                **usage,
            })

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr(groq, "ChatGroq", partial(ChatGroq, http_async_client=client))
            result = await run_decision_brief(
                load_registry(), request=SAMPLE_REQUEST, model=groq.create_groq_model(), observe=progress.append,
            )

        assert result.run.error is None
        assert result.brief == draft

    asyncio.run(verify_sdk())

    assert len(requests) == 4
    usage = [event for event in progress if event.type == "model_usage"]
    assert [(event.task_id, event.total_tokens) for event in usage] == [(None, 11), ("research", 11), ("draft", 11)]
    assert all(event.input_tokens == 8 and event.output_tokens == 3 for event in usage)
    selected_model = fallback if use_fallback else groq.DEFAULT_GROQ_MODEL
    assert attempts == ([groq.DEFAULT_GROQ_MODEL, fallback] if use_fallback else [selected_model]) * 4
    assert [event.model_id for event in progress if event.type == "model_fallback"] == (
        [fallback] * 4 if use_fallback else []
    )
    assert all(event.model_id == selected_model for event in usage)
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


@pytest.mark.parametrize("status", [400, 401, 403])
def test_permanent_provider_rejection_does_not_fall_back(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "local-test-key")
    monkeypatch.setenv("GROQ_MODEL", groq.DEFAULT_GROQ_MODEL)
    monkeypatch.setenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-120b")
    requests: list[httpx.Request] = []

    def reject(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status, json={"error": {"message": "private-provider-error"}})

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
            monkeypatch.setattr(groq, "ChatGroq", partial(ChatGroq, http_async_client=client))
            result = await run_decision_brief(load_registry(), request=SAMPLE_REQUEST, model=groq.create_groq_model())
        assert result.run.error is not None and result.run.error.code == "planner_failed"
        assert "private-provider-error" not in result.run.error.message

    asyncio.run(check())
    assert len(requests) == 1


@pytest.mark.parametrize("fallback", ["openai/gpt-oss-20b", "unverified-model"])
def test_fallback_configuration_is_capability_allowlisted(monkeypatch: pytest.MonkeyPatch, fallback: str) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "local-test-key")
    monkeypatch.setenv("GROQ_MODEL", groq.DEFAULT_GROQ_MODEL)
    monkeypatch.setenv("GROQ_FALLBACK_MODEL", fallback)
    with pytest.raises(groq.GroqConfigurationError, match="distinct GPT-OSS"):
        groq.create_groq_model()


@pytest.mark.parametrize("reported", ["missing", "inconsistent", "valid", "over-limit"])
def test_live_token_usage_reservation_and_reset(monkeypatch: pytest.MonkeyPatch, reported: str) -> None:
    messages = [SystemMessage(content="Review the run."), HumanMessage(content='{"request": "Check the cache plan."}')]
    one_reservation = groq._request_size(messages, BriefReview.model_json_schema()) + PROMPT_OVERHEAD + COMPLETION_TOKEN_LIMIT
    monkeypatch.setenv("GROQ_API_KEY", "local-test-key")
    monkeypatch.setenv("GROQ_MODEL", groq.DEFAULT_GROQ_MODEL)
    monkeypatch.setenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("AGENTMESH_RUN_TOKEN_LIMIT", str(one_reservation + (11 if reported == "valid" else 0)))
    attempts: list[str] = []

    def reply(request: httpx.Request) -> httpx.Response:
        model_id = json.loads(request.content)["model"]
        attempts.append(model_id)
        usages = {
            "missing": {},
            "inconsistent": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 1},
            "valid": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
            "over-limit": {"prompt_tokens": one_reservation, "completion_tokens": 1, "total_tokens": one_reservation + 1},
        }
        return httpx.Response(200, json={
            "id": "review", "object": "chat.completion", "created": 1, "model": model_id,
            "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": '{"approved":true,"notes":"Checked the source IDs."}',
            }}],
            "usage": usages[reported],
        })

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            monkeypatch.setattr(groq, "ChatGroq", partial(ChatGroq, http_async_client=client))
            configured = groq.create_groq_model()
            for _ in range(2):
                run_model = configured.for_run()
                if reported == "over-limit":
                    with pytest.raises(PolicyFailure, match="Provider-reported usage"):
                        await run_model.structured(messages, BriefReview)
                else:
                    assert (await run_model.structured(messages, BriefReview)).approved
                    if reported == "valid":
                        assert (await run_model.structured(messages, BriefReview)).approved
                with pytest.raises(PolicyFailure) as failure:
                    await run_model.structured(messages, BriefReview)
                assert failure.value.code == "token_budget_exhausted"

    asyncio.run(check())
    assert attempts == [groq.DEFAULT_GROQ_MODEL] * (4 if reported == "valid" else 2)


def test_policy_denies_bad_message_roles_and_underfunded_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    messages = [SystemMessage(content="Review."), HumanMessage(content="Data")]
    limit = groq._request_size(messages, BriefReview.model_json_schema()) + PROMPT_OVERHEAD + COMPLETION_TOKEN_LIMIT
    monkeypatch.setenv("GROQ_API_KEY", "local-test-key")
    monkeypatch.setenv("GROQ_MODEL", groq.DEFAULT_GROQ_MODEL)
    monkeypatch.setenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("AGENTMESH_RUN_TOKEN_LIMIT", str(limit))
    attempts: list[str] = []

    def unavailable(request: httpx.Request) -> httpx.Response:
        attempts.append(json.loads(request.content)["model"])
        return httpx.Response(503, json={"error": {"message": "Unavailable"}})

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(unavailable)) as client:
            monkeypatch.setattr(groq, "ChatGroq", partial(ChatGroq, http_async_client=client))
            model = groq.create_groq_model().for_run()
            with pytest.raises(PolicyFailure) as malformed:
                await model.structured(list(reversed(messages)), BriefReview)
            assert malformed.value.code == "policy_denied"
            with pytest.raises(PolicyFailure) as exhausted:
                await model.structured(messages, BriefReview)
            assert exhausted.value.code == "token_budget_exhausted"

    asyncio.run(check())
    assert attempts == [groq.DEFAULT_GROQ_MODEL]


def test_parallel_calls_share_reservations_and_cancellation_keeps_the_charge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    messages = [SystemMessage(content="Review."), HumanMessage(content="Data")]
    limit = groq._request_size(messages, BriefReview.model_json_schema()) + PROMPT_OVERHEAD + COMPLETION_TOKEN_LIMIT
    monkeypatch.setenv("GROQ_API_KEY", "local-test-key")
    monkeypatch.setenv("GROQ_MODEL", groq.DEFAULT_GROQ_MODEL)
    monkeypatch.delenv("GROQ_FALLBACK_MODEL", raising=False)
    monkeypatch.setenv("AGENTMESH_RUN_TOKEN_LIMIT", str(limit))

    async def check() -> None:
        sent = asyncio.Event()

        async def hold_response(request: httpx.Request) -> httpx.Response:
            assert not sent.is_set()
            sent.set()
            await asyncio.Event().wait()
            pytest.fail("The first provider attempt should be cancelled.")

        async with httpx.AsyncClient(transport=httpx.MockTransport(hold_response)) as client:
            monkeypatch.setattr(groq, "ChatGroq", partial(ChatGroq, http_async_client=client))
            model = groq.create_groq_model().for_run()
            async with asyncio.timeout(3):
                pending = asyncio.create_task(model.structured(messages, BriefReview))
                try:
                    await sent.wait()
                    with pytest.raises(PolicyFailure, match="lacks enough token budget"):
                        await model.structured(messages, BriefReview)
                finally:
                    pending.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await pending
                with pytest.raises(PolicyFailure, match="lacks enough token budget"):
                    await model.structured(messages, BriefReview)

    asyncio.run(check())
