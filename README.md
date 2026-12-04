# AgentMesh

AgentMesh is a configurable multi-agent orchestration platform. It is designed to register specialized agents, route tasks by capability, execute workflows with tools, and make each run inspectable.

**Project status:** The public demo runs the V3 decision-brief fixture. Choose **Run sample** to inspect routing, tool activity, agent handoffs, and the cited brief. [Public dashboard](https://agentmesh-three-lemon.vercel.app) · [API health](https://agentmesh-api-zbzk.onrender.com/health) · [Progress](PROGRESS.md)

## Run the backend locally

Use Python 3.12. The API starts without cloud accounts, API keys, or a database.

From the repository root in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m uvicorn agentmesh.main:app --reload
```

On macOS or Linux:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m pytest
.venv/bin/python -m uvicorn agentmesh.main:app --reload
```

Open [the liveness endpoint](http://127.0.0.1:8000/health) for `{"status":"ok"}` or [the interactive API docs](http://127.0.0.1:8000/docs) to inspect the contract.

## Run the dashboard

With the backend running, use Node.js 24+ in a second terminal.

```powershell
cd frontend
npm.cmd ci
npm.cmd run dev
```

On macOS and Linux, use `npm` in place of `npm.cmd`. Open the local dashboard at `http://localhost:3000` and choose **Run sample**. The graph and timeline update as agents run and the reviewed brief appears with its cited sources. Dashboard runs use the offline fixture.

The dashboard defaults to `http://127.0.0.1:8000` for the API. Set `NEXT_PUBLIC_AGENTMESH_API_URL` in `frontend/.env.local` if the API address changes. The API allows `http://localhost:3000` and `http://127.0.0.1:3000` by default. Set `AGENTMESH_FRONTEND_ORIGIN` in the backend environment if the dashboard runs elsewhere.

`POST /api/v1/runs` returns a run ID and a per-run token. The dashboard sends that token in an authorization header when opening the stream or fetching the snapshot. The API keeps run history in memory. Finished runs expire after 15 minutes, and the demo returns HTTP 429 if the process reaches its launch or concurrency limit. See [the run contract](PROJECT_SPEC.md#v1-run-contract) for endpoint details.

## Deploy the fixture demo

The Docker image runs the API as an unprivileged user with one Uvicorn worker. Render supplies the port through `PORT`. To test the image locally, run these commands from the repository root with port 8000 available.

```powershell
docker build -t agentmesh-api .
docker run --rm -p 127.0.0.1:8000:8000 agentmesh-api
```

With the image running, open a second terminal and smoke-test the fixture API using the development virtual environment.

```powershell
.\.venv\Scripts\python.exe scripts/smoke_deployment.py --api-url http://127.0.0.1:8000 --origin http://localhost:3000
```

For a public deployment:

1. Create a Next.js project on a Vercel Hobby account with `frontend` as the root directory. Use its production `vercel.app` domain as the dashboard origin.
2. Connect the source repository to Render and apply [render.yaml](render.yaml). Confirm the single Docker web service uses **Free**, then set `AGENTMESH_FRONTEND_ORIGIN` to the exact HTTPS dashboard origin without a trailing slash. Use a Render workspace without a payment method so quota exhaustion pauses service or builds.
3. Set the Vercel Production variable `NEXT_PUBLIC_AGENTMESH_API_URL` to the API's HTTPS `onrender.com` origin. Deploy or redeploy the dashboard so Next.js embeds the current URL in the client build.
4. Run the smoke script with the hosted API and dashboard origins. Then open the production dashboard in a clean browser session, launch the fixture, and check the live graph, timeline, citations, and reconnect behavior. After Render has gone idle, repeat the run and record the observed wake-up time.

The browser connects directly to the API for SSE. The dashboard retries read-only workflow lookup while Render wakes, then sends a single launch request. The hosted demo uses fixtures throughout. [Render Free limits](https://render.com/docs/free) · [Vercel Hobby](https://vercel.com/docs/plans/hobby) · [Vercel environment variables](https://vercel.com/docs/environment-variables)

The [release and rollback guide](docs/RELEASE.md) covers the GitHub Actions gate, local Chromium tests, a manual production release, and the portfolio walkthrough.

## Run with PostgreSQL

Storage is optional. Set `DATABASE_URL` on the backend to persist runs, events, and LangGraph checkpoints. A backend started without this setting uses the existing in-memory mode.

From the repository root in PowerShell, choose a local PostgreSQL password and use the same value when restarting the Compose database.

```powershell
$env:AGENTMESH_POSTGRES_PASSWORD = "<your-local-postgres-password>"
docker compose up -d --wait postgres
$agentmeshPassword = [Uri]::EscapeDataString($env:AGENTMESH_POSTGRES_PASSWORD)
$env:DATABASE_URL = "postgresql://agentmesh:${agentmeshPassword}@127.0.0.1:55432/agentmesh"
.\.venv\Scripts\python.exe -m pip install -e ".[dev,postgres]"
.\.venv\Scripts\python.exe -m uvicorn agentmesh.main:app --reload --loop asyncio:SelectorEventLoop
```

The startup process applies packaged SQL migrations in a private `agentmesh` schema. The API keeps the existing run token contract and stores only its digest. The PostgreSQL pool uses at most three connections. Expired runs are hidden on read and deleted with their events and checkpoints when a later launch prunes history. Completed runs can be opened with the original token after restarting the API.

For Supabase Free, use the project’s direct connection or the shared pooler in **Session mode** on port 5432. Use the session pooler if the backend only has IPv4. Download the Supabase root CA from Database Settings and set `sslmode=verify-full` and `sslrootcert` in the backend’s `DATABASE_URL`. For a containerized backend, build with `docker build --build-arg INSTALL_POSTGRES=true -t agentmesh-api .` and make the CA available inside the container. [Supabase pooling and limits](https://supabase.com/docs/guides/database/connecting-to-postgres/pooling-and-limits) · [Supabase PostgreSQL TLS setup](https://supabase.com/docs/guides/database/psql)

To run the PostgreSQL integration tests on the Compose instance, create a dedicated local database once and use its connection URL.

```powershell
docker compose exec postgres createdb -U agentmesh agentmesh_test
$env:AGENTMESH_TEST_DATABASE_URL = "postgresql://agentmesh:${agentmeshPassword}@127.0.0.1:55432/agentmesh_test"
.\.venv\Scripts\python.exe -m pytest backend/tests/test_postgres.py
```

## Configure agents and workflows

Edit the [bundled registry](backend/agentmesh/registry/definitions.toml) and restart the backend. The file defines capabilities, tool references, agent prompts and roles, and versioned workflows. A workflow names its planner, supervisor, and worker pool, then declares the task capabilities its workers must cover. Workflow versions are identified by ID and a positive integer version.

AgentMesh validates and loads the file before the API serves requests. If startup fails, check the file path and the field or reference reported in the error. The `search-catalog` entry authorizes catalog access for the research workers. The executor checks both the selected agent's permissions and the task's required tool IDs before validating arguments and running the search.

## Execution and recovery

`run_workflow` takes a workflow ID and version, a request, and async planner and worker adapters. The planning node validates the proposal with Pydantic. By default, the supervisor advances the LangGraph run one task at a time. The router considers workers in the workflow that have the requested capability and every required tool permission. It selects the highest priority and breaks ties by ascending agent ID.

In sequential mode, each worker receives the completed results of earlier tasks. The supervisor stops after the last task or the first failure. Plans may contain up to eight tasks. The result includes each completed task's assigned agent and output, plus a structured error if execution stopped early.

To opt in to parallel execution, set `max_parallel_tasks` to 2–4 in a workflow definition. A planner can mark independent tasks with `depends_on: []` and provide earlier task IDs in `depends_on` for dependent tasks. Omitting `depends_on` makes a task wait for all previous tasks. The supervisor starts a bounded batch of ready tasks. Each branch sees its declared prerequisite results, and the join returns completed results in plan order. A permanent failure stops later batches and retains results from successful siblings.

An adapter attempt has a 12-second deadline. For replay-safe adapters, set `max_attempts` to 2 or 3 to retry timeouts and classified transient failures with exponential backoff. The default is one attempt. Policy rejections and invalid outputs are terminal. Fixture API runs also have a 15-second overall execution deadline.

For an interrupted fixture in PostgreSQL mode, send `POST /api/v1/runs/{run_id}/resume` with the original run token as a Bearer credential. The API returns `202` when it accepts recovery and `409` when the run is still claimed, terminal, or has reached its three-resume cap. A normal shutdown releases the claim. After a process crash, the claim expires at most 60 seconds after it was issued. Use the existing status and SSE endpoints to follow the run. The public V1 demo uses memory mode.

Recovery reuses committed LangGraph outputs and may repeat work interrupted before a checkpoint. The built-in recoverable workflow uses only fixtures and a read-only catalog. If you extend recovery to a mutating tool, require an idempotency key at the destination or reconcile the effect before retrying.

Run `python -m pytest backend/tests/test_orchestration.py` to exercise the execution modes with deterministic adapters. The PostgreSQL integration tests verify the resume API and its execution claims.

## Review an approval run

Start the backend in PostgreSQL mode with a dedicated operator token in its environment. In PowerShell, generate a token and copy it locally before starting Uvicorn.

```powershell
$env:AGENTMESH_OPERATOR_TOKEN = & .\.venv\Scripts\python.exe -c 'import secrets; print(secrets.token_urlsafe(32))'
Set-Clipboard -Value $env:AGENTMESH_OPERATOR_TOKEN
.\.venv\Scripts\python.exe -m uvicorn agentmesh.main:app --reload --loop asyncio:SelectorEventLoop
```

Start the frontend as usual and open `http://localhost:3000/operator`. Paste the token, then select **Start approval sample**. The fixture pauses after the model reviewer and shows the candidate brief and citations. Approve to publish the brief from its checkpoint, or reject to end the run. The browser keeps the operator token in memory until the console is locked or reloaded. With no token configured, the backend disables the operator API.

The decision window is five minutes. PostgreSQL uses its own clock and records the first decision with its timestamp and actor. The API records a system expiry on the next detail read or decision attempt. Audit records follow the run’s retention period. If the backend stops after recording an approval, use **Recover interrupted run** after the execution claim clears.

The diagnostics view shows observed planner, worker, and catalog timings and outcomes. An adapter timing includes retries and backoff. API logs correlate sanitized events by run ID and sequence. Fixture runs show token usage as unavailable. The bounded local `--live` sample reports token counts only for responses where Groq supplies usage metadata.

## Use the local MCP catalog

Install the optional MCP Python SDK and run the offline decision brief through the MCP subprocess.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,mcp]"
.\.venv\Scripts\python.exe -m agentmesh.workflows.demo --mcp
```

To use MCP in the Runs API and operator console, set `AGENTMESH_CATALOG_TRANSPORT=mcp` in the backend environment before starting Uvicorn. The default `local` mode uses the in-process adapter. The server comes from this repository and runs over stdio for the backend lifespan. The SDK passes only its platform environment allowlist to the subprocess. AgentMesh verifies the server name and version plus the search tool's schemas and read-only annotations before registration. Registry checks still enforce the agent and task permissions and validate tool arguments and results.

Discovery has an eight-second deadline. A tool call has three seconds to respond. A timeout or disconnection produces a structured run error. Restart the backend to re-establish a lost stdio session. The backend closes the child session at shutdown. This transport targets the bundled catalog and requires no network endpoint or credentials. [MCP client transports](https://py.sdk.modelcontextprotocol.io/client/transports/)

For a local Docker build, use `docker build --build-arg INSTALL_MCP=true -t agentmesh-api .` and pass `-e AGENTMESH_CATALOG_TRANSPORT=mcp` when starting the container. Pair the MCP build argument with `--build-arg INSTALL_POSTGRES=true` to use PostgreSQL and operator approvals in the same image.

Run `python -m pytest backend/tests/test_mcp_catalog.py` to verify discovery, permissions, timeouts, disconnects, and stdio cleanup.

## Build and run a saved workflow

Use the same PostgreSQL and operator token setup as the [approval console](#review-an-approval-run), then open `http://localhost:3000/builder`. The library includes **Catalog digest** and **Parallel catalog comparison**. Load one, then drag nodes, connect their handles, or use the Inspector to edit nodes and dependencies with the keyboard. The workflow ID determines which version history receives the next save.

Select **Validate** for server feedback and **Save version** to create an immutable snapshot. Check **Publish as template** to also list that version in the library with its input schema and example values. Published templates are available to the authenticated operator. The workspace holds up to 64 saved versions.

Select a saved version and supply its launch inputs. Each catalog search uses the run query unless that node has a query override. **Collect evidence** merges its direct dependencies' excerpts by source ID. The graph supports up to eight nodes, one output, and four concurrently scheduled tasks. The backend rejects cycles, missing nodes, invalid settings, and unavailable or unauthorized tools before saving. These workflows use the read-only catalog and can use the in-process or MCP adapter.

**Run version** launches the selected immutable graph. Follow node progress and inspect the collected citations and excerpts in the run result. The API retains the version reference and inputs for restart recovery. Run credentials stay in browser memory, and the authenticated run endpoints use the same retention and resume rules as the existing fixture.

## Trace agent handoffs

Open the run timeline, expand **Execution events** in the builder, or open **Agent handoffs** in the operator diagnostics. Each delivered dependency shows the sending and receiving agents, the source and destination tasks, and the hop number. The built-in sample shows the research-to-draft handoff at hop 1 and the draft-to-review handoff at hop 2.

The executor uses a versioned in-process envelope. Its correlation ID is the API run ID, and its message ID is derived from the run, tasks, and agents so it stays stable across replay. An envelope references a completed artifact in the executor. Events carry the reference metadata, while workers receive the artifact after validation. The executor rejects malformed references, task cycles, and chains longer than seven hops. When resuming an older checkpoint, the executor uses its saved plan to recover lineage for new handoffs. Historical events may have no handoff entries.

## Run the technical decision brief

The built-in sample compares cache-aside and write-through for a read-heavy service. The planner proposes research, drafting, and review. The research agent requests the local catalog search, the writer receives the retrieved excerpts, and the reviewer checks the draft. AgentMesh checks that every cited source ID was returned by that run's search before sending the draft to the reviewer.

After installing the project, run the fixed sample with deterministic model responses and the real local catalog tool.

```powershell
.\.venv\Scripts\python.exe -m agentmesh.workflows.demo
```

To verify live inference, set `GROQ_API_KEY` in your local terminal using a key from a Groq Free account, then run the same sample with `--live`.

```powershell
.\.venv\Scripts\python.exe -m agentmesh.workflows.demo --live
```

On macOS or Linux, use `.venv/bin/python` in these commands. AgentMesh accepts `openai/gpt-oss-20b` as the default `GROQ_MODEL` and `openai/gpt-oss-120b` as an alternative. Both are listed on Groq Free and support the separate structured-output and local tool-calling requests this workflow uses. Use a key from a Groq Free account. [Groq structured outputs](https://console.groq.com/docs/structured-outputs) · [Groq tool support](https://console.groq.com/docs/tool-use/overview) · [Groq rate limits](https://console.groq.com/docs/rate-limits)

Set `GROQ_FALLBACK_MODEL` to the other supported model to opt in to one fallback attempt per call. Fallback handles timeouts, provider unavailability, and rate limits. Policy denials, authentication failures, and invalid model output end the attempt without fallback. The bundled sample makes up to four provider requests by default or eight with fallback, within the same 60-second CLI deadline.

The live CLI starts each run with a 24,000-token budget. Set `AGENTMESH_RUN_TOKEN_LIMIT` to adjust it. Each attempt reserves an estimate based on the UTF-8 size of its prompt and schemas, with a framing allowance and a hard provider cap of 1,024 completion tokens. Valid provider usage replaces the reservation. Missing or inconsistent usage, provider errors, and cancellations keep the full charge. The prompt reservation is an estimate, and provider usage can exceed it before AgentMesh receives the response. The CLI reports observed usage and any fallback attempt. The live budget lasts for one local CLI run.

The decision brief sends run requests, catalog excerpts, and prior outputs in a data message separate from its system instructions. The backend enforces tool allowlists and requires registered tools to declare themselves read-only. It also bounds model requests and task artifacts before they can reach the model or a downstream worker.

## Evaluate and benchmark the decision brief

Run the paired benchmark offline from the repository root.

```powershell
.\.venv\Scripts\python.exe -m agentmesh.evaluation --repeat 5 --output agentmesh-evaluation.json
```

The [versioned dataset](backend/agentmesh/evaluation/decision-brief-v1.json) has six cases covering successful briefs, missing evidence, an unlisted tool request, and an unsupported citation. AgentMesh executes its normal planner, routing, search, writer, and reviewer. The single-agent baseline uses the same model family, catalog search and citation validation for search and drafting. Each variant runs the same case inputs, and the runner alternates which variant goes first. The baseline has no routing score because it uses one fixed agent.

The JSON includes the dataset hash, selected cases, repetitions, environment, model settings, logical model calls, elapsed time, and observed token usage. Each case checks the expected termination, tool outcome, retrieved sources, and published citations. AgentMesh also checks the agent sequence. An expected rejection can pass the evaluation. Any mismatch yields a nonzero exit code after the report is written.

Fixture mode uses independently scripted responses and measures local execution time. The optional live mode accepts one live-enabled case and uses the same Groq Free model for both variants, with fallback disabled. It makes up to six model requests under the bundled workflow settings. Provider usage can be complete, partial, or unavailable. Review the account's current limits before a live comparison. [Groq rate limits](https://console.groq.com/docs/rate-limits)

```powershell
.\.venv\Scripts\python.exe -m agentmesh.evaluation --live --case cache-strategies --output agentmesh-evaluation-live.json
```

The live command requires a Groq Free key in `GROQ_API_KEY`. The other live-enabled cases are `staleness-expiry` and `warm-writes`. The benchmark scores execution and citation coverage. Use the fixture results in [PROGRESS.md](PROGRESS.md) to reproduce the local workload.

## Documentation

| Document | Purpose |
| --- | --- |
| [Project specification](PROJECT_SPEC.md) | Release scope, module boundaries, run contract, and deployment constraints |
| [Roadmap](ROADMAP.md) | Milestones, step-level tasks, and review criteria |
| [Progress](PROGRESS.md) | Verified changes, checks, and approval status |
| [Development instructions](AGENTS.md) | Development workflow and repository standards |
