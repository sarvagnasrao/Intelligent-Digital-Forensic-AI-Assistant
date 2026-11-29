"""Add credential indicators.

Revision ID: 015
Revises: 014
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = "015"
down_revision = "014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "credential_indicators",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("artifact_id", sa.Integer(), sa.ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("indicator_type", sa.String(length=64), nullable=False),
        sa.Column("masked_value", sa.String(length=256), nullable=False),
        sa.Column("source_ref", sa.String(length=512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_credential_case", "credential_indicators", ["case_id"])
    op.create_index("ix_credential_artifact", "credential_indicators", ["artifact_id"])


def downgrade() -> None:
    op.drop_index("ix_credential_artifact", table_name="credential_indicators")
    op.drop_index("ix_credential_case", table_name="credential_indicators")
    op.drop_table("credential_indicators")