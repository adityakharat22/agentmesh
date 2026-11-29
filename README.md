# AgentMesh

AgentMesh is a configurable multi-agent orchestration platform. It is designed to register specialized agents, route tasks by capability, execute workflows with tools, and make each run inspectable.

**Project status:** V1 development. The technical decision brief runs locally from a dashboard or the fixture command. An opt-in Groq adapter is available for live checks. See [PROGRESS.md](PROGRESS.md) for verification results.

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

## Configure agents and workflows

Edit the [bundled registry](backend/agentmesh/registry/definitions.toml) and restart the backend. The file defines capabilities, tool references, agent prompts and roles, and versioned workflows. A workflow names its planner, supervisor, and worker pool, then declares the task capabilities its workers must cover. Workflow versions are identified by ID and a positive integer version.

AgentMesh validates and loads the file before the API serves requests. If startup fails, check the file path and the field or reference reported in the error. The `search-catalog` entry authorizes catalog access for the research workers. The executor checks both the selected agent's permissions and the task's required tool IDs before validating arguments and running the search.

## Verify sequential execution

`run_workflow` takes a workflow ID and version, a request, and async planner and worker adapters. The planning node validates the proposal with Pydantic, then the deterministic supervisor advances the LangGraph run one task at a time. The router considers workers in the workflow that have the requested capability and every required tool permission. It selects the highest priority and breaks ties by ascending agent ID.

Each worker receives the completed results of earlier tasks. The supervisor stops after the last task or the first failure. Plans may contain up to eight tasks. The result includes each completed task's assigned agent and output, plus a structured error if execution stopped early.

After installing the development dependencies, run `python -m pytest backend/tests/test_orchestration.py` in the virtual environment to exercise this flow with local fake adapters.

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

On macOS or Linux, use `.venv/bin/python` in these commands. The default `GROQ_MODEL` is `openai/gpt-oss-20b`. If you override it, choose a Free model that supports both JSON Schema output and local tool calling. The sample makes up to four provider requests, with no automatic retries and a 60-second overall time limit. [Groq structured outputs](https://console.groq.com/docs/structured-outputs) · [Groq tool support](https://console.groq.com/docs/tool-use/overview) · [Groq rate limits](https://console.groq.com/docs/rate-limits)

## Documentation

| Document | Purpose |
| --- | --- |
| [Project specification](PROJECT_SPEC.md) | Release scope, module boundaries, run contract, and deployment constraints |
| [Roadmap](ROADMAP.md) | Milestones, step-level tasks, and review criteria |
| [Progress](PROGRESS.md) | Verified changes, checks, and approval status |
| [Development instructions](AGENTS.md) | Development workflow and repository standards |
