from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncGenerator, AsyncIterable, Coroutine
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID, uuid4

from livekit.agents import AgentSession
from openai import AsyncOpenAI

from relaycore.banking import BankingService
from relaycore.config import settings
from relaycore.database import AsyncSessionLocal
from relaycore.redis_client import redis_client
from relaycore.repositories import finish_tool_execution, insert_tool_execution
from relaycore.security import enforce_policy_guardrail, redact_text

logger = logging.getLogger("relaycore.agent")

AgentRoleName = Literal["triage", "fraud", "account_resolution"]
MAX_BACKGROUND_TASKS = 20
HANDOFF_WATCHDOG_SECONDS = 20.0
CONFIRMATION_AWAIT_SECONDS = 1.0
EVENT_TOPIC = "relaycore.events"


@dataclass
class CallData:
    call_id: UUID
    customer_id: UUID
    room_name: str
    pending_background_tasks: set[asyncio.Task[None]] = field(default_factory=set)
    current_agent: AgentRoleName = "triage"
    handoff_started_at: float | None = None
    pending_handoff_tool_execution_id: UUID | None = None
    pending_handoff_watchdog_task: asyncio.Task[None] | None = None
    pending_source_agent: AgentRoleName | None = None
    active_confirmation_kind: Literal["freeze", "dispute"] | None = None
    active_confirmation_resource_id: UUID | None = None
    confirmation_observation_task: asyncio.Task[None] | None = None
    dropped_background_writes: int = 0
    db_engine: Any = None
    session_factory: Any = None
    openai_client: AsyncOpenAI | None = None


worker_call_data: dict[str, CallData] = {}
worker_sessions: dict[str, AgentSession[CallData]] = {}
worker_rooms: dict[str, Any] = {}
greeted_calls: set[UUID] = set()


def validate_worker_provider_keys() -> None:
    missing = [
        name
        for name, value in (
            ("DEEPGRAM_API_KEY", settings.deepgram_api_key),
            ("OPENAI_API_KEY", settings.openai_api_key),
        )
        if not value.strip()
    ]
    if missing:
        raise RuntimeError(f"Missing required voice-worker provider keys: {', '.join(missing)}")


def build_openai_client() -> AsyncOpenAI:
    if settings.openai_api_key.startswith("sk-"):
        return AsyncOpenAI(api_key=settings.openai_api_key)
    return AsyncOpenAI(
        api_key=settings.openai_api_key,
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )


def spawn_bounded(
    call_data: CallData,
    coroutine: Coroutine[Any, Any, None],
) -> asyncio.Task[None] | None:
    if len(call_data.pending_background_tasks) >= MAX_BACKGROUND_TASKS:
        coroutine.close()
        call_data.dropped_background_writes += 1
        return None

    task: asyncio.Task[None] = asyncio.create_task(coroutine)
    call_data.pending_background_tasks.add(task)

    def _on_done(done_task: asyncio.Task[None]) -> None:
        call_data.pending_background_tasks.discard(done_task)
        if not done_task.cancelled():
            exc = done_task.exception()
            if exc is not None:
                logger.warning(
                    "Background task failed: error=%s call_id=%s",
                    type(exc).__name__,
                    call_data.call_id,
                )

    task.add_done_callback(_on_done)
    return task


async def publish_room_event(room_name: str, payload: dict[str, Any]) -> None:
    room = worker_rooms.get(room_name)
    if room is None:
        return
    try:
        if not room.isconnected():
            return
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        await room.local_participant.publish_data(
            encoded,
            reliable=True,
            topic=EVENT_TOPIC,
        )
    except Exception as exc:
        logger.warning(
            "Failed to publish room event: error=%s room=%s",
            type(exc).__name__,
            room_name,
        )


async def clear_prior_confirmation_keys(call_data: CallData) -> None:
    if (
        call_data.active_confirmation_kind is None
        or call_data.active_confirmation_resource_id is None
    ):
        return
    try:
        async with (call_data.session_factory or AsyncSessionLocal)() as db:
            service = BankingService(db=db, redis=redis_client)
            await service.clear_confirmation(
                customer_id=call_data.customer_id,
                call_id=call_data.call_id,
                action=call_data.active_confirmation_kind,
                resource_id=call_data.active_confirmation_resource_id,
            )
    except Exception as exc:
        logger.warning(
            "Failed clearing prior confirmation keys: error=%s call_id=%s",
            type(exc).__name__,
            call_data.call_id,
        )


async def handoff_watchdog(call_data: CallData, execution_id: UUID) -> None:
    await asyncio.sleep(HANDOFF_WATCHDOG_SECONDS)
    if call_data.pending_handoff_tool_execution_id != execution_id:
        return

    elapsed_ms = (
        (time.perf_counter() - call_data.handoff_started_at) * 1000.0
        if call_data.handoff_started_at is not None
        else HANDOFF_WATCHDOG_SECONDS * 1000.0
    )
    try:
        async with (call_data.session_factory or AsyncSessionLocal)() as db:
            async with db.begin():
                await finish_tool_execution(
                    db=db,
                    execution_id=execution_id,
                    status="failed",
                    result_redacted={"reason": "handoff_timeout"},
                    duration_ms=elapsed_ms,
                )
    except Exception as exc:
        logger.warning(
            "Failed marking timed-out handoff execution: error=%s call_id=%s",
            type(exc).__name__,
            call_data.call_id,
        )
    finally:
        if call_data.pending_handoff_tool_execution_id == execution_id:
            call_data.pending_handoff_tool_execution_id = None
            call_data.pending_handoff_watchdog_task = None
            call_data.pending_source_agent = None
            call_data.handoff_started_at = None


async def prepare_handoff(
    call_data: CallData,
    tool_name: str,
    target_agent: AgentRoleName,
    reason: str,
) -> None:
    safe_reason = redact_text(reason).redacted_text[:240]
    async with (call_data.session_factory or AsyncSessionLocal)() as db:
        async with db.begin():
            execution = await insert_tool_execution(
                db=db,
                call_id=call_data.call_id,
                agent_name=call_data.current_agent,
                tool_name=tool_name,
                idempotency_key=f"{call_data.call_id}:handoff:{uuid4()}",
                request_redacted={"target_agent": target_agent, "reason": safe_reason},
            )
            execution_id = execution.id

    call_data.pending_handoff_tool_execution_id = execution_id
    call_data.pending_source_agent = call_data.current_agent
    call_data.handoff_started_at = time.perf_counter()
    call_data.pending_handoff_watchdog_task = spawn_bounded(
        call_data,
        handoff_watchdog(call_data, execution_id),
    )


async def guarded_text_stream(
    text: AsyncIterable[str],
    call_id: UUID | None = None,
) -> AsyncGenerator[str, None]:
    buffer = ""
    async for chunk in text:
        buffer += chunk
        while True:
            match = re.search(r"[.!?\n]", buffer)
            if match is None:
                break
            end = match.end()
            sentence = buffer[:end]
            buffer = buffer[end:]
            safe_sentence, triggered = enforce_policy_guardrail(sentence)
            if triggered:
                logger.warning("Pre-TTS policy guardrail triggered: call_id=%s", call_id)
                yield safe_sentence
                return
            yield safe_sentence
    if buffer:
        safe_tail, triggered = enforce_policy_guardrail(buffer)
        if triggered:
            logger.warning("Pre-TTS policy guardrail triggered: call_id=%s", call_id)
        yield safe_tail
