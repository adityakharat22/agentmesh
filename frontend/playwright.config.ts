import { randomBytes } from "node:crypto";
import { resolve } from "node:path";
import { defineConfig } from "@playwright/test";

const databaseUrl = process.env.AGENTMESH_E2E_DATABASE_URL;
if (!databaseUrl) {
  throw new Error("Set AGENTMESH_E2E_DATABASE_URL to the dedicated local agentmesh_browser database.");
}
const database = new URL(databaseUrl);
if (!["127.0.0.1", "localhost", "[::1]"].includes(database.hostname) || database.pathname !== "/agentmesh_browser") {
  throw new Error("Browser tests require the dedicated local agentmesh_browser database.");
}

const token = (process.env.AGENTMESH_E2E_OPERATOR_TOKEN ??= randomBytes(32).toString("hex"));
const origin = "http://127.0.0.1:3000";
const python = process.env.AGENTMESH_E2E_PYTHON ?? "python";

export default defineConfig({
  testDir: "./e2e",
  timeout: 45_000,
  expect: { timeout: 16_000 },
  workers: 1,
  forbidOnly: !!process.env.CI,
  reporter: "line",
  use: { baseURL: origin, browserName: "chromium" },
  webServer: [
    {
      command: `"${python}" -m uvicorn agentmesh.main:app --host 127.0.0.1 --port 8000 --loop asyncio:SelectorEventLoop`,
      cwd: resolve(__dirname, ".."),
      url: "http://127.0.0.1:8000/health",
      timeout: 30_000,
      env: {
        DATABASE_URL: databaseUrl,
        AGENTMESH_OPERATOR_TOKEN: token,
        AGENTMESH_FRONTEND_ORIGIN: origin,
        AGENTMESH_CATALOG_TRANSPORT: "mcp",
        LANGSMITH_TRACING: "false",
        LANGCHAIN_TRACING_V2: "false",
      },
    },
    {
      command: "npm run start -- --hostname 127.0.0.1 --port 3000",
      cwd: __dirname,
      url: origin,
      timeout: 30_000,
      env: { NEXT_TELEMETRY_DISABLED: "1" },
    },
  ],
});
