"""Add normalized relationship support records.

Revision ID: 022
Revises: 021
Create Date: 2026-11-30
"""
from alembic import op
import sqlalchemy as sa

revision = "022"
down_revision = "021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "relationship_supports",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("relationship_id", sa.Integer(), sa.ForeignKey("entity_relationships.id", ondelete="CASCADE"), nullable=False),
        sa.Column("artifact_id", sa.Integer(), sa.ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("evidence_id", sa.Integer(), sa.ForeignKey("evidence.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_rel_support_rel", "relationship_supports", ["relationship_id"])
    op.create_index("ix_rel_support_artifact", "relationship_supports", ["artifact_id"])
    op.create_index("ix_rel_support_evidence", "relationship_supports", ["evidence_id"])


def downgrade() -> None:
    op.drop_index("ix_rel_support_evidence", table_name="relationship_supports")
    op.drop_index("ix_rel_support_artifact", table_name="relationship_supports")
    op.drop_index("ix_rel_support_rel", table_name="relationship_supports")
    op.drop_table("relationship_supports")