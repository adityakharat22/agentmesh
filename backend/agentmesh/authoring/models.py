from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from agentmesh.orchestration.models import MAX_PLAN_TASKS
from agentmesh.registry.models import Definition, Identifier
from agentmesh.tools.catalog import CatalogQuery

AuthoringID = Annotated[Identifier, StringConstraints(max_length=64)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Coordinate = Annotated[float, Field(strict=True, ge=-10_000, le=10_000, allow_inf_nan=False)]
NodeKind = Literal["catalog-search", "collect-evidence"]


class WorkflowNode(Definition):
    id: AuthoringID
    kind: NodeKind
    label: Label
    x: Coordinate
    y: Coordinate
    query_override: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)] | None = None


class WorkflowEdge(Definition):
    source: AuthoringID
    target: AuthoringID


class WorkflowDraft(Definition):
    workflow_id: AuthoringID
    title: Label
    max_parallel_tasks: int = Field(default=1, strict=True, ge=1, le=4)
    nodes: tuple[WorkflowNode, ...] = Field(max_length=MAX_PLAN_TASKS)
    edges: tuple[WorkflowEdge, ...] = Field(max_length=28)
    example_inputs: CatalogQuery


class SaveWorkflow(Definition):
    graph: WorkflowDraft
    publish_as_template: bool = Field(default=False, strict=True)


class WorkflowVersion(Definition):
    graph: WorkflowDraft
    input_schema: dict[str, object]
    version: int
    created_at: datetime
    published_as_template: bool


class WorkflowTemplate(Definition):
    template_id: str
    name: str
    graph: WorkflowDraft
    input_schema: dict[str, object]


class WorkflowValidation(Definition):
    valid: bool
    issues: tuple[str, ...] = ()


class AuthoredLaunch(Definition):
    inputs: CatalogQuery
