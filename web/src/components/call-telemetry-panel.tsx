"use client";

import type {
  LatencySampleResponse,
  ToolExecutionResponse,
} from "@/lib/types";

interface CallTelemetryPanelProps {
  samples: LatencySampleResponse[];
  tools: ToolExecutionResponse[];
  loading: boolean;
}

const STAGE_ORDER = [
  "stt_delay",
  "eot_delay",
  "memory_retrieval",
  "llm_ttft",
  "tts_ttfb",
  "e2e_latency",
  "handoff",
  "tool",
];

function summarizeStages(samples: LatencySampleResponse[]) {
  const byStage = new Map<string, number[]>();
  for (const s of samples) {
    const arr = byStage.get(s.stage) ?? [];
    arr.push(s.duration_ms);
    byStage.set(s.stage, arr);
  }

  return STAGE_ORDER.filter((stage) => byStage.has(stage)).map((stage) => {
    const values = (byStage.get(stage) ?? []).sort((a, b) => a - b);
    const mean = values.reduce((acc, v) => acc + v, 0) / values.length;
    const p95Idx = Math.min(
      values.length - 1,
      Math.ceil((values.length - 1) * 0.95)
    );
    return {
      stage,
      count: values.length,
      meanMs: Math.round(mean),
      p95Ms: Math.round(values[p95Idx]),
    };
  });
}

export default function CallTelemetryPanel({
  samples,
  tools,
  loading,
}: CallTelemetryPanelProps) {
  const stages = summarizeStages(samples);
  const maxMs = Math.max(100, ...stages.map((s) => s.p95Ms));

  return (
    <div className="two-column">
      <section className="panel" aria-label="Stage latency waterfall" aria-busy={loading}>
        <div className="panel-header">
          <h2>Stage Latency Waterfall</h2>
          <span className="muted">{samples.length} samples</span>
        </div>

        {stages.length === 0 ? (
          <p className="empty-state">No latency samples recorded for this call yet.</p>
        ) : (
          <div className="waterfall-list">
            {stages.map((row) => {
              const widthPct = Math.max(4, Math.min(100, (row.meanMs / maxMs) * 100));
              return (
                <div key={row.stage} className="waterfall-row">
                  <div className="waterfall-meta">
                    <strong>{row.stage}</strong>
                    <span className="muted">
                      mean {row.meanMs} ms · p95 {row.p95Ms} ms (n={row.count})
                    </span>
                  </div>
                  <div className="waterfall-track">
                    <div
                      className="waterfall-bar"
                      style={{ width: `${widthPct}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      <section className="panel" aria-label="Tool execution audit" aria-busy={loading}>
        <div className="panel-header">
          <h2>Tool Execution Audit</h2>
          <span className="muted">{tools.length} executions</span>
        </div>

        {tools.length === 0 ? (
          <p className="empty-state">No tool executions recorded for this call.</p>
        ) : (
          <div className="event-list">
            {tools.map((tool) => (
              <div key={tool.id} className="event-row">
                <div className="waterfall-meta">
                  <span>
                    <span className="status-pill">{tool.status}</span>{" "}
                    <strong>{tool.tool_name}</strong>{" "}
                    <span className="muted">({tool.agent_name})</span>
                  </span>
                  <span className="muted">
                    {tool.duration_ms !== null
                      ? `${Math.round(tool.duration_ms)} ms`
                      : "in progress"}
                  </span>
                </div>
                <div className="muted">
                  {new Date(tool.started_at).toLocaleTimeString()}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}