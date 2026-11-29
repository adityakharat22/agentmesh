"use client";

import { Background, Controls, Handle, Position, ReactFlow } from "@xyflow/react";
import type { Edge, Node, NodeProps } from "@xyflow/react";
import { FilePenLine, GitBranch, Library, Search, ShieldCheck } from "lucide-react";
import { createContext, useContext, useEffect, useMemo, useState } from "react";

import type { RunEvent } from "../../lib/runs";

const stages = [
  { id: "plan", label: "Plan", Icon: GitBranch },
  { id: "research-catalog", label: "Research", Icon: Search },
  { id: "draft-brief", label: "Draft", Icon: FilePenLine },
  { id: "review-brief", label: "Review", Icon: ShieldCheck },
  { id: "search-catalog", label: "Catalog search", Icon: Library },
];

type StageStatus = "pending" | "running" | "done" | "failed";
type StageRuntime = { status: StageStatus; agent?: string | null };
const StageRuntimeContext = createContext<ReadonlyMap<string, StageRuntime>>(new Map());

type StageNode = Node<{
  stage: (typeof stages)[number];
  compact: boolean;
}, "stage">;

const stageStatus: Record<StageStatus, string> = {
  pending: "Pending",
  running: "Running",
  done: "Complete",
  failed: "Failed",
};

function StageCard({ data }: NodeProps<StageNode>) {
  const { Icon, id, label } = data.stage;
  const runtime = useContext(StageRuntimeContext);
  const status = runtime.get(id)?.status ?? "pending";
  const agent = runtime.get(id)?.agent;
  const tool = id === "search-catalog";
  const usesTopHandle = tool ? !data.compact : data.compact;
  return (
    <div className={`graph-node graph-node--${status}${tool ? " graph-node--tool" : ""}`}>
      {id !== "plan" && (
        <Handle type="target" position={usesTopHandle ? Position.Top : Position.Left} />
      )}
      <span className="node-icon"><Icon size={16} aria-hidden="true" /></span>
      <div className="node-body">
        <strong>{label}</strong>
        <span>{agent ?? stageStatus[status]}</span>
      </div>
      <span className="node-indicator" role="img" aria-label={stageStatus[status]} title={stageStatus[status]} />
      {!tool && id !== "review-brief" && (
        <Handle type="source" position={data.compact ? Position.Bottom : Position.Right} />
      )}
      {id === "research-catalog" && (
        <Handle id="tool" type="source" position={data.compact ? Position.Right : Position.Bottom} />
      )}
    </div>
  );
}

const nodeTypes = { stage: StageCard };
const fitOptions = { padding: "12%", maxZoom: 1.05 } as const;

function runtimeFromEvents(events: RunEvent[]): ReadonlyMap<string, StageRuntime> {
  const runtime = new Map<string, StageRuntime>();
  for (const event of events) {
    if (event.type === "plan_started" || event.type === "plan_completed") {
      runtime.set("plan", { status: event.type === "plan_started" ? "running" : "done", agent: event.agent_id });
    } else if (event.type === "task_started" || event.type === "task_completed") {
      if (event.capability_id) runtime.set(event.capability_id, {
        status: event.type === "task_started" ? "running" : "done", agent: event.agent_id,
      });
    } else if (event.type === "tool_completed" && event.tool_id) {
      runtime.set(event.tool_id, { status: "done" });
    } else if (event.type === "run_failed") {
      for (const [id, stage] of runtime) {
        if (stage.status === "running") runtime.set(id, { ...stage, status: "failed" });
      }
    }
  }
  return runtime;
}

function layoutNodes(compact: boolean): StageNode[] {
  return stages.map((stage, index) => ({
    id: stage.id,
    type: "stage",
    draggable: false,
    position: index === 4
      ? (compact ? { x: 193, y: 91 } : { x: 192, y: 122 })
      : (compact ? { x: 0, y: index * 91 } : { x: index * 192, y: 0 }),
    data: { stage, compact },
  }));
}

function layoutEdges(runtime: ReadonlyMap<string, StageRuntime>): Edge[] {
  const connections = [
    ["plan", "research-catalog"], ["research-catalog", "draft-brief"],
    ["draft-brief", "review-brief"], ["research-catalog", "search-catalog"],
  ];
  return connections.map(([source, target]) => {
    const tool = target === "search-catalog";
    const status = runtime.get(target)?.status;
    return {
      id: `${source}-${target}`, source, target, sourceHandle: tool ? "tool" : undefined,
      type: "smoothstep",
      animated: status === "running",
      style: {
        stroke: status === "done" || status === "running" ? "#52ddb3" : "#41575b",
        strokeWidth: 1.55,
        strokeDasharray: tool ? "4 5" : undefined,
      },
    };
  });
}

export function ExecutionGraph({ events }: { events: RunEvent[] }) {
  const [compact, setCompact] = useState(false);

  useEffect(() => {
    const query = window.matchMedia("(max-width: 680px)");
    const update = () => setCompact(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);

  const nodes = useMemo(() => layoutNodes(compact), [compact]);
  const runtime = useMemo(() => runtimeFromEvents(events), [events]);
  const edges = useMemo(() => layoutEdges(runtime), [runtime]);
  return (
    <StageRuntimeContext.Provider value={runtime}>
      <div className="flow-canvas" aria-label="Workflow execution graph">
        <ReactFlow key={String(compact)} nodes={nodes} edges={edges} nodeTypes={nodeTypes}
          fitView fitViewOptions={fitOptions} forceColorMode="dark" minZoom={0.25} maxZoom={1.7}
          nodesConnectable={false} elementsSelectable={false} panOnDrag zoomOnScroll={false}>
          <Background gap={18} size={1.2} color="#263c3e" />
          <Controls showInteractive={false} position="bottom-left" />
        </ReactFlow>
      </div>
    </StageRuntimeContext.Provider>
  );
}
