import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

pytest.importorskip("mcp")

from mcp import Client, StdioServerParameters
from mcp.server import Server
from mcp.types import CallToolResult, ListToolsResult, TextContent

from agentmesh import main
from agentmesh.orchestration.events import ExecutionProgress
from agentmesh.orchestration.models import PlannedTask
from agentmesh.registry.loader import load_registry
from agentmesh.tools import mcp_catalog, mcp_catalog_server
from agentmesh.tools.catalog import CATALOG_TOOL_ID, CatalogConfigurationError, open_catalog_tools
from agentmesh.tools.registry import ToolCallRejected
from agentmesh.workflows.decision_brief import run_decision_brief
from agentmesh.workflows.fixtures import SAMPLE_REQUEST, FixtureModel

INPUT = {"workflow_id": "technical-decision-brief", "workflow_version": 1, "sample_id": "cache-strategies"}
TASK = PlannedTask(id="research", capability_id="research-catalog", instruction="Search the catalog.",
                   required_tool_ids=(CATALOG_TOOL_ID,))


def make_server(*, name=mcp_catalog_server.SERVER_NAME, list_tools=mcp_catalog_server.list_tools,
                call_tool=mcp_catalog_server.call_tool) -> Server:
    return Server(name, version=mcp_catalog_server.SERVER_VERSION, on_list_tools=list_tools, on_call_tool=call_tool)


def test_fixture_api_calls_the_actual_stdio_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTMESH_CATALOG_TRANSPORT", "mcp")
    calls: list[str] = []
    call_tool = Client.call_tool

    async def record_call(client, name, arguments):
        calls.append(name)
        assert arguments == {"query": "cache-aside write-through", "limit": 2}
        return await call_tool(client, name, arguments)

    monkeypatch.setattr(Client, "call_tool", record_call)

    async def check() -> None:
        async with main.app.router.lifespan_context(main.app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                started = await client.post("/api/v1/runs", json=INPUT)
                assert started.status_code == 202
                run = started.json()
                path = f"/api/v1/runs/{run['run_id']}"
                headers = {"Authorization": f"Bearer {run['access_token']}"}
                stream = (await client.get(f"{path}/events", headers=headers)).raise_for_status()
                events = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")]
                assert [event["type"] for event in events].count("tool_completed") == 1
                snapshot = (await client.get(path, headers=headers)).raise_for_status().json()
                assert snapshot["status"] == "succeeded"
                assert len(snapshot["events"]) == 12
                assert {source["source_id"] for source in snapshot["sources"]} == {"cache-aside", "write-through"}
        assert calls == [CATALOG_TOOL_ID]

    asyncio.run(check(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)


@pytest.mark.parametrize("problem", ["identity", "input", "output", "annotation", "duplicate", "missing", "page"])
def test_discovery_rejects_missing_or_changed_catalog_contract(problem: str) -> None:
    async def list_tools(ctx, params):
        listing = await mcp_catalog_server.list_tools(ctx, params)
        tool = listing.tools[0]
        if problem == "input":
            tool.input_schema = {"type": "object"}
        elif problem == "output":
            tool.output_schema = {"type": "object"}
        elif problem == "annotation":
            tool.annotations = None
        elif problem == "duplicate":
            listing.tools.append(tool)
        elif problem == "missing":
            listing.tools.clear()
        elif problem == "page":
            listing.next_cursor = "unexpected-page"
        return listing

    async def check() -> None:
        name = "unknown-catalog" if problem == "identity" else mcp_catalog_server.SERVER_NAME
        async with Client(make_server(name=name, list_tools=list_tools)) as client:
            with pytest.raises(CatalogConfigurationError, match="MCP catalog|MCP search tool"):
                await mcp_catalog._register_catalog(client)

    asyncio.run(check())


def test_registry_checks_permissions_and_arguments_before_sending_rpc() -> None:
    calls: list[str] = []

    async def list_tools(ctx, params) -> ListToolsResult:
        listing = await mcp_catalog_server.list_tools(ctx, params)
        listing.tools.append(listing.tools[0].model_copy(update={"name": "unapproved"}))
        return listing

    async def call_tool(ctx, params):
        calls.append(params.name)
        return await mcp_catalog_server.call_tool(ctx, params)

    async def check() -> None:
        agent = load_registry().agents["catalog-researcher"]
        async with Client(make_server(list_tools=list_tools, call_tool=call_tool)) as client:
            tools = await mcp_catalog._register_catalog(client)
            assert [spec["function"]["name"] for spec in tools.specs(agent, TASK)] == [CATALOG_TOOL_ID]
            denied = agent.model_copy(update={"allowed_tool_ids": ()})
            with pytest.raises(ToolCallRejected, match="allowlist"):
                await tools.aexecute(denied, TASK, CATALOG_TOOL_ID, {"query": "cache"})
            with pytest.raises(ToolCallRejected, match="allowlist"):
                await tools.aexecute(agent, TASK.model_copy(update={"required_tool_ids": ()}), CATALOG_TOOL_ID, {"query": "cache"})
            with pytest.raises(ToolCallRejected, match="schema validation"):
                await tools.aexecute(agent, TASK, CATALOG_TOOL_ID, {"query": "cache", "limit": "2"})
            extra_agent = agent.model_copy(update={"allowed_tool_ids": ("unapproved",)})
            extra_task = TASK.model_copy(update={"required_tool_ids": ("unapproved",)})
            with pytest.raises(ToolCallRejected, match="no registered implementation"):
                await tools.aexecute(extra_agent, extra_task, "unapproved", {"query": "cache"})
            assert calls == []
            await tools.aexecute(agent, TASK, CATALOG_TOOL_ID, {"query": "cache"})
        assert calls == [CATALOG_TOOL_ID]

    asyncio.run(check())


@pytest.mark.parametrize("kind", ["timeout", "bad-output"])
def test_protocol_failures_are_safe_and_reported_in_workflow_events(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    async def call_tool(ctx, params):
        nonlocal calls
        calls += 1
        if kind == "timeout":
            if calls == 1:
                await asyncio.Event().wait()
            return await mcp_catalog_server.call_tool(ctx, params)
        return CallToolResult(content=[], structured_content={"catalog_version": 1, "excerpts": "untrusted-marker"})

    async def check() -> None:
        events: list[ExecutionProgress] = []
        async with Client(make_server(call_tool=call_tool)) as client:
            tools = await mcp_catalog._register_catalog(client)
            result = await run_decision_brief(
                load_registry(), request=SAMPLE_REQUEST, model=FixtureModel(), tools=tools, observe=events.append,
            )
            if kind == "timeout":
                agent = load_registry().agents["catalog-researcher"]
                recovered = await tools.aexecute(agent, TASK, CATALOG_TOOL_ID, {"query": "cache-aside"})
                assert recovered.excerpts
        code = "tool_timeout" if kind == "timeout" else "tool_rejected"
        assert result.run.error is not None and result.run.error.code == code
        assert "untrusted-marker" not in result.run.error.message
        assert result.brief is None
        assert [(event.type, event.error_code) for event in events if event.type == "tool_failed"] == [("tool_failed", code)]

    monkeypatch.setattr(mcp_catalog, "CALL_TIMEOUT_SECONDS", 0.1)
    asyncio.run(check())


def test_server_rejects_unknown_tools_and_bad_arguments() -> None:
    async def check() -> None:
        async with Client(make_server()) as client:
            await client.list_tools()
            missing = await client.call_tool("unknown", {"query": "cache"})
            invalid = await client.call_tool(CATALOG_TOOL_ID, {"query": "cache", "limit": 20})
            assert missing.is_error and missing.content == [TextContent(type="text", text="Unknown catalog tool.")]
            assert invalid.is_error and invalid.content == [TextContent(type="text", text="Invalid catalog arguments.")]

    asyncio.run(check())


@pytest.mark.parametrize("disconnect", [False, True])
def test_stdio_process_exit_and_credential_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disconnect: bool,
) -> None:
    script = tmp_path / "catalog.py"
    script.write_text(
        "import asyncio, json, os, sys\n"
        "from pathlib import Path\n"
        "from agentmesh.tools import mcp_catalog_server as catalog\n"
        "from mcp.server import Server\n"
        "from mcp.server.stdio import stdio_server\n"
        "state = Path(__file__).with_suffix('.json')\n"
        "inherited = any(key in os.environ for key in ('GROQ_API_KEY', 'DATABASE_URL', 'AGENTMESH_OPERATOR_TOKEN'))\n"
        "async def call(ctx, params):\n"
        "    if sys.argv[1] == 'disconnect':\n"
        "        os._exit(0)\n"
        "    return await catalog.call_tool(ctx, params)\n"
        "async def main():\n"
        "    server = Server(catalog.SERVER_NAME, version=catalog.SERVER_VERSION, on_list_tools=catalog.list_tools, on_call_tool=call)\n"
        "    async with stdio_server() as (reader, writer):\n"
        "        await server.run(reader, writer, server.create_initialization_options())\n"
        "state.write_text(json.dumps({'inherited': inherited, 'closed': False}))\n"
        "asyncio.run(main())\n"
        "state.write_text(json.dumps({'inherited': inherited, 'closed': True}))\n",
        encoding="utf-8",
    )
    for key in ("GROQ_API_KEY", "DATABASE_URL", "AGENTMESH_OPERATOR_TOKEN"):
        monkeypatch.setenv(key, "test-only-sentinel")

    async def check() -> None:
        parameters = StdioServerParameters(command=sys.executable, args=["-I", str(script), "disconnect" if disconnect else "normal"])
        async with asyncio.timeout(12):
            async with Client(parameters) as client:
                tools = await mcp_catalog._register_catalog(client)
                result = await run_decision_brief(load_registry(), request=SAMPLE_REQUEST, model=FixtureModel(), tools=tools)
                if disconnect:
                    assert result.run.error is not None and result.run.error.code == "tool_unavailable"
                else:
                    assert result.run.status == "succeeded"
        assert json.loads(script.with_suffix(".json").read_text()) == {"inherited": False, "closed": not disconnect}

    asyncio.run(check())


def test_invalid_transport_fails_explicitly() -> None:
    async def check() -> None:
        with pytest.raises(CatalogConfigurationError, match="AGENTMESH_CATALOG_TRANSPORT"):
            async with open_catalog_tools("https://example.invalid/mcp"):
                pytest.fail("An unapproved transport was opened.")

    asyncio.run(check())
