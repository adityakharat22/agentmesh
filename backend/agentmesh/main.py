import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal, TypedDict

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .registry.loader import load_registry
from .runs.api import router as runs_router
from .runs.service import RunService


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.registry = load_registry()
    app.state.runs = RunService(app.state.registry)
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


class HealthResponse(TypedDict):
    status: Literal["ok"]


@app.get("/health")
async def health() -> HealthResponse:
    """Report API liveness without consulting external services."""
    return {"status": "ok"}
