from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from agentmesh.orchestration.models import PlannedTask, ToolFailureCode
from agentmesh.registry.models import AgentDefinition


class ToolCallRejected(ValueError):
    """A requested tool is unavailable, unauthorized, or invalid."""


class ToolCallFailed(RuntimeError):
    """A tool transport failure with an error safe to report in run events."""

    def __init__(self, code: ToolFailureCode, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class LocalTool[Input: BaseModel]:
    description: str
    input_schema: type[Input]
    output_schema: type[BaseModel]
    handler: Callable[[Input], object]
    read_only: bool = False


@dataclass(frozen=True)
class AsyncTool[Input: BaseModel]:
    description: str
    input_schema: type[Input]
    output_schema: type[BaseModel]
    handler: Callable[[Input], Awaitable[object]]
    read_only: bool = False


class ToolRegistry:
    def __init__(self, tools: Mapping[str, LocalTool | AsyncTool]) -> None:
        self._tools = dict(tools)

    def specs(self, agent: AgentDefinition, task: PlannedTask) -> list[dict[str, Any]]:
        tools = []
        for tool_id in task.required_tool_ids:
            tool = self._require_allowed_tool(agent, task, tool_id)
            tools.append({
                "type": "function",
                "function": {
                    "name": tool_id,
                    "description": tool.description,
                    "parameters": tool.input_schema.model_json_schema(),
                },
            })
        return tools

    def execute(
        self, agent: AgentDefinition, task: PlannedTask, tool_id: str, arguments: object
    ) -> BaseModel:
        tool = self._require_allowed_tool(agent, task, tool_id)
        if isinstance(tool, AsyncTool):
            raise ToolCallRejected("The tool requires async execution.")
        return self._execute_local(tool, arguments)

    async def aexecute(
        self, agent: AgentDefinition, task: PlannedTask, tool_id: str, arguments: object
    ) -> BaseModel:
        tool = self._require_allowed_tool(agent, task, tool_id)
        if isinstance(tool, LocalTool):
            return self._execute_local(tool, arguments)
        try:
            validated_arguments = tool.input_schema.model_validate(arguments)
            output = await tool.handler(validated_arguments)
            return tool.output_schema.model_validate(output)
        except ValidationError:
            raise ToolCallRejected("The tool input or output failed schema validation.") from None

    @staticmethod
    def _execute_local(tool: LocalTool, arguments: object) -> BaseModel:
        try:
            validated_arguments = tool.input_schema.model_validate(arguments)
            return tool.output_schema.model_validate(tool.handler(validated_arguments))
        except ValidationError:
            raise ToolCallRejected("The tool input or output failed schema validation.") from None

    def _require_allowed_tool(
        self, agent: AgentDefinition, task: PlannedTask, tool_id: str
    ) -> LocalTool | AsyncTool:
        if tool_id not in agent.allowed_tool_ids or tool_id not in task.required_tool_ids:
            raise ToolCallRejected("The tool is outside the agent or task allowlist.")
        tool = self._tools.get(tool_id)
        if tool is None:
            raise ToolCallRejected("The tool has no registered implementation.")
        if tool.read_only is not True:
            raise ToolCallRejected("Only explicitly read-only tools are permitted.")
        return tool
