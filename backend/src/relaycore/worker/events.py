from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from relaycore.banking import BankingService
from relaycore.database import AsyncSessionLocal
from relaycore.memory import MemoryService
from relaycore.redis_client import redis_client
from relaycore.repositories import append_event
from relaycore.security import enforce_policy_guardrail, redact_text
from relaycore.telemetry import record_latency, record_redaction
from relaycore.worker.runtime import (
    CallData,
    build_openai_client,
    publish_room_event,
    spawn_bounded,
)

logger = logging.getLogger("relaycore.agent")


def extract_metric_samples(
    speaker: Literal["user", "assistant"],
    metrics: Any,
) -> tuple[str | None, list[tuple[str, float]]]:
    if metrics is None:
        return None, []
    metric_map = (
        (("transcription_delay", "stt_delay"), ("end_of_turn_delay", "eot_delay"))
        if speaker == "user"
        else (
            ("llm_node_ttft", "llm_ttft"),
            ("tts_node_ttfb", "tts_ttfb"),
            ("e2e_latency", "e2e_latency"),
        )
    )
    speech_id = (
        metrics.get("speech_id")
        if isinstance(metrics, dict)
        else getattr(metrics, "speech_id", None)
    )
    samples: list[tuple[str, float]] = []
    for attr_name, stage in metric_map:
        value_seconds = (
            metrics.get(attr_name)
            if isinstance(metrics, dict)
            else getattr(metrics, attr_name, None)
        )
        if isinstance(value_seconds, (int, float)) and value_seconds >= 0:
            samples.append((stage, float(value_seconds) * 1000.0))
    return (str(speech_id) if speech_id else None), samples


async def observe_confirmation_ordered(
    call_data: CallData,
    prior_task: asyncio.Task[None] | None,
    action: Literal["freeze", "dispute"],
    resource_id: UUID,
    raw_transcript: str,
) -> None:
    if prior_task is not None and not prior_task.done():
        try:
            await prior_task
        except Exception:
            pass

    async with (call_data.session_factory or AsyncSessionLocal)() as db:
        service = BankingService(db=db, redis=redis_client)
        matched = await service.observe_user_confirmation(
            customer_id=call_data.customer_id,
            call_id=call_data.call_id,
            action=action,
            resource_id=resource_id,
            transcript=raw_transcript,
        )
        if not matched:
            exists = await service.pending_confirmation_exists(
                customer_id=call_data.customer_id,
                call_id=call_data.call_id,
                action=action,
                resource_id=resource_id,
            )
            if not exists and (
                call_data.active_confirmation_kind == action
                and call_data.active_confirmation_resource_id == resource_id
            ):
                call_data.active_confirmation_kind = None
                call_data.active_confirmation_resource_id = None


async def store_case_fact_bg(call_data: CallData, fact: str) -> None:
    client = call_data.openai_client or build_openai_client()
    async with (call_data.session_factory or AsyncSessionLocal)() as db:
        async with db.begin():
            memory_service = MemoryService(db=db, openai_client=client)
            await memory_service.store_case_fact(
                customer_id=call_data.customer_id,
                call_id=call_data.call_id,
                fact=fact,
            )


async def persist_and_publish_turn(
    call_data: CallData,
    speaker: Literal["user", "assistant"],
    agent_name: str,
    raw_text: str,
    metrics: Any,
) -> None:
    if speaker == "assistant":
        raw_text, guardrail_hit = enforce_policy_guardrail(raw_text)
        if guardrail_hit:
            logger.warning("Policy guardrail triggered: call_id=%s", call_data.call_id)
    redaction = redact_text(raw_text)
    redacted_text = redaction.redacted_text
    if not redacted_text.strip():
        return

    async with (call_data.session_factory or AsyncSessionLocal)() as db:
        async with db.begin():
            event = await append_event(
                db=db,
                call_id=call_data.call_id,
                event_type="transcript",
                speaker=speaker,
                agent_name=agent_name,
                redacted_text=redacted_text,
                payload={"redacted": redaction.count > 0},
            )
            seq = event.seq

    await publish_room_event(
        call_data.room_name,
        {
            "type": "transcript",
            "call_id": str(call_data.call_id),
            "occurred_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "speaker": speaker,
            "agent": agent_name,
            "text": redacted_text,
            "seq": seq,
        },
    )

    if redaction.count > 0:
        spawn_bounded(
            call_data,
            record_redaction(
                call_id=call_data.call_id,
                categories=redaction.categories,
                redaction_count=redaction.count,
                session_factory=call_data.session_factory,
            ),
        )

    speech_id, metric_samples = extract_metric_samples(speaker, metrics)
    for stage, duration_ms in metric_samples:
        spawn_bounded(
            call_data,
            record_latency(
                call_id=call_data.call_id,
                stage=stage,
                duration_ms=duration_ms,
                speech_id=speech_id,
                session_factory=call_data.session_factory,
                attributes={"agent_name": agent_name, "success": True},
            ),
        )

    client = call_data.openai_client or build_openai_client()
    async with (call_data.session_factory or AsyncSessionLocal)() as db:
        async with db.begin():
            memory_service = MemoryService(db=db, openai_client=client)
            await memory_service.store_turn(
                customer_id=call_data.customer_id,
                call_id=call_data.call_id,
                text=redacted_text,
                importance=3,
            )
