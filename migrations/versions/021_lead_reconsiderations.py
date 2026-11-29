"""Add structured lead reconsideration history.

Revision ID: 021
Revises: 020
Create Date: 2026-11-30
"""
from alembic import op
import sqlalchemy as sa

revision = "021"
down_revision = "020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lead_reconsiderations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("memory_id", sa.Integer(), sa.ForeignKey("case_memories.id", ondelete="SET NULL"), nullable=True),
        sa.Column("finding_id", sa.Integer(), sa.ForeignKey("findings.id", ondelete="SET NULL"), nullable=True),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_reconsideration_case", "lead_reconsiderations", ["case_id"])


def downgrade() -> None:
    op.drop_index("ix_reconsideration_case", table_name="lead_reconsiderations")
    op.drop_table("lead_reconsiderations")