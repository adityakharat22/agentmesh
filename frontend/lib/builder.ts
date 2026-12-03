import { operatorApi } from "./operator";
import type { RunHandle } from "./runs";

export type NodeKind = "catalog-search" | "collect-evidence";
export type WorkflowInputs = { query: string; limit: number };
export type WorkflowNode = {
  id: string; label: string; kind: NodeKind; x: number; y: number; query_override: string | null;
};
export type WorkflowEdge = { source: string; target: string };
export type WorkflowDraft = {
  workflow_id: string; title: string; max_parallel_tasks: number;
  nodes: WorkflowNode[]; edges: WorkflowEdge[]; example_inputs: WorkflowInputs;
};
export type WorkflowVersion = {
  graph: WorkflowDraft; input_schema: WorkflowInputSchema; version: number; created_at: string; published_as_template: boolean;
};
type WorkflowInputSchema = { required?: string[]; properties: Record<string, { type: string; minimum?: number; maximum?: number; maxLength?: number }> };
export type WorkflowTemplate = {
  template_id: string; name: string; graph: WorkflowDraft; input_schema: WorkflowInputSchema;
};
export type WorkflowValidation = { valid: boolean; issues: string[] };

export function listTemplates(token: string) {
  return operatorApi<WorkflowTemplate[]>(token, "/builder/templates");
}

export function listVersions(token: string) {
  return operatorApi<WorkflowVersion[]>(token, "/builder/workflows");
}

export function validateGraph(token: string, graph: WorkflowDraft) {
  return operatorApi<WorkflowValidation>(token, "/builder/validate", { method: "POST", body: graph });
}

export function saveVersion(token: string, graph: WorkflowDraft, publish: boolean) {
  return operatorApi<WorkflowVersion>(token, "/builder/workflows", {
    method: "POST", body: { graph, publish_as_template: publish },
  });
}

export function launchVersion(token: string, saved: WorkflowVersion, inputs: WorkflowInputs) {
  return operatorApi<RunHandle>(token, `/builder/workflows/${encodeURIComponent(saved.graph.workflow_id)}/${saved.version}/runs`, {
    method: "POST", body: { inputs },
  });
}
