export type CallStatus = "created" | "active" | "completed" | "failed";
export type AgentRole = "triage" | "fraud" | "account_resolution";

export interface CustomerSummary {
  id: string;
  display_name: string;
  masked_phone: string;
}

export interface CreateVoiceTokenRequest {
  customer_id: string;
}

export interface CreateVoiceTokenResponse {
  call_id: string;
  room_name: string;
  livekit_url: string;
  participant_token: string;
  expires_at: string;
}

export interface CallSummary {
  id: string;
  status: CallStatus;
  active_agent: AgentRole;
  started_at: string | null;
  ended_at: string | null;
  created_at: string;
  handoff_count: number;
}

export interface ConversationEventResponse {
  id: string;
  seq: number;
  event_type: string;
  speaker: string;
  agent_name: string | null;
  redacted_text: string | null;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface CallDetail extends CallSummary {
  customer_id: string;
  room_name: string;
  events: ConversationEventResponse[];
}

export interface CallListResponse {
  items: CallSummary[];
  total: number;
}

export interface EventListResponse {
  items: ConversationEventResponse[];
  next_after_seq: number | null;
}

export interface DashboardMetrics {
  calls_today: number;
  active_calls: number;
  handoff_success_rate: number;
  average_handoff_ms: number | null;
  p95_end_to_end_latency_ms: number | null;
  pii_redaction_count: number;
}

export interface EvaluationLatestResponse {
  run_id: string;
  strategy: string;
  status: string;
  report: Record<string, unknown>;
  started_at: string;
  completed_at: string | null;
}

export type RelayCoreRoomEvent =
  | {
      type: "agent_state";
      call_id: string;
      occurred_at: string;
      agent: AgentRole;
      state: "active";
    }
  | {
      type: "transcript";
      call_id: string;
      occurred_at: string;
      speaker: "user" | "assistant";
      agent: string;
      text: string;
      seq: number;
    }
  | {
      type: "handoff";
      call_id: string;
      occurred_at: string;
      from_agent: string;
      to_agent: string;
      handoff_ms: number;
    }
  | {
      type: "tool_status";
      call_id: string;
      occurred_at: string;
      tool_name: string;
      status: "started" | "succeeded" | "failed" | "denied";
      summary: string;
    };


export interface LatencySampleResponse {
  id: string;
  speech_id: string | null;
  stage: string;
  duration_ms: number;
  success: boolean;
  attributes: Record<string, unknown>;
  created_at: string;
}

export interface ToolExecutionResponse {
  id: string;
  agent_name: string;
  tool_name: string;
  status: string;
  duration_ms: number | null;
  started_at: string;
  finished_at: string | null;
}

export interface CallTelemetryResponse {
  latency_samples: LatencySampleResponse[];
  tool_executions: ToolExecutionResponse[];
}
