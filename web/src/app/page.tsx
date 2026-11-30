"use client";

import { useCallback, useEffect, useState } from "react";

import CallList from "@/components/call-list";
import MetricsPanel from "@/components/metrics-panel";
import VoiceConsole from "@/components/voice-console";
import { getCalls, getDashboardMetrics, getDemoCustomer } from "@/lib/api";
import type { CallSummary, CustomerSummary, DashboardMetrics } from "@/lib/types";

export default function DashboardPage() {
  const [customer, setCustomer] = useState<CustomerSummary | null>(null);
  const [calls, setCalls] = useState<CallSummary[]>([]);
  const [metrics, setMetrics] = useState<DashboardMetrics | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const loadInitial = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [customerData, callsData, metricsData] = await Promise.all([
        getDemoCustomer(),
        getCalls(20),
        getDashboardMetrics(),
      ]);
      setCustomer(customerData);
      setCalls(callsData.items);
      setMetrics(metricsData);
    } catch {
      setError("Dashboard unavailable");
    } finally {
      setLoading(false);
    }
  }, []);

  const refreshOperationalData = useCallback(async () => {
    if (document.visibilityState !== "visible") {
      return;
    }
    try {
      const [callsData, metricsData] = await Promise.all([
        getCalls(20),
        getDashboardMetrics(),
      ]);
      setCalls(callsData.items);
      setMetrics(metricsData);
    } catch {
      // Preserve last known dashboard state on transient refresh failure
    }
  }, []);

  useEffect(() => {
    let active = true;
    Promise.all([getDemoCustomer(), getCalls(20), getDashboardMetrics()])
      .then(([customerData, callsData, metricsData]) => {
        if (!active) return;
        setCustomer(customerData);
        setCalls(callsData.items);
        setMetrics(metricsData);
      })
      .catch(() => {
        if (!active) return;
        setError("Dashboard unavailable");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!customer) {
      return;
    }
    const intervalId = window.setInterval(() => {
      void refreshOperationalData();
    }, 10000);

    const handleVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        void refreshOperationalData();
      }
    };
    document.addEventListener("visibilitychange", handleVisibilityChange);

    return () => {
      window.clearInterval(intervalId);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    };
  }, [customer, refreshOperationalData]);

  const handleCallCreated = useCallback(
    () => {
      void refreshOperationalData();
    },
    [refreshOperationalData]
  );

  return (
    <main className="app-shell">
      <header className="topbar">
        <div className="brand">
          <h1>RELAYCORE / VOICE OPERATIONS</h1>
          <p className="muted">
            Multi-agent voice orchestration for secure customer operations
          </p>
        </div>
        <span className="status-pill">LOCAL DEMO</span>
      </header>

      {error && !customer ? (
        <section className="panel" role="alert">
          <h2>Dashboard unavailable</h2>
          <p className="error-text">
            Could not load demo customer profile or backend metrics.
          </p>
          <div>
            <button
              type="button"
              className="secondary-button"
              onClick={() => void loadInitial()}
            >
              Retry
            </button>
          </div>
        </section>
      ) : (
        <div className="page-grid">
          <MetricsPanel metrics={metrics} loading={loading} />
          <div className="two-column">
            {customer ? (
              <VoiceConsole
                customer={customer}
                onCallCreated={handleCallCreated}
              />
            ) : (
              <section className="panel" aria-busy="true">
                <p className="muted">Loading voice console...</p>
              </section>
            )}
            <CallList calls={calls} loading={loading} />
          </div>
        </div>
      )}
    </main>
  );
}
