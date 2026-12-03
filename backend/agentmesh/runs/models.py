from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from agentmesh.orchestration.events import ProgressType
from agentmesh.orchestration.handoffs import AgentHandoff
from agentmesh.tools.catalog import CatalogResult
from agentmesh.workflows.decision_brief import DecisionBrief

RunStatus = Literal["queued", "running", "awaiting_approval", "succeeded", "failed"]
EventType = Literal[
    ProgressType, "run_queued", "run_started", "run_succeeded", "run_failed",
    "approval_requested", "approval_approved", "approval_rejected", "approval_expired",
]
ApprovalChoice = Literal["approve", "reject"]
ApprovalDecision = Literal["approved", "rejected", "expired"]


class WorkflowSample(BaseModel):
    id: str
    version: int
    title: str
    description: str
    sample_id: str
    sample_request: str
    mode: Literal["fixture"] = "fixture"


class RunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow_id: str = Field(max_length=64)
    workflow_version: int = Field(ge=1, strict=True)
    sample_id: str = Field(max_length=64)


class RunCreated(BaseModel):
    run_id: UUID
    access_token: str
    status: Literal["queued"] = "queued"


class RunResumed(BaseModel):
    run_id: UUID


class RunEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: UUID
    sequence: int
    timestamp: datetime
    type: EventType
    task_id: str | None = None
    capability_id: str | None = None
    agent_id: str | None = None
    eligible_agent_ids: tuple[str, ...] = ()
    tool_id: str | None = None
    source_count: int | None = None
    error_code: str | None = None
    duration_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    handoffs: tuple[AgentHandoff, ...] = ()
    model_id: str | None = None


class CitedSource(BaseModel):
    source_id: str
    title: str


class RunFailure(BaseModel):
    code: str
    message: str


class RunSnapshot(BaseModel):
    run_id: UUID
    workflow_id: str
    workflow_version: int
    status: RunStatus
    events: tuple[RunEvent, ...]
    brief: DecisionBrief | None
    sources: tuple[CitedSource, ...]
    error: RunFailure | None
    approval_required: bool = False
    approval_decision: ApprovalDecision | None = None
    catalog: CatalogResult | None = None


class ApprovalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: ApprovalChoice


class ApprovalAudit(BaseModel):
    expires_at: datetime
    decision: ApprovalDecision | None
    decided_at: datetime | None
    actor: Literal["operator", "system"] | None


class OperatorRunSummary(BaseModel):
    run_id: UUID
    status: RunStatus
    created_at: datetime


class OperatorRunDetail(BaseModel):
    run: RunSnapshot
    approval: ApprovalAudit | None
    candidate: DecisionBrief | None
