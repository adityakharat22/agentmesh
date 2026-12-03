import asyncio
import os
import sys
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from anyio import BrokenResourceError, ClosedResourceError, EndOfStream
from mcp import Client, StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError
from mcp.types import CONNECTION_CLOSED, REQUEST_TIMEOUT
from pydantic import ValidationError

from .catalog import CATALOG_TOOL, CATALOG_TOOL_ID, CatalogConfigurationError, CatalogQuery, CatalogResult
from .mcp_catalog_server import SERVER_NAME, SERVER_VERSION
from .registry import AsyncTool, ToolCallFailed, ToolCallRejected, ToolRegistry

DISCOVERY_TIMEOUT_SECONDS = 8
CALL_TIMEOUT_SECONDS = 3
CONNECTION_ERRORS = (BrokenResourceError, ClosedResourceError, EndOfStream, OSError)


async def _call_catalog(client: Client, query: CatalogQuery) -> dict:
    try:
        async with asyncio.timeout(CALL_TIMEOUT_SECONDS):
            result = await client.call_tool(CATALOG_TOOL_ID, query.model_dump(mode="json"))
    except TimeoutError:
        raise ToolCallFailed("tool_timeout", "The MCP catalog did not respond in time.") from None
    except CONNECTION_ERRORS:
        raise ToolCallFailed("tool_unavailable", "The MCP catalog connection is unavailable.") from None
    except MCPError as exc:
        if exc.code == REQUEST_TIMEOUT:
            raise ToolCallFailed("tool_timeout", "The MCP catalog did not respond in time.") from None
        if exc.code == CONNECTION_CLOSED:
            raise ToolCallFailed("tool_unavailable", "The MCP catalog connection is unavailable.") from None
        raise ToolCallRejected("The MCP catalog rejected the call.") from None
    except (RuntimeError, ValidationError):
        raise ToolCallRejected("The MCP catalog response failed validation.") from None

    if result.is_error or result.structured_content is None:
        raise ToolCallRejected("The MCP catalog did not return a structured result.")
    return result.structured_content


async def _register_catalog(client: Client) -> ToolRegistry:
    identity = client.server_info
    if identity is None or (identity.name, identity.version) != (SERVER_NAME, SERVER_VERSION):
        raise CatalogConfigurationError("The MCP catalog server identity did not match.")
    listing = await client.list_tools()
    allowed = [tool for tool in listing.tools if tool.name == CATALOG_TOOL_ID]
    if listing.next_cursor is not None or len(allowed) != 1:
        raise CatalogConfigurationError("The MCP catalog did not advertise exactly one approved search tool.")
    tool = allowed[0]
    if (
        tool.input_schema != CatalogQuery.model_json_schema()
        or tool.output_schema != CatalogResult.model_json_schema()
        or tool.annotations is None
        or tool.annotations.read_only_hint is not True
        or tool.annotations.destructive_hint is not False
        or tool.annotations.open_world_hint is not False
    ):
        raise CatalogConfigurationError("The MCP search tool did not match the approved schemas and annotations.")

    async def search(query: CatalogQuery) -> dict:
        return await _call_catalog(client, query)

    return ToolRegistry({CATALOG_TOOL_ID: AsyncTool(
        description=CATALOG_TOOL.description,
        input_schema=CatalogQuery,
        output_schema=CatalogResult,
        handler=search,
        read_only=True,
    )})


@asynccontextmanager
async def open_mcp_catalog_tools() -> AsyncIterator[ToolRegistry]:
    parameters = StdioServerParameters(command=sys.executable, args=["-I", "-m", "agentmesh.tools.mcp_catalog_server"])
    with open(os.devnull, "w", encoding="utf-8") as stderr:
        transport = stdio_client(parameters, errlog=stderr)
        stack = AsyncExitStack()
        try:
            try:
                async with asyncio.timeout(DISCOVERY_TIMEOUT_SECONDS):
                    client = await stack.enter_async_context(Client(transport))
                    tools = await _register_catalog(client)
            except (MCPError, ValidationError, ExceptionGroup, *CONNECTION_ERRORS):
                raise CatalogConfigurationError("The MCP catalog could not start or respond to discovery.") from None
            yield tools
        finally:
            # Close only the transport; application exceptions must retain their original type.
            await stack.aclose()
