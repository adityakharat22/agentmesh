"use client";

import { Background, Controls, Handle, Position, ReactFlow } from "@xyflow/react";
import type { Connection, Edge, Node, NodeProps, OnEdgesChange, OnNodesChange } from "@xyflow/react";
import { Layers3, Search } from "lucide-react";
import type { NodeKind, WorkflowDraft, WorkflowEdge } from "../../lib/builder";
import type { RunEvent } from "../../lib/runs";

type NodeStatus = "running" | "done" | "failed";
export type EditorNode = Node<{ label: string; kind: NodeKind; queryOverride: string | null; status?: NodeStatus }, "workflow">;
export const nodeKinds: Record<NodeKind, string> = { "catalog-search": "Catalog search", "collect-evidence": "Collect evidence" };

export function editorNodes(graph: WorkflowDraft): EditorNode[] {
  return graph.nodes.map((node) => ({
    id: node.id, type: "workflow", position: { x: node.x, y: node.y },
    data: { label: node.label, kind: node.kind, queryOverride: node.query_override },
  }));
}

export function editorEdge({ source, target }: WorkflowEdge): Edge {
  return { id: `${source}:${target}`, source, target, type: "smoothstep" };
}

function WorkflowCard({ data, selected }: NodeProps<EditorNode>) {
  const Icon = data.kind === "catalog-search" ? Search : Layers3;
  return (
    <div className={`builder-node ${selected ? "builder-node--selected" : ""}`} data-status={data.status}>
      <Handle type="target" position={Position.Left} />
      <div className="node-icon"><Icon size={16} aria-hidden="true" /></div>
      <div className="min-w-0">
        <strong className="line-clamp-2 text-sm [overflow-wrap:anywhere]" title={data.label}>{data.label}</strong>
        <span className="block text-xs text-[var(--muted)]">{nodeKinds[data.kind]}</span>
      </div>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

const nodeTypes = { workflow: WorkflowCard };
const fitOptions = { padding: 20, maxZoom: 1 };
const edgeOptions = { style: { stroke: "#669b91", strokeWidth: 1.75 } };

export function BuilderCanvas({ nodes, edges, events, onNodesChange, onEdgesChange, onConnect, onSelectNode, onDeleteNodes, disabled }: {
  nodes: EditorNode[]; edges: Edge[]; events: RunEvent[]; onNodesChange: OnNodesChange<EditorNode>;
  onEdgesChange: OnEdgesChange; onConnect: (connection: Connection) => void; onSelectNode: (id: string) => void;
  onDeleteNodes: (nodes: EditorNode[]) => void; disabled: boolean;
}) {
  const statuses = new Map<string, NodeStatus>();
  for (const event of events) {
    if (event.task_id && event.type === "task_started") statuses.set(event.task_id, "running");
    if (event.task_id && event.type === "task_completed") statuses.set(event.task_id, "done");
    if (event.task_id && event.type === "task_failed") statuses.set(event.task_id, "failed");
  }
  const visibleNodes = events.length ? nodes.map((node) => ({
    ...node, data: { ...node.data, status: statuses.get(node.id) },
  })) : nodes;
  return (
    <div className="builder-canvas" aria-label="Editable workflow graph">
      <ReactFlow<EditorNode, Edge>
        nodes={visibleNodes} edges={edges} nodeTypes={nodeTypes}
        onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect}
        onNodeClick={(_, node) => onSelectNode(node.id)} onNodesDelete={onDeleteNodes}
        defaultEdgeOptions={edgeOptions} nodesDraggable={!disabled} nodesConnectable={!disabled}
        deleteKeyCode={disabled ? null : ["Delete", "Backspace"]} forceColorMode="dark" fitView fitViewOptions={fitOptions}
        minZoom={0.25} maxZoom={1.8}
      >
        <Background color="#2b4143" gap={22} size={1.1} />
        <Controls showInteractive={false} />
      </ReactFlow>
      {nodes.length === 0 && <p className="pointer-events-none absolute inset-x-4 top-8 text-center text-sm text-[var(--muted)]">
        Add a node or load a template.
      </p>}
    </div>
  );
}
