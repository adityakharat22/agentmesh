"use client";

import { addEdge, useEdgesState, useNodesState } from "@xyflow/react";
import type { Connection, Edge } from "@xyflow/react";
import { CheckCircle2, GitBranchPlus, Layers3, Play, Plus, Search, Trash2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { launchVersion, listTemplates, listVersions, saveVersion, validateGraph } from "../../lib/builder";
import type { NodeKind, WorkflowDraft, WorkflowInputs, WorkflowTemplate, WorkflowValidation, WorkflowVersion } from "../../lib/builder";
import { followRun } from "../../lib/runs";
import type { RunEvent, RunHandle, RunSnapshot } from "../../lib/runs";
import { HandoffLineage } from "../components/handoff-lineage";
import { BuilderCanvas, editorEdge, editorNodes, nodeKinds } from "./canvas";
import type { EditorNode } from "./canvas";

const empty: WorkflowDraft = {
  workflow_id: "my-workflow", title: "Untitled workflow", max_parallel_tasks: 1, nodes: [], edges: [],
  example_inputs: { query: "cache-aside", limit: 2 },
};
const button = "builder-button";
const primary = "builder-button builder-button--primary";
const field = "builder-field";
const panel = "builder-panel";

function graphKey(graph: WorkflowDraft) {
  return JSON.stringify([graph.workflow_id, graph.title, graph.max_parallel_tasks,
    graph.nodes.map(({ id, kind, label, x, y, query_override }) => [id, kind, label, x, y, query_override]),
    graph.edges.map(({ source, target }) => [source, target]),
  ]);
}

function RunResult({ snapshot, events, interrupted, version }: {
  snapshot: RunSnapshot | null; events: RunEvent[]; interrupted: string; version: number;
}) {
  return (
    <section className={panel} aria-labelledby="builder-run-title">
      <div className="builder-panel-header">
        <h2 id="builder-run-title">Run result · v{version}</h2>
        <span className="builder-chip" role="status">{snapshot?.status ?? (interrupted ? "Connection lost" : "Running")}</span>
      </div>
      {interrupted && <p role="alert" className="mb-3 text-sm text-[#ffc3bc]">{interrupted}</p>}
      {snapshot?.error && <p className="mb-3 text-sm text-[#ffc3bc]">{snapshot.error.message}</p>}
      {snapshot?.catalog && (
        <div className="space-y-4">
          <p className="text-sm text-[var(--muted)]">{snapshot.catalog.excerpts.length} catalog sources collected</p>
          {snapshot.catalog.excerpts.map((entry) => (
            <article key={entry.source_id} className="rounded-lg border border-[var(--border)] p-3.5">
              <h3 className="text-sm font-semibold">{entry.title}</h3>
              <p className="mt-1 text-xs text-[var(--muted)]">{entry.excerpt}</p>
              <code className="mt-2 block text-xs text-[var(--accent)]">{entry.source_id}</code>
            </article>
          ))}
        </div>
      )}
      {events.length > 0 && <details className="mt-4 text-sm text-[var(--muted)]">
        <summary className="cursor-pointer">Execution events ({events.length})</summary>
        <ol className="mt-2 space-y-1 font-mono text-xs">
          {events.map((event) => <li key={event.sequence}>
            {event.type.replaceAll("_", " ")}{event.task_id ? ` · ${event.task_id}` : ""}
            <HandoffLineage handoffs={event.handoffs} />
          </li>)}
        </ol>
      </details>}
    </section>
  );
}

export default function BuilderPage() {
  const [token, setToken] = useState("");
  const [templates, setTemplates] = useState<WorkflowTemplate[]>([]);
  const [versions, setVersions] = useState<WorkflowVersion[]>([]);
  const [activeVersion, setActiveVersion] = useState<WorkflowVersion | null>(null);
  const [templateId, setTemplateId] = useState("");
  const [nodes, setNodes, onNodesChange] = useNodesState<EditorNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [workflowId, setWorkflowId] = useState(empty.workflow_id);
  const [title, setTitle] = useState(empty.title);
  const [parallel, setParallel] = useState(1);
  const [inputs, setInputs] = useState<WorkflowInputs>(empty.example_inputs);
  const [selectedId, setSelectedId] = useState("");
  const [edgeSource, setEdgeSource] = useState("");
  const [edgeTarget, setEdgeTarget] = useState("");
  const [canvasRevision, setCanvasRevision] = useState(0);
  const [publish, setPublish] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [validation, setValidation] = useState<{ key: string; result: WorkflowValidation } | null>(null);
  const [watch, setWatch] = useState<{ run: RunHandle; version: number } | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [snapshot, setSnapshot] = useState<RunSnapshot | null>(null);
  const [streamError, setStreamError] = useState("");

  const selected = nodes.find((node) => node.id === selectedId);
  const draft: WorkflowDraft = {
    workflow_id: workflowId, title, max_parallel_tasks: parallel, example_inputs: inputs,
    nodes: nodes.map(({ id, position, data }) => ({
      id, label: data.label, kind: data.kind, x: position.x, y: position.y, query_override: data.queryOverride,
    })),
    edges: edges.map(({ source, target }) => ({ source, target })),
  };
  const validationKey = JSON.stringify(draft);
  const currentValidation = validation?.key === validationKey ? validation.result : null;
  const savedMatches = activeVersion !== null && graphKey(activeVersion.graph) === graphKey(draft);
  const following = watch !== null && snapshot?.status !== "succeeded" && snapshot?.status !== "failed" && !streamError;
  const nodeLabels = new Map(nodes.map((node) => [node.id, node.data.label]));
  const schema = (activeVersion?.input_schema ?? templates.find((item) => item.template_id === templateId)?.input_schema)?.properties;

  useEffect(() => {
    if (watch === null) return;
    const controller = new AbortController();
    void followRun(watch.run, controller.signal, (event) => {
      setEvents((current) => [...current, event]);
    }, (result) => {
      setSnapshot(result);
      setEvents(result.events);
    }).catch((failure: unknown) => {
      if (!controller.signal.aborted) setStreamError((failure as Error).message);
    });
    return () => controller.abort();
  }, [watch]);

  async function request(action: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    setError("");
    try { await action(); }
    catch (failure) { setError((failure as Error).message); }
    finally { setBusy(false); }
  }

  function clearRun() {
    setWatch(null);
    setSnapshot(null);
    setEvents([]);
    setStreamError("");
  }

  function load(graph: WorkflowDraft, version: WorkflowVersion | null = null) {
    setNodes(editorNodes(graph));
    setEdges(graph.edges.map(editorEdge));
    setWorkflowId(graph.workflow_id);
    setTitle(graph.title);
    setParallel(graph.max_parallel_tasks);
    setInputs(graph.example_inputs);
    setActiveVersion(version);
    setSelectedId(graph.nodes[0]?.id ?? "");
    setEdgeSource("");
    setEdgeTarget("");
    setCanvasRevision((revision) => revision + 1);
    setPublish(version?.published_as_template ?? false);
    setValidation(null);
    setMessage("");
    setError("");
    clearRun();
  }

  function unlock(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const entered = String(new FormData(form).get("operatorToken")).trim();
    form.reset();
    void request(async () => {
      const [library, saved] = await Promise.all([listTemplates(entered), listVersions(entered)]);
      setTemplates(library);
      setVersions(saved);
      setToken(entered);
      setTemplateId(library[0]?.template_id ?? "");
      load(library[0]?.graph ?? empty);
    });
  }

  function newNode(kind: NodeKind) {
    const id = `${kind}-${crypto.randomUUID().slice(0, 8)}`;
    setNodes((current) => [...current, {
      id, type: "workflow", position: { x: 120 + current.length * 24, y: 105 + current.length * 23 },
      data: { label: nodeKinds[kind], kind, queryOverride: null },
    }]);
    setSelectedId(id);
  }

  function removeNodes(ids: string[]) {
    setNodes((current) => current.filter((node) => !ids.includes(node.id)));
    setEdges((current) => current.filter((edge) => !ids.includes(edge.source) && !ids.includes(edge.target)));
    if (ids.includes(selectedId)) setSelectedId("");
    if (ids.includes(edgeSource)) setEdgeSource("");
    if (ids.includes(edgeTarget)) setEdgeTarget("");
  }

  function addDependency({ source, target }: Pick<Connection, "source" | "target">) {
    if (source && target) setEdges((current) => addEdge(editorEdge({ source, target }), current));
  }

  function updateNode(update: Partial<EditorNode["data"]>) {
    setNodes((current) => current.map((node) => node.id === selectedId ? { ...node, data: { ...node.data, ...update } } : node));
  }

  function save() {
    void request(async () => {
      const saved = await saveVersion(token, draft, publish);
      setTemplateId("");
      load(saved.graph, saved);
      setVersions((current) => [saved, ...current]);
      setValidation({ key: validationKey, result: { valid: true, issues: [] } });
      setMessage(`Saved version ${saved.version}${saved.published_as_template ? " and published its template" : ""}.`);
      if (saved.published_as_template) setTemplates(await listTemplates(token));
    });
  }

  function launch() {
    if (!activeVersion) return;
    void request(async () => {
      const run = await launchVersion(token, activeVersion, inputs);
      clearRun();
      setWatch({ run, version: activeVersion.version });
    });
  }

  return (
    <>
      <header className="topbar">
        <div className="shell topbar-inner justify-between">
          <Link href="/" className="brand">Agent<span className="brand-mesh -ml-2">Mesh</span></Link>
          <nav className="flex items-center gap-2" aria-label="Workspace">
            <Link href="/operator" className={button}>Operator console</Link>
            {token && <button type="button" className={button} disabled={busy} onClick={() => {
              setToken(""); setTemplates([]); setVersions([]); setTemplateId(""); load(empty);
            }}>Lock builder</button>}
          </nav>
        </div>
      </header>
      <main className="shell main">
        <div className="page-heading flex-wrap">
          <div><h1>Workflow builder</h1><p>Connect catalog steps, save a version, and run it.</p></div>
          {token && <div className="flex flex-wrap gap-2">
            <button type="button" className={button} disabled={busy || following} onClick={() => void request(async () => {
              setValidation({ key: validationKey, result: await validateGraph(token, draft) });
            })}><CheckCircle2 size={15} aria-hidden="true" /> Validate</button>
            <button type="button" className={primary} disabled={busy || following} onClick={save}>Save version</button>
          </div>}
        </div>
        {error && <p role="alert" className="builder-notice builder-notice--error">{error}</p>}
        {message && <p role="status" className="builder-notice">{message}</p>}
        {currentValidation && (!message || !currentValidation.valid) && (
          <div role={currentValidation.valid ? "status" : "alert"}
            className={`builder-notice ${currentValidation.valid ? "" : "builder-notice--error"}`}>
            {currentValidation.valid ? "Graph is valid." : currentValidation.issues.map((issue) => <p key={issue}>{issue}</p>)}
          </div>
        )}
        {!token ? (
          <form className={`${panel} max-w-md space-y-4`} onSubmit={unlock}>
            <label className="builder-label">Operator token<input name="operatorToken" type="password" className={field} required autoComplete="off" /></label>
            <button className={primary} disabled={busy}>Unlock builder</button>
          </form>
        ) : (
          <div className="builder-grid">
            <aside className={`${panel} builder-library`} aria-labelledby="template-library-title">
              <div className="builder-panel-header"><h2 id="template-library-title">Library</h2></div>
              <label className="builder-label">Template
                <select aria-label="Template" className={field} value={templateId} disabled={busy || following} onChange={(event) => {
                  setTemplateId(event.target.value);
                  const template = templates.find((item) => item.template_id === event.target.value);
                  if (template) load(template.graph);
                }}>
                  <option value="">Select a template</option>
                  {templates.map((item) => <option key={item.template_id} value={item.template_id}>{item.name}</option>)}
                </select>
              </label>
              <label className="builder-label mt-4">Saved version
                <select aria-label="Saved version" className={field} value={activeVersion ? `${activeVersion.graph.workflow_id}/${activeVersion.version}` : ""}
                  disabled={busy || following} onChange={(event) => {
                    const version = versions.find((item) => `${item.graph.workflow_id}/${item.version}` === event.target.value);
                    if (version) { setTemplateId(""); load(version.graph, version); }
                  }}>
                  <option value="">Select a saved version</option>
                  {versions.map((item) => (
                    <option key={`${item.graph.workflow_id}/${item.version}`} value={`${item.graph.workflow_id}/${item.version}`}>
                      {item.graph.title} · v{item.version}
                    </option>
                  ))}
                </select>
              </label>
              <button type="button" className={`${button} mt-4`} disabled={busy || following} onClick={() => {
                setTemplateId(""); load(empty);
              }}><Plus size={15} aria-hidden="true" /> New graph</button>
              <div className="builder-inputs">
                <h3>Run inputs</h3>
                <label className="builder-label mt-3">Catalog query
                  <input className={field} value={inputs.query} maxLength={schema?.query?.maxLength ?? 160}
                    onChange={(event) => setInputs({ ...inputs, query: event.target.value })} disabled={busy || following} />
                </label>
                <label className="builder-label mt-3">Results per search
                  <input className={field} type="number" min={schema?.limit?.minimum ?? 1} max={schema?.limit?.maximum ?? 3}
                    value={inputs.limit} onChange={(event) => setInputs({ ...inputs, limit: Number(event.target.value) })} disabled={busy || following} />
                </label>
                <button type="button" className={`${primary} mt-4 w-full`} disabled={!savedMatches || busy || following} onClick={launch}>
                  <Play size={14} aria-hidden="true" /> {activeVersion ? `Run version ${activeVersion.version}` : "Run saved version"}
                </button>
              </div>
            </aside>
            <div className="builder-workspace">
              <section className="builder-graph-panel" aria-labelledby="graph-editor-title">
                <div className="builder-graph-heading">
                  <div><h2 id="graph-editor-title">{title || "Untitled workflow"}</h2><p>{nodes.length} nodes · {edges.length} dependencies</p></div>
                  <span className="builder-chip">{savedMatches ? `Version ${activeVersion?.version}` : "Draft"}</span>
                </div>
                <div className="builder-tools">
                  <button type="button" className={button} disabled={busy || following || nodes.length >= 8} onClick={() => newNode("catalog-search")}><Search size={14} aria-hidden="true" /> Add search</button>
                  <button type="button" className={button} disabled={busy || following || nodes.length >= 8} onClick={() => newNode("collect-evidence")}><Layers3 size={14} aria-hidden="true" /> Add collector</button>
                </div>
                <BuilderCanvas key={canvasRevision} nodes={nodes} edges={edges} events={events} onNodesChange={onNodesChange}
                  onEdgesChange={onEdgesChange} onConnect={addDependency} onSelectNode={setSelectedId}
                  onDeleteNodes={(removed) => removeNodes(removed.map((node) => node.id))} disabled={busy || following} />
              </section>
              {watch && <RunResult snapshot={snapshot} events={events} interrupted={streamError} version={watch.version} />}
            </div>
            <aside className={`${panel} builder-inspector`} aria-labelledby="builder-inspector-title">
              <div className="builder-panel-header"><h2 id="builder-inspector-title">Inspector</h2></div>
              <fieldset className="space-y-3" disabled={busy || following}>
                <label className="builder-label">Workflow title<input className={field} value={title} maxLength={80} onChange={(event) => setTitle(event.target.value)} /></label>
                <label className="builder-label">Workflow ID<input className={`${field} font-mono`} value={workflowId} maxLength={64} onChange={(event) => setWorkflowId(event.target.value)} /></label>
                <label className="builder-label">Parallel tasks<input className={field} type="number" min="1" max="4" value={parallel} onChange={(event) => setParallel(Number(event.target.value))} /></label>
                <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={publish} onChange={(event) => setPublish(event.target.checked)} /> Publish as template</label>
              </fieldset>
              <fieldset className="builder-inputs space-y-3" disabled={busy || following}>
                <legend className="sr-only">Node settings</legend>
                <label className="builder-label">Selected node
                  <select aria-label="Selected node" className={field} value={selected?.id ?? ""} onChange={(event) => setSelectedId(event.target.value)}>
                    <option value="">Select a node</option>
                    {nodes.map((node) => <option key={node.id} value={node.id}>{node.data.label}</option>)}
                  </select>
                </label>
                {selected && <>
                  <label className="builder-label">Node label<input className={field} value={selected.data.label} maxLength={80} onChange={(event) => updateNode({ label: event.target.value })} /></label>
                  {selected.data.kind === "catalog-search" && <label className="builder-label">Search query override
                    <input className={field} value={selected.data.queryOverride ?? ""} maxLength={160} placeholder="Use the run query"
                      onChange={(event) => updateNode({ queryOverride: event.target.value || null })} />
                  </label>}
                  <button type="button" className={button} onClick={() => removeNodes([selected.id])}><Trash2 size={14} aria-hidden="true" /> Delete node</button>
                </>}
              </fieldset>
              <fieldset className="builder-inputs space-y-3" disabled={busy || following}>
                <legend className="sr-only">Dependency settings</legend>
                <h3>Dependencies</h3>
                <label className="builder-label">From<select aria-label="From" className={field} value={edgeSource} onChange={(event) => setEdgeSource(event.target.value)}>
                  <option value="">Select source</option>{nodes.map((node) => <option key={node.id} value={node.id}>{node.data.label}</option>)}
                </select></label>
                <label className="builder-label">To<select aria-label="To" className={field} value={edgeTarget} onChange={(event) => setEdgeTarget(event.target.value)}>
                  <option value="">Select destination</option>{nodes.map((node) => <option key={node.id} value={node.id}>{node.data.label}</option>)}
                </select></label>
                <button type="button" className={button} disabled={!edgeSource || !edgeTarget} onClick={() => addDependency({ source: edgeSource, target: edgeTarget })}><GitBranchPlus size={14} aria-hidden="true" /> Add dependency</button>
                {edges.length > 0 && <ul className="space-y-2 text-xs text-[var(--muted)]">
                  {edges.map((edge) => {
                    const name = `${nodeLabels.get(edge.source)} to ${nodeLabels.get(edge.target)}`;
                    return <li key={edge.id} className="flex items-center justify-between gap-2">
                      <span className="break-words">{nodeLabels.get(edge.source)} → {nodeLabels.get(edge.target)}</span>
                      <button type="button" className="builder-icon-button" aria-label={`Remove dependency ${name}`}
                        onClick={() => setEdges((current) => current.filter((item) => item.id !== edge.id))}>
                        <Trash2 size={14} aria-hidden="true" />
                      </button>
                    </li>;
                  })}
                </ul>}
              </fieldset>
            </aside>
          </div>
        )}
      </main>
    </>
  );
}
