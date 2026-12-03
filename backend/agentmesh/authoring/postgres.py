from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from agentmesh.tools.catalog import CatalogQuery

from .models import SaveWorkflow, WorkflowVersion
from .storage import WorkflowCapacityError

MAX_SAVED_VERSIONS = 64


class PostgresWorkflowStore:
    def __init__(self, connect: Callable[[], AbstractAsyncContextManager[AsyncConnection]]) -> None:
        self._connect = connect

    async def list_versions(self) -> list[WorkflowVersion]:
        async with self._connect() as conn:
            cursor = await conn.execute("""
                SELECT graph, input_schema, version, created_at, published_as_template
                FROM agentmesh_workflow_versions ORDER BY created_at DESC, workflow_id, version DESC
                """)
            return [WorkflowVersion.model_validate(row) for row in await cursor.fetchall()]

    async def get(self, workflow_id: str, version: int) -> WorkflowVersion | None:
        async with self._connect() as conn:
            cursor = await conn.execute("""
                SELECT graph, input_schema, version, created_at, published_as_template
                FROM agentmesh_workflow_versions WHERE workflow_id = %s AND version = %s
                """, (workflow_id, version))
            row = await cursor.fetchone()
        return WorkflowVersion.model_validate(row) if row is not None else None

    async def save(self, request: SaveWorkflow) -> WorkflowVersion:
        async with self._connect() as conn, conn.transaction():
            await conn.execute("LOCK TABLE agentmesh_workflow_versions IN SHARE ROW EXCLUSIVE MODE")
            cursor = await conn.execute("""
                SELECT count(*) AS total, coalesce(max(version) FILTER (WHERE workflow_id = %s), 0) + 1 AS next_version
                FROM agentmesh_workflow_versions
                """, (request.graph.workflow_id,))
            stats = await cursor.fetchone()
            if stats["total"] >= MAX_SAVED_VERSIONS:
                raise WorkflowCapacityError("The saved workflow version limit of 64 has been reached.")
            cursor = await conn.execute("""
                INSERT INTO agentmesh_workflow_versions (workflow_id, version, graph, input_schema, published_as_template)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING graph, input_schema, version, created_at, published_as_template
                """, (request.graph.workflow_id, stats["next_version"], Jsonb(request.graph.model_dump(mode="json")),
                      Jsonb(CatalogQuery.model_json_schema()), request.publish_as_template))
            return WorkflowVersion.model_validate(await cursor.fetchone())
