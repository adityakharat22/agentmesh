# AgentMesh progress

**V3 · Step 15. Testing and CI/CD** (GitHub Actions passed and the public fixture is live).

| Step | Status |
| --- | --- |
| 1. Project initialization and environment setup | Verified and approved |
| 2. Agent and workflow registry | Verified and approved |
| 3. Sequential execution and dynamic routing | Verified and approved |
| 4. Model adapter, tool calling and first workflow | Verified offline and with Groq Free. Approved |
| 5. Runs API and execution visualization | Verified locally and approved |
| 6. Free-tier public deployment | Public dashboard and API verified and approved |
| 7. PostgreSQL and checkpoints | Verified locally and on Supabase Free. Maintainer approved proceeding |
| 8. Parallel execution and recovery | Verified and approved |
| 9. Human approval and run observability | Verified and approved |
| 10. MCP integration | Verified and approved |
| 11. Visual workflow builder and templates | Verified and approved |
| 12. Agent communication protocol | Verified and approved |
| 13. Guardrails, model fallback and token budgets | Verified and approved |
| 14. Evaluation and benchmarking | Verified and approved |
| 15. Testing and CI/CD | Verified locally and on GitHub Actions. Public V3 fixture verified |

## 2026-11-28 · Workspace inspection and documentation

- Found an empty workspace at `D:\Agentmesh` and no Git repository in that path or its parents.
- Verified Git 2.43.0, Python 3.12.1, Node v24.19.0 and npm 10.8.3. The Docker CLI reports 28.1.1 and a Docker configuration access warning.
- Added the project specification, roadmap, development instructions, README and this log.
- Chose a technical decision brief as the proposed V1 reference workflow, with fixture-backed public runs and local Groq checks.

## 2026-11-28 · Step 1 verified

- Initialized local Git on `main` and added ignore rules for local environment files, virtual environments and generated frontend and Python artifacts. Verified those rules with `git check-ignore` and checked that `.env.example` can be tracked.
- Git flagged the sandbox-owned `.git` directory when accessed from the Windows user account. Repository status and ignore checks passed with `git -c safe.directory=D:/Agentmesh`. No global Git configuration changed. Git history is empty.
- Created a local Python 3.12 virtual environment and installed the backend in editable mode with its development extras. The install resolved FastAPI 0.165.0, Uvicorn 0.54.0, HTTPX 0.29.0 and Pytest 9.2.0.
- Added a typed FastAPI liveness endpoint and an HTTPX ASGI smoke test. `python -m pytest -W error` in the virtual environment passed one test. It verified `GET /health` returns HTTP 200 and `{"status":"ok"}` in-process. `python -m pip check` reported no dependency conflicts.
- Added PowerShell and macOS/Linux setup instructions. Step 1 requires no provider credentials or services. Docker daemon access was outside the Step 1 verification scope.
- Step 2 is pending maintainer approval.

## 2026-11-29 · Step 2 verified

- The maintainer approved the Step 1 review and authorized Step 2.
- Added Pydantic definitions and a TOML loader for capabilities, tool references, agents, and versioned workflows. The loader checks duplicate IDs, reference integrity, role assignments and worker coverage before publishing read-only indexes.
- FastAPI loads the registry during startup and rejects invalid configuration. The bundled decision brief contains a planner, a supervisor, and four workers, including two eligible for catalog research. Configuration changes take effect after restarting the backend.
- `python -m pytest -W error` passed 16 tests, including the liveness check, registry startup and rejection of invalid configuration. `python -m pip check` reported no dependency conflicts. Built a local wheel and verified that it includes the bundled TOML definitions.
- This step verified configuration and startup. Live model calls, routing decisions and executable tools are scheduled for later steps. Step 3 is pending maintainer approval.

## 2026-11-29 · Step 3 verified

- The maintainer approved proceeding from the registry to sequential execution.
- Added a reusable LangGraph engine with async planner and worker adapter contracts, typed run state, and structured run results. Pydantic validates the whole plan before execution and limits it to eight tasks with unique IDs. The graph also has an execution step limit.
- Implemented deterministic supervision and routing. Each task is assigned from the workflow's worker pool by capability and required tool permissions. Higher priority wins and ascending agent ID breaks ties. A worker receives earlier task results, and the run retains completed tasks when an adapter fails.
- Installed LangGraph 1.2.24. With hosted tracing disabled, `python -m pytest -W error` passed all 33 tests. The 17 orchestration tests cover ordered execution, permission filtering, priority and ties, invalid plans, unsupported capabilities, termination and adapter failures. `python -m pip check` reported no dependency conflicts.
- Verified the engine in-process with fake adapters. Groq inference and executable tools are scheduled for Step 4, and the runs API is scheduled for Step 5. Step 4 is pending maintainer approval.

## 2026-11-29 · Step 4 implemented and verified offline

- The maintainer approved proceeding from sequential execution to the model and tool adapters.
- Added LangChain's Groq adapter with a configurable model, request timeout, completion token cap and no automatic retries. The demo uses separate structured-output and tool-selection calls and caps the live sample at four requests and 60 seconds.
- Registered a read-only search against a versioned catalog. The executor checks the agent and task allowlists and validates arguments and results. The decision-brief workflow checks citations against the records actually retrieved, then publishes the brief after reviewer approval.
- Added an offline fixture command and an opt-in live command. The offline demo routed research, drafting and review in order and printed a brief citing `cache-aside` and `write-through`.
- `python -m pytest -W error` passed all 47 tests. The new tests cover the end-to-end brief, invalid citations, denied tools, malformed calls, review rejection and the Groq SDK's request and response handling via a local mock transport. `python -m pip check` reported no dependency conflicts.
- Live Groq inference remains unverified because `GROQ_API_KEY` was unavailable. The live command exited with a configuration error before making a request. Step 5 is pending maintainer approval.

## 2026-11-29 · Step 5 verified locally

- The maintainer approved proceeding to the Runs API and dashboard.
- Added workflow lookup, fixture launch, status snapshots and FastAPI SSE streaming. Launch returns a per-run token for authenticated reads. The run service limits request size, concurrent work, launch rate, runtime and retained history. Completed runs expire after 15 minutes.
- Event delivery reports actual planning, worker assignments, eligible candidates, catalog activity and completion. The stream carries sanitized metadata. Reconnecting clients send the last event sequence and use snapshots to recover status and output.
- Built the Next.js, Tailwind and React Flow dashboard. The graph and timeline update during execution, and the result panel shows the reviewed brief and citations. Separated stage status from React Flow's layout data after screenshots exposed disappearing nodes during updates.
- `python -m pytest -W error` passed all 52 backend tests, including SSE replay, token enforcement, capacity, expiry and failure responses. `python -m pip check` found no conflicts. The Next.js production build and TypeScript checks passed.
- Verified the full flow in isolated Chrome on desktop and mobile. The sample produced 12 timeline events, five visible graph nodes, and two citations. Mobile recovered from an interrupted stream with no duplicate events or horizontal overflow. Browser handling of a rate-limit response was verified separately.
- Hosted behavior and live Groq inference remain unverified. Step 6 is pending maintainer approval.

## 2026-11-29 · Step 6 deployment candidate verified locally

- The maintainer approved proceeding to the V1 public fixture deployment.
- Added a multi-stage Python 3.12 Docker image, an allowlisted build context, and a Render Blueprint for one Free web service. The API runs with an unprivileged user and one worker, binds to Render's `PORT`, and uses `/health` for readiness checks.
- Added a deployment smoke command and bounded dashboard retries for Render startup. The browser retries the read-only workflow request and sends one launch request once the API responds.
- Built and ran the image locally on container port 10000. The smoke check verified health, token protection, CORS, 12 fixture events with replay after event 3, and two citations. The production Next.js build and TypeScript checks passed. Isolated Chrome recovered from simulated startup failures and displayed the completed run. All 52 backend tests passed with warnings treated as errors, and `pip check` found no conflicts.
- Vercel Hobby access was identified, but the connector returned HTTP 403 for project creation. Render still requires an account connection. Hosted URLs and hosted cold-start observations remain pending.
- Prepared local commit `b9fb368` as the deployment source. After the maintainer authorized the exact upload, created the [private GitHub repository](https://github.com/adityakharat22/agentmesh) and verified `b9fb368` on `main`. Render access and Vercel project creation remain pending.
- Confirmed the Render plugin is installed after the maintainer reported connecting it. The current thread and local Codex CLI could not list Render workspaces, so repository access and the Free workspace still need verification from a Render-enabled thread. The Vercel Hobby scope has no AgentMesh project, and a new CLI sign-in is awaiting authorization.

## 2026-11-29 · Step 6 public fixture verified

- The maintainer authorized both hosting CLIs. The Render Blueprint validated in the authorized workspace. Created one Free Docker web service from private GitHub `main` at commit `b9fb368`, with auto-deploy disabled and the production Vercel origin allowlisted.
- Created the Next.js project in Vercel Hobby and configured the Production API origin. Published the 11 frontend source files from `b9fb368` through the authenticated CLI.
- The [Render API](https://agentmesh-api-zbzk.onrender.com/health) passed health, origin enforcement, authenticated SSE replay after event 3, and the cited-result check. The [public Vercel dashboard](https://agentmesh-three-lemon.vercel.app) completed the full fixture in a signed-out Chrome session with 12 events, five visible completed graph nodes, and two citations. The workflow metadata appeared after 3.5 seconds from page navigation in this pre-idle check.
- An idle-window verification is pending. The API serves the bundled offline fixture, and live Groq inference remains outside the hosted demo.
- Rechecked after a 15-minute, 20-second interval without verification traffic. The public dashboard loaded the fixture in 2.2 seconds with no workflow request retries, then completed with 12 events and two citations. No spin-down was observed during this check, so it does not establish cold-start latency. All 52 backend tests, dependency checks, the Next.js production build and TypeScript passed again. The maintainer's conditional go-ahead was taken as approval to begin Step 7.

## 2026-11-30 · Step 7 local persistence verified

- Added an optional PostgreSQL backend, a private application schema with versioned migrations, a three-connection pool, and a Compose database for development. The API commits each run snapshot and its SSE event together, stores only the SHA-256 digest of each access token, and commits LangGraph checkpoints at graph step boundaries using the run ID as the thread ID. Retention cleanup removes expired run histories and their checkpoint threads.
- All 54 backend tests passed against PostgreSQL 17.12. The integration tests restored a run and its LangGraph checkpoint, checked SSE replay and token protection, verified retention cleanup, and checked startup when the database was unavailable. `pip check` found no dependency conflicts.
- An independent Docker process test saved a fixture run, stopped the API container, and restored the exact snapshot from a fresh API container connected to the same database. The restored run contained 12 events and two citations. SSE replay resumed after event 10. The first test attempt timed out during startup and passed on retry.
- Rechecked the public Render Free service and confirmed the live deploy uses `b9fb368`. A signed-out browser run completed with 12 events and two citations after two workflow metadata retries. Workflow metadata appeared 24.1 seconds after navigation in this sample.
- The public demo still uses the V1 fixture configuration.

## 2026-11-30 · Step 7 Supabase Free verified

- After the maintainer completed CLI sign-in, created one default-size project in a new AgentMesh Free organization. Chose Oregon to match the Render API region. The project status is `ACTIVE_HEALTHY`. No paid add-ons were selected.
- Applied the AgentMesh and LangGraph migrations through the IPv4 session pooler using `sslmode=verify-full` with the Supabase root CA. The standard trust bundle did not recognize the pooler's certificate. Verified the provider CA fingerprint and kept certificate and hostname verification enabled.
- Ran one fixture through local FastAPI connected to Supabase. A fresh FastAPI lifespan restored the exact authenticated snapshot with 12 events and two citations, replayed only events 11 and 12, and read the three completed tasks from the LangGraph checkpoint. The test verified that the `anon` and `authenticated` roles lack access to the private schema.
- The database password was generated locally and saved in a Windows-encrypted credential file covered by `.gitignore`. The public V1 API continues to use in-memory storage. Live Groq inference remains unverified.

## 2026-11-30 · Step 8 parallel execution and recovery verified

- Began Step 8 under the maintainer’s go-ahead after verifying Step 7 on Supabase Free.
- Added optional task dependencies and bounded LangGraph fan-out. Each branch receives its prerequisite results. A reducer collects branch outcomes by task ID, then the join emits successes and selects any terminal error in plan order. The decision-brief sample stays sequential.
- Added a 12-second adapter-attempt deadline, classification for transient provider errors, finite exponential backoff, and an opt-in maximum of three attempts per adapter call. The bundled registry keeps one attempt. Fixture API execution retains its overall 15-second cap.
- Added an authenticated resume endpoint and migration for PostgreSQL execution claims. One conditional update decides which backend owns a resume. A normal shutdown releases the claim, and a crashed process leaves a claim that expires after at most 60 seconds. Each run allows up to three resumes. The fixture skips work already checkpointed and suppresses duplicate lifecycle events on replay.
- All 63 backend tests passed against a fresh PostgreSQL 17.12 database with warnings treated as errors. Tests exercised concurrency bounds, stable join order, a committed branch surviving interruption without rerunning its worker, transient and terminal failures, stale claim fencing, and a race between two API instances. `pip check` and the PostgreSQL-enabled Docker image build passed. A fresh API container from the rebuilt image restored the same completed run and replayed its final two events.
- Applied the execution-claim migration to the dedicated Supabase Free project over verified TLS. Re-ran the fixture and confirmed snapshot restoration, SSE replay, and LangGraph checkpoint reads. Recovery of a partially executed run was tested locally. The recovery endpoint supports the read-only fixture. Mutating actions require destination-side idempotency or reconciliation before enabling replay.
- The Step 8 code is available for local review. Step 9 is pending maintainer approval.

## 2026-11-30 · Step 9 human approval and observability verified

- The maintainer approved moving from Step 8 to human approval and run observability.
- Added an opt-in, single-operator API and Next.js console. The fixture interrupts its LangGraph thread after review. An authenticated operator sees the candidate and its citations while the API withholds the published brief. PostgreSQL records the first decision, the timestamp, and the actor in the same transaction as the run transition and event.
- Approval resumes the existing checkpoint. Rejection or expiry ends the run without publishing the candidate. PostgreSQL enforces a five-minute decision window and records expiry on the next detail read or decision attempt. The approval audit follows run retention. The browser holds the operator token only in memory.
- Added correlated event logs and planner, worker, and catalog timings and outcomes. The Groq adapter records provider-reported input, output, and total tokens. Mocked HTTP responses covered both reported and missing counts. The approval fixture has no provider usage, and live Groq inference remains unverified.
- All 68 backend tests passed against temporary PostgreSQL 17.12 with warnings treated as errors, and `pip check` passed. Tests covered rejection, expiry, concurrent decisions, approval after restart, recovery after a decision was saved, and event/log payload boundaries.
- Next.js production build and TypeScript checks passed. Local Chrome verified authentication, approval on desktop, rejection on mobile, diagnostics, and clearing the browser’s operator credential on reload. Adjusted the mobile diagnostics table so durations fit at 390 px and verified the updated layout.
- Applied migration `003_run_approvals.sql` to the dedicated Supabase Free project over verified TLS. One fixture paused, survived a FastAPI restart, and published the same brief after approval with 14 events. A duplicate decision returned HTTP 409.
- Step 9 is ready for local review. Step 10 is pending maintainer approval.

## 2026-11-30 · Step 10 MCP integration verified

- The maintainer approved Step 10. Added the optional MCP Python SDK 2.x extra and tested version 2.3.0. Added a repository-owned stdio server that exposes the existing read-only catalog search with the same Pydantic schemas as the in-process tool.
- Added an async adapter to the registry. Discovery verifies server name and version, the allowlisted tool, both schemas, and read-only annotations. The registry checks agent and task permissions and validates arguments before sending a call. It validates the structured response before delivering it to the workflow.
- Added an eight-second discovery deadline and a three-second tool-call deadline. A timed-out request emits `tool_timeout`. An unexpected disconnect emits `tool_unavailable`. The client closes the subprocess at backend shutdown. The bundled stdio subprocess received none of the three test credential sentinels.
- All 84 backend tests passed against temporary PostgreSQL 17.12 with warnings treated as errors. `pip check` passed. Tests covered discovery drift, unknown tools, denied or malformed requests, invalid responses, timeout recovery, a disconnected subprocess, and graceful close. The full REST/SSE fixture produced 12 events and two citations. The MCP-backed PostgreSQL approval test verified publication after a backend restart.
- Verified the offline CLI on Windows and in a Linux Docker image built with both optional extras. The container completed the MCP fixture with networking disabled. Verified that the default CLI completes without importing the MCP SDK. The integration is scoped to the repository-owned local catalog. A lost stdio session requires a backend restart, and live Groq inference remains unverified.
- Step 10 is ready for review. Step 11 is pending maintainer approval.

## 2026-11-30 · Step 11 workflow builder and templates verified

- The maintainer approved Step 11. Added `/builder` with an authenticated template and version library, a React Flow editor, keyboard-accessible dependency controls, and an inspector for graph settings. The initial node types are Catalog search and Collect evidence.
- Added server-side checks for cycles, missing or duplicate edges, invalid node configuration, worker eligibility, and tool permissions. The server converts a valid graph into a deterministic LangGraph dependency plan and uses the existing bounded executor and tool registry.
- Added migration `004_workflow_versions.sql`. PostgreSQL allocates versions transactionally and stores each graph, input schema, and template publication flag. The builder can launch any retained version. Run recovery uses its saved version and original inputs. The version library keeps up to 64 snapshots.
- All 92 backend tests passed against temporary PostgreSQL 17.12, and `pip check` passed. Integration tests verified concurrent version allocation, immutable versions after restart, launching different versions with different evidence, and restoring launch inputs before the first LangGraph checkpoint.
- The Next.js production build and typecheck passed. Chrome verified template loading, node dragging, cycle rejection, publishing, version reload, and a saved run with three completed nodes, two MCP calls, two catalog sources, and 13 execution events. Verified the editor at 390 px without page overflow.
- Step 11 is ready for local review. The builder runs authenticated, read-only catalog graphs. The public deployment was outside this step’s verification. Step 12 is pending maintainer approval.

## 2026-12-03 · Step 12 agent communication protocol verified

- The maintainer approved Step 12. Added versioned in-process envelopes with the run correlation ID, stable message IDs, sender and receiver IDs, source and destination task IDs, and hop count. The seven-hop limit follows the existing eight-task plan limit.
- The executor verifies envelopes against the worker roster and committed task dependencies before giving workers access to artifacts. It rejects malformed messages, mismatched dependencies, duplicate artifacts, and task cycles. Run events carry only handoff metadata, and the dashboard, builder, and operator console display that lineage.
- Checkpoints retain lineage with completed tasks. On resume from an older checkpoint, the executor reconstructs missing lineage from the saved plan for new handoffs. Historical events can lack handoff metadata.
- All 111 backend tests passed with warnings treated as errors against temporary PostgreSQL 17.12. `pip check`, the Next.js production build, and the TypeScript check passed. Tests verified forged envelopes, cycle and hop limits, stable IDs after restart, and recovery of older sequential and explicit-dependency checkpoints.
- Chrome verified three handoffs on the sample timeline, two in an MCP-backed parallel builder run, and three in operator diagnostics before approval. Verification was local and used deterministic model fixtures. Live Groq inference and public deployment verification remain pending.
- Step 12 is ready for local review. Step 13 is pending maintainer approval.

## 2026-12-03 · Step 13 guardrails, model fallback and token budgets verified

- The maintainer approved Step 13. Added terminal policy errors for invalid or oversized model data and task artifacts. The decision brief separates system instructions from run data. The tool registry requires explicit read-only registration as well as agent and task allowlisting. The executor checks artifact size before committing output and before delivering a dependency to another worker.
- Added a fresh 24,000-token budget to each live decision-brief run. Each attempt reserves estimated prompt and schema tokens plus a 1,024-completion-token cap. Valid provider usage settles the reservation. Missing or inconsistent usage, failed requests, and cancellation retain the full reservation. The prompt estimate uses UTF-8 size and a framing allowance. Live budget state exists for the local CLI execution.
- Restricted live configuration to GPT-OSS 20B and 120B, both listed on Groq Free with structured output and local tool calling. The optional fallback handles transient provider errors and unavailable models and reserves its own capacity. Policy, authentication, and response-validation failures are terminal. Model usage and fallback events carry the selected model ID.
- All 127 backend tests passed with warnings treated as errors against temporary PostgreSQL 17.12. Tests used a mocked Groq HTTP transport for fallback, rejected requests, missing or inconsistent usage, concurrent reservations, cancellation, and budget exhaustion. Tests also covered untrusted catalog text, writable tool denial, and oversized handoff artifacts. `pip check`, the Next.js production build, and TypeScript passed.
- Both offline CLI transports produced the same two expected citations. Chrome verified local dashboard, MCP-backed builder, and operator approval flows. Live Groq calls and a public rollout remain unverified.
- Step 13 is ready for local review. Step 14 is pending maintainer approval.

## 2026-12-03 · Step 14 evaluation and benchmarking verified

- The maintainer approved Step 14. Added decision-brief dataset v1 with six cases and explicit expectations for termination, routing, tool outcome, retrieved evidence, and published citations. Three cases exercise successful briefs and three exercise expected failures.
- Added `python -m agentmesh.evaluation` and a single-agent baseline that searches and drafts through the same catalog and citation checks as the AgentMesh workflow. The two variants receive the same requests. AgentMesh has additional planning, routing, and review stages. Fixture responses are scripted separately from the dataset expectations.
- The JSON report records the dataset hash, settings, sample counts, execution time, logical model calls, failed expectations, and provider token observations. Fixture mode is the default. Live mode requires one supported case, uses the same Groq model for both variants, and disables fallback.
- Ran five repetitions of all six fixture cases from an installed wheel on Windows 11 AMD64 with Python 3.12.1 and LangGraph 1.2.24. Each variant passed 30 of 30 runs, including 15 expected rejections. AgentMesh made 95 logical model calls with a 5.380 ms median and the single-agent baseline made 50 with a 0.544 ms median. These times measure local execution with scripted model responses. Provider token usage was unavailable.
- The installed wheel reproduced the source checkout's dataset fingerprint, outcomes, call counts, routes, tools, evidence, and citations. All 134 backend tests passed against temporary PostgreSQL 17.12 with warnings treated as errors. `pip check` passed. Tests verified expectation misses, rejection of invalid live selections, and partial usage reporting with a mocked Groq transport.
- Live measurements remain pending because this session had no Groq key. Step 14 is ready for review. Step 15 is pending maintainer approval.

## 2026-12-03 · Step 15 testing and release rehearsal verified locally

- The maintainer approved Step 15. Added a GitHub Actions workflow for a standard Ubuntu runner with disposable PostgreSQL, SHA-pinned actions, read-only repository access, backend tests, Next.js build and typecheck, Chromium tests, and a fixture release-image smoke check. The workflow needs no deploy credentials or LLM keys.
- Added regression coverage for invalid and terminal SSE cursors, parallel fan-in with unequal lineage depths, the mobile dashboard, authenticated approval, and publishing and running a parallel MCP workflow. Confirmed the first browser run exposed an overly broad alert selector and fixed it. All three Chromium tests passed from the clean source export.
- Actionlint passed. The clean Next.js build and typecheck passed. All 136 backend tests and `pip check` passed on Linux with Python 3.12.16 and PostgreSQL 17.12, with test warnings treated as errors.
- Fixed the Docker build allowlist to package the evaluation dataset. The candidate Linux image passed all six fixture benchmark cases for both variants with networking disabled. The candidate then passed the public API smoke with V3 handoffs on a loopback port. Replacing it on that port with the image rebuilt from `b9fb368` passed the legacy fixture smoke with 12 events, replay after event 3, and two citations.
- The existing public dashboard returned HTTP 200. The existing V1 API became reachable after 22.7 seconds in this check and completed one fixture with 12 events and two citations. Added [release gates, rollback steps, and a portfolio walkthrough](docs/RELEASE.md).
- The private repository's remote `main` was verified at `b9fb368`. The candidate is ready for review. GitHub-hosted CI and a public V3 rollout require publication of the candidate.

## 2026-12-03 · V3 public fixture release verified

- The maintainer merged [PR #1](https://github.com/adityakharat22/agentmesh/pull/1) and approved the release. Verified that the merged source tree matches the reviewed candidate. [GitHub Actions on the merged commit](https://github.com/adityakharat22/agentmesh/actions/runs/47149195418) passed for `f3cca512147240865ef21af9352984c11ac1d67f`.
- Deployed that exact commit to the existing Render Free service. The live deployment is `dep-dc8pfq0n74is73a6kk3g` and the previous deployment is `dep-dc5sjs6c6qcc73a9g2pg`. Verified the public fixture configuration, CORS, authenticated SSE replay after event 3, three handoffs, and two citations. [Render service](https://dashboard.render.com/web/srv-dc5sjrmc6qcc73a9g1t0)
- Built and verified a staged frontend from the merged commit on Vercel Hobby and promoted `dpl_7RhBRkw4UcC4gcyPaqaGm9uFU4oA`. The previous production deployment is `dpl_5uAWZdECtqKfpryG1ZTyPSwuidfq`. Revoked the automation bypass created by the authenticated preview check and verified Vercel Authentication was active.
- The promoted dashboard returned HTTP 200 in signed-out Chromium. A complete sample showed 12 events, three agent handoffs, and the two expected citations. The public demo uses deterministic model responses and the local catalog. [Public dashboard](https://agentmesh-three-lemon.vercel.app)

## 2026-12-04 · Live Groq decision brief verified

- Ran one live `cache-strategies` decision brief locally on Windows with Python 3.12.1 and the in-process catalog. The run used Groq Free with `openai/gpt-oss-20b`, temperature 0, low reasoning effort, a 1,024-token completion cap per request, a 24,000-token run budget, and fallback disabled.
- The research, writing, and review agents completed. One catalog search succeeded. The reviewed brief cited `cache-aside`, `write-through`, and `cache-expiry`. The run had no provider errors.
- End-to-end wall time was 4.330 seconds for this single sample. Groq reported 2,776 tokens across four responses. These measurements describe the live workflow smoke check. The paired benchmark results above use offline fixtures.
