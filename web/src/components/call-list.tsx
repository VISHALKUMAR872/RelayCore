"use client";

import Link from "next/link";

import type { CallSummary } from "@/lib/types";

interface CallListProps {
  calls: CallSummary[];
  loading: boolean;
}

function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString();
}

export default function CallList({ calls, loading }: CallListProps) {
  return (
    <section className="panel" aria-label="Recent calls" aria-busy={loading}>
      <div className="panel-header">
        <h2>Recent Calls</h2>
        <span className="muted">{calls.length} shown</span>
      </div>

      {loading && calls.length === 0 ? (
        <div className="call-list" aria-busy="true">
          <div className="call-row muted">Loading recent calls...</div>
          <div className="call-row muted">Fetching call states...</div>
        </div>
      ) : calls.length === 0 ? (
        <p className="empty-state">
          No calls yet. Start a voice session to create the first call.
        </p>
      ) : (
        <div className="call-list">
          {calls.map((call) => (
            <Link key={call.id} href={`/calls/${call.id}`} className="call-row">
              <div>
                <strong>{call.id.slice(0, 8)}</strong>
                <div className="muted">{formatTimestamp(call.created_at)}</div>
              </div>
              <div>
                <span className="status-pill">{call.status}</span>
              </div>
              <div>
                <span className="muted">Agent: </span>
                <span>{call.active_agent}</span>
              </div>
              <div className="muted">Handoffs: {call.handoff_count}</div>
            </Link>
          ))}
        </div>
      )}
    </section>
  );
}
