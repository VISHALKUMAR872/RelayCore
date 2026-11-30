from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Integer, cast, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from relaycore.models import (
    CallSession,
    ConversationEvent,
    Customer,
    EvaluationRun,
    LatencySample,
    MemoryItem,
    PaymentCard,
    ToolExecution,
    Transaction,
)

DEMO_CUSTOMER_EXTERNAL_REF = "DEMO-CUSTOMER-001"
TRANSFER_TOOL_NAMES = (
    "transfer_to_fraud",
    "transfer_to_account_resolution",
    "transfer_to_triage",
)


async def get_demo_customer(db: AsyncSession) -> Customer | None:
    stmt = select(Customer).where(Customer.external_ref == DEMO_CUSTOMER_EXTERNAL_REF)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_customer_by_id(db: AsyncSession, customer_id: UUID) -> Customer | None:
    stmt = select(Customer).where(Customer.id == customer_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def create_call(
    db: AsyncSession,
    customer_id: UUID,
    room_name: str,
    call_id: UUID | None = None,
) -> CallSession:
    call = CallSession(
        customer_id=customer_id,
        room_name=room_name,
        status="created",
        active_agent="triage",
        handoff_count=0,
        last_event_seq=0,
    )
    if call_id is not None:
        call.id = call_id
    db.add(call)
    await db.flush()
    return call


async def get_call_for_customer(
    db: AsyncSession,
    call_id: UUID,
    customer_id: UUID,
) -> CallSession | None:
    stmt = select(CallSession).where(
        CallSession.id == call_id,
        CallSession.customer_id == customer_id,
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_calls_for_customer(
    db: AsyncSession,
    customer_id: UUID,
    limit: int,
) -> tuple[list[CallSession], int]:
    total_stmt = select(func.count(CallSession.id)).where(CallSession.customer_id == customer_id)
    total = int((await db.execute(total_stmt)).scalar_one())

    items_stmt = (
        select(CallSession)
        .where(CallSession.customer_id == customer_id)
        .order_by(CallSession.created_at.desc())
        .limit(limit)
    )
    items = list((await db.execute(items_stmt)).scalars().all())
    return items, total


async def append_event(
    db: AsyncSession,
    call_id: UUID,
    event_type: str,
    speaker: str,
    agent_name: str | None,
    redacted_text: str | None,
    payload: dict[str, Any],
) -> ConversationEvent:
    seq_result = await db.execute(
        text(
            "UPDATE call_sessions "
            "SET last_event_seq = last_event_seq + 1 "
            "WHERE id = :call_id "
            "RETURNING last_event_seq"
        ),
        {"call_id": call_id},
    )
    seq_row = seq_result.first()
    if seq_row is None:
        raise LookupError(f"Call session not found: {call_id}")

    event = ConversationEvent(
        call_id=call_id,
        seq=int(seq_row[0]),
        event_type=event_type,
        speaker=speaker,
        agent_name=agent_name,
        redacted_text=redacted_text,
        payload=dict(payload),
    )
    db.add(event)
    await db.flush()
    return event


async def get_call_events(
    db: AsyncSession,
    call_id: UUID,
    after_seq: int,
    limit: int,
) -> tuple[list[ConversationEvent], int | None]:
    stmt = (
        select(ConversationEvent)
        .where(
            ConversationEvent.call_id == call_id,
            ConversationEvent.seq > after_seq,
        )
        .order_by(ConversationEvent.seq.asc())
        .limit(limit)
    )
    events = list((await db.execute(stmt)).scalars().all())
    next_after_seq = events[-1].seq if events else None
    return events, next_after_seq


async def list_transactions(
    db: AsyncSession,
    customer_id: UUID,
    limit: int = 10,
) -> list[Transaction]:
    stmt = (
        select(Transaction)
        .where(Transaction.customer_id == customer_id)
        .order_by(Transaction.occurred_at.desc())
        .limit(limit)
    )
    return list((await db.execute(stmt)).scalars().all())


async def get_transaction(
    db: AsyncSession,
    customer_id: UUID,
    transaction_id: UUID,
) -> Transaction | None:
    stmt = select(Transaction).where(
        Transaction.id == transaction_id,
        Transaction.customer_id == customer_id,
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_card_for_customer(
    db: AsyncSession,
    customer_id: UUID,
) -> PaymentCard | None:
    stmt = (
        select(PaymentCard)
        .where(PaymentCard.customer_id == customer_id)
        .order_by(PaymentCard.created_at.desc())
        .limit(1)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def insert_tool_execution(
    db: AsyncSession,
    call_id: UUID,
    agent_name: str,
    tool_name: str,
    idempotency_key: str,
    request_redacted: dict[str, Any],
) -> ToolExecution:
    execution = ToolExecution(
        call_id=call_id,
        agent_name=agent_name,
        tool_name=tool_name,
        idempotency_key=idempotency_key,
        status="started",
        request_redacted=dict(request_redacted),
        result_redacted={},
    )
    db.add(execution)
    await db.flush()
    return execution


async def finish_tool_execution(
    db: AsyncSession,
    execution_id: UUID,
    status: Literal["succeeded", "failed", "denied"],
    result_redacted: dict[str, Any],
    duration_ms: float,
) -> ToolExecution:
    stmt = select(ToolExecution).where(ToolExecution.id == execution_id)
    execution = (await db.execute(stmt)).scalar_one_or_none()
    if execution is None:
        raise LookupError(f"Tool execution not found: {execution_id}")

    execution.status = status
    execution.result_redacted = dict(result_redacted)
    execution.duration_ms = max(0.0, float(duration_ms))
    execution.finished_at = datetime.now(UTC)
    await db.flush()
    return execution


async def insert_latency_sample(
    db: AsyncSession,
    call_id: UUID,
    stage: str,
    duration_ms: float,
    speech_id: str | None = None,
    attributes: dict[str, Any] | None = None,
) -> LatencySample:
    sample = LatencySample(
        call_id=call_id,
        speech_id=speech_id,
        stage=stage,
        duration_ms=max(0.0, float(duration_ms)),
        success=True,
        attributes=dict(attributes or {}),
    )
    db.add(sample)
    await db.flush()
    return sample


async def create_memory_item(
    db: AsyncSession,
    customer_id: UUID,
    source_call_id: UUID,
    memory_kind: str,
    content_redacted: str,
    embedding: list[float],
    importance: int,
    expires_at: datetime,
) -> MemoryItem:
    item = MemoryItem(
        customer_id=customer_id,
        source_call_id=source_call_id,
        memory_kind=memory_kind,
        content_redacted=content_redacted,
        embedding=embedding,
        importance=importance,
        expires_at=expires_at,
    )
    db.add(item)
    await db.flush()
    return item


async def search_memory_items(
    db: AsyncSession,
    customer_id: UUID,
    query_embedding: list[float],
    limit: int,
    now: datetime,
    max_distance: float = 0.45,
) -> list[MemoryItem]:
    capped_limit = max(1, min(limit, 4))
    distance = MemoryItem.embedding.cosine_distance(query_embedding)
    stmt = (
        select(MemoryItem)
        .where(
            MemoryItem.customer_id == customer_id,
            or_(MemoryItem.expires_at.is_(None), MemoryItem.expires_at > now),
            distance <= max_distance,
        )
        .order_by(distance)
        .limit(capped_limit)
    )
    return list((await db.execute(stmt)).scalars().all())


async def get_latest_evaluation(db: AsyncSession) -> EvaluationRun | None:
    stmt = (
        select(EvaluationRun)
        .where(EvaluationRun.status == "completed")
        .order_by(EvaluationRun.completed_at.desc(), EvaluationRun.started_at.desc())
        .limit(1)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_dashboard_metrics(
    db: AsyncSession,
    customer_id: UUID,
    now: datetime | None = None,
) -> dict[str, Any]:
    current_time = now or datetime.now(UTC)
    utc_midnight = current_time.replace(hour=0, minute=0, second=0, microsecond=0)
    last_24h = current_time - timedelta(hours=24)

    calls_today_stmt = select(func.count(CallSession.id)).where(
        CallSession.customer_id == customer_id,
        CallSession.created_at >= utc_midnight,
    )
    calls_today = int((await db.execute(calls_today_stmt)).scalar_one())

    active_calls_stmt = select(func.count(CallSession.id)).where(
        CallSession.customer_id == customer_id,
        CallSession.status == "active",
    )
    active_calls = int((await db.execute(active_calls_stmt)).scalar_one())

    total_handoffs_stmt = (
        select(func.count(ToolExecution.id))
        .join(CallSession, ToolExecution.call_id == CallSession.id)
        .where(
            CallSession.customer_id == customer_id,
            ToolExecution.tool_name.in_(TRANSFER_TOOL_NAMES),
            ToolExecution.status.in_(("started", "succeeded", "failed", "denied")),
        )
    )
    total_handoffs = int((await db.execute(total_handoffs_stmt)).scalar_one())

    succeeded_handoffs_stmt = (
        select(func.count(ToolExecution.id))
        .join(CallSession, ToolExecution.call_id == CallSession.id)
        .where(
            CallSession.customer_id == customer_id,
            ToolExecution.tool_name.in_(TRANSFER_TOOL_NAMES),
            ToolExecution.status == "succeeded",
        )
    )
    succeeded_handoffs = int((await db.execute(succeeded_handoffs_stmt)).scalar_one())
    handoff_success_rate = (
        float(succeeded_handoffs) / float(total_handoffs) if total_handoffs > 0 else 0.0
    )

    avg_handoff_stmt = (
        select(func.avg(LatencySample.duration_ms))
        .join(CallSession, LatencySample.call_id == CallSession.id)
        .where(
            CallSession.customer_id == customer_id,
            LatencySample.stage == "handoff",
        )
    )
    avg_handoff_raw = (await db.execute(avg_handoff_stmt)).scalar_one_or_none()
    average_handoff_ms = float(avg_handoff_raw) if avg_handoff_raw is not None else None

    p95_e2e_stmt = (
        select(func.percentile_cont(0.95).within_group(LatencySample.duration_ms))
        .join(CallSession, LatencySample.call_id == CallSession.id)
        .where(
            CallSession.customer_id == customer_id,
            LatencySample.stage == "e2e_latency",
        )
    )
    p95_e2e_raw = (await db.execute(p95_e2e_stmt)).scalar_one_or_none()
    p95_end_to_end_latency_ms = float(p95_e2e_raw) if p95_e2e_raw is not None else None

    pii_count_stmt = (
        select(
            func.coalesce(
                func.sum(cast(ConversationEvent.payload["redaction_count"].astext, Integer)),
                0,
            )
        )
        .join(CallSession, ConversationEvent.call_id == CallSession.id)
        .where(
            CallSession.customer_id == customer_id,
            ConversationEvent.event_type == "pii_redaction",
            ConversationEvent.created_at >= last_24h,
        )
    )
    pii_redaction_count = int((await db.execute(pii_count_stmt)).scalar_one())

    return {
        "calls_today": calls_today,
        "active_calls": active_calls,
        "handoff_success_rate": handoff_success_rate,
        "average_handoff_ms": average_handoff_ms,
        "p95_end_to_end_latency_ms": p95_end_to_end_latency_ms,
        "pii_redaction_count": pii_redaction_count,
    }


async def get_call_telemetry(
    db: AsyncSession,
    call_id: UUID,
) -> tuple[list[LatencySample], list[ToolExecution]]:
    samples_stmt = (
        select(LatencySample)
        .where(LatencySample.call_id == call_id)
        .order_by(LatencySample.created_at.asc())
        .limit(500)
    )
    tools_stmt = (
        select(ToolExecution)
        .where(ToolExecution.call_id == call_id)
        .order_by(ToolExecution.started_at.asc())
        .limit(200)
    )
    samples = list((await db.execute(samples_stmt)).scalars().all())
    tools = list((await db.execute(tools_stmt)).scalars().all())
    return samples, tools
