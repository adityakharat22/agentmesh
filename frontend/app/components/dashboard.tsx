"use client";

import {
  Activity, AlertCircle, Check, CircleCheck, FileText, GitBranch, Layers3,
  LoaderCircle, Play, Radio, Waypoints,
} from "lucide-react";
import { useEffect, useState } from "react";

import {
  API_STARTUP_TIMEOUT_MS, followRun, launchRun, listWorkflows,
  type RunEvent, type RunHandle, type RunSnapshot, type RunStatus, type Workflow,
} from "../../lib/runs";
import { ExecutionGraph } from "./execution-graph";
import { HandoffLineage } from "./handoff-lineage";

const eventTitles: Record<RunEvent["type"], string> = {
  run_queued: "Run queued",
  run_started: "Run started",
  plan_started: "Planning started",
  plan_completed: "Plan accepted",
  plan_failed: "Planning failed",
  task_started: "Worker assigned",
  task_completed: "Task completed",
  task_failed: "Task failed",
  tool_completed: "Catalog searched",
  tool_failed: "Tool failed",
  model_usage: "Model usage reported",
  model_fallback: "Fallback model selected",
  approval_requested: "Approval requested",
  approval_approved: "Approval granted",
  approval_rejected: "Approval rejected",
  approval_expired: "Approval expired",
  run_failed: "Run failed",
  run_succeeded: "Run completed",
};

const statusLabels: Record<RunStatus, string> = {
  queued: "Queued", running: "Running", awaiting_approval: "Awaiting approval", succeeded: "Succeeded", failed: "Failed",
};

function eventDetail(event: RunEvent) {
  if (event.type === "tool_completed") return `${event.tool_id} · ${event.source_count} excerpts`;
  if (event.type === "task_started" && event.eligible_agent_ids.length > 1) {
    return `${event.agent_id} · ${event.eligible_agent_ids.length} eligible`;
  }
  return event.model_id ?? event.agent_id ?? event.error_code;
}

function Timeline({ events, watching }: { events: RunEvent[]; watching: boolean }) {
  return (
    <section className="panel timeline-panel" aria-labelledby="timeline-heading">
      <div className="panel-heading">
        <div className="section-label"><Activity size={17} /><h2 id="timeline-heading">Event timeline</h2></div>
        {watching && <span className="live-label"><Radio size={14} /> Listening</span>}
      </div>
      {events.length === 0 ? (
        <div className="empty-state">
          <div className="empty-icon"><Activity size={23} /></div>
          <strong>Waiting for a run</strong>
          <p>Routing decisions and tool calls appear here as the sample executes.</p>
        </div>
      ) : (
        <ol className="timeline" aria-label="Execution events">
          {events.map((event) => (
            <li key={event.sequence} className={`timeline-entry timeline-entry--${event.type}`}>
              <span className="event-marker" aria-hidden="true" />
              <div className="event-content">
                <strong>{eventTitles[event.type]}</strong>
                {eventDetail(event) && <span>{eventDetail(event)}</span>}
                {event.type === "task_started" && event.eligible_agent_ids.length > 1 && (
                  <span className="event-candidates">Eligible: {event.eligible_agent_ids.join(", ")}</span>
                )}
                <HandoffLineage handoffs={event.handoffs} />
              </div>
              <time dateTime={event.timestamp}>
                {new Date(event.timestamp).toLocaleTimeString([], {
                  hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit",
                })}
              </time>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function Brief({ snapshot, status }: { snapshot: RunSnapshot | null; status: RunStatus | null }) {
  const brief = snapshot?.brief;
  return (
    <section id="result" className="panel brief-panel" aria-labelledby="brief-heading">
      <div className="panel-heading">
        <div className="section-label"><FileText size={17} /><h2 id="brief-heading">Decision brief</h2></div>
        {brief && <span className="live-label"><CircleCheck size={14} /> Reviewed</span>}
      </div>
      {brief ? (
        <div className="brief-content">
          <div className="brief-sections">
            <div><h3>Summary</h3><p>{brief.summary}</p></div>
            <div><h3>Comparison</h3><p>{brief.comparison}</p></div>
            <div><h3>Recommendation</h3><p>{brief.recommendation}</p></div>
          </div>
          <aside aria-label="Cited sources" className="sources">
            <h3>Sources</h3>
            {snapshot.sources.map((source) => (
              <div className="brief-source" key={source.source_id}>
                <strong>{source.title}</strong><code>{source.source_id}</code>
              </div>
            ))}
          </aside>
        </div>
      ) : (
        <div className="brief-placeholder">
          {status === "failed"
            ? "This run ended before a reviewed brief was available."
            : "The reviewed brief and its source citations appear here when the run completes."}
        </div>
      )}
    </section>
  );
}

export function Dashboard() {
  const [workflow, setWorkflow] = useState<Workflow | null>(null);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [catalogSlow, setCatalogSlow] = useState(false);
  const [catalogAttempt, retryCatalog] = useState(0);
  const [run, setRun] = useState<RunHandle | null>(null);
  const [status, setStatus] = useState<RunStatus | null>(null);
  const [watching, setWatching] = useState(false);
  const [launching, setLaunching] = useState(false);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [snapshot, setSnapshot] = useState<RunSnapshot | null>(null);
  const [runError, setRunError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(API_STARTUP_TIMEOUT_MS)]);
    const slowTimer = setTimeout(() => setCatalogSlow(true), 2500);
    void listWorkflows(signal).then(([sample]) => {
      if (controller.signal.aborted) return;
      setWorkflow(sample ?? null);
      if (!sample) setCatalogError("No fixture workflow is available.");
    }).catch(() => {
      if (!controller.signal.aborted) setCatalogError("The run API is unavailable. Try again in a moment.");
    }).finally(() => {
      clearTimeout(slowTimer);
    });
    return () => {
      controller.abort();
      clearTimeout(slowTimer);
    };
  }, [catalogAttempt]);

  useEffect(() => {
    if (!run) return;
    const controller = new AbortController();
    void followRun(
      run,
      controller.signal,
      (event) => {
        if (controller.signal.aborted) return;
        setEvents((current) => [...current, event]);
        if (event.type === "run_started") setStatus("running");
        if (event.type === "run_failed") setStatus("failed");
        if (event.type === "run_succeeded") setStatus("succeeded");
      },
      (current) => {
        setEvents(current.events);
        setStatus(current.status);
        setSnapshot(current);
      },
    ).catch((error: unknown) => {
      if (!controller.signal.aborted) setRunError(error instanceof Error ? error.message : "Run unavailable.");
    }).finally(() => {
      if (!controller.signal.aborted) setWatching(false);
    });
    return () => controller.abort();
  }, [run]);

  async function beginRun() {
    if (!workflow || watching) return;
    setWatching(true);
    setLaunching(true);
    setRunError(null);
    setRun(null);
    setEvents([]);
    setSnapshot(null);
    setStatus(null);
    try {
      await listWorkflows(AbortSignal.timeout(API_STARTUP_TIMEOUT_MS));
      const created = await launchRun(workflow);
      setStatus(created.status);
      setRun(created);
    } catch (error: unknown) {
      setRunError(error instanceof Error ? error.message : "The sample could not start.");
      setWatching(false);
    } finally {
      setLaunching(false);
    }
  }

  const error = runError ?? snapshot?.error?.message;

  return (
    <>
      <header className="topbar">
        <div className="shell topbar-inner">
          <a className="brand" href="#" aria-label="AgentMesh home">
            <span className="brand-mark"><Waypoints size={21} strokeWidth={2} /></span>
            <span>Agent<span className="brand-mesh">Mesh</span></span>
          </a>
          <div className="fixture-label ml-auto"><span /> Fixture mode</div>
        </div>
      </header>

      <main className="shell main">
        <div className="page-heading">
          <div>
            <h1>Run console</h1>
            <p>Trace a multi-agent workflow from plan to reviewed output.</p>
          </div>
          <a href="#result" className="jump-link"><FileText size={15} aria-hidden="true" /> Decision brief</a>
        </div>

        <section className="panel workflow-panel" aria-label="Sample workflow">
          <div className="workflow-main">
            <div className="workflow-icon"><Layers3 size={24} strokeWidth={1.65} /></div>
            <div>
              <div className="workflow-title">
                <h2>{workflow?.title ?? "Technical decision brief"}</h2>
                {workflow && <code>v{workflow.version}</code>}
              </div>
              <p>{workflow?.sample_request ?? (catalogError ? "Sample unavailable." :
                catalogSlow ? "Waiting for the API. Free hosting can take about a minute to wake." :
                "Loading sample…")}</p>
            </div>
          </div>
          <button type="button" className="run-button" disabled={!workflow || watching} onClick={beginRun}>
            {watching ? <LoaderCircle className="spin" size={17} /> : <Play size={17} fill="currentColor" />}
            {launching ? "Starting sample" : watching ? "Running sample" : "Run sample"}
          </button>
        </section>

        {catalogError && (
          <div className="notice" role="alert">
            <AlertCircle size={18} /><span>{catalogError}</span>
            <button type="button" onClick={() => {
              setCatalogError(null);
              setCatalogSlow(false);
              retryCatalog((value) => value + 1);
            }}>
              Retry
            </button>
          </div>
        )}
        {error && <div className="notice" role="alert"><AlertCircle size={18} /><span>{error}</span></div>}

        <div className="execution-grid">
          <section className="panel graph-panel" aria-labelledby="graph-heading">
            <div className="panel-heading">
              <div className="section-label"><GitBranch size={17} /><h2 id="graph-heading">Execution graph</h2></div>
              <span className={`run-status run-status--${status ?? "idle"}`} role="status">
                {status === "succeeded" ? <Check size={14} /> : <span className="status-dot" />}
                {status ? statusLabels[status] : "Ready"}
              </span>
            </div>
            <ExecutionGraph events={events} />
            <div className="graph-footer">
              <span><i className="legend-line" /> Workflow step</span>
              <span><i className="legend-line legend-line--dashed" /> Tool call</span>
              {run && <code title={run.run_id}>Run {run.run_id.slice(0, 8)}</code>}
            </div>
          </section>
          <Timeline events={events} watching={watching} />
        </div>
        <Brief snapshot={snapshot} status={status} />
      </main>
    </>
  );
}
