import asyncio
import json
import re
from contextlib import asynccontextmanager
from functools import partial

import httpx
import pytest

from agentmesh import main
from agentmesh.runs import service

INPUT = {
    "workflow_id": "technical-decision-brief",
    "workflow_version": 1,
    "sample_id": "cache-strategies",
}
PREFIX = "/api/v1"


@asynccontextmanager
async def client():
    async with main.app.router.lifespan_context(main.app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://testserver"
        ) as test_client:
            yield test_client


async def launch(test_client: httpx.AsyncClient) -> tuple[str, dict[str, str]]:
    response = await test_client.post(f"{PREFIX}/runs", json=INPUT)
    assert response.status_code == 202
    data = response.json()
    assert data["status"] == "queued"
    return f"{PREFIX}/runs/{data['run_id']}", {"Authorization": f"Bearer {data['access_token']}"}


def parse_events(stream: str) -> list[dict]:
    return [json.loads(data) for data in re.findall(r"^data: (.+)$", stream, re.MULTILINE)]


def test_operator_routes_require_explicit_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTMESH_OPERATOR_TOKEN", raising=False)

    async def check() -> None:
        async with client() as test_client:
            response = await test_client.get(f"{PREFIX}/operator/runs", headers={"Authorization": "Bearer test"})
            assert response.status_code == 404

    asyncio.run(check())


def test_fixture_launch_and_authenticated_event_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "RunService", partial(service.RunService, fixture_delay=0))

    async def check() -> None:
        async with client() as test_client:
            workflows = await test_client.get(f"{PREFIX}/workflows")
            assert workflows.status_code == 200
            assert workflows.json()[0]["sample_id"] == INPUT["sample_id"]

            path, auth = await launch(test_client)
            assert (await test_client.get(path)).status_code == 404
            assert (await test_client.get(f"{path}/events", headers={
                "Authorization": "Bearer wrong-token"
            })).status_code == 404

            stream = await test_client.get(f"{path}/events", headers=auth)
            assert stream.headers["content-type"].startswith("text/event-stream")
            events = parse_events(stream.text)
            sequences = list(range(1, len(events) + 1))
            assert [event["sequence"] for event in events] == sequences
            assert [int(item) for item in re.findall(r"^id: (\d+)", stream.text, re.MULTILINE)] == sequences
            assert events[0]["type"] == "run_queued"
            assert events[-1]["type"] == "run_succeeded"
            research = next(event for event in events if event["type"] == "task_started")
            assert research["agent_id"] == "catalog-researcher"
            assert research["eligible_agent_ids"] == ["catalog-researcher", "secondary-researcher"]
            assert research["handoffs"] == []
            started = {event["task_id"]: event for event in events if event["type"] == "task_started"}
            handoffs = [message for event in started.values() for message in event["handoffs"]]
            assert {(m["source_task_id"], m["task_id"], m["hop"]) for m in handoffs} == {
                ("research", "draft", 1), ("research", "review", 1), ("draft", "review", 2),
            }
            assert len({m["message_id"] for m in handoffs}) == 3
            for message in handoffs:
                assert message["correlation_id"] == path.rsplit("/", 1)[-1]
                assert message["sender_agent_id"] == started[message["source_task_id"]]["agent_id"]
                assert message["receiver_agent_id"] == started[message["task_id"]]["agent_id"]
                assert {
                    "version", "correlation_id", "message_id", "sender_agent_id", "receiver_agent_id",
                    "source_task_id", "task_id", "hop",
                } == message.keys()
            tool = next(event for event in events if event["type"] == "tool_completed")
            assert tool["tool_id"] == "search-catalog"
            assert tool["source_count"] == 2
            assert "instruction" not in research and "excerpt" not in tool
            assert auth["Authorization"].split()[-1] not in stream.text

            resumed = await test_client.get(
                f"{path}/events", headers={**auth, "Last-Event-ID": str(research["sequence"])}
            )
            assert parse_events(resumed.text) == events[research["sequence"]:]
            snapshot = (await test_client.get(path, headers=auth)).json()
            assert snapshot["status"] == "succeeded"
            assert snapshot["events"] == events
            assert set(snapshot["brief"]["cited_source_ids"]) == {"cache-aside", "write-through"}
            assert all("excerpt" not in source for source in snapshot["sources"])
            assert "access_token" not in snapshot

    asyncio.run(check())


def test_launch_rejects_unsupported_and_oversized_inputs() -> None:
    async def check() -> None:
        async with client() as test_client:
            endpoint = f"{PREFIX}/runs"
            unsupported = await test_client.post(endpoint, json={**INPUT, "sample_id": "other"})
            invalid = await test_client.post(endpoint, json={**INPUT, "prompt": "custom input"})
            oversized = await test_client.post(endpoint, json={**INPUT, "prompt": "x" * 1200})
            invalid_type = await test_client.post(endpoint, content=b"{}")
            assert [response.status_code for response in (
                unsupported, invalid, oversized, invalid_type
            )] == [404, 422, 413, 415]

    asyncio.run(check())


def test_event_replay_rejects_invalid_cursors_and_returns_empty_after_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main, "RunService", partial(service.RunService, fixture_delay=0))

    async def check() -> None:
        async with client() as test_client:
            path, auth = await launch(test_client)
            url = f"{path}/events"
            for cursor in ("-1", "not-a-sequence"):
                response = await test_client.get(url, headers={**auth, "Last-Event-ID": cursor})
                assert response.status_code == 422
            finished = await test_client.get(url, headers=auth)
            last_event = parse_events(finished.text)[-1]
            assert last_event["type"] == "run_succeeded"
            replay = await test_client.get(url, headers={**auth, "Last-Event-ID": str(last_event["sequence"])})
            assert replay.status_code == 200
            assert replay.text == ""

    asyncio.run(check())


def test_capacity_is_bounded_and_completed_runs_expire(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0
    monkeypatch.setattr(service, "monotonic", lambda: now)
    monkeypatch.setattr(main, "RunService", partial(
        service.RunService, max_active=1, launch_limit=1, retention_seconds=2, fixture_delay=0.03
    ))

    async def check() -> None:
        nonlocal now
        async with client() as test_client:
            path, auth = await launch(test_client)
            busy = await test_client.post(f"{PREFIX}/runs", json=INPUT)
            assert busy.status_code == 429
            assert busy.headers["Retry-After"] == "60"
            stream = await test_client.get(f"{path}/events", headers=auth)
            assert parse_events(stream.text)[-1]["type"] == "run_succeeded"

            now = 3
            assert (await test_client.get(path, headers=auth)).status_code == 404
            assert (await test_client.get(f"{path}/events", headers=auth)).status_code == 404
            assert (await test_client.post(f"{PREFIX}/runs", json=INPUT)).status_code == 429
            now = 61
            assert (await test_client.post(f"{PREFIX}/runs", json=INPUT)).status_code == 202

    asyncio.run(check())


def test_failed_runs_are_reported_without_adapter_exception_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail(*args, **kwargs):
        raise RuntimeError("internal error")

    monkeypatch.setattr(service, "run_decision_brief", fail)

    async def check() -> None:
        async with client() as test_client:
            path, auth = await launch(test_client)
            stream = await test_client.get(f"{path}/events", headers=auth)
            assert parse_events(stream.text)[-1]["type"] == "run_failed"
            snapshot = await test_client.get(path, headers=auth)
            assert snapshot.json()["status"] == "failed"
            assert snapshot.json()["brief"] is None
            assert snapshot.json()["error"]["code"] == "run_failed"
            assert "internal error" not in snapshot.text and "internal error" not in stream.text

    asyncio.run(check())


def test_cors_supports_authenticated_reconnect_only_from_configured_origins() -> None:
    async def check() -> None:
        async with client() as test_client:
            headers = {
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization, Last-Event-ID",
            }
            local = await test_client.options(
                f"{PREFIX}/runs/example/events", headers={**headers, "Origin": "http://localhost:3000"}
            )
            unknown = await test_client.options(
                f"{PREFIX}/runs/example/events", headers={**headers, "Origin": "https://elsewhere.invalid"}
            )
            assert local.status_code == 200
            assert local.headers["access-control-allow-origin"] == "http://localhost:3000"
            assert "access-control-allow-origin" not in unknown.headers

    asyncio.run(check())
