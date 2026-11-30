"""Initial RelayCore database schema with pgvector support.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-11-23 00:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "customers",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("external_ref", sa.String(length=40), nullable=False, unique=True),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("masked_phone", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    op.create_table(
        "bank_accounts",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "customer_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("customers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("account_last4", sa.CHAR(length=4), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("status IN ('active','closed')", name="ck_bank_accounts_status"),
    )
    op.create_index("ix_bank_accounts_customer_id", "bank_accounts", ["customer_id"])

    op.create_table(
        "payment_cards",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "customer_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("customers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "account_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("bank_accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("card_last4", sa.CHAR(length=4), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("frozen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('active','frozen','replaced')", name="ck_payment_cards_status"
        ),
    )
    op.create_index("ix_payment_cards_customer_status", "payment_cards", ["customer_id", "status"])

    op.create_table(
        "transactions",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "customer_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("customers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "card_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("payment_cards.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("merchant", sa.String(length=160), nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "is_disputed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.CheckConstraint("amount >= 0", name="ck_transactions_amount_non_negative"),
        sa.CheckConstraint(
            "status IN ('pending','posted','reversed')", name="ck_transactions_status"
        ),
    )
    op.create_index(
        "ix_transactions_customer_occurred_at_desc",
        "transactions",
        ["customer_id", sa.text("occurred_at DESC")],
    )

    op.create_table(
        "disputes",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "customer_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("customers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "transaction_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("transactions.id", ondelete="RESTRICT"),
            nullable=False,
            unique=True,
        ),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("idempotency_key", sa.String(length=100), nullable=False, unique=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('opened','under_review','resolved','rejected')",
            name="ck_disputes_status",
        ),
    )

    op.create_table(
        "call_sessions",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "customer_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("customers.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("room_name", sa.String(length=128), nullable=False, unique=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("active_agent", sa.String(length=32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "handoff_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "last_event_seq",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('created','active','completed','failed')",
            name="ck_call_sessions_status",
        ),
        sa.CheckConstraint("handoff_count >= 0", name="ck_call_sessions_handoff_count"),
        sa.CheckConstraint("last_event_seq >= 0", name="ck_call_sessions_last_event_seq"),
    )
    op.create_index(
        "ix_call_sessions_customer_created_desc",
        "call_sessions",
        ["customer_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_call_sessions_status_created_desc",
        "call_sessions",
        ["status", sa.text("created_at DESC")],
    )

    op.create_table(
        "conversation_events",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "call_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("call_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("speaker", sa.String(length=24), nullable=False),
        sa.Column("agent_name", sa.String(length=32), nullable=True),
        sa.Column("redacted_text", sa.Text(), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("call_id", "seq", name="uq_conversation_events_call_seq"),
    )
    op.create_index("ix_conversation_events_call_seq", "conversation_events", ["call_id", "seq"])

    op.create_table(
        "memory_items",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "customer_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("customers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_call_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("call_sessions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("memory_kind", sa.String(length=24), nullable=False),
        sa.Column("content_redacted", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(1536), nullable=False),
        sa.Column(
            "importance",
            sa.SmallInteger(),
            nullable=False,
            server_default=sa.text("3"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "memory_kind IN ('episode','preference','case_fact')",
            name="ck_memory_items_kind",
        ),
        sa.CheckConstraint("importance BETWEEN 1 AND 5", name="ck_memory_items_importance"),
    )
    op.create_index(
        "ix_memory_items_customer_created_desc",
        "memory_items",
        ["customer_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_memory_items_embedding_hnsw",
        "memory_items",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )

    op.create_table(
        "tool_executions",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "call_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("call_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("agent_name", sa.String(length=32), nullable=False),
        sa.Column("tool_name", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=100), nullable=False, unique=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "request_redacted",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "result_redacted",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("duration_ms", sa.Double(), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('started','succeeded','failed','denied')",
            name="ck_tool_executions_status",
        ),
    )
    op.create_index(
        "ix_tool_executions_call_started_at", "tool_executions", ["call_id", "started_at"]
    )

    op.create_table(
        "latency_samples",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "call_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("call_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("speech_id", sa.String(length=128), nullable=True),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("duration_ms", sa.Double(), nullable=False),
        sa.Column(
            "success",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "attributes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("duration_ms >= 0", name="ck_latency_samples_duration_non_negative"),
    )
    op.create_index(
        "ix_latency_samples_call_stage_created",
        "latency_samples",
        ["call_id", "stage", "created_at"],
    )

    op.create_table(
        "evaluation_cases",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("case_key", sa.String(length=80), nullable=False, unique=True),
        sa.Column("transcript", sa.Text(), nullable=False),
        sa.Column("expected_agent", sa.String(length=32), nullable=False),
        sa.Column("expected_tool", sa.String(length=64), nullable=True),
        sa.Column("expected_task_complete", sa.Boolean(), nullable=False),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    op.create_table(
        "evaluation_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("strategy", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("total_cases", sa.Integer(), nullable=False),
        sa.Column(
            "completed_cases",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "report",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('running','completed','failed')",
            name="ck_evaluation_runs_status",
        ),
    )

    op.create_table(
        "evaluation_results",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "run_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "case_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("evaluation_cases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("predicted_agent", sa.String(length=32), nullable=False),
        sa.Column("predicted_tool", sa.String(length=64), nullable=True),
        sa.Column("route_correct", sa.Boolean(), nullable=False),
        sa.Column("tool_correct", sa.Boolean(), nullable=False),
        sa.Column("task_complete", sa.Boolean(), nullable=False),
        sa.Column("route_latency_ms", sa.Double(), nullable=False),
        sa.Column("context_tokens", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("run_id", "case_id", name="uq_evaluation_results_run_case"),
    )


def downgrade() -> None:
    op.drop_table("evaluation_results")
    op.drop_table("evaluation_runs")
    op.drop_table("evaluation_cases")
    op.drop_index("ix_latency_samples_call_stage_created", table_name="latency_samples")
    op.drop_table("latency_samples")
    op.drop_index("ix_tool_executions_call_started_at", table_name="tool_executions")
    op.drop_table("tool_executions")
    op.drop_index("ix_memory_items_embedding_hnsw", table_name="memory_items")
    op.drop_index("ix_memory_items_customer_created_desc", table_name="memory_items")
    op.drop_table("memory_items")
    op.drop_index("ix_conversation_events_call_seq", table_name="conversation_events")
    op.drop_table("conversation_events")
    op.drop_index("ix_call_sessions_status_created_desc", table_name="call_sessions")
    op.drop_index("ix_call_sessions_customer_created_desc", table_name="call_sessions")
    op.drop_table("call_sessions")
    op.drop_table("disputes")
    op.drop_index("ix_transactions_customer_occurred_at_desc", table_name="transactions")
    op.drop_table("transactions")
    op.drop_index("ix_payment_cards_customer_status", table_name="payment_cards")
    op.drop_table("payment_cards")
    op.drop_index("ix_bank_accounts_customer_id", table_name="bank_accounts")
    op.drop_table("bank_accounts")
    op.drop_table("customers")
