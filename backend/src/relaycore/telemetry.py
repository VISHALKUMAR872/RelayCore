import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID, uuid4

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from relaycore.config import settings
from relaycore.database import AsyncSessionLocal
from relaycore.repositories import append_event, insert_latency_sample

logger = logging.getLogger(__name__)

ALLOWED_LATENCY_STAGES = frozenset(
    {
        "stt_delay",
        "eot_delay",
        "llm_ttft",
        "tts_ttfb",
        "e2e_latency",
        "handoff",
        "tool",
        "memory_retrieval",
    }
)

_SAFE_SPAN_ATTRIBUTE_KEYS = frozenset(
    {
        "call_id",
        "tool_name",
        "agent_name",
        "stage",
        "success",
        "duration_ms",
        "trace_id",
        "from_agent",
        "to_agent",
    }
)

_telemetry_configured = False


def _parse_otlp_headers(raw_headers: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for pair in raw_headers.split(","):
        if "=" not in pair:
            continue
        key, value = pair.split("=", 1)
        clean_key = key.strip()
        clean_value = value.strip()
        if clean_key:
            headers[clean_key] = clean_value
    return headers


def configure_telemetry() -> None:
    global _telemetry_configured
    if _telemetry_configured:
        return

    resource = Resource.create({"service.name": settings.otel_service_name})
    provider = TracerProvider(resource=resource)

    if settings.otel_traces_exporter == "otlp" and settings.otel_exporter_otlp_endpoint.strip():
        exporter = OTLPSpanExporter(
            endpoint=settings.otel_exporter_otlp_endpoint.strip(),
            headers=_parse_otlp_headers(settings.otel_exporter_otlp_headers),
        )
        provider.add_span_processor(BatchSpanProcessor(exporter))

    trace.set_tracer_provider(provider)
    _telemetry_configured = True


@contextmanager
def trace_operation(
    name: str,
    attributes: dict[str, str | int | float | bool] | None = None,
) -> Iterator[trace.Span]:
    tracer = trace.get_tracer("relaycore")
    safe_attrs: dict[str, str | int | float | bool] = {"trace_id": uuid4().hex}
    if attributes:
        for key, value in attributes.items():
            if key in _SAFE_SPAN_ATTRIBUTE_KEYS and isinstance(value, (str, int, float, bool)):
                safe_attrs[key] = value
    with tracer.start_as_current_span(name, attributes=safe_attrs) as span:
        yield span


async def record_latency(
    call_id: UUID,
    stage: str,
    duration_ms: float,
    speech_id: str | None = None,
    attributes: dict[str, str | int | float | bool] | None = None,
    session_factory: Any = None,
) -> None:
    if stage not in ALLOWED_LATENCY_STAGES:
        logger.warning("Ignoring unknown latency stage=%s call_id=%s", stage, call_id)
        return

    safe_attrs: dict[str, str | int | float | bool] = {}
    if attributes:
        for key, value in attributes.items():
            if key in _SAFE_SPAN_ATTRIBUTE_KEYS and isinstance(value, (str, int, float, bool)):
                safe_attrs[key] = value

    try:
        factory = session_factory or AsyncSessionLocal
        async with factory() as db:
            async with db.begin():
                await insert_latency_sample(
                    db=db,
                    call_id=call_id,
                    stage=stage,
                    duration_ms=max(0.0, float(duration_ms)),
                    speech_id=speech_id,
                    attributes=safe_attrs,
                )
    except Exception as exc:
        logger.warning(
            "Failed to record latency sample: error=%s call_id=%s",
            type(exc).__name__,
            call_id,
        )


async def record_redaction(
    call_id: UUID,
    categories: list[str],
    redaction_count: int,
    session_factory: Any = None,
) -> None:
    if redaction_count <= 0:
        return
    try:
        factory = session_factory or AsyncSessionLocal
        async with factory() as db:
            async with db.begin():
                await append_event(
                    db=db,
                    call_id=call_id,
                    event_type="pii_redaction",
                    speaker="system",
                    agent_name=None,
                    redacted_text=None,
                    payload={
                        "categories": list(categories),
                        "redaction_count": int(redaction_count),
                    },
                )
    except Exception as exc:
        logger.warning(
            "Failed to record PII redaction event: error=%s call_id=%s",
            type(exc).__name__,
            call_id,
        )
