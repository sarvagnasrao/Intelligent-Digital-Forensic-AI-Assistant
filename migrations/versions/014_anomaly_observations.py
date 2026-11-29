"""Add anomaly observations.

Revision ID: 014
Revises: 013
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = "014"
down_revision = "013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "anomaly_observations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("artifact_id", sa.Integer(), sa.ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("rule", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("source_ref", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_anomaly_case", "anomaly_observations", ["case_id"])
    op.create_index("ix_anomaly_artifact", "anomaly_observations", ["artifact_id"])


def downgrade() -> None:
    op.drop_index("ix_anomaly_artifact", table_name="anomaly_observations")
    op.drop_index("ix_anomaly_case", table_name="anomaly_observations")
    op.drop_table("anomaly_observations")