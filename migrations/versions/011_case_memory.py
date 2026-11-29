"""Add structured case memory.

Revision ID: 011
Revises: 010
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = "011"
down_revision = "010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "case_memories",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("author_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("memory_type", sa.String(length=24), nullable=False, server_default="statement"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("extracted_identifiers", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("superseded_by_id", sa.Integer(), sa.ForeignKey("case_memories.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source_message_id", sa.Integer(), sa.ForeignKey("ai_chat_messages.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_case_memory_case_status", "case_memories", ["case_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_case_memory_case_status", table_name="case_memories")
    op.drop_table("case_memories")
