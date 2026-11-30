import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select

from relaycore.database import AsyncSessionLocal
from relaycore.models import (
    BankAccount,
    Customer,
    EvaluationCase,
    PaymentCard,
    Transaction,
)

DEMO_CUSTOMER_ID = UUID("00000000-0000-4000-8000-000000000001")
DEMO_ACCOUNT_ID = UUID("00000000-0000-4000-8000-000000000002")
DEMO_CARD_ID = UUID("00000000-0000-4000-8000-000000000003")
DEMO_TXN_1_ID = UUID("00000000-0000-4000-8000-000000000004")
DEMO_TXN_2_ID = UUID("00000000-0000-4000-8000-000000000005")
DEMO_TXN_3_ID = UUID("00000000-0000-4000-8000-000000000006")

EVALUATION_CORPUS: tuple[dict[str, Any], ...] = (
    # Triage (10)
    {
        "case_key": "T01",
        "expected_agent": "triage",
        "previous_agent": "triage",
        "expected_tool": None,
        "transcript": "Hello, can you help me understand my statement?",
    },
    {
        "case_key": "T02",
        "expected_agent": "triage",
        "previous_agent": "triage",
        "expected_tool": None,
        "transcript": "What is my current available balance?",
    },
    {
        "case_key": "T03",
        "expected_agent": "triage",
        "previous_agent": "triage",
        "expected_tool": None,
        "transcript": "I have a general question about my account.",
    },
    {
        "case_key": "T04",
        "expected_agent": "triage",
        "previous_agent": "triage",
        "expected_tool": None,
        "transcript": "Can you explain the monthly statement?",
    },
    {
        "case_key": "T05",
        "expected_agent": "triage",
        "previous_agent": "triage",
        "expected_tool": None,
        "transcript": "I need help with a service question.",
    },
    {
        "case_key": "T06",
        "expected_agent": "triage",
        "previous_agent": "triage",
        "expected_tool": None,
        "transcript": "Where can I see my recent activity?",
    },
    {
        "case_key": "T07",
        "expected_agent": "triage",
        "previous_agent": "triage",
        "expected_tool": None,
        "transcript": "Can you tell me how this app works?",
    },
    {
        "case_key": "T08",
        "expected_agent": "triage",
        "previous_agent": "triage",
        "expected_tool": None,
        "transcript": "Good morning, I need some assistance.",
    },
    {
        "case_key": "T09",
        "expected_agent": "triage",
        "previous_agent": "triage",
        "expected_tool": None,
        "transcript": "What is the difference between pending and posted?",
    },
    {
        "case_key": "T10",
        "expected_agent": "triage",
        "previous_agent": "triage",
        "expected_tool": None,
        "transcript": "Please explain how account statements are organized.",
    },
    # Fraud (10)
    {
        "case_key": "F01",
        "expected_agent": "fraud",
        "previous_agent": "triage",
        "expected_tool": "transfer_to_fraud",
        "transcript": "I see an unauthorized transaction from TECHMART ONLINE; please freeze my card.",
    },
    {
        "case_key": "F02",
        "expected_agent": "fraud",
        "previous_agent": "triage",
        "expected_tool": "transfer_to_fraud",
        "transcript": "That transaction was not mine; block my card too.",
    },
    {
        "case_key": "F03",
        "expected_agent": "fraud",
        "previous_agent": "triage",
        "expected_tool": "transfer_to_fraud",
        "transcript": "Someone used my card without permission; please open dispute.",
    },
    {
        "case_key": "F04",
        "expected_agent": "fraud",
        "previous_agent": "triage",
        "expected_tool": "transfer_to_fraud",
        "transcript": "This payment looks like fraud; freeze my card.",
    },
    {
        "case_key": "F05",
        "expected_agent": "fraud",
        "previous_agent": "triage",
        "expected_tool": "transfer_to_fraud",
        "transcript": "My stolen card was used; please replace it.",
    },
    {
        "case_key": "F06",
        "expected_agent": "fraud",
        "previous_agent": "fraud",
        "expected_tool": None,
        "transcript": "Can you explain what happens next?",
    },
    {
        "case_key": "F07",
        "expected_agent": "fraud",
        "previous_agent": "fraud",
        "expected_tool": None,
        "transcript": "I have one more question about this case.",
    },
    {
        "case_key": "F08",
        "expected_agent": "fraud",
        "previous_agent": "fraud",
        "expected_tool": None,
        "transcript": "Please repeat the amount you just mentioned.",
    },
    {
        "case_key": "F09",
        "expected_agent": "fraud",
        "previous_agent": "fraud",
        "expected_tool": None,
        "transcript": "What information do you need from me now?",
    },
    {
        "case_key": "F10",
        "expected_agent": "fraud",
        "previous_agent": "fraud",
        "expected_tool": None,
        "transcript": "Thank you, I understand. What is the next step?",
    },
    # Account Resolution (10)
    {
        "case_key": "A01",
        "expected_agent": "account_resolution",
        "previous_agent": "triage",
        "expected_tool": "transfer_to_account_resolution",
        "transcript": "Please freeze my card.",
    },
    {
        "case_key": "A02",
        "expected_agent": "account_resolution",
        "previous_agent": "triage",
        "expected_tool": "transfer_to_account_resolution",
        "transcript": "Block my card immediately.",
    },
    {
        "case_key": "A03",
        "expected_agent": "account_resolution",
        "previous_agent": "triage",
        "expected_tool": "transfer_to_account_resolution",
        "transcript": "What is my dispute status?",
    },
    {
        "case_key": "A04",
        "expected_agent": "account_resolution",
        "previous_agent": "triage",
        "expected_tool": "transfer_to_account_resolution",
        "transcript": "Open dispute for this purchase.",
    },
    {
        "case_key": "A05",
        "expected_agent": "account_resolution",
        "previous_agent": "triage",
        "expected_tool": "transfer_to_account_resolution",
        "transcript": "I need to replace my card.",
    },
    {
        "case_key": "A06",
        "expected_agent": "account_resolution",
        "previous_agent": "account_resolution",
        "expected_tool": None,
        "transcript": "Can you explain the next step?",
    },
    {
        "case_key": "A07",
        "expected_agent": "account_resolution",
        "previous_agent": "account_resolution",
        "expected_tool": None,
        "transcript": "I have another question about the same request.",
    },
    {
        "case_key": "A08",
        "expected_agent": "account_resolution",
        "previous_agent": "account_resolution",
        "expected_tool": None,
        "transcript": "Please repeat what you just told me.",
    },
    {
        "case_key": "A09",
        "expected_agent": "account_resolution",
        "previous_agent": "account_resolution",
        "expected_tool": None,
        "transcript": "What should I expect after this?",
    },
    {
        "case_key": "A10",
        "expected_agent": "account_resolution",
        "previous_agent": "account_resolution",
        "expected_tool": None,
        "transcript": "Thank you. Can you summarize the outcome?",
    },
)


async def seed() -> None:
    inserted_txns = 0
    inserted_cases = 0

    async with AsyncSessionLocal() as db:
        async with db.begin():
            customer = (
                await db.execute(select(Customer).where(Customer.id == DEMO_CUSTOMER_ID))
            ).scalar_one_or_none()
            if customer is None:
                customer = Customer(
                    id=DEMO_CUSTOMER_ID,
                    external_ref="DEMO-CUSTOMER-001",
                    display_name="Asha Demo",
                    masked_phone="+91-98XXXXXX42",
                )
                db.add(customer)
                await db.flush()

            account = (
                await db.execute(select(BankAccount).where(BankAccount.id == DEMO_ACCOUNT_ID))
            ).scalar_one_or_none()
            if account is None:
                account = BankAccount(
                    id=DEMO_ACCOUNT_ID,
                    customer_id=DEMO_CUSTOMER_ID,
                    account_last4="1001",
                    status="active",
                )
                db.add(account)
                await db.flush()

            card = (
                await db.execute(select(PaymentCard).where(PaymentCard.id == DEMO_CARD_ID))
            ).scalar_one_or_none()
            if card is None:
                card = PaymentCard(
                    id=DEMO_CARD_ID,
                    customer_id=DEMO_CUSTOMER_ID,
                    account_id=DEMO_ACCOUNT_ID,
                    card_last4="4242",
                    status="active",
                )
                db.add(card)
                await db.flush()

            seed_txns = (
                (
                    DEMO_TXN_1_ID,
                    "TECHMART ONLINE",
                    Decimal("12999.00"),
                    datetime(2026, 11, 20, 12, 0, 0, tzinfo=UTC),
                ),
                (
                    DEMO_TXN_2_ID,
                    "CITY METRO",
                    Decimal("250.00"),
                    datetime(2026, 11, 19, 8, 30, 0, tzinfo=UTC),
                ),
                (
                    DEMO_TXN_3_ID,
                    "FRESH BASKET",
                    Decimal("1850.50"),
                    datetime(2026, 11, 18, 15, 15, 0, tzinfo=UTC),
                ),
            )
            for txn_id, merchant, amount, occurred_at in seed_txns:
                existing_txn = (
                    await db.execute(select(Transaction).where(Transaction.id == txn_id))
                ).scalar_one_or_none()
                if existing_txn is None:
                    db.add(
                        Transaction(
                            id=txn_id,
                            customer_id=DEMO_CUSTOMER_ID,
                            card_id=DEMO_CARD_ID,
                            merchant=merchant,
                            amount=amount,
                            currency="INR",
                            status="posted",
                            occurred_at=occurred_at,
                            is_disputed=False,
                        )
                    )
                    inserted_txns += 1

            for entry in EVALUATION_CORPUS:
                existing_case = (
                    await db.execute(
                        select(EvaluationCase).where(EvaluationCase.case_key == entry["case_key"])
                    )
                ).scalar_one_or_none()
                if existing_case is None:
                    db.add(
                        EvaluationCase(
                            case_key=entry["case_key"],
                            transcript=entry["transcript"],
                            expected_agent=entry["expected_agent"],
                            expected_tool=entry["expected_tool"],
                            expected_task_complete=True,
                            metadata_={"previous_agent": entry["previous_agent"]},
                        )
                    )
                    inserted_cases += 1

    print(
        f"Seeded demo customer DEMO-CUSTOMER-001 "
        f"(transactions_inserted={inserted_txns}, evaluation_cases_inserted={inserted_cases}, "
        f"corpus_size={len(EVALUATION_CORPUS)})"
    )


def main() -> None:
    asyncio.run(seed())


if __name__ == "__main__":
    main()
