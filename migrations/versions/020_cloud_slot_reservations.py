"""Add cross-process cloud slot reservations.

Revision ID: 020
Revises: 019
Create Date: 2026-11-30
"""
from alembic import op
import sqlalchemy as sa

revision = "020"
down_revision = "019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cloud_slot_reservations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("provider_key", sa.String(length=256), nullable=False),
        sa.Column("owner_id", sa.String(length=128), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_cloud_slot_provider", "cloud_slot_reservations", ["provider_key"])
    op.create_index("ix_cloud_slot_expires", "cloud_slot_reservations", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_cloud_slot_expires", table_name="cloud_slot_reservations")
    op.drop_index("ix_cloud_slot_provider", table_name="cloud_slot_reservations")
    op.drop_table("cloud_slot_reservations")