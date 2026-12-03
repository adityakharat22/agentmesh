import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI

pytest.importorskip("langgraph.checkpoint.postgres")

from psycopg import AsyncConnection
from psycopg.conninfo import conninfo_to_dict

from agentmesh import main
from agentmesh.authoring.api import router as builder_router
from agentmesh.runs import service
from agentmesh.runs.api import router
from agentmesh.runs.models import RunEvent, RunSnapshot
from agentmesh.runs.operator_api import router as operator_router
from agentmesh.runs.persistence import StorageUnavailable
from agentmesh.runs.postgres import open_postgres_store
from agentmesh.workflows.decision_brief import DecisionBrief
from agentmesh.workflows.fixtures import FixtureModel

INPUT = {
    "workflow_id": "technical-decision-brief",
    "workflow_version": 1,
    "sample_id": "cache-strategies",
}
OPERATOR_TOKEN = "test-only-operator-token-with-over-32-characters"
OPERATOR_AUTH = {"Authorization": f"Bearer {OPERATOR_TOKEN}"}
BUILDER = "/api/v1/operator/builder"


@pytest.fixture
def test_dsn() -> str:
    dsn = os.getenv("AGENTMESH_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("AGENTMESH_TEST_DATABASE_URL is required for PostgreSQL integration.")
    settings = conninfo_to_dict(dsn)
    if settings.get("host") not in {"127.0.0.1", "localhost", "::1"} or (
        settings.get("dbname") != "agentmesh_test"
    ):
        pytest.fail("PostgreSQL integration requires the dedicated local agentmesh_test database.")
    return dsn


@asynccontextmanager
async def api():
    app = FastAPI(lifespan=main.lifespan)
    app.include_router(router)
    app.include_router(operator_router)
    app.include_router(builder_router)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            yield client


def test_builder_publishes_immutable_versions_and_launches_the_selected_version(
    test_dsn: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", test_dsn)
    monkeypatch.setenv("AGENTMESH_OPERATOR_TOKEN", OPERATOR_TOKEN)

    async def check() -> None:
        async with api() as client:
            assert (await client.get(f"{BUILDER}/templates")).status_code == 401
            templates = (await client.get(f"{BUILDER}/templates", headers=OPERATOR_AUTH)).raise_for_status().json()
            template = next(item for item in templates if item["template_id"] == "builtin/parallel-catalog")
            assert template["input_schema"]["required"] == ["query"]
            draft = template["graph"]
            draft["workflow_id"] = f"test-workflow-{uuid4().hex[:8]}"
            path = f"{BUILDER}/workflows/{draft['workflow_id']}"
            invalid = {**draft, "edges": [*draft["edges"], {"source": "evidence", "target": "cache-aside"}]}
            checked = (await client.post(f"{BUILDER}/validate", headers=OPERATOR_AUTH, json=invalid)).raise_for_status().json()
            assert not checked["valid"] and "cycle" in checked["issues"][0]
            assert (await client.post(f"{BUILDER}/workflows", headers=OPERATOR_AUTH, json={"graph": invalid})).status_code == 422
            created = await client.post(f"{BUILDER}/workflows", headers=OPERATOR_AUTH,
                                        json={"graph": draft, "publish_as_template": True})
            assert created.status_code == 201
            first = created.json()
            changed = {**draft, "title": "One branch", "nodes": [node for node in draft["nodes"] if node["id"] != "write-through"],
                       "edges": [edge for edge in draft["edges"] if edge["source"] != "write-through"]}
            results = await asyncio.gather(*(
                client.post(f"{BUILDER}/workflows", headers=OPERATOR_AUTH, json={"graph": changed}) for _ in range(2)
            ))
            assert sorted(item.raise_for_status().json()["version"] for item in results) == [2, 3]

        async with api() as restarted:
            assert (await restarted.get(f"{path}/1", headers=OPERATOR_AUTH)).raise_for_status().json() == first
            library = (await restarted.get(f"{BUILDER}/templates", headers=OPERATOR_AUTH)).raise_for_status().json()
            published = next(item for item in library if item["template_id"] == f"saved/{draft['workflow_id']}/1")
            assert published["graph"] == first["graph"] and published["input_schema"] == template["input_schema"]
            inputs = {"inputs": {"query": "cache-aside test-private-input", "limit": 1}}
            bad = await restarted.post(f"{path}/1/runs", headers=OPERATOR_AUTH, json={"inputs": {"query": "x", "limit": 20}})
            assert bad.status_code == 422
            for version, source_ids in [(1, {"cache-aside", "write-through"}), (2, {"cache-aside"})]:
                launched = await restarted.post(f"{path}/{version}/runs", headers=OPERATOR_AUTH, json=inputs)
                assert launched.status_code == 202
                run = launched.json()
                run_path = f"/api/v1/runs/{run['run_id']}"
                auth = {"Authorization": f"Bearer {run['access_token']}"}
                stream = (await restarted.get(f"{run_path}/events", headers=auth)).raise_for_status()
                assert "run_succeeded" in stream.text and "test-private-input" not in stream.text
                snapshot = (await restarted.get(run_path, headers=auth)).raise_for_status().json()
                assert snapshot["workflow_version"] == version
                assert {item["source_id"] for item in snapshot["catalog"]["excerpts"]} == source_ids
                assert (await restarted.get(run_path)).status_code == 404

    asyncio.run(check(), loop_factory=asyncio.SelectorEventLoop)


def test_saved_workflow_resumes_with_original_launch_input_before_first_checkpoint(
    test_dsn: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", test_dsn)
    monkeypatch.setenv("AGENTMESH_OPERATOR_TOKEN", OPERATOR_TOKEN)

    async def check() -> None:
        started = asyncio.Event()
        execute = service.execute_authored

        async def interrupt(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        async with api() as first:
            template = (await first.get(f"{BUILDER}/templates", headers=OPERATOR_AUTH)).raise_for_status().json()[0]
            graph = {**template["graph"], "workflow_id": f"resume-graph-{uuid4().hex[:8]}"}
            created = (await first.post(f"{BUILDER}/workflows", headers=OPERATOR_AUTH, json={"graph": graph})).raise_for_status().json()
            monkeypatch.setattr(service, "execute_authored", interrupt)
            run = (await first.post(
                f"{BUILDER}/workflows/{graph['workflow_id']}/{created['version']}/runs", headers=OPERATOR_AUTH,
                json={"inputs": {"query": "freshness", "limit": 1}},
            )).raise_for_status().json()
            await asyncio.wait_for(started.wait(), timeout=3)

        monkeypatch.setattr(service, "execute_authored", execute)
        async with api() as restarted:
            path = f"/api/v1/runs/{run['run_id']}"
            auth = {"Authorization": f"Bearer {run['access_token']}"}
            assert (await restarted.post(f"{path}/resume", headers=auth)).status_code == 202
            assert "run_succeeded" in (await restarted.get(f"{path}/events", headers=auth)).raise_for_status().text
            snapshot = (await restarted.get(path, headers=auth)).raise_for_status().json()
            assert [entry["source_id"] for entry in snapshot["catalog"]["excerpts"]] == ["cache-expiry"]

    asyncio.run(check(), loop_factory=asyncio.SelectorEventLoop)


async def wait_for_operator_run(client: httpx.AsyncClient, path: str, status: str) -> dict:
    async with asyncio.timeout(10):
        while True:
            detail = (await client.get(path, headers=OPERATOR_AUTH)).raise_for_status().json()
            if detail["run"]["status"] == status:
                return detail
            assert detail["run"]["status"] not in {"succeeded", "failed"}, detail["run"]["status"]
            await asyncio.sleep(0.05)


@pytest.mark.parametrize("catalog_transport", ["local", "mcp"])
def test_operator_can_approve_once_after_restart_and_publish_the_checkpointed_brief(
    test_dsn: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, catalog_transport: str,
) -> None:
    if catalog_transport == "mcp":
        pytest.importorskip("mcp")
    monkeypatch.setenv("AGENTMESH_CATALOG_TRANSPORT", catalog_transport)
    monkeypatch.setenv("DATABASE_URL", test_dsn)
    monkeypatch.setenv("AGENTMESH_OPERATOR_TOKEN", OPERATOR_TOKEN)
    caplog.set_level(logging.INFO, logger="uvicorn.error.agentmesh")

    async def check() -> None:
        async with api() as first:
            assert (await first.get("/api/v1/operator/runs")).status_code == 401
            created = (await first.post("/api/v1/operator/runs", headers=OPERATOR_AUTH)).raise_for_status().json()
            assert set(created) == {"run_id"}
            path = f"/api/v1/operator/runs/{created['run_id']}"
            paused = await wait_for_operator_run(first, path, "awaiting_approval")
            assert paused["run"]["brief"] is None
            assert paused["candidate"]["cited_source_ids"] == ["cache-aside", "write-through"]
            assert paused["approval"]["decision"] is None
            assert (await first.get(f"/api/v1/runs/{created['run_id']}")).status_code == 404
            listed = (await first.get("/api/v1/operator/runs", headers=OPERATOR_AUTH)).raise_for_status().json()
            assert any(item["run_id"] == created["run_id"] for item in listed)

        async with api() as second, api() as third:
            decision_url = f"{path}/decision"
            assert (await second.post(decision_url, json={"decision": "approve"})).status_code == 401
            assert (await second.post(decision_url, headers=OPERATOR_AUTH, json={"decision": "bypass"})).status_code == 422
            contenders = await asyncio.gather(*(
                client.post(decision_url, headers=OPERATOR_AUTH, json={"decision": "approve"})
                for client in (second, third)
            ))
            assert sorted(response.status_code for response in contenders) == [200, 409]
            done = await wait_for_operator_run(second, path, "succeeded")
            assert done["candidate"] is None and done["run"]["brief"] == paused["candidate"]
            assert done["approval"]["decision"] == "approved" and done["approval"]["actor"] == "operator"
            assert done["approval"]["decided_at"] is not None
            events = done["run"]["events"]
            assert [event["sequence"] for event in events] == list(range(1, 15))
            assert [event["type"] for event in events[-3:]] == ["approval_requested", "approval_approved", "run_succeeded"]
            measurements = [event for event in events if event["duration_ms"] is not None]
            assert len(measurements) == 5 and all(event["duration_ms"] >= 0 for event in measurements)
            assert all(event["total_tokens"] is None for event in events)
            assert created["run_id"] in caplog.text and '"type":"approval_approved"' in caplog.text
            assert OPERATOR_TOKEN not in caplog.text and paused["candidate"]["summary"] not in caplog.text

    asyncio.run(check(), loop_factory=asyncio.SelectorEventLoop)


@pytest.mark.parametrize(("choice", "expired"), [("reject", False), ("approve", True)])
def test_rejected_or_expired_approval_does_not_publish_the_candidate(
    test_dsn: str, monkeypatch: pytest.MonkeyPatch, choice: str, expired: bool,
) -> None:
    monkeypatch.setenv("DATABASE_URL", test_dsn)
    monkeypatch.setenv("AGENTMESH_OPERATOR_TOKEN", OPERATOR_TOKEN)

    async def check() -> None:
        async with api() as client:
            created = (await client.post("/api/v1/operator/runs", headers=OPERATOR_AUTH)).raise_for_status().json()
            path = f"/api/v1/operator/runs/{created['run_id']}"
            await wait_for_operator_run(client, path, "awaiting_approval")
            if expired:
                async with await AsyncConnection.connect(test_dsn, autocommit=True) as conn:
                    await conn.execute(
                        "UPDATE agentmesh.agentmesh_run_approvals SET expires_at = now() WHERE run_id = %s",
                        (UUID(created["run_id"]),),
                    )
            response = await client.post(f"{path}/decision", headers=OPERATOR_AUTH, json={"decision": choice})
            assert response.status_code == (409 if expired else 200)
            detail = await wait_for_operator_run(client, path, "failed")
            decision = "expired" if expired else "rejected"
            assert detail["approval"]["actor"] == ("system" if expired else "operator")
            assert detail["approval"]["decision"] == decision
            assert detail["run"]["events"][-1]["type"] == f"approval_{decision}"
            assert detail["run"]["brief"] is None and detail["candidate"] is None
            assert (await client.post(f"{path}/resume", headers=OPERATOR_AUTH)).status_code == 409

    asyncio.run(check(), loop_factory=asyncio.SelectorEventLoop)


def test_operator_can_recover_an_approval_committed_before_runner_starts(
    test_dsn: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", test_dsn)
    monkeypatch.setenv("AGENTMESH_OPERATOR_TOKEN", OPERATOR_TOKEN)

    async def check() -> None:
        async with api() as first:
            created = (await first.post("/api/v1/operator/runs", headers=OPERATOR_AUTH)).raise_for_status().json()
            run_id = UUID(created["run_id"])
            path = f"/api/v1/operator/runs/{run_id}"
            await wait_for_operator_run(first, path, "awaiting_approval")
            assert (await first.post(f"{path}/resume", headers=OPERATOR_AUTH)).status_code == 409

        owner = uuid4()
        async with open_postgres_store(test_dsn) as store:
            assert await store.resolve_approval(run_id, "approve", owner, 900, 32) == "approved"
            await store.release(run_id, owner)

        async with api() as restarted:
            assert (await restarted.post(f"{path}/resume", headers=OPERATOR_AUTH)).status_code == 202
            done = await wait_for_operator_run(restarted, path, "succeeded")
            events = [event["type"] for event in done["run"]["events"]]
            assert events.count("tool_completed") == events.count("approval_approved") == 1

    asyncio.run(check(), loop_factory=asyncio.SelectorEventLoop)


def test_run_events_and_checkpoint_survive_restart(
    test_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", test_dsn)

    async def check() -> None:
        async with api() as first:
            response = await first.post("/api/v1/runs", json=INPUT)
            assert response.status_code == 202
            created = response.json()
            path = f"/api/v1/runs/{created['run_id']}"
            auth = {"Authorization": f"Bearer {created['access_token']}"}
            stream = await first.get(f"{path}/events", headers=auth)
            assert "run_succeeded" in stream.text
            before = (await first.get(path, headers=auth)).json()
            assert before["status"] == "succeeded"

        async with api() as restarted:
            denied = await restarted.get(path, headers={"Authorization": "Bearer wrong"})
            assert denied.status_code == 404
            restored = await restarted.get(path, headers=auth)
            assert restored.status_code == 200
            assert restored.json() == before
            replay = await restarted.get(f"{path}/events", headers={
                **auth, "Last-Event-ID": "9",
            })
            assert replay.status_code == 200
            assert "id: 9" not in replay.text.splitlines()
            assert "id: 10" in replay.text.splitlines()
            assert "run_succeeded" in replay.text

        config = {"configurable": {"thread_id": created["run_id"]}}
        async with open_postgres_store(test_dsn) as store:
            checkpoint = await store.graph.aget_state(config)
            assert checkpoint.next == ()
            assert [result.task_id for result in checkpoint.values["completed_tasks"]] == [
                "research", "draft", "review",
            ]

            async with await AsyncConnection.connect(test_dsn, autocommit=True) as conn:
                cursor = await conn.execute(
                    "SELECT token_digest FROM agentmesh.agentmesh_runs WHERE run_id = %s",
                    (created["run_id"],),
                )
                row = await cursor.fetchone()
                assert row is not None
                assert row[0] == sha256(created["access_token"].encode()).digest()
                await conn.execute(
                    "UPDATE agentmesh.agentmesh_runs SET expires_at = now() WHERE run_id = %s",
                    (created["run_id"],),
                )
            assert (await store.load(UUID(created["run_id"]), row[0])) is None
            assert await store.prune(0)
            assert (await store.graph.aget_state(config)).values == {}

    asyncio.run(check(), loop_factory=asyncio.SelectorEventLoop)


def test_authenticated_resume_across_two_backends_replays_only_unfinished_work(
    test_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", test_dsn)

    async def check() -> None:
        drafting = asyncio.Event()
        draft_attempts = 0
        searches = 0

        class InterruptedFixture(FixtureModel):
            async def structured(self, messages, schema):
                nonlocal draft_attempts
                if schema is DecisionBrief:
                    draft_attempts += 1
                    if draft_attempts == 1:
                        drafting.set()
                        await asyncio.Event().wait()
                return await super().structured(messages, schema)

            async def select_tool(self, messages, tools):
                nonlocal searches
                searches += 1
                return await super().select_tool(messages, tools)

        monkeypatch.setattr(service, "FixtureModel", InterruptedFixture)
        async with api() as first:
            created = (await first.post("/api/v1/runs", json=INPUT)).raise_for_status().json()
            path = f"/api/v1/runs/{created['run_id']}"
            auth = {"Authorization": f"Bearer {created['access_token']}"}
            await asyncio.wait_for(drafting.wait(), timeout=6)
            interrupted = (await first.get(path, headers=auth)).raise_for_status().json()
            draft = next(event for event in interrupted["events"]
                         if event["type"] == "task_started" and event["task_id"] == "draft")
            assert len(draft["handoffs"]) == 1
            assert draft["handoffs"][0]["correlation_id"] == created["run_id"]
            assert (await first.post(f"{path}/resume", headers=auth)).status_code == 409

        async with api() as second, api() as third:
            assert (await second.post(f"{path}/resume", headers={"Authorization": "Bearer invalid"})).status_code == 404
            contenders = await asyncio.gather(
                second.post(f"{path}/resume", headers=auth), third.post(f"{path}/resume", headers=auth)
            )
            assert sorted(response.status_code for response in contenders) == [202, 409]
            winner = second if contenders[0].status_code == 202 else third
            assert "run_succeeded" in (await winner.get(f"{path}/events", headers=auth)).raise_for_status().text
            restored = (await winner.get(path, headers=auth)).raise_for_status().json()
            assert restored["status"] == "succeeded"
            assert [event["sequence"] for event in restored["events"]] == list(range(1, 13))
            assert restored["events"][draft["sequence"] - 1] == draft
            review = next(event for event in restored["events"]
                          if event["type"] == "task_started" and event["task_id"] == "review")
            assert {(m["source_task_id"], m["hop"]) for m in review["handoffs"]} == {
                ("research", 1), ("draft", 2),
            }
            assert (await winner.post(f"{path}/resume", headers=auth)).status_code == 409
        assert draft_attempts == 2
        assert searches == 1

    asyncio.run(check(), loop_factory=asyncio.SelectorEventLoop)


def test_configured_database_outage_fails_startup_with_a_safe_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://agentmesh@127.0.0.1:1/agentmesh")

    async def start() -> None:
        async with api():
            pytest.fail("Startup should fail while the configured database is unreachable.")

    with pytest.raises(StorageUnavailable, match="PostgreSQL startup checks or migrations failed"):
        asyncio.run(start(), loop_factory=asyncio.SelectorEventLoop)


def test_crashed_owner_can_be_replaced_and_resumes_are_bounded(test_dsn: str) -> None:
    async def check() -> None:
        run_id, initial_owner = uuid4(), uuid4()
        digest = sha256(b"local-claim-test").digest()
        snapshot = RunSnapshot(
            run_id=run_id, workflow_id="technical-decision-brief", workflow_version=1,
            status="queued", events=(), brief=None, sources=(), error=None,
        )
        queued = RunEvent(run_id=run_id, sequence=1, timestamp=datetime.now(UTC), type="run_queued")
        async with open_postgres_store(test_dsn) as store:
            await store.save(snapshot, queued, digest, initial_owner, 900, 32)
            assert not await store.claim(run_id, digest, uuid4())
            async with await AsyncConnection.connect(test_dsn, autocommit=True) as conn:
                await conn.execute(
                    "UPDATE agentmesh.agentmesh_runs SET claim_until = now() WHERE run_id = %s", (run_id,)
                )
            owner = uuid4()
            assert await store.claim(run_id, digest, owner)
            await store.release(run_id, initial_owner)
            assert not await store.claim(run_id, digest, uuid4())
            started = RunEvent(run_id=run_id, sequence=2, timestamp=datetime.now(UTC), type="run_started")
            with pytest.raises(StorageUnavailable, match="no longer owns"):
                await store.save(snapshot, started, digest, initial_owner, 900, 32)
            for _ in range(2):
                await store.release(run_id, owner)
                owner = uuid4()
                assert await store.claim(run_id, digest, owner)
            await store.release(run_id, owner)
            assert not await store.claim(run_id, digest, uuid4())

    asyncio.run(check(), loop_factory=asyncio.SelectorEventLoop)
