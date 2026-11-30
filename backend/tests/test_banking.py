from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from relaycore.banking import BankingService
from relaycore.models import BankAccount, Customer, PaymentCard, Transaction
from tests.conftest import FakeAsyncRedis


async def _create_customer_fixture(
    db: AsyncSession,
    external_ref: str,
) -> tuple[Customer, PaymentCard, Transaction]:
    customer = Customer(
        id=uuid4(),
        external_ref=external_ref,
        display_name="Test Customer",
        masked_phone="+91-98XXXXXX11",
    )
    account = BankAccount(
        id=uuid4(),
        customer_id=customer.id,
        account_last4="2002",
        status="active",
    )
    card = PaymentCard(
        id=uuid4(),
        customer_id=customer.id,
        account_id=account.id,
        card_last4="4242",
        status="active",
    )
    txn = Transaction(
        id=uuid4(),
        customer_id=customer.id,
        card_id=card.id,
        merchant="TECHMART ONLINE",
        amount=Decimal("12999.00"),
        currency="INR",
        status="posted",
        occurred_at=datetime(2026, 11, 20, 12, 0, tzinfo=UTC),
        is_disputed=False,
    )
    db.add(customer)
    await db.flush()
    db.add(account)
    await db.flush()
    db.add(card)
    await db.flush()
    db.add(txn)
    await db.flush()
    return customer, card, txn


@pytest.mark.asyncio
async def test_freeze_requires_valid_confirmation_and_is_idempotent(
    db_session: AsyncSession,
    fake_redis: FakeAsyncRedis,
) -> None:
    customer, card, _txn = await _create_customer_fixture(db_session, f"TEST-{uuid4().hex[:8]}")
    call_id = uuid4()
    service = BankingService(db=db_session, redis=fake_redis)  # type: ignore[arg-type]

    # No challenge -> denied
    with pytest.raises(PermissionError):
        await service.confirm_freeze(customer.id, call_id, card.id)

    code = await service.request_freeze_confirmation(customer.id, call_id, card.id)
    assert len(code) == 6 and code.isdigit()

    # Wrong phrase -> rejected
    assert not await service.observe_user_confirmation(
        customer.id, call_id, "freeze", card.id, "I confirm freeze 000000"
    )
    with pytest.raises(PermissionError):
        await service.confirm_freeze(customer.id, call_id, card.id)

    # Exact phrase -> accepted once
    assert await service.observe_user_confirmation(
        customer.id, call_id, "freeze", card.id, f"  i CONFIRM   freeze {code} "
    )
    # Replay of same phrase -> false because pending moved atomically
    assert not await service.observe_user_confirmation(
        customer.id, call_id, "freeze", card.id, f"I confirm freeze {code}"
    )

    frozen_card = await service.confirm_freeze(customer.id, call_id, card.id)
    assert frozen_card.status == "frozen"
    assert frozen_card.frozen_at is not None

    # Duplicate freeze is an idempotent no-op
    again = await service.confirm_freeze(customer.id, call_id, card.id)
    assert again.status == "frozen"


@pytest.mark.asyncio
async def test_expired_and_cross_call_confirmation_denied(
    db_session: AsyncSession,
    fake_redis: FakeAsyncRedis,
) -> None:
    customer, card, _txn = await _create_customer_fixture(db_session, f"TEST-{uuid4().hex[:8]}")
    call_a = uuid4()
    call_b = uuid4()
    service = BankingService(db=db_session, redis=fake_redis)  # type: ignore[arg-type]

    code = await service.request_freeze_confirmation(customer.id, call_a, card.id)
    pending_key = BankingService._pending_key(call_a, customer.id, "freeze", card.id)
    await fake_redis.expire_now(pending_key)

    assert not await service.observe_user_confirmation(
        customer.id, call_a, "freeze", card.id, f"I confirm freeze {code}"
    )

    code2 = await service.request_freeze_confirmation(customer.id, call_a, card.id)
    assert await service.observe_user_confirmation(
        customer.id, call_a, "freeze", card.id, f"I confirm freeze {code2}"
    )
    # Cross-call reuse denied
    with pytest.raises(PermissionError):
        await service.confirm_freeze(customer.id, call_b, card.id)


@pytest.mark.asyncio
async def test_dispute_ownership_and_idempotency(
    db_session: AsyncSession,
    fake_redis: FakeAsyncRedis,
) -> None:
    customer_a, _card_a, txn_a = await _create_customer_fixture(
        db_session, f"TESTA-{uuid4().hex[:8]}"
    )
    customer_b, _card_b, _txn_b = await _create_customer_fixture(
        db_session, f"TESTB-{uuid4().hex[:8]}"
    )
    call_id = uuid4()
    service = BankingService(db=db_session, redis=fake_redis)  # type: ignore[arg-type]

    # Wrong customer ownership denied
    with pytest.raises(PermissionError):
        await service.request_dispute_confirmation(customer_b.id, call_id, txn_a.id)

    code = await service.request_dispute_confirmation(customer_a.id, call_id, txn_a.id)
    assert await service.observe_user_confirmation(
        customer_a.id, call_id, "dispute", txn_a.id, f"I confirm dispute {code}"
    )

    dispute1 = await service.open_dispute(customer_a.id, call_id, txn_a.id, "Unrecognized charge")
    assert dispute1.status == "opened"
    assert dispute1.idempotency_key == f"dispute:{txn_a.id}"

    # Second open_dispute is idempotent without requiring a second challenge
    dispute2 = await service.open_dispute(customer_a.id, call_id, txn_a.id, "Duplicate request")
    assert dispute2.id == dispute1.id
