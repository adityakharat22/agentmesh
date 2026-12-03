import argparse
import asyncio
import json
import platform
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

from agentmesh.models.groq import (
    GROQ_REASONING_EFFORT, GROQ_REQUEST_TIMEOUT_SECONDS, GROQ_TEMPERATURE, GroqConfigurationError, create_groq_model,
)
from agentmesh.models.token_budget import COMPLETION_TOKEN_LIMIT
from agentmesh.registry.loader import load_registry
from agentmesh.workflows.decision_brief import WORKFLOW_ID, WORKFLOW_VERSION

from .dataset import load_dataset
from .fixtures import EvaluationFixture
from .runner import CASE_TIMEOUT_SECONDS, benchmark, summarize


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare the AgentMesh decision brief with a single-agent baseline.")
    parser.add_argument("--case", help="Run just one case ID from the bundled dataset.")
    parser.add_argument("--repeat", type=int, default=1, help="Number of fixture repetitions from 1 to 20.")
    parser.add_argument("--live", action="store_true", help="Opt in to one paired Groq Free run for a supported case.")
    parser.add_argument("--output", type=Path, help="Write the UTF-8 JSON report to a file. Defaults to standard output.")
    args = parser.parse_args(argv)

    dataset, fingerprint = load_dataset()
    cases = tuple(case for case in dataset.cases if args.case is None or case.id == args.case)
    if not cases:
        parser.error("Unknown case ID. Available IDs are " + ", ".join(case.id for case in dataset.cases) + ".")
    if not 1 <= args.repeat <= 20:
        parser.error("--repeat must be between 1 and 20.")

    registry = load_registry()
    workflow = registry.workflows[(WORKFLOW_ID, WORKFLOW_VERSION)]
    settings: dict[str, object] = {"seed": None}
    if args.live:
        if args.case is None or args.repeat != 1 or not cases[0].live:
            parser.error("--live requires one live-enabled --case and --repeat 1.")
        try:
            model = create_groq_model(allow_fallback=False)
        except GroqConfigurationError as exc:
            parser.error(str(exc))
        settings.update(
            model_id=model.model_id, temperature=GROQ_TEMPERATURE, reasoning_effort=GROQ_REASONING_EFFORT,
            provider_timeout_seconds=GROQ_REQUEST_TIMEOUT_SECONDS, max_completion_tokens=COMPLETION_TOKEN_LIMIT,
            run_token_limit=model.token_limit, provider_retries=0, fallback=False,
        )
        model_for_case = lambda _: model
    else:
        settings.update(model_id="evaluation-fixture", scripted=True, delay_seconds=0)
        model_for_case = EvaluationFixture

    started_at = datetime.now(UTC).isoformat()
    results = asyncio.run(benchmark(cases, registry, model_for_case, args.repeat))
    report = {
        "schema_version": 1, "started_at": started_at, "mode": "live" if args.live else "fixture",
        "dataset": {"id": dataset.id, "version": dataset.version, "sha256": fingerprint},
        "workload": {
            "workflow_id": workflow.id, "workflow_version": workflow.version,
            "catalog_version": dataset.catalog_version, "catalog_transport": "local",
            "case_ids": [case.id for case in cases], "repeats": args.repeat,
            "case_timeout_seconds": CASE_TIMEOUT_SECONDS,
            "agentmesh_max_attempts": workflow.max_attempts, "agentmesh_max_parallel_tasks": workflow.max_parallel_tasks,
        },
        "environment": {
            "os": platform.system(), "os_release": platform.release(), "machine": platform.machine(),
            "python": platform.python_version(),
            "packages": {name: version(name) for name in ("langgraph", "langchain-groq", "groq", "pydantic")},
        },
        "settings": settings, "summary": summarize(results), "runs": results,
    }
    serialized = json.dumps(report, indent=2) + "\n"
    if args.output is None:
        print(serialized, end="")
    else:
        args.output.write_text(serialized, encoding="utf-8")
    return 0 if all(result["passed"] for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
