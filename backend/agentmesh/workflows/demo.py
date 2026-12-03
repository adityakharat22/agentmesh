import argparse
import asyncio
import sys

from agentmesh.models.groq import GroqConfigurationError, WorkflowModel, create_groq_model
from agentmesh.orchestration.events import ExecutionProgress, ProgressObserver
from agentmesh.registry.loader import RegistryConfigurationError, load_registry
from agentmesh.tools.catalog import CatalogConfigurationError, open_catalog_tools

from .decision_brief import DecisionBriefResult, run_decision_brief
from .fixtures import SAMPLE_REQUEST, FixtureModel


async def _run_sample(model: WorkflowModel, observe: ProgressObserver, transport: str) -> DecisionBriefResult:
    async with asyncio.timeout(60):
        async with open_catalog_tools(transport) as tools:
            return await run_decision_brief(
                load_registry(), request=SAMPLE_REQUEST, model=model, observe=observe, tools=tools,
            )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the bundled technical decision brief.")
    parser.add_argument("--live", action="store_true", help="Run the sample using Groq Free.")
    parser.add_argument("--mcp", action="store_true", help="Use the local MCP server for the catalog search.")
    options = parser.parse_args()

    usage: list[ExecutionProgress] = []

    def collect(progress: ExecutionProgress) -> None:
        if progress.type == "model_usage":
            usage.append(progress)
        elif progress.type == "model_fallback":
            print(f"Groq fallback attempt: {progress.model_id}", file=sys.stderr)

    transport = "mcp" if options.mcp else "local"
    try:
        model = create_groq_model() if options.live else FixtureModel()
        result = asyncio.run(_run_sample(model, collect, transport))
    except (CatalogConfigurationError, GroqConfigurationError, RegistryConfigurationError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except TimeoutError:
        print("The sample reached its 60-second time limit.", file=sys.stderr)
        return 1

    if result.run.error is not None:
        print(f"{result.run.error.code}: {result.run.error.message}", file=sys.stderr)
        return 1

    brief = result.brief
    assert brief is not None
    print(f"Mode: {'Groq live' if options.live else 'offline fixture'}")
    print(f"Catalog transport: {transport}")
    if usage:
        print(f"Provider-reported tokens: {sum(event.total_tokens or 0 for event in usage)} across {len(usage)} responses")
    else:
        print("Provider-reported tokens: unavailable")
    print(f"Request: {SAMPLE_REQUEST}")
    print("Agents: " + " -> ".join(task.agent_id for task in result.run.completed_tasks))
    print(f"\nSummary\n{brief.summary}\n")
    print(f"Comparison\n{brief.comparison}\n")
    print(f"Recommendation\n{brief.recommendation}\n")
    print("Sources")
    for source in result.evidence:
        if source.source_id in brief.cited_source_ids:
            print(f"- [{source.source_id}] {source.title}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
