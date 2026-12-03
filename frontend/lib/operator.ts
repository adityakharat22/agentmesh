import { API_URL, requireResponse, type RunSnapshot, type RunStatus } from "./runs";

export type ApprovalChoice = "approve" | "reject";

export interface OperatorRunSummary {
  run_id: string;
  status: RunStatus;
  created_at: string;
}

export interface OperatorRunDetail {
  run: RunSnapshot;
  candidate: RunSnapshot["brief"];
  approval: {
    expires_at: string;
    decided_at: string | null;
    decision: "approved" | "rejected" | "expired" | null;
    actor: "operator" | "system" | null;
  } | null;
}

export async function operatorRequest<T>(
  token: string, path = "", options: { method?: "POST"; decision?: ApprovalChoice; signal?: AbortSignal } = {},
): Promise<T> {
  const { method, decision, signal } = options;
  return operatorApi(token, `/runs${path}`, { method, body: decision ? { decision } : undefined, signal });
}

export async function operatorApi<T>(
  token: string, path: string, options: { method?: "POST"; body?: object; signal?: AbortSignal } = {},
): Promise<T> {
  const { method, body, signal } = options;
  const headers = new Headers({ Authorization: `Bearer ${token}` });
  if (body) headers.set("Content-Type", "application/json");
  const timeout = AbortSignal.timeout(10_000);
  const response = await requireResponse(await fetch(`${API_URL}/api/v1/operator${path}`, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
    redirect: "error",
    signal: signal ? AbortSignal.any([timeout, signal]) : timeout,
  }));
  return response.json() as Promise<T>;
}
