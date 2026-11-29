FROM python:3.12-slim AS build

RUN python -m venv /opt/agentmesh
WORKDIR /build
COPY pyproject.toml README.md ./
COPY backend/agentmesh ./backend/agentmesh
RUN /opt/agentmesh/bin/python -m pip install --no-cache-dir .

FROM python:3.12-slim

ENV PATH="/opt/agentmesh/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LANGSMITH_TRACING=false \
    LANGCHAIN_TRACING_V2=false

COPY --from=build /opt/agentmesh /opt/agentmesh
RUN groupadd --system agentmesh \
    && useradd --system --gid agentmesh --no-create-home --shell /usr/sbin/nologin agentmesh
USER agentmesh
EXPOSE 8000

CMD ["sh", "-c", "exec python -m uvicorn agentmesh.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --workers 1"]
