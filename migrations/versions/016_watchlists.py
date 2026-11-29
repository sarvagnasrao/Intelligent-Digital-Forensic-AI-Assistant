"""Add case watchlists and matches.

Revision ID: 016
Revises: 015
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = "016"
down_revision = "015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "watchlists",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("pattern", sa.String(length=512), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_watchlist_case", "watchlists", ["case_id"])
    op.create_table(
        "watchlist_matches",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("watchlist_id", sa.Integer(), sa.ForeignKey("watchlists.id", ondelete="CASCADE"), nullable=False),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("artifact_id", sa.Integer(), sa.ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("excerpt", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_watchlist_match_case", "watchlist_matches", ["case_id"])
    op.create_index("ix_watchlist_match_watchlist", "watchlist_matches", ["watchlist_id"])


def downgrade() -> None:
    op.drop_index("ix_watchlist_match_watchlist", table_name="watchlist_matches")
    op.drop_index("ix_watchlist_match_case", table_name="watchlist_matches")
    op.drop_table("watchlist_matches")
    op.drop_index("ix_watchlist_case", table_name="watchlists")
    op.drop_table("watchlists")