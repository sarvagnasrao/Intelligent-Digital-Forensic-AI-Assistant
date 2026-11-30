"""Add purpose-scoped cloud consent records.

Revision ID: 027
Revises: 026
Create Date: 2026-11-30

One case-level consent flag cannot describe chat, evidence analysis, embeddings
and investigation planning destinations. This table stores one explicit
authorization per purpose and exact destination, preserves revoked rows as
history, and permits multiple valid destinations to coexist.

SQLite-compatible: plain CREATE TABLE with named indexes. No existing data is
modified and the legacy Case consent columns remain intact for compatibility.
"""
from alembic import op
import sqlalchemy as sa

revision = "027"
down_revision = "026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cloud_destination_consents",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("cases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("authorized_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("connection_id", sa.String(256), nullable=False),
        sa.Column("endpoint", sa.String(512), nullable=False),
        sa.Column("model", sa.String(512), nullable=False),
        sa.Column("scope_hash", sa.String(64), nullable=False),
        sa.Column("consent_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_cloud_consent_case", "cloud_destination_consents", ["case_id"])
    op.create_index("ix_cloud_consent_actor", "cloud_destination_consents", ["authorized_by_id"])
    op.create_index("ix_cloud_consent_case_purpose", "cloud_destination_consents", ["case_id", "purpose"])
    op.create_index("ix_cloud_consent_scope", "cloud_destination_consents", ["scope_hash"])


def downgrade() -> None:
    op.drop_index("ix_cloud_consent_scope", table_name="cloud_destination_consents")
    op.drop_index("ix_cloud_consent_case_purpose", table_name="cloud_destination_consents")
    op.drop_index("ix_cloud_consent_actor", table_name="cloud_destination_consents")
    op.drop_index("ix_cloud_consent_case", table_name="cloud_destination_consents")
    op.drop_table("cloud_destination_consents")
