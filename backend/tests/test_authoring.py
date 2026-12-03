import pytest

from agentmesh.authoring.engine import GraphValidationError, compile_plan
from agentmesh.authoring.models import WorkflowDraft, WorkflowEdge, WorkflowNode
from agentmesh.registry.loader import load_registry
from agentmesh.tools.catalog import CatalogQuery, local_catalog_tools
from agentmesh.tools.registry import ToolRegistry


@pytest.fixture
def draft() -> WorkflowDraft:
    return WorkflowDraft(
        workflow_id="authoring-test", title="Authoring test", max_parallel_tasks=2,
        nodes=(
            WorkflowNode(id="merge", label="Merge", kind="collect-evidence", x=200, y=0),
            WorkflowNode(id="second", label="Second", kind="catalog-search", x=0, y=100),
            WorkflowNode(id="first", label="First", kind="catalog-search", x=0, y=0),
        ),
        edges=(WorkflowEdge(source="second", target="merge"), WorkflowEdge(source="first", target="merge")),
        example_inputs=CatalogQuery(query="cache-aside", limit=1),
    )


def test_compiled_edges_determine_stable_dependencies(draft: WorkflowDraft) -> None:
    definition, plan = compile_plan(draft, load_registry(), local_catalog_tools(), version=3)
    assert (definition.id, definition.version, definition.max_parallel_tasks) == ("authoring-test", 3, 2)
    assert [(task.id, task.depends_on) for task in plan.tasks] == [
        ("first", ()), ("second", ()), ("merge", ("first", "second")),
    ]


@pytest.mark.parametrize(("source", "target", "message"), [
    ("merge", "first", "cycle"), ("ghost", "merge", "existing nodes"),
    ("first", "merge", "duplicate edges"), ("first", "first", "Self connections"),
])
def test_invalid_edges_are_rejected(draft: WorkflowDraft, source: str, target: str, message: str) -> None:
    changed = draft.model_copy(update={"edges": (*draft.edges, WorkflowEdge(source=source, target=target))})
    with pytest.raises(GraphValidationError, match=message):
        compile_plan(changed, load_registry(), local_catalog_tools(), version=1)


def test_authored_graph_requires_single_output_and_approved_tool(draft: WorkflowDraft) -> None:
    registry = load_registry()
    with pytest.raises(GraphValidationError, match="one output"):
        compile_plan(draft.model_copy(update={"edges": ()}), registry, local_catalog_tools(), version=1)
    with pytest.raises(GraphValidationError, match="requires a tool unavailable"):
        compile_plan(draft, registry, ToolRegistry({}), version=1)
    reserved = draft.model_copy(update={"workflow_id": "technical-decision-brief"})
    with pytest.raises(GraphValidationError, match="bundled workflow IDs"):
        compile_plan(reserved, registry, local_catalog_tools(), version=1)
