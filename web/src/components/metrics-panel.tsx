"use client";

import type { DashboardMetrics } from "@/lib/types";

interface MetricsPanelProps {
  metrics: DashboardMetrics | null;
  loading: boolean;
}

function formatRate(value: number | undefined): string {
  if (value === undefined || Number.isNaN(value)) {
    return "—";
  }
  return `${(value * 100).toFixed(1)}%`;
}

function formatMs(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  return `${Math.round(value)} ms`;
}

export default function MetricsPanel({ metrics, loading }: MetricsPanelProps) {
  const cards = [
    {
      label: "Calls today",
      value: metrics ? String(metrics.calls_today) : "—",
    },
    {
      label: "Active calls",
      value: metrics ? String(metrics.active_calls) : "—",
    },
    {
      label: "Handoff success rate",
      value: metrics ? formatRate(metrics.handoff_success_rate) : "—",
    },
    {
      label: "Mean handoff latency",
      value: metrics ? formatMs(metrics.average_handoff_ms) : "—",
    },
    {
      label: "P95 end-to-end latency",
      value: metrics ? formatMs(metrics.p95_end_to_end_latency_ms) : "—",
    },
    {
      label: "PII redactions (24h)",
      value: metrics ? String(metrics.pii_redaction_count) : "—",
    },
  ];

  return (
    <section className="panel" aria-label="Operational metrics" aria-busy={loading}>
      <div className="panel-header">
        <h2>Operational Metrics</h2>
        <span className="muted">{loading ? "Updating..." : "Live telemetry"}</span>
      </div>
      <div className="metric-grid">
        {cards.map((card) => (
          <div key={card.label} className="metric-card">
            <div className="metric-value">{loading && !metrics ? "..." : card.value}</div>
            <div className="metric-label">{card.label}</div>
          </div>
        ))}
      </div>
    </section>
  );
}
