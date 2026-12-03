import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from uuid import UUID

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph.state import CompiledStateGraph
from psycopg import AsyncConnection, Error
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from agentmesh.authoring.postgres import PostgresWorkflowStore
from agentmesh.orchestration.engine import compile_workflow_graph
from agentmesh.tools.catalog import CatalogQuery
from agentmesh.workflows.decision_brief import DecisionBrief

from .models import (
    ApprovalAudit, ApprovalChoice, ApprovalDecision, OperatorRunDetail, OperatorRunSummary,
    RunEvent, RunFailure, RunSnapshot,
)
from .persistence import StorageUnavailable

POSTGRES_CONNECTION_TIMEOUT = 5
CLAIM_DURATION = timedelta(seconds=60)
MAX_RESUMES = 3
APPROVAL_WINDOW = timedelta(minutes=5)


async def _append_event(conn: AsyncConnection, event: RunEvent, event_limit: int) -> None:
    await conn.execute(
        "INSERT INTO agentmesh_run_events (run_id, sequence, event) VALUES (%s, %s, %s)",
        (event.run_id, event.sequence, Jsonb(event.model_dump(mode="json"))),
    )
    if event.sequence > event_limit:
        await conn.execute(
            "DELETE FROM agentmesh_run_events WHERE run_id = %s AND sequence <= %s",
            (event.run_id, event.sequence - event_limit),
        )


class PostgresRunStore:
    def __init__(self, pool: AsyncConnectionPool, graph: CompiledStateGraph) -> None:
        self._pool = pool
        self.graph = graph
        self.workflows = PostgresWorkflowStore(self._connection)

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        try:
            async with self._pool.connection() as conn:
                yield conn
        except (Error, PoolTimeout):
            raise StorageUnavailable("PostgreSQL could not complete the operation.") from None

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
    ) -> None:
        body = Jsonb(snapshot.model_dump(mode="json", exclude={"events"}))
        retention = timedelta(seconds=retention_seconds)
        finished = snapshot.status in {"failed", "succeeded"}
        async with self._connection() as conn, conn.transaction():
            if event.type == "run_queued":
                await conn.execute(
                    """
                    INSERT INTO agentmesh_runs
                        (run_id, token_digest, snapshot, expires_at, execution_id, claim_until, authored_inputs)
                    VALUES (%s, %s, %s, now() + %s, %s, now() + %s, %s)
                    """,
                    (snapshot.run_id, token_digest, body, retention, execution_id, CLAIM_DURATION,
                     Jsonb(authored_inputs.model_dump(mode="json")) if authored_inputs is not None else None),
                )
            else:
                cursor = await conn.execute(
                    """
                    UPDATE agentmesh_runs
                    SET snapshot = %s, expires_at = now() + %s, finished = %s,
                        claim_until = CASE WHEN %s THEN NULL ELSE claim_until END
                    WHERE run_id = %s AND execution_id = %s AND claim_until > now() AND NOT finished
                    """,
                    (body, retention, finished, finished or candidate is not None, snapshot.run_id, execution_id),
                )
                if cursor.rowcount != 1:
                    raise StorageUnavailable("This runner no longer owns the execution claim.")
            if candidate is not None:
                await conn.execute(
                    """
                    INSERT INTO agentmesh_run_approvals (run_id, candidate, expires_at)
                    VALUES (%s, %s, clock_timestamp() + %s)
                    """,
                    (snapshot.run_id, Jsonb(candidate.model_dump(mode="json")), APPROVAL_WINDOW),
                )
            await _append_event(conn, event, event_limit)

    async def load(self, run_id: UUID, token_digest: bytes) -> RunSnapshot | None:
        row = await self._load(run_id, token_digest)
        return RunSnapshot.model_validate({**row["snapshot"], "events": row["events"]}) if row else None

    async def load_authored_inputs(self, run_id: UUID, token_digest: bytes) -> CatalogQuery | None:
        async with self._connection() as conn:
            cursor = await conn.execute("""
                SELECT authored_inputs FROM agentmesh_runs
                WHERE run_id = %s AND token_digest = %s AND expires_at > now() AND authored_inputs IS NOT NULL
                """, (run_id, token_digest))
            row = await cursor.fetchone()
        return CatalogQuery.model_validate(row["authored_inputs"]) if row else None

    async def _load(self, run_id: UUID, token_digest: bytes | None) -> dict | None:
        async with self._connection() as conn:
            cursor = await conn.execute(
                """
                SELECT runs.snapshot, runs.token_digest, a.expires_at AS approval_expires_at,
                       a.decision, a.decided_at, a.actor, a.candidate,
                       COALESCE((SELECT jsonb_agg(e.event ORDER BY e.sequence)
                           FROM agentmesh_run_events AS e WHERE e.run_id = runs.run_id), '[]'::jsonb) AS events
                FROM agentmesh_runs AS runs
                LEFT JOIN agentmesh_run_approvals AS a USING (run_id)
                WHERE runs.run_id = %s AND runs.expires_at > now()
                    AND CASE WHEN %s::bytea IS NULL THEN runs.snapshot->>'approval_required' = 'true'
                             ELSE runs.token_digest = %s END
                """,
                (run_id, token_digest, token_digest),
            )
            return await cursor.fetchone()

    async def operator_runs(self) -> list[OperatorRunSummary]:
        async with self._connection() as conn:
            cursor = await conn.execute(
                """
                SELECT run_id, snapshot->>'status' AS status, created_at
                FROM agentmesh_runs
                WHERE snapshot->>'approval_required' = 'true' AND expires_at > now()
                ORDER BY created_at DESC, run_id DESC LIMIT 30
                """
            )
            return [OperatorRunSummary.model_validate(row) for row in await cursor.fetchall()]

    async def operator_run(self, run_id: UUID) -> tuple[OperatorRunDetail, bytes] | None:
        row = await self._load(run_id, None)
        if row is None:
            return None
        snapshot = RunSnapshot.model_validate({**row["snapshot"], "events": row["events"]})
        audit = ApprovalAudit(
            expires_at=row["approval_expires_at"], decision=row["decision"],
            decided_at=row["decided_at"], actor=row["actor"],
        ) if row["approval_expires_at"] is not None else None
        candidate = DecisionBrief.model_validate(row["candidate"]) if snapshot.status == "awaiting_approval" else None
        return OperatorRunDetail(run=snapshot, approval=audit, candidate=candidate), row["token_digest"]

    async def resolve_approval(
        self, run_id: UUID, choice: ApprovalChoice | None, execution_id: UUID | None,
        retention_seconds: float, event_limit: int,
    ) -> ApprovalDecision | None:
        async with self._connection() as conn, conn.transaction():
            cursor = await conn.execute(
                """
                SELECT r.snapshot, a.expires_at,
                       (SELECT max(sequence) FROM agentmesh_run_events WHERE run_id = r.run_id) AS sequence
                FROM agentmesh_runs AS r JOIN agentmesh_run_approvals AS a USING (run_id)
                WHERE run_id = %s AND r.expires_at > now() AND a.decision IS NULL
                    AND r.snapshot->>'status' = 'awaiting_approval'
                    AND (%s OR a.expires_at <= clock_timestamp())
                FOR UPDATE OF r, a
                """,
                (run_id, choice is not None),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            clock = await conn.execute("SELECT clock_timestamp() AS at")
            resolved_at: datetime = (await clock.fetchone())["at"]
            decision: ApprovalDecision
            if row["expires_at"] <= resolved_at:
                decision = "expired"
            elif choice is None:
                return None
            else:
                decision = "approved" if choice == "approve" else "rejected"
            approved = decision == "approved"
            error = None if approved else RunFailure(
                code=f"approval_{decision}", message="The approval expired." if decision == "expired" else "The operator rejected the brief.",
            )
            snapshot = RunSnapshot.model_validate({**row["snapshot"], "events": ()}).model_copy(update={
                "status": "running" if approved else "failed", "approval_decision": decision, "error": error,
            })
            await conn.execute(
                """
                UPDATE agentmesh_run_approvals SET decision = %s, decided_at = %s, actor = %s
                WHERE run_id = %s
                """,
                (decision, resolved_at, "system" if decision == "expired" else "operator", run_id),
            )
            await conn.execute(
                """
                UPDATE agentmesh_runs SET snapshot = %s, expires_at = now() + %s, finished = %s,
                    execution_id = %s, claim_until = %s
                WHERE run_id = %s
                """,
                (Jsonb(snapshot.model_dump(mode="json", exclude={"events"})), timedelta(seconds=retention_seconds),
                 not approved, execution_id if approved else None, resolved_at + CLAIM_DURATION if approved else None, run_id),
            )
            await _append_event(conn, RunEvent(
                run_id=run_id, sequence=row["sequence"] + 1, timestamp=resolved_at, type=f"approval_{decision}",
                error_code=error.code if error else None,
            ), event_limit)
            return decision

    async def claim(self, run_id: UUID, token_digest: bytes, execution_id: UUID) -> bool:
        async with self._connection() as conn:
            cursor = await conn.execute(
                """
                UPDATE agentmesh_runs
                SET execution_id = %s, claim_until = now() + %s, resume_count = resume_count + 1
                WHERE run_id = %s AND token_digest = %s AND expires_at > now() AND NOT finished
                  AND snapshot->>'status' IN ('queued', 'running')
                  AND (claim_until IS NULL OR claim_until <= now()) AND resume_count < %s
                """,
                (execution_id, CLAIM_DURATION, run_id, token_digest, MAX_RESUMES),
            )
            return cursor.rowcount == 1

    async def release(self, run_id: UUID, execution_id: UUID) -> None:
        async with self._connection() as conn:
            await conn.execute(
                """
                UPDATE agentmesh_runs SET claim_until = NULL
                WHERE run_id = %s AND execution_id = %s AND claim_until IS NOT NULL
                """,
                (run_id, execution_id),
            )

    async def prune(self, keep: int) -> bool:
        async with self._connection() as conn, conn.transaction():
            expired = await conn.execute(
                """
                DELETE FROM agentmesh_runs
                WHERE expires_at <= now() AND (claim_until IS NULL OR claim_until <= now())
                RETURNING run_id
                """
            )
            removed = await expired.fetchall()
            evicted = await conn.execute(
                """
                DELETE FROM agentmesh_runs WHERE run_id IN (
                    SELECT run_id FROM agentmesh_runs WHERE finished
                    ORDER BY created_at DESC, run_id DESC
                    OFFSET GREATEST(%s - (SELECT count(*) FROM agentmesh_runs WHERE NOT finished), 0)
                )
                RETURNING run_id
                """,
                (keep,),
            )
            removed.extend(await evicted.fetchall())
            if removed:
                saver = AsyncPostgresSaver(conn)
                for row in removed:
                    await saver.adelete_thread(str(row["run_id"]))
            cursor = await conn.execute("SELECT count(*) AS remaining FROM agentmesh_runs")
            count = await cursor.fetchone()
            return count["remaining"] <= keep


async def _configure_connection(conn: AsyncConnection) -> None:
    await conn.execute("SET search_path TO agentmesh, pg_catalog")


async def _migrate(pool: AsyncConnectionPool) -> None:
    scripts = files("agentmesh.runs").joinpath("migrations")
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('agentmesh-schema-migrations'))")
        await conn.execute("CREATE SCHEMA IF NOT EXISTS agentmesh")
        await conn.execute("REVOKE ALL ON SCHEMA agentmesh FROM PUBLIC")
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agentmesh_schema_migrations (
                version text PRIMARY KEY,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        cursor = await conn.execute("SELECT version FROM agentmesh_schema_migrations")
        applied = {row["version"] for row in await cursor.fetchall()}
        for script in sorted(scripts.iterdir(), key=lambda path: path.name):
            if script.name.endswith(".sql") and script.name not in applied:
                await conn.execute(script.read_text(encoding="utf-8"))
                await conn.execute(
                    "INSERT INTO agentmesh_schema_migrations (version) VALUES (%s)",
                    (script.name,),
                )


@asynccontextmanager
async def open_postgres_store(dsn: str) -> AsyncIterator[PostgresRunStore]:
    if sys.platform == "win32" and not isinstance(asyncio.get_running_loop(), asyncio.SelectorEventLoop):
        raise StorageUnavailable("On Windows, start Uvicorn with --loop asyncio:SelectorEventLoop.")
    try:
        pool = AsyncConnectionPool(
            dsn,
            configure=_configure_connection,
            min_size=1,
            max_size=3,
            timeout=POSTGRES_CONNECTION_TIMEOUT,
            kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
            name="agentmesh-postgres",
            open=False,
        )
    except (Error, ValueError):
        raise StorageUnavailable("The PostgreSQL connection settings are invalid.") from None

    try:
        try:
            await pool.open(wait=True, timeout=POSTGRES_CONNECTION_TIMEOUT)
            await _migrate(pool)
            serializer = JsonPlusSerializer(allowed_msgpack_modules=[
                ("agentmesh.orchestration.models", "PlannedTask"),
                ("agentmesh.orchestration.models", "TaskResult"),
                ("agentmesh.orchestration.models", "RunError"),
            ])
            saver = AsyncPostgresSaver(pool, serde=serializer)
            await saver.setup()
        except (Error, PoolTimeout):
            raise StorageUnavailable("PostgreSQL startup checks or migrations failed.") from None
        yield PostgresRunStore(pool, compile_workflow_graph(saver))
    finally:
        await pool.close()
