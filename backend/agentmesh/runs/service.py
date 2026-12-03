import asyncio
import logging
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from secrets import compare_digest, token_urlsafe
from time import monotonic
from uuid import UUID, uuid4

from agentmesh.authoring.engine import AuthoredExecution, GraphValidationError, compile_plan, execute_authored
from agentmesh.authoring.service import WorkflowAuthoring
from agentmesh.orchestration.events import ExecutionProgress
from agentmesh.registry.loader import DefinitionRegistry
from agentmesh.tools.catalog import CatalogQuery, CatalogResult, local_catalog_tools
from agentmesh.tools.registry import ToolRegistry
from agentmesh.workflows.decision_brief import (
    WORKFLOW_ID,
    WORKFLOW_VERSION,
    DecisionBrief,
    run_decision_brief,
)
from agentmesh.workflows.fixtures import SAMPLE_REQUEST, FixtureModel

from .models import (
    ApprovalChoice,
    ApprovalDecision,
    CitedSource,
    EventType,
    OperatorRunDetail,
    OperatorRunSummary,
    RunCreated,
    RunEvent,
    RunFailure,
    RunInput,
    RunResumed,
    RunSnapshot,
    RunStatus,
    WorkflowSample,
)
from .persistence import RunPersistence, StorageUnavailable

SAMPLE_ID = "cache-strategies"
RATE_WINDOW_SECONDS = 60
MAX_RETAINED_EVENTS = 32
RUN_TIMEOUT_SECONDS = 15
logger = logging.getLogger("uvicorn.error.agentmesh")


class RunCapacityError(RuntimeError):
    """The process has reached a demo capacity limit."""


class RunResumeConflict(RuntimeError):
    """The run is active, finished, or has exhausted its resume limit."""


class ApprovalConflict(RuntimeError):
    """This run has no pending decision, or its decision window has closed."""


def _log_event(event: RunEvent) -> None:
    logger.info("agentmesh.run_event %s", event.model_dump_json(exclude_none=True))


@dataclass
class RunRecord:
    run_id: UUID
    token_digest: bytes = field(repr=False)
    sample: WorkflowSample | None
    authored: AuthoredExecution | None = field(default=None, repr=False)
    approval_required: bool = False
    approval_decision: ApprovalDecision | None = None
    execution_id: UUID = field(default_factory=uuid4)
    status: RunStatus = "queued"
    error: RunFailure | None = None
    finished_at: float | None = None
    brief: DecisionBrief | None = None
    catalog: CatalogResult | None = None
    sources: tuple[CitedSource, ...] = ()
    _events: deque[RunEvent] = field(default_factory=lambda: deque(maxlen=MAX_RETAINED_EVENTS))
    _changed: asyncio.Event = field(default_factory=asyncio.Event)
    _sequence: int = 0
    _publish_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _replayed: set[tuple[EventType, str | None, str | None]] = field(default_factory=set)

    def restore(self, snapshot: RunSnapshot) -> None:
        self.apply(snapshot)
        self._events.extend(snapshot.events)
        self._sequence = self._events[-1].sequence
        self._replayed = {(event.type, event.task_id, event.tool_id) for event in snapshot.events}

    def next_event(self, event_type: EventType, **metadata: object) -> RunEvent:
        return RunEvent(
            run_id=self.run_id,
            sequence=self._sequence + 1,
            timestamp=datetime.now(UTC),
            type=event_type,
            **metadata,
        )

    def publish(self, event: RunEvent) -> None:
        self._sequence = event.sequence
        self._events.append(event)
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    def apply(self, snapshot: RunSnapshot) -> None:
        self.status = snapshot.status
        self.approval_required = snapshot.approval_required
        self.approval_decision = snapshot.approval_decision
        self.error = snapshot.error
        self.brief = snapshot.brief
        self.catalog = snapshot.catalog
        self.sources = snapshot.sources
        if snapshot.status in {"failed", "succeeded"}:
            self.finished_at = monotonic()

    def snapshot(self) -> RunSnapshot:
        if self.authored is not None:
            workflow_id, version = self.authored.version.graph.workflow_id, self.authored.version.version
        else:
            assert self.sample is not None
            workflow_id, version = self.sample.id, self.sample.version
        return RunSnapshot(
            run_id=self.run_id,
            workflow_id=workflow_id,
            workflow_version=version,
            status=self.status,
            events=tuple(self._events),
            brief=self.brief,
            sources=self.sources,
            error=self.error,
            approval_required=self.approval_required,
            approval_decision=self.approval_decision,
            catalog=self.catalog,
        )

    async def stream(self, after: int) -> AsyncIterator[RunEvent]:
        while True:
            # Capture the notification with the batch so progress during delivery wakes us up.
            changed = self._changed
            batch = tuple(event for event in self._events if event.sequence > after)
            finished = self.finished_at is not None or self.status == "awaiting_approval"
            for event in batch:
                after = event.sequence
                yield event
            if finished:
                return
            await changed.wait()


@dataclass(frozen=True)
class StoredRun:
    saved: RunSnapshot

    def snapshot(self) -> RunSnapshot:
        return self.saved

    async def stream(self, after: int) -> AsyncIterator[RunEvent]:
        for event in self.saved.events:
            if event.sequence > after:
                yield event


type RunView = RunRecord | StoredRun


class RunService:
    def __init__(
        self,
        registry: DefinitionRegistry,
        *,
        max_active: int = 3,
        max_records: int = 64,
        launch_limit: int = 12,
        retention_seconds: float = 900,
        fixture_delay: float = 0.45,
        store: RunPersistence | None = None,
        tools: ToolRegistry | None = None,
    ) -> None:
        self._registry = registry
        self._max_active = max_active
        self._max_records = max_records
        self._launch_limit = launch_limit
        self._retention = retention_seconds
        self._fixture_delay = fixture_delay
        self._store = store
        self._tools = tools if tools is not None else local_catalog_tools()
        self.authoring = WorkflowAuthoring(registry, self._tools, store.workflows) if store is not None else None
        self._launch_lock = asyncio.Lock()
        self._records: dict[UUID, RunRecord] = {}
        self._launches: deque[float] = deque()
        self._tasks: set[asyncio.Task[None]] = set()

    def workflows(self) -> list[WorkflowSample]:
        definition = self._registry.workflows.get((WORKFLOW_ID, WORKFLOW_VERSION))
        if definition is None:
            return []
        return [WorkflowSample(
            id=definition.id,
            version=definition.version,
            title="Technical decision brief",
            description=definition.description,
            sample_id=SAMPLE_ID,
            sample_request=SAMPLE_REQUEST,
        )]

    async def launch(self, data: RunInput, *, approval_required: bool = False) -> RunCreated | None:
        sample = next(iter(self.workflows()), None)
        if sample is None or (data.workflow_id, data.workflow_version, data.sample_id) != (
            sample.id, sample.version, sample.sample_id
        ):
            return None
        return await self._launch(sample, approval_required=approval_required)

    async def launch_authored(self, workflow_id: str, version: int, inputs: CatalogQuery) -> RunCreated | None:
        if self.authoring is None:
            return None
        saved = await self.authoring.versions.get(workflow_id, version)
        if saved is None:
            return None
        compile_plan(saved.graph, self._registry, self._tools, version)
        return await self._launch(None, authored=AuthoredExecution(saved, inputs))

    async def _launch(
        self, sample: WorkflowSample | None, *, approval_required: bool = False, authored: AuthoredExecution | None = None,
    ) -> RunCreated:
        async with self._launch_lock:
            now = self._require_capacity()
            if self._store is not None and not await self._store.prune(self._max_records - 1):
                raise RunCapacityError
            self._make_room()
            token = token_urlsafe(24)
            record = RunRecord(
                uuid4(), sha256(token.encode()).digest(), sample, authored=authored, approval_required=approval_required,
            )
            await self._publish(record, "run_queued")
            self._schedule(record, now)
            return RunCreated(run_id=record.run_id, access_token=token)

    async def launch_operator_run(self) -> RunResumed | None:
        sample = next(iter(self.workflows()), None)
        if self._store is None or sample is None:
            return None
        created = await self.launch(RunInput(
            workflow_id=sample.id, workflow_version=sample.version, sample_id=sample.sample_id,
        ), approval_required=True)
        return RunResumed(run_id=created.run_id) if created else None

    async def operator_runs(self) -> list[OperatorRunSummary]:
        return await self._store.operator_runs() if self._store is not None else []

    async def operator_run(self, run_id: UUID) -> OperatorRunDetail | None:
        store = self._store
        if store is None:
            return None
        saved = await store.operator_run(run_id)
        if saved is None:
            return None
        detail, _ = saved
        if detail.run.status != "awaiting_approval":
            return detail
        if await store.resolve_approval(run_id, None, None, self._retention, MAX_RETAINED_EVENTS) is None:
            return detail
        latest = await store.operator_run(run_id)
        if latest is not None:
            _log_event(latest[0].run.events[-1])
            return latest[0]
        return None

    async def decide(self, run_id: UUID, choice: ApprovalChoice) -> OperatorRunDetail | None:
        store = self._store
        sample = next(iter(self.workflows()), None)
        if store is None or sample is None:
            return None

        async with self._launch_lock:
            saved = await store.operator_run(run_id)
            if saved is None:
                return None
            detail, digest = saved
            if detail.run.status != "awaiting_approval":
                raise ApprovalConflict("This run has no pending approval.")
            if choice == "approve":
                now = self._require_capacity()
                if run_id not in self._records:
                    self._make_room()
            record = RunRecord(run_id, digest, sample)
            decision = await store.resolve_approval(
                run_id, choice, record.execution_id, self._retention, MAX_RETAINED_EVENTS,
            )
            if decision is None:
                raise ApprovalConflict("The approval was already resolved.")
            try:
                latest = await store.operator_run(run_id)
                if latest is None:
                    return None
                _log_event(latest[0].run.events[-1])
                if decision == "expired":
                    raise ApprovalConflict("The approval expired.")
                if decision == "approved":
                    record.restore(latest[0].run)
                    self._schedule(record, now, resume=True)
                return latest[0]
            finally:
                if decision == "approved" and self._records.get(run_id) is not record:
                    await store.release(run_id, record.execution_id)

    async def resume(self, run_id: UUID, token: str) -> RunResumed | None:
        return await self._resume(run_id, sha256(token.encode()).digest())

    async def resume_operator(self, run_id: UUID) -> RunResumed | None:
        saved = await self._store.operator_run(run_id) if self._store is not None else None
        return await self._resume(run_id, saved[1]) if saved else None

    async def _resume(self, run_id: UUID, digest: bytes) -> RunResumed | None:
        store = self._store
        sample = next(iter(self.workflows()), None)
        if store is None:
            return None

        async with self._launch_lock:
            saved = await store.load(run_id, digest)
            if saved is None:
                return None
            if saved.status not in {"queued", "running"}:
                raise RunResumeConflict
            authored = None
            if sample is None or (saved.workflow_id, saved.workflow_version) != (sample.id, sample.version):
                version = await store.workflows.get(saved.workflow_id, saved.workflow_version)
                inputs = await store.load_authored_inputs(run_id, digest)
                if version is None or inputs is None:
                    return None
                authored = AuthoredExecution(version, inputs)
                sample = None
            now = self._require_capacity()
            if run_id not in self._records:
                self._make_room()
            record = RunRecord(run_id, digest, sample, authored=authored)
            if not await store.claim(run_id, digest, record.execution_id):
                raise RunResumeConflict
            try:
                latest = await store.load(run_id, digest)
                if latest is None:
                    return None
                record.restore(latest)
                self._schedule(record, now, resume=True)
            finally:
                if self._records.get(run_id) is not record:
                    await store.release(run_id, record.execution_id)
        return RunResumed(run_id=run_id)

    def _require_capacity(self) -> float:
        now = monotonic()
        self._remove_expired(now)
        while self._launches and now - self._launches[0] >= RATE_WINDOW_SECONDS:
            self._launches.popleft()
        if len(self._tasks) >= self._max_active or len(self._launches) >= self._launch_limit:
            raise RunCapacityError
        return now

    def _make_room(self) -> None:
        if len(self._records) < self._max_records:
            return
        oldest = next((
            key for key, record in self._records.items()
            if record.finished_at is not None or record.status == "awaiting_approval"
        ), None)
        if oldest is None:
            raise RunCapacityError
        del self._records[oldest]

    def _schedule(self, record: RunRecord, now: float, *, resume: bool = False) -> None:
        self._records[record.run_id] = record
        self._launches.append(now)
        task = asyncio.create_task(self._execute(record, resume=resume))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def get(self, run_id: UUID, token: str) -> RunView | None:
        self._remove_expired(monotonic())
        digest = sha256(token.encode()).digest()
        record = self._records.get(run_id)
        if record is not None and record.status != "awaiting_approval":
            return record if compare_digest(record.token_digest, digest) else None
        if self._store is not None:
            snapshot = await self._store.load(run_id, digest)
            if snapshot is not None:
                return StoredRun(snapshot)
        return None

    async def close(self) -> None:
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _remove_expired(self, now: float) -> None:
        expired = [
            run_id for run_id, record in self._records.items()
            if record.finished_at is not None and now - record.finished_at >= self._retention
        ]
        for run_id in expired:
            del self._records[run_id]

    async def _publish(
        self, record: RunRecord, event_type: EventType, *,
        snapshot: RunSnapshot | None = None, candidate: DecisionBrief | None = None, **metadata: object
    ) -> None:
        async with record._publish_lock:
            event = record.next_event(event_type, **metadata)
            if (
                event.type not in {"model_usage", "model_fallback"}
                and (event.type, event.task_id, event.tool_id) in record._replayed
            ):
                return
            if self._store is not None:
                await self._store.save(
                    snapshot if snapshot is not None else record.snapshot(),
                    event,
                    record.token_digest,
                    record.execution_id,
                    self._retention,
                    MAX_RETAINED_EVENTS,
                    candidate,
                    record.authored.inputs if event_type == "run_queued" and record.authored is not None else None,
                )
            if snapshot is not None:
                record.apply(snapshot)
            record.publish(event)
            _log_event(event)

    async def _execute(self, record: RunRecord, *, resume: bool) -> None:
        try:
            if record.status == "queued":
                await self._publish(
                    record, "run_started", snapshot=record.snapshot().model_copy(update={"status": "running"})
                )
            await self._run(record, resume=resume)
        except StorageUnavailable:
            failure = RunFailure(code="storage_unavailable", message="Run storage is unavailable.")
            record.apply(record.snapshot().model_copy(update={"status": "failed", "error": failure}))
            event = record.next_event("run_failed", error_code=failure.code)
            record.publish(event)
            _log_event(event)
        finally:
            unsaved = (record.finished_at is None and record.status != "awaiting_approval") or (
                record.error is not None and record.error.code == "storage_unavailable"
            )
            if self._store is not None and unsaved:
                try:
                    await self._store.release(record.run_id, record.execution_id)
                except StorageUnavailable:
                    # A disconnected process leaves a time-limited claim.
                    pass

    async def _run(self, record: RunRecord, *, resume: bool) -> None:
        async def publish(progress: ExecutionProgress) -> None:
            metadata = asdict(progress)
            metadata.pop("type")
            await self._publish(record, progress.type, **metadata)

        error: RunFailure | None = None
        brief: DecisionBrief | None = None
        catalog: CatalogResult | None = None
        sources: tuple[CitedSource, ...] = ()
        try:
            async with asyncio.timeout(RUN_TIMEOUT_SECONDS):
                if record.authored is not None:
                    assert self._store is not None
                    run, catalog = await execute_authored(
                        record.authored, self._registry, self._tools, observe=publish, graph=self._store.graph,
                        thread_id=str(record.run_id), resume=resume,
                    )
                    result = None
                else:
                    assert record.sample is not None
                    result = await run_decision_brief(
                        self._registry, request=record.sample.sample_request, model=FixtureModel(delay_seconds=self._fixture_delay),
                        tools=self._tools, observe=publish, graph=self._store.graph if self._store is not None else None,
                        thread_id=str(record.run_id), resume=resume,
                        require_approval=record.approval_required, approved=record.approval_decision == "approved",
                    )
                    run = result.run
        except StorageUnavailable:
            raise
        except GraphValidationError:
            error = RunFailure(code="invalid_workflow", message="The saved workflow is incompatible with the current registry.")
        except TimeoutError:
            error = RunFailure(code="run_timeout", message="The sample exceeded its time limit.")
        except Exception:
            error = RunFailure(code="run_failed", message="The sample could not complete.")
        else:
            if run.error is not None:
                error = RunFailure(code=run.error.code, message=run.error.message)
            elif catalog is not None:
                sources = tuple(CitedSource(source_id=entry.source_id, title=entry.title) for entry in catalog.excerpts)
            elif result is not None and run.awaiting_approval and result.brief is not None:
                snapshot = record.snapshot().model_copy(update={"status": "awaiting_approval"})
                await self._publish(record, "approval_requested", snapshot=snapshot, candidate=result.brief)
                return
            elif result is not None and result.brief is not None:
                brief = result.brief
                sources = tuple(
                    CitedSource(source_id=source.source_id, title=source.title)
                    for source in result.evidence if source.source_id in brief.cited_source_ids
                )
            else:
                error = RunFailure(code="run_failed", message="The sample returned no brief.")

        status: RunStatus = "failed" if error is not None else "succeeded"
        snapshot = record.snapshot().model_copy(update={
            "status": status, "brief": brief, "catalog": catalog, "sources": sources, "error": error
        })
        if error is not None:
            await self._publish(record, "run_failed", snapshot=snapshot, error_code=error.code)
            return
        await self._publish(record, "run_succeeded", snapshot=snapshot)
