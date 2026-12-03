from agentmesh.registry.loader import DefinitionRegistry
from agentmesh.tools.catalog import CatalogQuery
from agentmesh.tools.registry import ToolRegistry

from .engine import GraphValidationError, compile_plan
from .models import SaveWorkflow, WorkflowDraft, WorkflowEdge, WorkflowNode, WorkflowTemplate, WorkflowValidation, WorkflowVersion
from .storage import WorkflowVersionStore

_COLLECT = WorkflowNode(id="evidence", kind="collect-evidence", label="Collect evidence", x=390, y=152)
_TEMPLATES = (
    WorkflowDraft(
        workflow_id="catalog-digest", title="Catalog digest", max_parallel_tasks=1,
        nodes=(WorkflowNode(id="research", kind="catalog-search", label="Search catalog", x=70, y=152), _COLLECT),
        edges=(WorkflowEdge(source="research", target="evidence"),),
        example_inputs=CatalogQuery(query="cache-aside write-through", limit=2),
    ),
    WorkflowDraft(
        workflow_id="parallel-catalog", title="Parallel catalog comparison", max_parallel_tasks=2,
        nodes=(
            WorkflowNode(id="cache-aside", kind="catalog-search", label="Primary strategy", x=70, y=70),
            WorkflowNode(id="write-through", kind="catalog-search", label="Write-through lookup", x=70, y=237,
                         query_override="write-through"),
            _COLLECT,
        ),
        edges=(WorkflowEdge(source="cache-aside", target="evidence"), WorkflowEdge(source="write-through", target="evidence")),
        example_inputs=CatalogQuery(query="cache-aside", limit=1),
    ),
)


class WorkflowAuthoring:
    def __init__(self, registry: DefinitionRegistry, tools: ToolRegistry, versions: WorkflowVersionStore) -> None:
        self.registry = registry
        self.tools = tools
        self.versions = versions

    def validate(self, draft: WorkflowDraft) -> WorkflowValidation:
        try:
            compile_plan(draft, self.registry, self.tools, version=1)
        except GraphValidationError as exc:
            return WorkflowValidation(valid=False, issues=(str(exc),))
        return WorkflowValidation(valid=True)

    async def save(self, request: SaveWorkflow) -> WorkflowVersion:
        compile_plan(request.graph, self.registry, self.tools, version=1)
        return await self.versions.save(request)

    async def templates(self) -> list[WorkflowTemplate]:
        schema = CatalogQuery.model_json_schema()
        templates = [WorkflowTemplate(
            template_id=f"builtin/{graph.workflow_id}", name=graph.title, graph=graph, input_schema=schema,
        ) for graph in _TEMPLATES]
        templates.extend(WorkflowTemplate(
            template_id=f"saved/{version.graph.workflow_id}/{version.version}",
            name=f"{version.graph.title} · v{version.version}", graph=version.graph, input_schema=version.input_schema,
        ) for version in await self.versions.list_versions() if version.published_as_template)
        return templates
