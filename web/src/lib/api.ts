import type {
  CallDetail,
  CallListResponse,
  CallTelemetryResponse,
  CreateVoiceTokenRequest,
  CreateVoiceTokenResponse,
  CustomerSummary,
  DashboardMetrics,
  EvaluationLatestResponse,
  EventListResponse,
} from "@/lib/types";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  if (!path.startsWith("/api/v1/")) {
    throw new Error("Invalid API path");
  }

  const headers = new Headers(init?.headers);
  if (init?.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(`/api/backend${path}`, {
    ...init,
    headers,
    cache: "no-store",
    credentials: "same-origin",
  });

  const contentType = response.headers.get("content-type") ?? "";
  const isJson = contentType.toLowerCase().includes("application/json");

  if (!response.ok) {
    if (isJson) {
      try {
        const body = (await response.json()) as {
          detail?: unknown;
          code?: unknown;
        };
        const code = typeof body.code === "string" ? body.code : "API_ERROR";
        const detail =
          typeof body.detail === "string" ? body.detail : "Request failed";
        throw new ApiError(response.status, code, detail);
      } catch (err) {
        if (err instanceof ApiError) {
          throw err;
        }
      }
    }
    throw new ApiError(response.status, "API_ERROR", "Request failed");
  }

  if (!isJson) {
    throw new ApiError(502, "INVALID_RESPONSE", "Unexpected non-JSON response");
  }

  return (await response.json()) as T;
}

export function getDemoCustomer(): Promise<CustomerSummary> {
  return apiFetch<CustomerSummary>("/api/v1/customers/demo");
}

export function getCalls(limit = 20): Promise<CallListResponse> {
  return apiFetch<CallListResponse>(`/api/v1/calls?limit=${encodeURIComponent(String(limit))}`);
}

export function getCall(callId: string): Promise<CallDetail> {
  return apiFetch<CallDetail>(`/api/v1/calls/${encodeURIComponent(callId)}`);
}

export function getCallEvents(
  callId: string,
  afterSeq = 0,
  limit = 100
): Promise<EventListResponse> {
  const params = new URLSearchParams({
    after_seq: String(afterSeq),
    limit: String(limit),
  });
  return apiFetch<EventListResponse>(
    `/api/v1/calls/${encodeURIComponent(callId)}/events?${params.toString()}`
  );
}

export function getDashboardMetrics(): Promise<DashboardMetrics> {
  return apiFetch<DashboardMetrics>("/api/v1/dashboard/metrics");
}

export function createVoiceToken(
  payload: CreateVoiceTokenRequest
): Promise<CreateVoiceTokenResponse> {
  return apiFetch<CreateVoiceTokenResponse>("/api/v1/voice/token", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getLatestEvaluation(): Promise<EvaluationLatestResponse> {
  return apiFetch<EvaluationLatestResponse>("/api/v1/evaluations/latest");
}


export function getCallTelemetry(callId: string): Promise<CallTelemetryResponse> {
  return apiFetch<CallTelemetryResponse>(
    `/api/v1/calls/${encodeURIComponent(callId)}/telemetry`
  );
}