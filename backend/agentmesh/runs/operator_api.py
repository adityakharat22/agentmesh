from collections.abc import AsyncIterator
from hashlib import sha256
from secrets import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError

from .api import bearer, read_json_body
from .models import ApprovalInput, OperatorRunDetail, OperatorRunSummary, RunResumed
from .persistence import StorageUnavailable
from .service import RATE_WINDOW_SECONDS, ApprovalConflict, RunCapacityError, RunResumeConflict, RunService

router = APIRouter(prefix="/api/v1/operator")


async def operator_service(
    request: Request,
    response: Response,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> AsyncIterator[RunService]:
    expected = request.app.state.operator_token_digest
    if expected is None:
        raise HTTPException(status_code=404, detail="Operator access is disabled.")
    if credentials is None or not compare_digest(expected, sha256(credentials.credentials.encode()).digest()):
        raise HTTPException(status_code=401, detail="Operator authentication failed.", headers={"WWW-Authenticate": "Bearer"})
    response.headers["Cache-Control"] = "no-store"
    try:
        yield request.app.state.runs
    except StorageUnavailable:
        raise HTTPException(status_code=503, detail="Run storage is unavailable.") from None
    except ApprovalConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except RunResumeConflict:
        raise HTTPException(status_code=409, detail="This execution is active or cannot be resumed.") from None
    except RunCapacityError:
        raise HTTPException(
            status_code=429, detail="The demo is busy. Try again shortly.",
            headers={"Retry-After": str(RATE_WINDOW_SECONDS)},
        ) from None


OperatorService = Annotated[RunService, Depends(operator_service, scope="function")]


@router.get("/runs")
async def list_runs(service: OperatorService) -> list[OperatorRunSummary]:
    return await service.operator_runs()


@router.post("/runs", status_code=202)
async def start_run(service: OperatorService) -> RunResumed:
    run = await service.launch_operator_run()
    if run is None:
        raise HTTPException(status_code=404, detail="The approval workflow is unavailable.")
    return run


@router.get("/runs/{run_id}")
async def read_run(run_id: UUID, service: OperatorService) -> OperatorRunDetail:
    run = await service.operator_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run unavailable or expired.")
    return run


@router.post("/runs/{run_id}/decision")
async def decide_run(run_id: UUID, request: Request, service: OperatorService) -> OperatorRunDetail:
    body = await read_json_body(request)
    try:
        data = ApprovalInput.model_validate_json(body)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Expected an approve or reject decision.") from None
    run = await service.decide(run_id, data.decision)
    if run is None:
        raise HTTPException(status_code=404, detail="Run unavailable or expired.")
    return run


@router.post("/runs/{run_id}/resume", status_code=202)
async def resume_run(run_id: UUID, service: OperatorService) -> RunResumed:
    run = await service.resume_operator(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run unavailable or expired.")
    return run
