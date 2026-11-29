"""Add case-scoped embedding cache.

Revision ID: 010
Revises: 009
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = "010"
down_revision = "009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "embedding_cache",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("config_fingerprint", sa.String(length=128), nullable=False),
        sa.Column("vector_json", sa.Text(), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("case_id", "content_hash", "config_fingerprint", name="uq_embedding_cache_case_content_config"),
    )
    op.create_index("ix_embedding_cache_case_config", "embedding_cache", ["case_id", "config_fingerprint"])


def downgrade() -> None:
    op.drop_index("ix_embedding_cache_case_config", table_name="embedding_cache")
    op.drop_table("embedding_cache")
