"use client";

import { useVoiceRoom } from "@/hooks/use-voice-room";
import type { CustomerSummary, RelayCoreRoomEvent } from "@/lib/types";

interface VoiceConsoleProps {
  customer: CustomerSummary;
  onCallCreated: (callId: string) => void;
}

function summarizeEvent(event: RelayCoreRoomEvent): string {
  switch (event.type) {
    case "agent_state":
      return `Agent active: ${event.agent}`;
    case "transcript":
      return `[${event.speaker}/${event.agent}] ${event.text}`;
    case "handoff":
      return `Handoff: ${event.from_agent} → ${event.to_agent} (${Math.round(event.handoff_ms)} ms)`;
    case "tool_status":
      return `Tool ${event.tool_name} (${event.status}): ${event.summary}`;
  }
}

export default function VoiceConsole({
  customer,
  onCallCreated,
}: VoiceConsoleProps) {
  const { status, error, activeAgent, events, start, stop, audioMountRef } =
    useVoiceRoom();

  const canStart = status === "idle" || status === "error";
  const canStop = status === "connected";
  const recentEvents = events.slice(-8);

  const handleStart = async () => {
    try {
      const callId = await start(customer.id);
      onCallCreated(callId);
    } catch {
      // Error state is managed inside useVoiceRoom
    }
  };

  return (
    <section className="panel voice-console" aria-label="Voice session console">
      <div className="panel-header">
        <div>
          <h2>Voice Session Console</h2>
          <p className="muted">
            Caller: {customer.display_name} ({customer.masked_phone})
          </p>
        </div>
        <span className="status-pill">{status}</span>
      </div>

      <p className="muted">
        Demo sandbox only — no real bank action is performed.
      </p>

      <div className="voice-actions">
        <button
          type="button"
          className="primary-button"
          onClick={handleStart}
          disabled={!canStart}
        >
          Start call
        </button>
        <button
          type="button"
          className="danger-button"
          onClick={() => void stop()}
          disabled={!canStop}
        >
          End call
        </button>
        <span className="muted">
          Active agent: <strong>{activeAgent ?? "—"}</strong>
        </span>
      </div>

      {error ? (
        <p className="error-text" role="alert">
          {error}
        </p>
      ) : null}

      <div className="audio-mount" ref={audioMountRef} aria-hidden="true" />

      <div className="event-list">
        {recentEvents.length === 0 ? (
          <p className="empty-state">
            Start a call to stream live agent state, handoffs, and redacted transcripts.
          </p>
        ) : (
          recentEvents.map((event, idx) => (
            <div key={`${event.occurred_at}-${idx}`} className="event-row">
              <div>{summarizeEvent(event)}</div>
              <div className="muted">{new Date(event.occurred_at).toLocaleTimeString()}</div>
            </div>
          ))
        )}
      </div>
    </section>
  );
}
