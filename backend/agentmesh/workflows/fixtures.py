import asyncio
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage
from pydantic import BaseModel

from agentmesh.tools.catalog import CATALOG_TOOL_ID

from .decision_brief import BriefPlan, BriefReview, DecisionBrief

SAMPLE_REQUEST = (
    "Compare cache-aside and write-through for a read-heavy service that can tolerate "
    "briefly stale reads but needs low write latency."
)

_PLAN = {
    "tasks": [
        {
            "id": "research",
            "capability_id": "research-catalog",
            "instruction": "Find catalog evidence for cache-aside and write-through.",
            "required_tool_ids": [CATALOG_TOOL_ID],
        },
        {
            "id": "draft",
            "capability_id": "draft-brief",
            "instruction": "Compare read behavior, write latency and consistency.",
            "required_tool_ids": [],
        },
        {
            "id": "review",
            "capability_id": "review-brief",
            "instruction": "Check the recommendation and validate the cited source IDs.",
            "required_tool_ids": [],
        },
    ],
}
_BRIEF = {
    "summary": "Cache-aside suits a read-heavy service where brief staleness is acceptable.",
    "comparison": (
        "Cache-aside fills the cache on read misses and needs expiry or invalidation. "
        "Write-through keeps updated keys warm and adds work before acknowledging writes."
    ),
    "recommendation": (
        "Start with cache-aside and use a freshness-based expiry policy. "
        "Reserve write-through for keys that need to be warm immediately after updates."
    ),
    "cited_source_ids": ["cache-aside", "write-through"],
}
_RESPONSES = {
    BriefPlan: _PLAN,
    DecisionBrief: _BRIEF,
    BriefReview: {"approved": True, "notes": "The recommendation and both citations are supported."},
}


class FixtureModel:
    """Return repeatable model responses for the built-in sample."""

    def __init__(self, delay_seconds: float = 0) -> None:
        self._delay_seconds = delay_seconds

    async def structured[Output: BaseModel](
        self, messages: Sequence[BaseMessage], schema: type[Output]
    ) -> Output:
        if self._delay_seconds:
            await asyncio.sleep(self._delay_seconds)
        return schema.model_validate(_RESPONSES[schema])

    async def select_tool(
        self, messages: Sequence[BaseMessage], tools: list[dict[str, Any]]
    ) -> AIMessage:
        if self._delay_seconds:
            await asyncio.sleep(self._delay_seconds)
        return AIMessage(content="", tool_calls=[{
            "name": CATALOG_TOOL_ID,
            "args": {"query": "cache-aside write-through", "limit": 2},
            "id": "fixture-search",
        }])
