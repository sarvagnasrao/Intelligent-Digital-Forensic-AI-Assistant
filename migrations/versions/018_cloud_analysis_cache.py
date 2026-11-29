"""Add persistent cloud analysis cache.

Revision ID: 018
Revises: 017
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = "018"
down_revision = "017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cloud_analysis_cache",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("endpoint", sa.String(length=512), nullable=False),
        sa.Column("model", sa.String(length=256), nullable=False),
        sa.Column("prompt_version", sa.String(length=32), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("context_version", sa.String(length=32), nullable=False),
        sa.Column("result_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_cloud_cache_case", "cloud_analysis_cache", ["case_id"])
    op.create_unique_constraint(
        "uq_cloud_analysis_cache",
        "cloud_analysis_cache",
        ["case_id", "input_hash", "provider", "endpoint", "model", "prompt_version", "schema_version", "context_version"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_cloud_analysis_cache", "cloud_analysis_cache", type_="unique")
    op.drop_index("ix_cloud_cache_case", table_name="cloud_analysis_cache")
    op.drop_table("cloud_analysis_cache")