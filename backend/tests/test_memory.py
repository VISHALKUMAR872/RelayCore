from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from relaycore.memory import MemoryService
from relaycore.models import CallSession, Customer, MemoryItem
from tests.conftest import FakeAsyncOpenAI


async def _create_customer_and_call(
    db: AsyncSession,
    ref_prefix: str,
) -> tuple[Customer, CallSession]:
    customer = Customer(
        id=uuid4(),
        external_ref=f"{ref_prefix}-{uuid4().hex[:8]}",
        display_name="Memory Test User",
        masked_phone="+91-98XXXXXX99",
    )
    call = CallSession(
        id=uuid4(),
        customer_id=customer.id,
        room_name=f"relaycore-{uuid4().hex}",
        status="active",
        active_agent="triage",
    )
    db.add(customer)
    await db.flush()
    db.add(call)
    await db.flush()
    return customer, call


@pytest.mark.asyncio
async def test_memory_redacts_pii_isolates_customers_and_filters_expired(
    db_session: AsyncSession,
    fake_openai: FakeAsyncOpenAI,
) -> None:
    customer_a, call_a = await _create_customer_and_call(db_session, "MEMA")
    customer_b, call_b = await _create_customer_and_call(db_session, "MEMB")

    service = MemoryService(db=db_session, openai_client=fake_openai)  # type: ignore[arg-type]

    await service.store_turn(
        customer_id=customer_a.id,
        call_id=call_a.id,
        text="Customer reported unauthorized TECHMART charge; email asha@example.com.",
    )
    await service.store_turn(
        customer_id=customer_b.id,
        call_id=call_b.id,
        text="Customer B asked about a completely different statement balance issue.",
    )

    stored_a = (
        await db_session.execute(select(MemoryItem).where(MemoryItem.customer_id == customer_a.id))
    ).scalar_one()
    assert "asha@example.com" not in stored_a.content_redacted
    assert "[REDACTED_EMAIL]" in stored_a.content_redacted

    # Insert an expired memory item for customer A
    expired_item = MemoryItem(
        customer_id=customer_a.id,
        source_call_id=call_a.id,
        memory_kind="episode",
        content_redacted="Expired old case note that must never be returned.",
        embedding=[0.1] * 1536,
        importance=3,
        expires_at=datetime.now(UTC) - timedelta(days=1),
    )
    db_session.add(expired_item)
    await db_session.flush()

    results = await service.retrieve(customer_a.id, "TECHMART charge", limit=4)
    assert len(results) == 1
    assert "TECHMART" in results[0]
    assert "Customer B" not in results[0]
    assert "Expired old case note" not in results[0]


@pytest.mark.asyncio
async def test_memory_dimension_mismatch_and_provider_failure_safety(
    db_session: AsyncSession,
) -> None:
    customer, call = await _create_customer_and_call(db_session, "MEMERR")

    bad_dim_service = MemoryService(
        db=db_session,
        openai_client=FakeAsyncOpenAI(dimensions=512),  # type: ignore[arg-type]
    )
    with pytest.raises(ValueError):
        await bad_dim_service.embed("Valid query text")

    failing_service = MemoryService(
        db=db_session,
        openai_client=FakeAsyncOpenAI(fail=True),  # type: ignore[arg-type]
    )
    # Retrieval and store_turn must fail safely without crashing a voice turn
    assert await failing_service.retrieve(customer.id, "anything", limit=4) == []
    await failing_service.store_turn(
        customer.id,
        call.id,
        "This turn should fail gracefully without raising to the voice loop.",
    )


@pytest.mark.asyncio
async def test_memory_skips_boilerplate_and_enforces_retrieval_timeout(
    db_session: AsyncSession,
    fake_openai: FakeAsyncOpenAI,
) -> None:
    import asyncio

    customer, call = await _create_customer_and_call(db_session, "MEMBOIL")
    service = MemoryService(db=db_session, openai_client=fake_openai)  # type: ignore[arg-type]

    await service.store_turn(
        customer_id=customer.id,
        call_id=call.id,
        text="Hello, welcome to RelayCore Triage. How can I help you today?",
    )
    rows = (
        (await db_session.execute(select(MemoryItem).where(MemoryItem.customer_id == customer.id)))
        .scalars()
        .all()
    )
    assert len(rows) == 0

    class _SlowEmbeddings:
        async def create(self, **_kwargs: object) -> object:
            await asyncio.sleep(0.5)
            return None

    class _SlowOpenAI:
        embeddings = _SlowEmbeddings()

    slow_service = MemoryService(db=db_session, openai_client=_SlowOpenAI())  # type: ignore[arg-type]
    assert (
        await slow_service.retrieve(customer.id, "prior card freeze", limit=4, timeout_seconds=0.05)
        == []
    )
