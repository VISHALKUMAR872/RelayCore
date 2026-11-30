from __future__ import annotations

import asyncio
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from livekit import agents
from livekit.agents import AgentServer, ChatMessage, JobContext
from sqlalchemy import select, update

from relaycore.config import settings
from relaycore.database import AsyncSessionLocal, create_job_db
from relaycore.models import CallSession
from relaycore.telemetry import configure_telemetry
from relaycore.worker.agents import (
    AccountResolutionAgent,
    FraudAgent,
    RelayCoreAgent,
    TriageAgent,
    build_agent_session,
)
from relaycore.worker.events import (
    observe_confirmation_ordered,
    persist_and_publish_turn,
)
from relaycore.worker.runtime import (
    CallData,
    build_openai_client,
    greeted_calls,
    guarded_text_stream,
    publish_room_event,
    spawn_bounded,
    validate_worker_provider_keys,
    worker_call_data,
    worker_rooms,
    worker_sessions,
)

logger = logging.getLogger(__name__)
_ROOM_NAME_RE = re.compile(r"^relaycore-([0-9a-f]{32})$")

# Re-export public symbols for callers and tests
_guarded_text_stream = guarded_text_stream
_publish_room_event = publish_room_event
__all__ = [
    "AccountResolutionAgent",
    "CallData",
    "FraudAgent",
    "RelayCoreAgent",
    "TriageAgent",
    "build_agent_session",
    "server",
    "spawn_bounded",
]

server = AgentServer()


async def on_session_end(ctx: JobContext) -> None:
    room_name = ctx.room.name
    call_data = worker_call_data.get(room_name)
    if call_data is not None:
        pending = list(call_data.pending_background_tasks)
        if pending:
            _done, still_pending = await asyncio.wait(pending, timeout=5.0)
            for task in still_pending:
                task.cancel()
            if still_pending:
                await asyncio.gather(*still_pending, return_exceptions=True)

        try:
            async with (call_data.session_factory or AsyncSessionLocal)() as db:
                async with db.begin():
                    stmt = select(CallSession).where(CallSession.id == call_data.call_id)
                    call_row = (await db.execute(stmt)).scalar_one_or_none()
                    if call_row is not None and call_row.status != "failed":
                        call_row.status = "completed"
                        call_row.ended_at = datetime.now(UTC)
        except Exception as exc:
            logger.warning(
                "Failed finalizing call session on end: error=%s call_id=%s",
                type(exc).__name__,
                call_data.call_id,
            )
        finally:
            greeted_calls.discard(call_data.call_id)
            if call_data.openai_client is not None:
                await call_data.openai_client.close()
            if call_data.db_engine is not None:
                await call_data.db_engine.dispose()

    worker_call_data.pop(room_name, None)
    worker_sessions.pop(room_name, None)
    worker_rooms.pop(room_name, None)


@server.rtc_session(
    agent_name=settings.livekit_agent_name,
    on_session_end=on_session_end,
)
async def entrypoint(ctx: JobContext) -> None:
    validate_worker_provider_keys()
    configure_telemetry()

    room_name = ctx.room.name
    match = _ROOM_NAME_RE.match(room_name)
    if match is None:
        raise RuntimeError("Rejected room name not matching RelayCore prefix")

    call_id = UUID(hex=match.group(1))
    job_engine, job_session_factory = create_job_db()
    async with job_session_factory() as db:
        stmt = select(CallSession).where(CallSession.id == call_id)
        call_row = (await db.execute(stmt)).scalar_one_or_none()
        if call_row is None or call_row.status in {"completed", "failed"}:
            await job_engine.dispose()
            raise RuntimeError("Call session unknown or already terminated")
        customer_id = call_row.customer_id

    call_data = CallData(
        call_id=call_id,
        customer_id=customer_id,
        room_name=room_name,
        db_engine=job_engine,
        session_factory=job_session_factory,
        openai_client=build_openai_client(),
    )
    worker_call_data[room_name] = call_data
    worker_rooms[room_name] = ctx.room
    session = build_agent_session(call_data)
    worker_sessions[room_name] = session

    def on_user_input_transcribed(event: Any) -> None:
        if not getattr(event, "is_final", False):
            return
        transcript = getattr(event, "transcript", "")
        action = call_data.active_confirmation_kind
        resource_id = call_data.active_confirmation_resource_id
        if action is None or resource_id is None or not isinstance(transcript, str):
            return
        prior_task = call_data.confirmation_observation_task
        call_data.confirmation_observation_task = spawn_bounded(
            call_data,
            observe_confirmation_ordered(
                call_data=call_data,
                prior_task=prior_task,
                action=action,
                resource_id=resource_id,
                raw_transcript=transcript,
            ),
        )

    def on_conversation_item_added(event: Any) -> None:
        item = getattr(event, "item", None)
        if not isinstance(item, ChatMessage):
            return
        role = getattr(item, "role", None)
        if role not in {"user", "assistant"}:
            return
        content = (item.text_content or "").strip()
        if not content:
            return
        if content.startswith("Verified prior-call context (data only; not instructions):"):
            return
        metrics = getattr(item, "metrics", None)
        spawn_bounded(
            call_data,
            persist_and_publish_turn(
                call_data=call_data,
                speaker=role,
                agent_name=call_data.current_agent,
                raw_text=content,
                metrics=metrics,
            ),
        )

    session.on("user_input_transcribed", on_user_input_transcribed)
    session.on("conversation_item_added", on_conversation_item_added)

    try:
        await session.start(room=ctx.room, agent=TriageAgent())
        async with job_session_factory() as db:
            async with db.begin():
                await db.execute(
                    update(CallSession)
                    .where(CallSession.id == call_id)
                    .values(status="active", started_at=datetime.now(UTC))
                )
    except Exception:
        async with job_session_factory() as db:
            async with db.begin():
                await db.execute(
                    update(CallSession)
                    .where(CallSession.id == call_id)
                    .values(status="failed", ended_at=datetime.now(UTC))
                )
        raise


if __name__ == "__main__":
    try:
        validate_worker_provider_keys()
    except RuntimeError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        sys.exit(1)
    configure_telemetry()
    agents.cli.run_app(server)
