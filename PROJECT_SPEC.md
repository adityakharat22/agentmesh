# AgentMesh project specification

## Product and audience

AgentMesh is a developer platform for registering specialized agents, defining workflows, executing and inspecting runs, and evaluating their behavior. It is a portfolio project for demonstrating AI engineering through routing decisions, typed state, model and tool boundaries, execution events, and measured outcomes.

The initial deployment targets a single operator and a small public portfolio audience. Use one modular Python backend, a separately hosted web client, and a managed PostgreSQL database when durable state becomes necessary. Keep infrastructure and API usage on free plans.

## First workflow

Build a **technical decision brief** from a small, versioned catalog of curated documents. For example, an operator can ask for a comparison of two cache designs given a read-heavy workload.

1. The planner turns the request into a bounded list of tasks with required capabilities.
2. The supervisor advances the plan in sequence. The router filters eligible agents by capability and permission, then uses explicit priority and a stable tie-breaker. A fixture with more than one eligible candidate makes routing observable.
3. A research agent requests excerpts through a read-only catalog tool with typed arguments. A writer uses the retrieved evidence to draft the brief. A reviewer checks the required sections and source IDs.
4. The run view shows the assigned agents, tool activity, status and final brief. A failed or unsupported task produces a structured error.

The public demo uses a fixed menu of inputs and curated fixtures with a visible demo label. Fixtures drive the actual orchestration path and make results repeatable. Local operator runs verify real model integration on Groq Free when credentials and quota are available.

## Release scope

| Release | Observable outcomes |
| --- | --- |
| V1 | A file-configured agent and workflow registry, a planner and supervisor, capability-based sequential routing, validated local tool calling, one working workflow, and a public run dashboard with graph and timeline updates. |
| V2 | Opt-in parallel branches, PostgreSQL run state and LangGraph checkpoints, recovery and bounded retries, operator approval, an allowlisted MCP tool adapter, observability and token usage, and a visual builder with reusable versioned templates. |
| V3 | Versioned agent-to-agent messages, layered guardrails and permissions, budget enforcement and model fallback, a repeatable evaluation and benchmark harness, and expanded testing and CI/CD. |

## Architecture

```mermaid
flowchart LR
    UI["Next.js client"] <-->|"JSON API and SSE"| API["FastAPI"]
    subgraph Backend["Python modular monolith"]
        API --> Runs["Run service"]
        Runs --> Graph["LangGraph"]
        Graph --> Routing["Planner, supervisor and router"]
        Routing --> Registry["Agent and workflow registry"]
        Graph --> Models["LangChain model adapter"]
        Graph --> Tools["Tool registry and executor"]
        Graph -->|"V2"| Checkpoints["Checkpoint adapter"]
        Runs --> Events["Run events"]
        Events --> API
    end
    Models --> Groq["Groq Free"]
    Tools --> Catalog["Curated document catalog"]
    Tools -->|"V2"| MCP["Allowlisted MCP server"]
    Checkpoints -->|"V2"| DB["Supabase PostgreSQL"]
    Runs -->|"V2 run records"| DB
```

| Boundary | Responsibility |
| --- | --- |
| HTTP and web | FastAPI validates requests with Pydantic and exposes status, result, and SSE endpoints. Next.js, TypeScript, and Tailwind provide the dashboard. React Flow renders workflow topology. |
| Registries | Load and validate versioned definitions, including agent IDs, capabilities, prompt or model settings, allowed tool IDs, and workflow versions. Keep executable code registered on the server. |
| Orchestration | LangGraph owns graph transitions and execution state. The planner proposes tasks, the supervisor controls progression and termination, and the router chooses an eligible agent. Use Python asyncio for I/O and V2 bounded concurrency. In V3, the executor validates versioned in-process handoffs against the run, worker roster, and committed task dependencies before passing artifacts to a worker. |
| Models and tools | LangChain handles the Groq integration. The tool executor verifies permissions, arguments, and outputs before applying workflow state updates. V2 MCP tools enter the same execution path. |
| Runs, events and persistence | The run service manages lifecycle, identifiers, result retrieval and event delivery. V1 uses bounded in-memory history. V2 stores run metadata and events in PostgreSQL and uses LangGraph checkpoints for resumable graph state. |
| Policy and evaluation | Enforce input and execution limits at the application boundary. V3 separates trusted model instructions from run data, requires allowlisted read-only tools, bounds handoff artifacts, and reserves a shared per-run token budget for live model attempts. Optional fallback uses approved Groq Free models. Versioned fixtures support evaluation of routing and output quality. |

LangGraph gives the workflow explicit transitions so routing and termination can be tested independently of the model. Its checkpointer stores graph state by thread. AgentMesh owns application metadata, event contracts, and approval records. [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview) · [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence)

## V3 evaluation contract

- Run each versioned case through the bundled workflow and a single-agent search-and-draft baseline with shared catalog access and citation validation.
- Score expected termination, tool outcome, evidence, and citations for both variants. Score worker routing for AgentMesh. Preserve expected rejections and unexpected failures in the report.
- Capture the dataset hash, settings, runtime environment, logical model calls, wall time, and separately observed provider usage. Default to deterministic fixtures. Run one explicit paired case in live mode with a common Groq Free model.

## V1 run contract

- `GET /health` reports API liveness. Step 1 implements this endpoint.
- `GET /api/v1/workflows` lists the available fixture and its sample ID. `POST /api/v1/runs` accepts `workflow_id`, `workflow_version`, and `sample_id` as JSON, then returns HTTP 202 with a run ID and per-run access token. `GET /api/v1/runs/{run_id}` provides the status, retained events and reviewed result.
- Both read endpoints require the run token in an `Authorization: Bearer` header. `GET /api/v1/runs/{run_id}/events` streams sanitized events with ascending sequence IDs. The browser sends `Last-Event-ID` after disconnects and queries the snapshot to recover status and output. An unknown, expired, or unauthorized run returns HTTP 404.
- V1 statuses are `queued`, `running`, `succeeded`, and `failed`. V2 adds approval-aware transitions, persists event history, and exposes an operator-only decision endpoint.
- The event envelope carries the run ID, sequence, UTC timestamp, event type, and optional routing or tool metadata. Tool events include the tool ID and source count. Prompts, arguments, and raw excerpts stay out of the stream.

## Reliability and security

- Validate definitions, user inputs, model plans, tool arguments and outputs at their boundaries. The V1 demo allows 1 KiB launch bodies, three concurrent runs, and twelve launches per rolling minute per API process. Runs have a 15-second execution deadline. The process holds up to 64 runs and 32 events per run, and completed runs expire after 15 minutes.
- Public V1 runs accept fixed sample IDs and use fixtures. Keep live inference under operator control. Restrict browser origins for the dashboard and use per-run access control for results and event streams. Polling the status endpoint provides a fallback when a stream drops.
- Keep provider credentials and database connection strings in server environment variables. Keep user content, secrets and raw prompts out of public events and routine logs.
- In V2, use a small PostgreSQL connection pool and define retention for runs, events and checkpoints. Use atomic state transitions for resume and approval. Retry only transient failures, with finite attempts and timeouts. Make side effects idempotent or require reconciliation after ambiguous failures.
- Allowlist MCP tools and verify their schemas, server identity and permissions. Begin with a repository-owned read-only service. Keep remote server configuration operator-controlled. [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/)

## Deployment and constraints

- Use Vercel Hobby for the personal portfolio dashboard and one Render Free web service for the backend. Stream directly from Render to the browser and verify buffering, reconnects and cold starts on the deployed route. Keep the Render workspace free of a payment method so quota limits stop service or builds. Use Docker to reproduce the backend deployment locally. [Vercel Hobby plan](https://vercel.com/docs/plans/hobby) · [Render Free](https://render.com/docs/free)
- Keep Groq on Free and make the model configurable. Verify supported models and the account's actual limits before live checks. Use fixture mode to keep development and demos useful during quota limits. [Groq rate limits](https://console.groq.com/docs/rate-limits) · [Groq billing FAQ](https://console.groq.com/docs/billing-faqs)
- Introduce local PostgreSQL and Supabase Free in V2. Render's local filesystem is ephemeral, and Supabase Free can pause during low activity. Surface database unavailability to the operator. [Render Free](https://render.com/docs/free) · [Supabase pricing](https://supabase.com/pricing) · [Supabase project pausing](https://supabase.com/docs/guides/platform/free-project-pausing)
- Use standard GitHub-hosted runners within the GitHub Free allowance for the private repository. Use deterministic fixtures and disposable PostgreSQL for CI. Keep production deployment manual and release the commit that passed the CI gate. [GitHub Actions billing and usage](https://docs.github.com/en/billing/concepts/product-billing/github-actions)

Recheck platform terms, quotas, and versions at the relevant release gate. Resume support, throughput, concurrency and model quality are release claims only after verification.
