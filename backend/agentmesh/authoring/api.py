from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request
from pydantic import BaseModel, ValidationError

from agentmesh.runs.api import read_json_body
from agentmesh.runs.models import RunCreated
from agentmesh.runs.operator_api import OperatorService
from agentmesh.runs.service import RunService

from .engine import GraphValidationError
from .models import AuthoringID, AuthoredLaunch, SaveWorkflow, WorkflowDraft, WorkflowTemplate, WorkflowValidation, WorkflowVersion
from .service import WorkflowAuthoring
from .storage import WorkflowCapacityError

router = APIRouter(prefix="/api/v1/operator/builder")
VersionNumber = Annotated[int, Path(ge=1, le=2_147_483_647)]
MAX_DRAFT_BYTES = 16_384


def authoring(service: RunService) -> WorkflowAuthoring:
    if service.authoring is None:
        raise HTTPException(status_code=404, detail="The workflow builder is disabled.")
    return service.authoring


async def parse[Payload: BaseModel](request: Request, schema: type[Payload]) -> Payload:
    body = await read_json_body(request, max_bytes=MAX_DRAFT_BYTES)
    try:
        return schema.model_validate_json(body)
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_context=False, include_input=False)[0]
        where = ".".join(str(part) for part in first["loc"])[:120] or "request"
        raise HTTPException(status_code=422, detail=f"Invalid {where}. {first['msg']}.") from None


@router.get("/templates")
async def templates(service: OperatorService) -> list[WorkflowTemplate]:
    return await authoring(service).templates()


@router.post("/validate")
async def validate(request: Request, service: OperatorService) -> WorkflowValidation:
    draft = await parse(request, WorkflowDraft)
    return authoring(service).validate(draft)


@router.get("/workflows")
async def versions(service: OperatorService) -> list[WorkflowVersion]:
    return await authoring(service).versions.list_versions()


@router.post("/workflows", status_code=201)
async def save(request: Request, service: OperatorService) -> WorkflowVersion:
    data = await parse(request, SaveWorkflow)
    try:
        return await authoring(service).save(data)
    except GraphValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except WorkflowCapacityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.get("/workflows/{workflow_id}/{version}")
async def version_detail(workflow_id: AuthoringID, version: VersionNumber, service: OperatorService) -> WorkflowVersion:
    saved = await authoring(service).versions.get(workflow_id, version)
    if saved is None:
        raise HTTPException(status_code=404, detail="Workflow version unavailable.")
    return saved


@router.post("/workflows/{workflow_id}/{version}/runs", status_code=202)
async def launch(workflow_id: AuthoringID, version: VersionNumber, request: Request, service: OperatorService) -> RunCreated:
    data = await parse(request, AuthoredLaunch)
    try:
        created = await service.launch_authored(workflow_id, version, data.inputs)
    except GraphValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if created is None:
        raise HTTPException(status_code=404, detail="Workflow version unavailable.")
    return created
