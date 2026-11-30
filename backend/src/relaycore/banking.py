import json
import secrets
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from relaycore.config import settings
from relaycore.models import Dispute, PaymentCard, Transaction
from relaycore.repositories import get_transaction, list_transactions

ConfirmationAction = Literal["freeze", "dispute"]

_CONFIRM_MOVE_LUA = """
local current = redis.call('GET', KEYS[1])
if not current or current ~= ARGV[1] then
    return 0
end
redis.call('DEL', KEYS[1])
redis.call('SET', KEYS[2], '1', 'EX', tonumber(ARGV[2]))
return 1
"""


class BankingService:
    def __init__(self, db: AsyncSession, redis: Redis) -> None:
        self._db = db
        self._redis = redis

    @staticmethod
    def _pending_key(
        call_id: UUID,
        customer_id: UUID,
        action: ConfirmationAction,
        resource_id: UUID,
    ) -> str:
        return f"confirmation:pending:{call_id}:{customer_id}:{action}:{resource_id}"

    @staticmethod
    def _confirmed_key(
        call_id: UUID,
        customer_id: UUID,
        action: ConfirmationAction,
        resource_id: UUID,
    ) -> str:
        return f"confirmation:confirmed:{call_id}:{customer_id}:{action}:{resource_id}"

    async def list_recent_transactions(
        self,
        customer_id: UUID,
        limit: int = 5,
    ) -> list[Transaction]:
        clamped = max(1, min(limit, 5))
        return await list_transactions(self._db, customer_id, limit=clamped)

    async def _create_confirmation_challenge(
        self,
        customer_id: UUID,
        call_id: UUID,
        action: ConfirmationAction,
        resource_id: UUID,
    ) -> str:
        code = f"{secrets.randbelow(900000) + 100000:06d}"
        payload = json.dumps(
            {
                "code": code,
                "customer_id": str(customer_id),
                "resource_id": str(resource_id),
                "action": action,
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        key = self._pending_key(call_id, customer_id, action, resource_id)
        await self._redis.set(key, payload, ex=settings.redis_confirmation_ttl_seconds)
        return code

    async def request_freeze_confirmation(
        self,
        customer_id: UUID,
        call_id: UUID,
        card_id: UUID,
    ) -> str:
        stmt = select(PaymentCard).where(
            PaymentCard.id == card_id,
            PaymentCard.customer_id == customer_id,
        )
        card = (await self._db.execute(stmt)).scalar_one_or_none()
        if card is None:
            raise PermissionError("Card not found for authenticated customer")
        return await self._create_confirmation_challenge(
            customer_id=customer_id,
            call_id=call_id,
            action="freeze",
            resource_id=card_id,
        )

    async def request_dispute_confirmation(
        self,
        customer_id: UUID,
        call_id: UUID,
        transaction_id: UUID,
    ) -> str:
        txn = await get_transaction(self._db, customer_id, transaction_id)
        if txn is None:
            raise PermissionError("Transaction not found for authenticated customer")
        return await self._create_confirmation_challenge(
            customer_id=customer_id,
            call_id=call_id,
            action="dispute",
            resource_id=transaction_id,
        )

    async def observe_user_confirmation(
        self,
        customer_id: UUID,
        call_id: UUID,
        action: ConfirmationAction,
        resource_id: UUID,
        transcript: str,
    ) -> bool:
        pending_key = self._pending_key(call_id, customer_id, action, resource_id)
        raw_challenge = await self._redis.get(pending_key)
        if not raw_challenge:
            return False

        try:
            challenge = json.loads(raw_challenge)
        except json.JSONDecodeError:
            return False

        if (
            challenge.get("customer_id") != str(customer_id)
            or challenge.get("resource_id") != str(resource_id)
            or challenge.get("action") != action
            or not isinstance(challenge.get("code"), str)
        ):
            return False

        word_to_digit = {
            "zero": "0",
            "oh": "0",
            "one": "1",
            "two": "2",
            "three": "3",
            "four": "4",
            "five": "5",
            "six": "6",
            "seven": "7",
            "eight": "8",
            "nine": "9",
        }
        cleaned = "".join(
            ch if ch.isalnum() or ch.isspace() else " " for ch in transcript.casefold()
        )
        tokens = [word_to_digit.get(tok, tok) for tok in cleaned.split()]
        # Collapse consecutive single-digit tokens into the 6-digit code
        merged: list[str] = []
        digit_buf: list[str] = []
        for tok in tokens:
            if len(tok) == 1 and tok.isdigit():
                digit_buf.append(tok)
            else:
                if digit_buf:
                    merged.append("".join(digit_buf))
                    digit_buf.clear()
                merged.append(tok)
        if digit_buf:
            merged.append("".join(digit_buf))
        normalized = " ".join(merged)
        expected = f"i confirm {action} {challenge['code']}"
        if normalized != expected:
            return False

        confirmed_key = self._confirmed_key(call_id, customer_id, action, resource_id)
        moved = await self._redis.eval(
            _CONFIRM_MOVE_LUA,
            2,
            pending_key,
            confirmed_key,
            raw_challenge,
            str(settings.redis_confirmation_ttl_seconds),
        )
        return int(moved) == 1

    async def clear_confirmation(
        self,
        customer_id: UUID,
        call_id: UUID,
        action: ConfirmationAction,
        resource_id: UUID,
    ) -> None:
        pending_key = self._pending_key(call_id, customer_id, action, resource_id)
        confirmed_key = self._confirmed_key(call_id, customer_id, action, resource_id)
        await self._redis.delete(pending_key, confirmed_key)

    async def pending_confirmation_exists(
        self,
        customer_id: UUID,
        call_id: UUID,
        action: ConfirmationAction,
        resource_id: UUID,
    ) -> bool:
        pending_key = self._pending_key(call_id, customer_id, action, resource_id)
        return bool(await self._redis.exists(pending_key))

    async def consume_confirmation(
        self,
        customer_id: UUID,
        call_id: UUID,
        action: ConfirmationAction,
        resource_id: UUID,
    ) -> bool:
        confirmed_key = self._confirmed_key(call_id, customer_id, action, resource_id)
        value = await self._redis.getdel(confirmed_key)
        return value == "1"

    async def confirm_freeze(
        self,
        customer_id: UUID,
        call_id: UUID,
        card_id: UUID,
    ) -> PaymentCard:
        stmt = (
            select(PaymentCard)
            .where(
                PaymentCard.id == card_id,
                PaymentCard.customer_id == customer_id,
            )
            .with_for_update()
        )
        card = (await self._db.execute(stmt)).scalar_one_or_none()
        if card is None:
            raise PermissionError("Card not found for authenticated customer")

        if card.status == "frozen":
            return card
        if card.status != "active":
            raise PermissionError(f"Card cannot be frozen in status {card.status}")

        confirmed = await self.consume_confirmation(
            customer_id=customer_id,
            call_id=call_id,
            action="freeze",
            resource_id=card_id,
        )
        if not confirmed:
            raise PermissionError("Spoken confirmation is required before freezing card")

        card.status = "frozen"
        card.frozen_at = datetime.now(UTC)
        await self._db.flush()
        return card

    async def open_dispute(
        self,
        customer_id: UUID,
        call_id: UUID,
        transaction_id: UUID,
        reason: str,
    ) -> Dispute:
        txn_stmt = (
            select(Transaction)
            .where(
                Transaction.id == transaction_id,
                Transaction.customer_id == customer_id,
            )
            .with_for_update()
        )
        txn = (await self._db.execute(txn_stmt)).scalar_one_or_none()
        if txn is None:
            raise PermissionError("Transaction not found for authenticated customer")
        if txn.status != "posted":
            raise PermissionError("Only posted transactions can be disputed")

        existing_stmt = select(Dispute).where(Dispute.transaction_id == transaction_id)
        existing = (await self._db.execute(existing_stmt)).scalar_one_or_none()
        if existing is not None:
            return existing

        confirmed = await self.consume_confirmation(
            customer_id=customer_id,
            call_id=call_id,
            action="dispute",
            resource_id=transaction_id,
        )
        if not confirmed:
            raise PermissionError("Spoken confirmation is required before opening dispute")

        safe_reason = reason.strip()[:500] or "Unauthorized transaction reported by customer"
        dispute = Dispute(
            customer_id=customer_id,
            transaction_id=transaction_id,
            reason=safe_reason,
            status="opened",
            idempotency_key=f"dispute:{transaction_id}",
        )
        try:
            async with self._db.begin_nested():
                self._db.add(dispute)
                txn.is_disputed = True
                await self._db.flush()
            return dispute
        except IntegrityError:
            reloaded = (await self._db.execute(existing_stmt)).scalar_one()
            return reloaded
