import json
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage
from pydantic import BaseModel

from agentmesh.tools.catalog import CATALOG_TOOL_ID
from agentmesh.workflows.decision_brief import BriefReview, DecisionBrief
from agentmesh.workflows.fixtures import FixtureModel

from .dataset import EvaluationCase

_QUERIES = {
    "cache-strategies": "cache-aside write-through",
    "staleness-expiry": "cache invalidation expiry time-to-live",
    "warm-writes": "warm write-through expiry time-to-live",
    "no-matching-evidence": "bloom filters",
    "unlisted-tool": "cache-aside write-through",
    "invalid-citation": "cache-aside write-through",
}

_DRAFTS = {
    "staleness-expiry": {
        "summary": "Cache-aside can combine explicit invalidation with a bounded time-to-live.",
        "comparison": "Invalidation responds to writes, while expiry limits how long a stale entry can survive.",
        "recommendation": "Choose the expiry from the freshness requirement and track hit rate, database load, and tail latency.",
        "cited_source_ids": ["cache-aside", "cache-expiry"],
    },
    "warm-writes": {
        "summary": "Write-through keeps selected keys warm by updating the cache and backing store during writes.",
        "comparison": "Write-through puts cache work on the write path. Expiry still limits the lifetime of an entry.",
        "recommendation": "Use write-through for keys with a warmth requirement and measure how expiry affects hit rate and load.",
        "cited_source_ids": ["write-through", "cache-expiry"],
    },
}


class EvaluationFixture(FixtureModel):
    """Script model responses independently of the dataset's expected outcomes."""

    def __init__(self, case: EvaluationCase) -> None:
        super().__init__()
        self._case = case

    def _check_request(self, messages: Sequence[BaseMessage]) -> None:
        if json.loads(messages[-1].content)["request"] != self._case.request:
            raise ValueError("The model received a request for a different evaluation case.")

    async def structured[Output: BaseModel](
        self, messages: Sequence[BaseMessage], schema: type[Output],
    ) -> Output:
        self._check_request(messages)
        if schema is BriefReview:
            return schema.model_validate({"approved": True, "notes": "Scripted approval for the fixture benchmark."})
        if schema is DecisionBrief:
            case_id = self._case.id
            if case_id in _DRAFTS:
                return schema.model_validate(_DRAFTS[case_id])
            if case_id == "invalid-citation":
                brief = await super().structured(messages, schema)
                return schema.model_validate({**brief.model_dump(), "cited_source_ids": ["cache-expiry"]})
        return await super().structured(messages, schema)

    async def select_tool(self, messages: Sequence[BaseMessage], tools: list[dict[str, Any]]) -> AIMessage:
        self._check_request(messages)
        case_id = self._case.id
        name = "list-catalog-entries" if case_id == "unlisted-tool" else CATALOG_TOOL_ID
        return AIMessage(content="", tool_calls=[{
            "name": name, "args": {"query": _QUERIES[case_id], "limit": 2}, "id": "evaluation-search",
        }])
