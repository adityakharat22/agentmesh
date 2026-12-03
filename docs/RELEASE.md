# AgentMesh release and rollback

The production demo uses the decision-brief fixture and an in-memory backend on Render Free. Vercel Hobby serves the dashboard. PostgreSQL, MCP, operator approval, and the workflow builder are verified locally with the richer test configuration.

## Release gates

1. Start from a clean checkout of the candidate commit. Verify that **AgentMesh CI** passes for that exact SHA. The workflow runs the backend suite against disposable PostgreSQL, builds and type-checks Next.js, runs the Chromium suite against the built dashboard, and checks the standalone Docker image.
2. Record the candidate SHA, the last known good Render deploy and Vercel production deployment IDs, and the public API and dashboard origins. Keep the repository private and use the existing free services. GitHub Free private repositories have a standard-runner allowance, so check account usage before repeated releases. [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions)
3. Keep `AGENTMESH_FRONTEND_ORIGIN` set to the production dashboard origin in Render. Set Vercel's Production `NEXT_PUBLIC_AGENTMESH_API_URL` to the Render origin before building the dashboard. Keep the production demo in fixture mode and leave database and operator credentials out of its deployment settings.
4. Keep Render auto-deploy off. In the existing service, select **Manual Deploy → Deploy a specific commit**, use the tested SHA, and wait for **Live**. Run the API smoke check before switching the dashboard. [Render manual deployment](https://render.com/docs/deploys#manual-deploys) · [Render health checks](https://render.com/docs/health-checks)
5. Stage the dashboard from that same clean commit using `vercel deploy --prod --skip-domain` in the linked frontend project. Open the staged URL to check that the dashboard renders, signing in if deployment protection is active. The full fixture is verified from the local CI browser and again on the allowlisted production origin. Promote the staged deployment built with Production variables. [Vercel manual promotion](https://vercel.com/docs/deployments/promoting-a-deployment)
6. Open the production dashboard in a fresh browser session after promotion. Run one sample and verify the timeline, handoffs, and the two citations. Check the existing API smoke again with the V3 flag and record the deployed IDs, elapsed health-check time, and result.

```powershell
.\.venv\Scripts\python.exe scripts/smoke_deployment.py `
  --api-url https://agentmesh-api-zbzk.onrender.com `
  --origin https://agentmesh-three-lemon.vercel.app --require-handoffs
```

The smoke check verifies CORS, authorization, delivery of three SSE events, replay from that cursor, and the terminal snapshot. The V3 flag also verifies handoff lineage. The public HTTP smoke consumes one fixture run.

## Rollback procedure

1. Compare the failing deployment IDs with the recorded release and known good pair. Confirm the earlier backend still serves the browser contract. For a dashboard regression, use **Instant Rollback** in the Vercel project to restore the immediately previous production deployment on Hobby. It restores the earlier build and its embedded API origin. After the fix, promote a verified deployment to resume normal assignment. [Vercel Instant Rollback](https://vercel.com/docs/instant-rollback)
2. For an API regression, open the existing Render service's deploy history and roll back to the recorded build while it is retained. If it is unavailable, manually deploy the recorded commit. Wait for **Live** and check that auto-deploy is off. [Render rollbacks](https://render.com/docs/rollbacks) · [Render specific commit deploys](https://render.com/docs/deploys#deploying-a-specific-commit)
3. Rerun the API smoke and the browser sample against the restored pair. Use the V3 flag only when that release supports handoffs. The in-memory demo starts fresh when the API instance is replaced. For a future durable release, verify the old application against the current database schema and handle data recovery independently.

The local rehearsal uses the same smoke script for the candidate container and for the documented V1 revision `b9fb368`, with both images using the same loopback API endpoint. This exercises release compatibility and rollback without affecting hosted traffic.

## Run the browser checks locally

Install the Python development, PostgreSQL, and MCP extras. With the Compose database running, create the dedicated browser database once. With the shell's local PostgreSQL password already set, run the following from the repository root.

```powershell
.\.venv\Scripts\python.exe -m pip install ".[dev,postgres,mcp]"
docker compose exec postgres createdb -U agentmesh agentmesh_browser
$agentmeshBrowserPassword = [Uri]::EscapeDataString($env:AGENTMESH_POSTGRES_PASSWORD)
$env:AGENTMESH_E2E_DATABASE_URL = "postgresql://agentmesh:${agentmeshBrowserPassword}@127.0.0.1:55432/agentmesh_browser"
$env:AGENTMESH_E2E_PYTHON = (Resolve-Path .venv/Scripts/python.exe).Path
Push-Location frontend
npm.cmd ci
npm.cmd run build
npm.cmd run typecheck
npx.cmd playwright install chromium
npm.cmd run test:e2e
Pop-Location
```

Use a checkout built for the default loopback API origin. Playwright starts FastAPI and the built dashboard on ports `8000` and `3000` and supplies a disposable operator token.

## Portfolio walkthrough

1. Open the [public dashboard](https://agentmesh-three-lemon.vercel.app), run the fixture, and follow research, drafting, and review through the event timeline to the cited brief.
2. Run the app locally with PostgreSQL and MCP. In the builder, load **Parallel catalog comparison**, save a version, and run it. Show the two search branches and the evidence node's handoffs. In the operator console, show a brief waiting for approval and then publish it.
3. Run the [offline benchmark](../README.md#evaluate-and-benchmark-the-decision-brief). Explain the expected rejections, logical model calls, and local fixture timing. Use the CI and release checks to show how you verify the same behavior from a clean candidate.
