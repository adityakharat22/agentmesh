"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { operatorRequest, type ApprovalChoice, type OperatorRunDetail, type OperatorRunSummary } from "../../lib/operator";
import type { RunEvent, RunStatus } from "../../lib/runs";
import { HandoffLineage } from "../components/handoff-lineage";

const labels: Record<RunStatus, string> = {
  queued: "Queued", running: "Running", awaiting_approval: "Awaiting approval", succeeded: "Succeeded", failed: "Failed",
};
const time = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const title = (value: string) => value.replaceAll("_", " ");
const active = (status: RunStatus) => status === "queued" || status === "running";
const button = "rounded-md border border-[#36504c] px-3.5 py-2.5 text-sm font-semibold hover:bg-[#1d3331] disabled:opacity-50";
const primary = `${button} border-[#427e6d] bg-[#214138] text-[#aaf6db]`;
const panel = "rounded-xl border border-[var(--border)] bg-[var(--panel)] p-5 sm:p-6";

function Diagnostics({ events }: { events: RunEvent[] }) {
  const measured = events.filter((event) => event.duration_ms != null);
  const usage = events.filter((event) => event.type === "model_usage" && event.total_tokens != null);
  const handoffs = events.flatMap((event) => event.handoffs ?? []);
  const totals = usage.reduce((total, event) => ({
    input: total.input + (event.input_tokens ?? 0),
    output: total.output + (event.output_tokens ?? 0),
    all: total.all + (event.total_tokens ?? 0),
  }), { input: 0, output: 0, all: 0 });
  return (
    <section className={panel} aria-labelledby="diagnostics-title">
      <h2 id="diagnostics-title" className="text-lg font-semibold">Run diagnostics</h2>
      <p className="mt-2 text-sm text-[var(--muted)]">
        {usage.length
          ? `${totals.all} provider-reported tokens across ${usage.length} responses (${totals.input} input, ${totals.output} output).`
          : "Provider token usage unavailable for this run."}
      </p>
      {measured.length > 0 && (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-[var(--muted)]">
              <tr>
                <th scope="col" className="py-2 pr-2">Stage or tool</th>
                <th scope="col" className="pr-2">Outcome</th>
                <th scope="col" className="text-right">Duration</th>
              </tr>
            </thead>
            <tbody>
              {measured.map((event) => (
                <tr key={event.sequence} className="border-t border-[var(--border)]">
                  <td className="py-2 pr-2 font-mono text-[0.8rem]">{event.tool_id ?? event.task_id ?? "planner"}</td>
                  <td className="pr-2">{event.error_code ? title(event.error_code) : event.tool_id ? `${event.source_count} excerpts` : "Completed"}</td>
                  <td className="text-right whitespace-nowrap tabular-nums">{event.duration_ms?.toFixed(1)} ms</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {handoffs.length > 0 && <details className="mt-4 text-sm text-[var(--muted)]">
        <summary className="cursor-pointer">Agent handoffs ({handoffs.length})</summary>
        <HandoffLineage handoffs={handoffs} />
      </details>}
    </section>
  );
}

export default function OperatorPage() {
  const [token, setToken] = useState("");
  const [runs, setRuns] = useState<OperatorRunSummary[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<OperatorRunDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const current = detail?.run.run_id === selected ? detail : null;

  useEffect(() => {
    if (!token || !selected || busy) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;

    async function poll() {
      try {
        const result = await operatorRequest<OperatorRunDetail>(token, `/${selected}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setDetail(result);
        const status = result.run.status;
        setRuns((items) => items.map((item) => item.run_id === selected && item.status !== status ? { ...item, status } : item));
        if (active(status) || status === "awaiting_approval") {
          timer = setTimeout(poll, status === "awaiting_approval" ? 3000 : 1200);
        }
      } catch (failure) {
        if (!controller.signal.aborted) setError((failure as Error).message);
      }
    }

    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [token, selected, busy]);

  async function request(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const key = String(new FormData(form).get("operatorToken")).trim();
    form.reset();
    void request(async () => {
      const list = await operatorRequest<OperatorRunSummary[]>(key);
      setRuns(list);
      setSelected(list[0]?.run_id ?? null);
      setToken(key);
    });
  }

  function lock() {
    setToken("");
    setSelected(null);
    setDetail(null);
    setRuns([]);
    setError("");
  }

  function start() {
    void request(async () => {
      const run = await operatorRequest<{ run_id: string }>(token, "", { method: "POST" });
      setSelected(run.run_id);
      setRuns(await operatorRequest<OperatorRunSummary[]>(token));
    });
  }

  function decide(decision: ApprovalChoice) {
    void request(async () => {
      setDetail(await operatorRequest<OperatorRunDetail>(token, `/${selected}/decision`, { method: "POST", decision }));
    });
  }

  const approval = current?.approval;
  const brief = current?.candidate ?? current?.run.brief;

  return (
    <>
      <header className="topbar">
        <div className="shell topbar-inner justify-between">
          <Link href="/" className="brand">Agent<span className="brand-mesh -ml-2">Mesh</span></Link>
          <nav className="flex items-center gap-2" aria-label="Workspace">
            <Link href="/builder" className={button}>Workflow builder</Link>
            {token && <button className={button} disabled={busy} onClick={lock}>Lock console</button>}
          </nav>
        </div>
      </header>
      <main className="shell main">
        <div className="page-heading flex-wrap">
          <div><h1>Operator console</h1><p>Review workflow briefs and inspect execution diagnostics.</p></div>
          {token && <button className={primary} disabled={busy} onClick={start}>Start approval sample</button>}
        </div>
        {error && <p role="alert" className="mb-4 rounded-lg border border-[#784c49] bg-[#2a1f20] p-3 text-[#ffc3bc]">{error}</p>}
        {!token ? (
          <form className={`${panel} max-w-md space-y-4`} onSubmit={connect}>
            <label htmlFor="operator-token" className="block text-sm font-semibold">Operator token</label>
            <input id="operator-token" name="operatorToken" type="password" required autoComplete="off"
              className="w-full rounded-md border border-[var(--border)] bg-[var(--background)] px-3 py-2.5 outline-offset-2 focus:outline-[var(--accent)]" />
            <button className={primary} disabled={busy}>Unlock console</button>
          </form>
        ) : (
          <div className="grid items-start gap-4 lg:grid-cols-[17rem_minmax(0,1fr)]">
            <section className={panel} aria-labelledby="approval-runs-title">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 id="approval-runs-title" className="text-lg font-semibold">Approval runs</h2>
                <button className={button} disabled={busy} onClick={() => void request(async () => {
                  setRuns(await operatorRequest<OperatorRunSummary[]>(token));
                })}>Refresh</button>
              </div>
              {runs.length === 0 && <p className="mt-4 text-sm text-[var(--muted)]">No approval runs yet.</p>}
              <ul className="mt-3 space-y-2">
                {runs.map((run) => (
                  <li key={run.run_id}>
                    <button aria-pressed={run.run_id === selected} disabled={busy}
                      className="w-full rounded-md border border-[var(--border)] px-3 py-2 text-left hover:bg-[#192b29] aria-pressed:border-[#427e6d] aria-pressed:bg-[#192b29]"
                      onClick={() => { setSelected(run.run_id); setError(""); }}>
                      <span className="block text-sm font-semibold">{labels[run.status]}</span>
                      <span className="block font-mono text-xs text-[var(--muted)]">{run.run_id.slice(0, 8)}</span>
                      <time dateTime={run.created_at} className="mt-0.5 block text-xs text-[var(--muted)]">{time.format(new Date(run.created_at))}</time>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
            {current ? (
              <div className="min-w-0 space-y-4">
                <section className={panel} aria-labelledby="run-review-title">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h2 id="run-review-title" className="text-xl font-semibold">Technical decision brief</h2>
                      <p className="mt-1 break-all font-mono text-xs text-[var(--muted)]">{current.run.run_id}</p>
                    </div>
                    <p role="status" className="rounded-md border border-[#36504c] bg-[#192b29] px-3 py-1 text-sm text-[#aaf6db]">{labels[current.run.status]}</p>
                  </div>
                  {approval && <p className="mt-4 text-sm text-[var(--muted)]">
                    {approval.decision && approval.decided_at
                      ? `${title(approval.decision)} by ${approval.actor} · ${time.format(new Date(approval.decided_at))}`
                      : `Decision due ${time.format(new Date(approval.expires_at))}`}
                  </p>}
                  {brief && <dl className="mt-6 space-y-4 text-sm leading-relaxed">
                    <div><dt className="font-semibold">Summary</dt><dd className="mt-1 text-[var(--muted)]">{brief.summary}</dd></div>
                    <div><dt className="font-semibold">Comparison</dt><dd className="mt-1 text-[var(--muted)]">{brief.comparison}</dd></div>
                    <div><dt className="font-semibold">Recommendation</dt><dd className="mt-1 text-[var(--muted)]">{brief.recommendation}</dd></div>
                    <div><dt className="font-semibold">Citations</dt><dd className="mt-1 font-mono text-[var(--muted)]">{brief.cited_source_ids.join(", ")}</dd></div>
                  </dl>}
                  {current.run.error && <p className="mt-4 text-sm text-[#ffc3bc]">{current.run.error.message}</p>}
                  {current.run.status === "awaiting_approval" && <div className="mt-5 flex flex-wrap gap-2">
                    <button className={primary} disabled={busy} onClick={() => decide("approve")}>Approve and publish</button>
                    <button className={button} disabled={busy} onClick={() => decide("reject")}>Reject</button>
                  </div>}
                  {active(current.run.status) && <button className={`${button} mt-4`} disabled={busy} onClick={() => void request(async () => {
                    await operatorRequest(token, `/${selected}/resume`, { method: "POST" });
                  })}>Recover interrupted run</button>}
                </section>
                <Diagnostics events={current.run.events} />
              </div>
            ) : <p role="status" className={panel}>{selected ? "Loading run…" : "Start a sample or select an approval run."}</p>}
          </div>
        )}
      </main>
    </>
  );
}
