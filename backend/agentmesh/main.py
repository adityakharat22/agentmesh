import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from hashlib import sha256
from typing import Literal, TypedDict

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .authoring.api import router as builder_router
from .registry.loader import load_registry
from .runs.api import router as runs_router
from .runs.operator_api import router as operator_router
from .runs.service import RunService
from .tools.catalog import open_catalog_tools


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.registry = load_registry()
    async with AsyncExitStack() as stack:
        database_url = os.getenv("DATABASE_URL")
        operator_token = os.getenv("AGENTMESH_OPERATOR_TOKEN")
        if operator_token and (len(operator_token) < 32 or any(char.isspace() for char in operator_token)):
            raise RuntimeError("AGENTMESH_OPERATOR_TOKEN must have at least 32 characters without whitespace.")
        if operator_token and not database_url:
            raise RuntimeError("Operator access requires DATABASE_URL for durable approvals.")
        store = None
        if database_url:
            try:
                from .runs.postgres import open_postgres_store
            except ModuleNotFoundError:
                raise RuntimeError("Install AgentMesh with its postgres extra to use DATABASE_URL.") from None
            store = await stack.enter_async_context(open_postgres_store(database_url))

        transport = os.getenv("AGENTMESH_CATALOG_TRANSPORT", "local")
        tools = await stack.enter_async_context(open_catalog_tools(transport))
        app.state.runs = RunService(app.state.registry, store=store, tools=tools)
        app.state.operator_token_digest = sha256(operator_token.encode()).digest() if operator_token else None
        try:
            yield
        finally:
            await app.state.runs.close()


app = FastAPI(title="AgentMesh", lifespan=lifespan)
frontend_origin = os.getenv("AGENTMESH_FRONTEND_ORIGIN")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[frontend_origin] if frontend_origin else [
        "http://localhost:3000", "http://127.0.0.1:3000"
    ],
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "Last-Event-ID"],
)
app.include_router(runs_router)
app.include_router(operator_router)
app.include_router(builder_router)


class HealthResponse(TypedDict):
    status: Literal["ok"]


@app.get("/health")
async def health() -> HealthResponse:
    """Report API liveness without consulting external services."""
    return {"status": "ok"}
