# AgentMesh development roadmap

Plan for roughly 10–16 weeks at 8–12 focused hours per week. Provider setup, deployment troubleshooting, and review may extend the schedule. Proceed in the order listed. Every numbered step ends with verification, a [PROGRESS.md](PROGRESS.md) update, and maintainer approval before the next step starts.

## Milestone 1 · V1 runnable public demo

**Estimate:** 3–5 weeks. **Exit:** a reviewer can open the public dashboard, run a fixture-backed example, and inspect route decisions, tool events, and the resulting brief. The maintainer can run the same workflow with Groq locally.

| Step and module | Implementation substeps | Review evidence |
| --- | --- | --- |
| **1. Project initialization and environment setup** | 1.1 Inspect the workspace and write the five project documents. 1.2 Initialize local Git, add secret and generated-file ignores, and verify Python 3.12 and Node/npm. 1.3 Set up a Python virtual environment, dependency manifest and FastAPI liveness endpoint. 1.4 Run the health smoke test and document setup. | A clean Python environment installs the project and Pytest verifies `GET /health` returns 200 with the expected liveness payload. Review the local repo state and setup commands. |
| **2. Agent and workflow registry** | 2.1 Model agent, capability, tool reference, and versioned workflow definitions with Pydantic. 2.2 Load developer-owned definitions at startup and supply sample roles. 2.3 Reject duplicate IDs, unknown references, and invalid configuration. | Load valid definitions and verify informative errors for invalid fixtures. |
| **3. Sequential execution and dynamic routing** | 3.1 Model shared run state and implement a small LangGraph state graph. 3.2 Add a typed planner contract and supervisor progression. 3.3 Route by capability and eligibility with stable tie-breaking and a step limit. | A fake planner runs a multi-step plan. Verify ties, missing capabilities, bad plans and termination. |
| **4. Model adapter, tool calling and first workflow** | 4.1 Connect a configurable Groq model via LangChain and keep deterministic doubles. 4.2 Register typed read-only catalog tools and enforce per-agent allowlists. 4.3 Assemble the decision brief workflow and verify that output cites retrieved source IDs. | Fixture integration verifies the complete run and tool rejection. An explicit bounded local smoke run separately verifies Groq credentials and model compatibility. |
| **5. Runs API and execution visualization** | 5.1 Expose launch and status endpoints backed by bounded in-memory run state. 5.2 Publish sanitized SSE progress and reconnect information. 5.3 Add the Next.js and Tailwind dashboard with React Flow and an event timeline. | Public fixture inputs complete through the UI. Check failure states, stream reconnect, expired runs, and rate-limit behavior. |
| **6. Free-tier public deployment** | 6.1 Build and smoke-test the backend Docker image. 6.2 Deploy the API on Render Free and the dashboard on Vercel Hobby. 6.3 Verify policies, quotas, and deployed request, stream, and result flow from a clean browser session. 6.4 Document demo URLs and show the fixture label. | A recruiter can load the public link and inspect a complete demo run. Record cold-start observations and verify public requests use no Groq quota. |

## Milestone 2 · V2 durable execution and authoring

**Estimate:** 4–6 weeks. **Exit:** a saved graph executes bounded parallel work, uses an approved MCP tool, and can resume from persisted state after an approval or simulated interruption.

| Step and module | Implementation substeps | Review evidence |
| --- | --- | --- |
| **7. PostgreSQL and checkpoints** | 7.1 Add local Postgres via Docker and versioned migrations. 7.2 Store run and event records and configure the async LangGraph checkpoint adapter. 7.3 Connect Supabase Free, bound the pool, and define retention and cleanup. | Restart the backend and restore a known run and checkpoint. Check migrations and database-unavailable behavior. |
| **8. Parallel execution and recovery** | 8.1 Add bounded fan-out and deterministic fan-in with explicit reducers. 8.2 Add timeouts, error classification, backoff, and retry limits. 8.3 Guard against overlapping resumes and document replay and side-effect behavior. | Verify concurrency bounds, stable merge results, partial failure recovery, and no duplicate effect in a replay test. |
| **9. Human approval and run observability** | 9.1 Add authenticated operator decisions, approval expiry, audit records, and checkpoint resume. 9.2 Emit correlated logs and capture node latency, tool outcomes and provider-reported token usage. 9.3 Add an operator view for decisions and diagnostics. | Test approve, reject, duplicate decisions and resuming after restart. Show observed timing and usage without revealing sensitive payloads. |
| **10. MCP integration** | 10.1 Add an MCP Python SDK client and a small local read-only server. 10.2 Discover allowlisted tool schemas and register approved tools. 10.3 Apply execution timeouts and close transport sessions cleanly. | Call a tool through the full registry path. Handle unknown tools, timeouts, and a disconnected server. |
| **11. Visual workflow builder and templates** | 11.1 Edit nodes and edges in React Flow. 11.2 Validate structure, configuration and policies on the server. 11.3 Save immutable workflow versions and publish reusable templates with input schemas. | Load a template, edit and validate it, save a new version, and launch a run. Show how invalid graphs are rejected. |

## Milestone 3 · V3 policy, evaluation and release engineering

**Estimate:** 3–5 weeks. **Exit:** a documented suite measures behavior against a reproducible baseline, verifies policy boundaries, and runs in GitHub Actions.

| Step and module | Implementation substeps | Review evidence |
| --- | --- | --- |
| **12. Agent communication protocol** | 12.1 Add a versioned in-process message envelope with sender, receiver, correlation and task IDs. 12.2 Validate handoffs and cap hops. 12.3 Display handoff lineage in run events. | Trace a handoff end to end and reject malformed or cyclic exchanges. |
| **13. Guardrails, model fallback and token budgets** | 13.1 Enforce policy before model, tool and handoff execution. 13.2 Reserve per-run token budgets and reconcile observed usage. 13.3 Add explicit fallback between currently supported Groq Free models with equivalent capabilities and keep policy failures terminal. | Exercise denied tools, untrusted content, unavailable models, missing usage and budget exhaustion. |
| **14. Evaluation and benchmarking** | 14.1 Version a small dataset and expected routing, tool and evidence outcomes. 14.2 Compare the platform to a single-model baseline on the same workload. 14.3 Record model, settings, sample counts, seeds where applicable, failures, elapsed time and observed token usage. | Reproduce a fixture-mode run and report real live measurements only when available. Distinguish fixture timing from provider latency and mark missing observations. |
| **15. Testing and CI/CD** | 15.1 Expand API, graph and browser regression tests. 15.2 Run backend tests and frontend checks on standard GitHub Actions runners. 15.3 Document release gates, deployment and rollback, and prepare the portfolio walkthrough. | CI passes from a clean checkout without cloud credentials. Exercise a release and record the rollback procedure. |
