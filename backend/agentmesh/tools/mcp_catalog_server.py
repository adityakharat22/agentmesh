import asyncio

from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp.types import CallToolRequestParams, CallToolResult, ListToolsResult, PaginatedRequestParams, TextContent, Tool, ToolAnnotations
from pydantic import ValidationError

from .catalog import CATALOG_TOOL, CATALOG_TOOL_ID, CATALOG_VERSION, CatalogQuery, CatalogResult, search_catalog

SERVER_NAME = "agentmesh-catalog"
SERVER_VERSION = f"{CATALOG_VERSION}.0.0"


async def list_tools(_: ServerRequestContext, params: PaginatedRequestParams | None) -> ListToolsResult:
    return ListToolsResult(tools=[Tool(
        name=CATALOG_TOOL_ID,
        description=CATALOG_TOOL.description,
        input_schema=CatalogQuery.model_json_schema(),
        output_schema=CatalogResult.model_json_schema(),
        annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False),
    )])


async def call_tool(_: ServerRequestContext, params: CallToolRequestParams) -> CallToolResult:
    if params.name != CATALOG_TOOL_ID:
        return CallToolResult(content=[TextContent(type="text", text="Unknown catalog tool.")], is_error=True)
    try:
        arguments = CatalogQuery.model_validate(params.arguments or {})
    except ValidationError:
        return CallToolResult(content=[TextContent(type="text", text="Invalid catalog arguments.")], is_error=True)
    result = search_catalog(arguments)
    return CallToolResult(
        content=[TextContent(type="text", text=result.model_dump_json())],
        structured_content=result.model_dump(mode="json"),
    )


async def main() -> None:
    server = Server(SERVER_NAME, version=SERVER_VERSION, on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
