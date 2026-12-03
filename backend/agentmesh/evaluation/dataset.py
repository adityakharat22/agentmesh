import json
from hashlib import sha256
from importlib.resources import files
from typing import Literal, Self

from pydantic import Field, model_validator

from agentmesh.registry.models import Definition, Identifier, IdList, Text, unique_ids
from agentmesh.tools.catalog import CATALOG_VERSION


class ExpectedTool(Definition):
    type: Literal["tool_completed", "tool_failed"]
    tool_id: Identifier
    source_count: int | None = Field(default=None, ge=0)
    error_code: Text | None = None


class EvaluationCase(Definition):
    id: Identifier
    request: Text = Field(max_length=500)
    live: bool = False
    error_code: Literal["tool_rejected", "no_evidence", "invalid_citations"] | None = None
    routed_agents: IdList
    tool: ExpectedTool
    evidence_ids: IdList
    cited_ids: IdList

    @model_validator(mode="after")
    def validate_expectations(self) -> Self:
        if self.error_code is None and not self.cited_ids:
            raise ValueError("A successful case needs expected citations.")
        if self.error_code is not None and self.cited_ids:
            raise ValueError("A rejected case cannot publish citations.")
        if not set(self.cited_ids).issubset(self.evidence_ids):
            raise ValueError("All expected citations must be retrieved evidence.")
        return self


class EvaluationDataset(Definition):
    id: Literal["decision-brief"]
    version: Literal[1]
    catalog_version: Literal[1]
    cases: tuple[EvaluationCase, ...] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_cases(self) -> Self:
        unique_ids(tuple(case.id for case in self.cases))
        if self.catalog_version != CATALOG_VERSION:
            raise ValueError("The dataset requires a different catalog version.")
        return self


def load_dataset() -> tuple[EvaluationDataset, str]:
    data = files("agentmesh.evaluation").joinpath("decision-brief-v1.json").read_text(encoding="utf-8")
    dataset = EvaluationDataset.model_validate_json(data)
    canonical = json.dumps(dataset.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return dataset, sha256(canonical.encode("utf-8")).hexdigest()
