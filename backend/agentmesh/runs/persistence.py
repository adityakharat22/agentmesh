from typing import Protocol
from uuid import UUID

from langgraph.graph.state import CompiledStateGraph

from agentmesh.authoring.storage import WorkflowVersionStore
from agentmesh.tools.catalog import CatalogQuery
from agentmesh.workflows.decision_brief import DecisionBrief

from .models import ApprovalChoice, ApprovalDecision, OperatorRunDetail, OperatorRunSummary, RunEvent, RunSnapshot


class StorageUnavailable(RuntimeError):
    """The configured persistence layer could not complete an operation."""


class RunPersistence(Protocol):
    graph: CompiledStateGraph
    workflows: WorkflowVersionStore

    async def save(
        self,
        snapshot: RunSnapshot,
        event: RunEvent,
        token_digest: bytes,
        execution_id: UUID,
        retention_seconds: float,
        event_limit: int,
        candidate: DecisionBrief | None = None,
        authored_inputs: CatalogQuery | None = None,
    ) -> None: ...

    async def load(self, run_id: UUID, token_digest: bytes) -> RunSnapshot | None: ...

    async def load_authored_inputs(self, run_id: UUID, token_digest: bytes) -> CatalogQuery | None: ...

    async def claim(self, run_id: UUID, token_digest: bytes, execution_id: UUID) -> bool: ...

    async def release(self, run_id: UUID, execution_id: UUID) -> None: ...

    async def operator_runs(self) -> list[OperatorRunSummary]: ...

    async def operator_run(self, run_id: UUID) -> tuple[OperatorRunDetail, bytes] | None: ...

    async def resolve_approval(
        self, run_id: UUID, choice: ApprovalChoice | None, execution_id: UUID | None,
        retention_seconds: float, event_limit: int,
    ) -> ApprovalDecision | None: ...

    async def prune(self, keep: int) -> bool: ...
