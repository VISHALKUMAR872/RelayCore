"use client";

import type { ConversationEventResponse } from "@/lib/types";

interface CallTimelineProps {
  events: ConversationEventResponse[];
  loading: boolean;
}

function formatTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString();
}

export default function CallTimeline({ events, loading }: CallTimelineProps) {
  const ordered = [...events].sort((a, b) => a.seq - b.seq);

  return (
    <section className="panel" aria-label="Call timeline" aria-busy={loading}>
      <div className="panel-header">
        <h2>Persisted Call Timeline</h2>
        <span className="muted">{ordered.length} events</span>
      </div>

      {loading && ordered.length === 0 ? (
        <p className="muted">Loading timeline events...</p>
      ) : ordered.length === 0 ? (
        <p className="empty-state">No persisted events for this call.</p>
      ) : (
        <div className="event-list">
          {ordered.map((event) => (
            <article key={event.id} className="event-row">
              <div>
                <span className="status-pill">{event.event_type}</span>{" "}
                <strong>{event.speaker}</strong>
                {event.agent_name ? (
                  <span className="muted"> ({event.agent_name})</span>
                ) : null}
                <span className="muted"> #{event.seq}</span>
              </div>
              {event.redacted_text ? <p>{event.redacted_text}</p> : null}
              <div className="muted">{formatTime(event.created_at)}</div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
