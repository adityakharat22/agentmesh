import type { AgentHandoff } from "../../lib/runs";

export function HandoffLineage({ handoffs = [] }: { handoffs?: AgentHandoff[] }) {
  if (handoffs.length === 0) return null;

  return (
    <ul className="mt-2 space-y-1.5 border-l border-[#365d54] pl-2 text-xs" aria-label="Agent handoffs">
      {handoffs.map((handoff) => (
        <li key={handoff.message_id} className="min-w-0 break-words">
          <p className="font-semibold text-[#a9e9d5]">
            {handoff.sender_agent_id} <span aria-hidden="true">→</span><span className="sr-only"> to </span> {handoff.receiver_agent_id}
          </p>
          <p className="mt-0.5 text-[var(--muted)]">
            {handoff.source_task_id} to {handoff.task_id} · hop {handoff.hop}
          </p>
        </li>
      ))}
    </ul>
  );
}
