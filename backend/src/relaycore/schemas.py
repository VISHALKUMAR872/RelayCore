from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class CustomerSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    display_name: str
    masked_phone: str


class CreateVoiceTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: UUID


class CreateVoiceTokenResponse(BaseModel):
    call_id: UUID
    room_name: str
    livekit_url: str
    participant_token: str
    expires_at: datetime


class CallSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: Literal["created", "active", "completed", "failed"]
    active_agent: Literal["triage", "fraud", "account_resolution"]
    started_at: datetime | None
    ended_at: datetime | None
    created_at: datetime
    handoff_count: int


class ConversationEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    seq: int
    event_type: str
    speaker: str
    agent_name: str | None
    redacted_text: str | None
    payload: dict[str, Any]
    created_at: datetime


class CallDetail(CallSummary):
    customer_id: UUID
    room_name: str
    events: list[ConversationEventResponse]


class CallListResponse(BaseModel):
    items: list[CallSummary]
    total: int


class EventListResponse(BaseModel):
    items: list[ConversationEventResponse]
    next_after_seq: int | None


class DashboardMetrics(BaseModel):
    calls_today: int
    active_calls: int
    handoff_success_rate: float
    average_handoff_ms: float | None
    p95_end_to_end_latency_ms: float | None
    pii_redaction_count: int


class EvaluationLatestResponse(BaseModel):
    run_id: UUID
    strategy: str
    status: str
    report: dict[str, Any]
    started_at: datetime
    completed_at: datetime | None


class ErrorResponse(BaseModel):
    detail: str
    code: str


class LatencySampleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    speech_id: str | None
    stage: str
    duration_ms: float
    success: bool
    attributes: dict[str, Any]
    created_at: datetime


class ToolExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    agent_name: str
    tool_name: str
    status: str
    duration_ms: float | None
    started_at: datetime
    finished_at: datetime | None


class CallTelemetryResponse(BaseModel):
    latency_samples: list[LatencySampleResponse]
    tool_executions: list[ToolExecutionResponse]
