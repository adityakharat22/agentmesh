export const API_URL = (process.env.NEXT_PUBLIC_AGENTMESH_API_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");
const RUNS_URL = `${API_URL}/api/v1/runs`;
export const API_STARTUP_TIMEOUT_MS = 90_000;
const CATALOG_RETRY_DELAYS = [0, 1000, 2000, 4000, 8000, 10000, 10000, 10000, 10000];

export type RunStatus = "queued" | "running" | "awaiting_approval" | "succeeded" | "failed";

export interface Workflow {
  id: string;
  version: number;
  title: string;
  description: string;
  sample_id: string;
  sample_request: string;
  mode: "fixture";
}

export interface RunHandle {
  run_id: string;
  access_token: string;
  status: "queued";
}

export interface AgentHandoff {
  version: "1";
  correlation_id: string;
  message_id: string;
  sender_agent_id: string;
  receiver_agent_id: string;
  source_task_id: string;
  task_id: string;
  hop: number;
}

export interface RunEvent {
  run_id: string;
  sequence: number;
  timestamp: string;
  type: "run_queued" | "run_started" | "plan_started" | "plan_completed" | "task_started"
    | "task_completed" | "tool_completed" | "run_succeeded" | "run_failed"
    | "plan_failed" | "task_failed" | "tool_failed" | "model_usage" | "model_fallback"
    | "approval_requested" | "approval_approved" | "approval_rejected" | "approval_expired";
  task_id: string | null;
  capability_id: string | null;
  agent_id: string | null;
  eligible_agent_ids: string[];
  tool_id: string | null;
  source_count: number | null;
  error_code: string | null;
  duration_ms?: number | null;
  input_tokens?: number | null;
  output_tokens?: number | null;
  total_tokens?: number | null;
  handoffs?: AgentHandoff[];
  model_id?: string | null;
}

export interface RunSnapshot {
  run_id: string;
  workflow_id?: string;
  workflow_version?: number;
  status: RunStatus;
  events: RunEvent[];
  brief: { summary: string; comparison: string; recommendation: string; cited_source_ids: string[] } | null;
  sources: { source_id: string; title: string }[];
  error: { code: string; message: string } | null;
  catalog?: { catalog_version: number; excerpts: { source_id: string; title: string; excerpt: string }[] } | null;
}

class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

export async function requireResponse(response: Response): Promise<Response> {
  if (response.ok) return response;
  const error = await response.json().catch(() => null);
  const detail = typeof error?.detail === "string" ? error.detail : "The run API is unavailable.";
  throw new ApiError(response.status, detail);
}

function pause(delay: number, signal: AbortSignal): Promise<void> {
  if (!delay || signal.aborted) return Promise.resolve();
  return new Promise((resolve) => {
    const finish = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", finish);
      resolve();
    };
    const timer = setTimeout(finish, delay);
    signal.addEventListener("abort", finish, { once: true });
  });
}

export async function listWorkflows(signal: AbortSignal): Promise<Workflow[]> {
  for (const delay of CATALOG_RETRY_DELAYS) {
    await pause(delay, signal);
    signal.throwIfAborted();
    try {
      const response = await requireResponse(await fetch(`${API_URL}/api/v1/workflows`, {
        signal: AbortSignal.any([signal, AbortSignal.timeout(10_000)]),
        cache: "no-store",
      }));
      return await response.json();
    } catch (error) {
      if (error instanceof ApiError && ![502, 503, 504].includes(error.status)) throw error;
    }
  }
  throw new Error("The run API is unavailable.");
}

export async function launchRun(workflow: Workflow): Promise<RunHandle> {
  const response = await requireResponse(await fetch(RUNS_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      workflow_id: workflow.id,
      workflow_version: workflow.version,
      sample_id: workflow.sample_id,
    }),
    signal: AbortSignal.timeout(8000),
  }));
  return response.json();
}

async function readEvents(
  run: RunHandle,
  after: number,
  signal: AbortSignal,
  onEvent: (event: RunEvent) => void,
) {
  const response = await requireResponse(await fetch(`${RUNS_URL}/${run.run_id}/events`, {
    headers: { Authorization: `Bearer ${run.access_token}`, "Last-Event-ID": String(after) },
    signal: AbortSignal.any([signal, AbortSignal.timeout(7000)]),
  }));
  const reader = response.body?.pipeThrough(new TextDecoderStream()).getReader();
  if (!reader) return;
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) return;
      buffer += value;
      let boundary: RegExpMatchArray | null;
      while ((boundary = buffer.match(/\r?\n\r?\n/)) !== null) {
        const frame = buffer.slice(0, boundary.index);
        buffer = buffer.slice((boundary.index ?? 0) + boundary[0].length);
        const data = frame.split(/\r?\n/)
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).trimStart())
          .join("\n");
        if (data) onEvent(JSON.parse(data) as RunEvent);
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

export async function followRun(
  run: RunHandle,
  signal: AbortSignal,
  onEvent: (event: RunEvent) => void,
  onSnapshot: (snapshot: RunSnapshot) => void,
) {
  let lastSequence = 0;
  for (let attempt = 0; attempt < 4 && !signal.aborted; attempt++) {
    try {
      await readEvents(run, lastSequence, signal, (event) => {
        if (event.sequence <= lastSequence) return;
        lastSequence = event.sequence;
        onEvent(event);
      });
    } catch {
      if (signal.aborted) return;
    }

    try {
      const response = await requireResponse(await fetch(`${RUNS_URL}/${run.run_id}`, {
        headers: { Authorization: `Bearer ${run.access_token}` },
        signal: AbortSignal.any([signal, AbortSignal.timeout(5000)]),
      }));
      const snapshot: RunSnapshot = await response.json();
      if (signal.aborted) return;
      onSnapshot(snapshot);
      if (snapshot.status === "succeeded" || snapshot.status === "failed") return;
      lastSequence = Math.max(lastSequence, snapshot.events.at(-1)?.sequence ?? 0);
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof ApiError && error.status === 404) throw error;
    }
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  if (!signal.aborted) throw new Error("The event stream is unavailable. Try launching the sample again.");
}
