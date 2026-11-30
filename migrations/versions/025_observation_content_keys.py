"""Add content identity and lifecycle state to analyst observations.

Revision ID: 025
Revises: 024
Create Date: 2026-11-30

Observation services now upsert by deterministic content keys instead of
deleting and recreating rows on every scan. This revision adds the indexed key
columns and explicit lifecycle state so a re-scan can preserve row identity and
mark observations that are no longer produced.

Uniqueness is deliberately NOT enforced here: legacy rows have NULL keys and
several historical rows can map to one new key. The services deduplicate by key
in the application layer before writing, so an upgrade never fails on existing
case data. NULL keys remain allowed and are reconciled on the first scan.

SQLite-compatible: all ALTER operations run through batch_alter_table.
"""
from alembic import op
import sqlalchemy as sa

revision = "025"
down_revision = "024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("anomaly_observations") as batch:
        batch.add_column(sa.Column("content_key", sa.String(64), nullable=True))
        batch.add_column(sa.Column(
            "status", sa.String(16), nullable=False, server_default="active"
        ))
        batch.create_index("ix_anomaly_content_key", ["content_key"])

    with op.batch_alter_table("credential_indicators") as batch:
        batch.add_column(sa.Column("content_key", sa.String(64), nullable=True))
        batch.add_column(sa.Column(
            "status", sa.String(16), nullable=False, server_default="active"
        ))
        batch.create_index("ix_credential_content_key", ["content_key"])

    with op.batch_alter_table("watchlist_matches") as batch:
        batch.add_column(sa.Column("match_key", sa.String(64), nullable=True))
        batch.add_column(sa.Column(
            "status", sa.String(16), nullable=False, server_default="active"
        ))
        batch.create_index("ix_watchlist_match_key", ["match_key"])

    with op.batch_alter_table("watchlists") as batch:
        batch.add_column(sa.Column(
            "active", sa.Boolean(), nullable=False, server_default=sa.true()
        ))


def downgrade() -> None:
    with op.batch_alter_table("watchlists") as batch:
        batch.drop_column("active")
    with op.batch_alter_table("watchlist_matches") as batch:
        batch.drop_index("ix_watchlist_match_key")
        batch.drop_column("status")
        batch.drop_column("match_key")
    with op.batch_alter_table("credential_indicators") as batch:
        batch.drop_index("ix_credential_content_key")
        batch.drop_column("status")
        batch.drop_column("content_key")
    with op.batch_alter_table("anomaly_observations") as batch:
        batch.drop_index("ix_anomaly_content_key")
        batch.drop_column("status")
        batch.drop_column("content_key")
