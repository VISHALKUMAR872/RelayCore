"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";

import CallTelemetryPanel from "@/components/call-telemetry-panel";
import CallTimeline from "@/components/call-timeline";
import { ApiError, getCall, getCallEvents, getCallTelemetry } from "@/lib/api";
import type {
  CallDetail,
  ConversationEventResponse,
  LatencySampleResponse,
  ToolExecutionResponse,
} from "@/lib/types";

const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function mergeEvents(
  existing: ConversationEventResponse[],
  incoming: ConversationEventResponse[]
): ConversationEventResponse[] {
  const byId = new Map<string, ConversationEventResponse>();
  for (const evt of existing) {
    byId.set(evt.id, evt);
  }
  for (const evt of incoming) {
    byId.set(evt.id, evt);
  }
  return Array.from(byId.values()).sort((a, b) => a.seq - b.seq);
}

function formatDateTime(iso: string | null): string {
  if (!iso) {
    return "—";
  }
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

export default function CallDetailPage() {
  const params = useParams<{ callId: string }>();
  const callId = params?.callId ?? "";
  const isValidUuid = UUID_RE.test(callId);

  const [call, setCall] = useState<CallDetail | null>(null);
  const [events, setEvents] = useState<ConversationEventResponse[]>([]);
  const [samples, setSamples] = useState<LatencySampleResponse[]>([]);
  const [tools, setTools] = useState<ToolExecutionResponse[]>([]);
  const [loading, setLoading] = useState<boolean>(isValidUuid);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const lastSeqRef = useRef<number>(0);

  const loadInitial = useCallback(async () => {
    if (!isValidUuid) {
      return;
    }
    try {
      const [callData, telemetryData] = await Promise.all([
        getCall(callId),
        getCallTelemetry(callId),
      ]);
      setCall(callData);
      const sorted = mergeEvents([], callData.events);
      if (sorted.length > 0) {
        lastSeqRef.current = sorted[sorted.length - 1].seq;
      }
      setEvents(sorted);
      setSamples(telemetryData.latency_samples);
      setTools(telemetryData.tool_executions);
      setErrorMessage(null);
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        setErrorMessage("Call not found");
      } else {
        setErrorMessage("Unable to load call details");
      }
    } finally {
      setLoading(false);
    }
  }, [callId, isValidUuid]);

  const pollDelta = useCallback(async () => {
    if (!isValidUuid) {
      return;
    }
    try {
      const [eventsData, telemetryData] = await Promise.all([
        getCallEvents(callId, lastSeqRef.current, 200),
        getCallTelemetry(callId),
      ]);
      if (eventsData.items.length > 0) {
        setEvents((prev) => {
          const merged = mergeEvents(prev, eventsData.items);
          lastSeqRef.current = merged[merged.length - 1].seq;
          return merged;
        });
      }
      setSamples(telemetryData.latency_samples);
      setTools(telemetryData.tool_executions);
    } catch {
      // Keep last known view on transient poll error
    }
  }, [callId, isValidUuid]);

  useEffect(() => {
    if (!isValidUuid) {
      return;
    }
    lastSeqRef.current = 0;
    const timer = window.setTimeout(() => {
      void loadInitial();
    }, 0);
    return () => {
      window.clearTimeout(timer);
    };
  }, [callId, isValidUuid, loadInitial]);

  useEffect(() => {
    if (!isValidUuid || !call) {
      return;
    }
    if (call.status !== "created" && call.status !== "active") {
      return;
    }
    const intervalId = window.setInterval(() => {
      void pollDelta();
    }, 3000);
    return () => {
      window.clearInterval(intervalId);
    };
  }, [call, isValidUuid, pollDelta]);

  return (
    <main className="app-shell">
      <header className="topbar">
        <div className="brand">
          <Link href="/" className="muted">
            ? Back to Dashboard
          </Link>
          <h1>Call Detail</h1>
        </div>
        {call ? <span className="status-pill">{call.status}</span> : null}
      </header>

      {!isValidUuid ? (
        <section className="panel" role="alert">
          <p className="error-text">Invalid call ID</p>
        </section>
      ) : errorMessage ? (
        <section className="panel" role="alert">
          <p className="error-text">{errorMessage}</p>
        </section>
      ) : (
        <div className="page-grid">
          <section className="panel" aria-label="Call metadata">
            <div className="panel-header">
              <h2>Session Summary</h2>
              <span className="muted">{call?.room_name ?? "—"}</span>
            </div>
            <div className="call-detail-header">
              <div className="metric-card">
                <div className="metric-label">Active agent</div>
                <div className="metric-value">{call?.active_agent ?? "—"}</div>
              </div>
              <div className="metric-card">
                <div className="metric-label">Handoffs</div>
                <div className="metric-value">
                  {call ? String(call.handoff_count) : "—"}
                </div>
              </div>
              <div className="metric-card">
                <div className="metric-label">Started</div>
                <div className="muted">{formatDateTime(call?.started_at ?? null)}</div>
              </div>
              <div className="metric-card">
                <div className="metric-label">Ended</div>
                <div className="muted">{formatDateTime(call?.ended_at ?? null)}</div>
              </div>
            </div>
          </section>

          <CallTelemetryPanel samples={samples} tools={tools} loading={loading} />
          <CallTimeline events={events} loading={loading} />
        </div>
      )}
    </main>
  );
}