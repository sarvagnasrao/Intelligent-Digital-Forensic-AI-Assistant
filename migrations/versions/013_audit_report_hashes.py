"""Add tamper-evident audit chain and report content hashes.

Revision ID: 013
Revises: 012
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = "013"
down_revision = "012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_events", sa.Column("previous_hash", sa.String(length=64), nullable=True))
    op.add_column("audit_events", sa.Column("event_hash", sa.String(length=64), nullable=True))
    op.create_index("ix_audit_event_hash", "audit_events", ["event_hash"])
    op.add_column("reports", sa.Column("content_hash", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("reports", "content_hash")
    op.drop_index("ix_audit_event_hash", table_name="audit_events")
    op.drop_column("audit_events", "event_hash")
    op.drop_column("audit_events", "previous_hash")