from typing import Protocol

from .models import SaveWorkflow, WorkflowVersion


class WorkflowCapacityError(RuntimeError):
    """The bounded local version library is full."""


class WorkflowVersionStore(Protocol):
    async def list_versions(self) -> list[WorkflowVersion]: ...

    async def get(self, workflow_id: str, version: int) -> WorkflowVersion | None: ...

    async def save(self, request: SaveWorkflow) -> WorkflowVersion: ...
