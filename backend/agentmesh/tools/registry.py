from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from agentmesh.orchestration.models import PlannedTask
from agentmesh.registry.models import AgentDefinition


class ToolCallRejected(ValueError):
    """A requested tool is unavailable, unauthorized, or invalid."""


@dataclass(frozen=True)
class LocalTool[Input: BaseModel]:
    description: str
    input_schema: type[Input]
    output_schema: type[BaseModel]
    handler: Callable[[Input], object]


class ToolRegistry:
    def __init__(self, tools: Mapping[str, LocalTool]) -> None:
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
        try:
            validated_arguments = tool.input_schema.model_validate(arguments)
            return tool.output_schema.model_validate(tool.handler(validated_arguments))
        except ValidationError:
            raise ToolCallRejected("The tool input or output failed schema validation.") from None

    def _require_allowed_tool(
        self, agent: AgentDefinition, task: PlannedTask, tool_id: str
    ) -> LocalTool:
        if tool_id not in agent.allowed_tool_ids or tool_id not in task.required_tool_ids:
            raise ToolCallRejected("The tool is outside the agent or task allowlist.")
        tool = self._tools.get(tool_id)
        if tool is None:
            raise ToolCallRejected("The tool has no registered implementation.")
        return tool
