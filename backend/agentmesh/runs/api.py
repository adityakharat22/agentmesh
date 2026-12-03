from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import ValidationError

from .models import RunCreated, RunInput, RunResumed, RunSnapshot, WorkflowSample
from .persistence import StorageUnavailable
from .service import RATE_WINDOW_SECONDS, RunCapacityError, RunResumeConflict, RunService, RunView

router = APIRouter(prefix="/api/v1")
bearer = HTTPBearer(auto_error=False)
MAX_INPUT_BYTES = 1024


async def get_service(request: Request) -> RunService:
    return request.app.state.runs


async def authorized_run(
    run_id: UUID,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    service: Annotated[RunService, Depends(get_service)],
) -> RunView:
    try:
        record = await service.get(run_id, credentials.credentials) if credentials is not None else None
    except StorageUnavailable:
        raise HTTPException(status_code=503, detail="Run storage is unavailable.") from None
    if record is None:
        raise HTTPException(status_code=404, detail="Run unavailable or expired.")
    return record


@router.get("/workflows")
async def workflows(service: Annotated[RunService, Depends(get_service)]) -> list[WorkflowSample]:
    return service.workflows()


async def read_json_body(request: Request, *, max_bytes: int = MAX_INPUT_BYTES) -> bytearray:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(status_code=415, detail="Expected an application/json body.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > max_bytes:
            raise HTTPException(status_code=413, detail="Run request is too large.")
        body.extend(chunk)
    return body


@router.post("/runs", status_code=202, openapi_extra={
    "requestBody": {
        "required": True,
        "content": {"application/json": {"schema": RunInput.model_json_schema()}},
    },
})
async def launch_run(
    request: Request, response: Response, service: Annotated[RunService, Depends(get_service)]
) -> RunCreated:
    body = await read_json_body(request)
    try:
        data = RunInput.model_validate_json(body)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Expected a workflow ID, version and sample ID.") from None

    try:
        created = await service.launch(data)
    except StorageUnavailable:
        raise HTTPException(status_code=503, detail="Run storage is unavailable.") from None
    except RunCapacityError:
        raise HTTPException(
            status_code=429,
            detail="The demo is busy. Try again shortly.",
            headers={"Retry-After": str(RATE_WINDOW_SECONDS)},
        ) from None
    if created is None:
        raise HTTPException(status_code=404, detail="This workflow sample is unavailable.")
    response.headers["Cache-Control"] = "no-store"
    return created


@router.get("/runs/{run_id}")
async def snapshot(
    response: Response, run: Annotated[RunView, Depends(authorized_run)]
) -> RunSnapshot:
    response.headers["Cache-Control"] = "no-store"
    return run.snapshot()


@router.post("/runs/{run_id}/resume", status_code=202)
async def resume_run(
    run_id: UUID,
    response: Response,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    service: Annotated[RunService, Depends(get_service)],
) -> RunResumed:
    try:
        resumed = await service.resume(run_id, credentials.credentials) if credentials is not None else None
    except StorageUnavailable:
        raise HTTPException(status_code=503, detail="Run storage is unavailable.") from None
    except RunResumeConflict:
        raise HTTPException(status_code=409, detail="This run cannot be resumed now.") from None
    except RunCapacityError:
        raise HTTPException(
            status_code=429,
            detail="The demo is busy. Try again shortly.",
            headers={"Retry-After": str(RATE_WINDOW_SECONDS)},
        ) from None
    if resumed is None:
        raise HTTPException(status_code=404, detail="Run unavailable or expired.")
    response.headers["Cache-Control"] = "no-store"
    return resumed


@router.get("/runs/{run_id}/events", response_class=EventSourceResponse)
async def stream_events(
    run: Annotated[RunView, Depends(authorized_run)],
    last_event_id: Annotated[int, Header(ge=0)] = 0,
) -> AsyncIterator[ServerSentEvent]:
    async for event in run.stream(last_event_id):
        yield ServerSentEvent(data=event.model_dump(mode="json"), id=str(event.sequence))
