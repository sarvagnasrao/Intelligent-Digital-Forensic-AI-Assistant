"""Add case-memory dependency tracking and correction history.

Revision ID: 012
Revises: 011
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = "012"
down_revision = "011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("case_memories") as batch_op:
        batch_op.add_column(sa.Column("correction_of_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("rejected_reason", sa.Text(), nullable=True))
    op.create_table(
        "case_memory_leads",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("memory_id", sa.Integer(), sa.ForeignKey("case_memories.id", ondelete="CASCADE"), nullable=False),
        sa.Column("finding_id", sa.Integer(), sa.ForeignKey("findings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relation", sa.String(length=32), nullable=False, server_default="supports"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("memory_id", "finding_id", name="uq_case_memory_lead"),
    )
    op.create_index("ix_case_memory_lead_memory", "case_memory_leads", ["memory_id"])
    op.create_index("ix_case_memory_lead_finding", "case_memory_leads", ["finding_id"])


def downgrade() -> None:
    with op.batch_alter_table("case_memory_leads") as batch_op:
        batch_op.drop_constraint("uq_case_memory_lead", type_="unique")
    op.drop_index("ix_case_memory_lead_finding", table_name="case_memory_leads")
    op.drop_index("ix_case_memory_lead_memory", table_name="case_memory_leads")
    op.drop_table("case_memory_leads")
    with op.batch_alter_table("case_memories") as batch_op:
        batch_op.drop_column("rejected_reason")
        batch_op.drop_column("rejected_at")
        batch_op.drop_column("correction_of_id")