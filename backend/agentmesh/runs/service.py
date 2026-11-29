import asyncio
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from secrets import compare_digest, token_urlsafe
from time import monotonic
from uuid import UUID, uuid4

from agentmesh.orchestration.events import ExecutionProgress
from agentmesh.registry.loader import DefinitionRegistry
from agentmesh.workflows.decision_brief import (
    WORKFLOW_ID,
    WORKFLOW_VERSION,
    DecisionBrief,
    run_decision_brief,
)
from agentmesh.workflows.fixtures import SAMPLE_REQUEST, FixtureModel

from .models import (
    CitedSource,
    EventType,
    RunCreated,
    RunEvent,
    RunFailure,
    RunInput,
    RunSnapshot,
    RunStatus,
    WorkflowSample,
)

SAMPLE_ID = "cache-strategies"
RATE_WINDOW_SECONDS = 60
MAX_RETAINED_EVENTS = 32
RUN_TIMEOUT_SECONDS = 15


class RunCapacityError(RuntimeError):
    """The process has reached a demo capacity limit."""


@dataclass
class RunRecord:
    run_id: UUID
    access_token: str = field(repr=False)
    sample: WorkflowSample
    status: RunStatus = "queued"
    error: RunFailure | None = None
    finished_at: float | None = None
    brief: DecisionBrief | None = None
    sources: tuple[CitedSource, ...] = ()
    _events: deque[RunEvent] = field(default_factory=lambda: deque(maxlen=MAX_RETAINED_EVENTS))
    _changed: asyncio.Event = field(default_factory=asyncio.Event)
    _sequence: int = 0

    def emit(self, type: EventType, **metadata: object) -> None:
        self._sequence += 1
        self._events.append(RunEvent(
            run_id=self.run_id,
            sequence=self._sequence,
            timestamp=datetime.now(UTC),
            type=type,
            **metadata,
        ))
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    def snapshot(self) -> RunSnapshot:
        return RunSnapshot(
            run_id=self.run_id,
            workflow_id=self.sample.id,
            workflow_version=self.sample.version,
            status=self.status,
            events=tuple(self._events),
            brief=self.brief,
            sources=self.sources,
            error=self.error,
        )

    async def stream(self, after: int) -> AsyncIterator[RunEvent]:
        while True:
            # Capture the notification with the batch so progress during delivery wakes us up.
            changed = self._changed
            batch = tuple(event for event in self._events if event.sequence > after)
            finished = self.finished_at is not None
            for event in batch:
                after = event.sequence
                yield event
            if finished:
                return
            await changed.wait()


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
    ) -> None:
        self._registry = registry
        self._max_active = max_active
        self._max_records = max_records
        self._launch_limit = launch_limit
        self._retention = retention_seconds
        self._fixture_delay = fixture_delay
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

    def launch(self, data: RunInput) -> RunCreated | None:
        sample = next(iter(self.workflows()), None)
        if sample is None or (data.workflow_id, data.workflow_version, data.sample_id) != (
            sample.id, sample.version, sample.sample_id
        ):
            return None

        now = monotonic()
        self._remove_expired(now)
        while self._launches and now - self._launches[0] >= RATE_WINDOW_SECONDS:
            self._launches.popleft()
        if len(self._tasks) >= self._max_active or len(self._launches) >= self._launch_limit:
            raise RunCapacityError

        if len(self._records) >= self._max_records:
            oldest = next((
                run_id for run_id, record in self._records.items() if record.finished_at is not None
            ), None)
            if oldest is None:
                raise RunCapacityError
            del self._records[oldest]

        record = RunRecord(uuid4(), token_urlsafe(24), sample)
        self._records[record.run_id] = record
        self._launches.append(now)
        record.emit("run_queued")
        task = asyncio.create_task(self._execute(record))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return RunCreated(run_id=record.run_id, access_token=record.access_token)

    def get(self, run_id: UUID, token: str) -> RunRecord | None:
        self._remove_expired(monotonic())
        record = self._records.get(run_id)
        if record is None or not compare_digest(record.access_token.encode(), token.encode()):
            return None
        return record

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

    async def _execute(self, record: RunRecord) -> None:
        def publish(progress: ExecutionProgress) -> None:
            metadata = asdict(progress)
            metadata.pop("type")
            record.emit(progress.type, **metadata)

        record.status = "running"
        record.emit("run_started")
        try:
            async with asyncio.timeout(RUN_TIMEOUT_SECONDS):
                result = await run_decision_brief(
                    self._registry,
                    request=record.sample.sample_request,
                    model=FixtureModel(delay_seconds=self._fixture_delay),
                    observe=publish,
                )
        except TimeoutError:
            record.error = RunFailure(code="run_timeout", message="The sample exceeded its time limit.")
        except Exception:
            record.error = RunFailure(code="run_failed", message="The sample could not complete.")
        else:
            if result.run.error is not None:
                record.error = RunFailure(code=result.run.error.code, message=result.run.error.message)
            elif result.brief is not None:
                record.brief = result.brief
                record.sources = tuple(
                    CitedSource(source_id=source.source_id, title=source.title)
                    for source in result.evidence if source.source_id in result.brief.cited_source_ids
                )
            else:
                record.error = RunFailure(code="run_failed", message="The sample returned no brief.")

        record.finished_at = monotonic()
        if record.error is not None:
            record.status = "failed"
            record.emit("run_failed", error_code=record.error.code)
        else:
            record.status = "succeeded"
            record.emit("run_succeeded")
