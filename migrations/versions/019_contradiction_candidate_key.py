"""Add stable candidate key to contradiction observations.

Revision ID: 019
Revises: 018
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = "019"
down_revision = "018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("contradiction_observations") as batch_op:
        batch_op.add_column(sa.Column("candidate_key", sa.String(length=64), nullable=True))
        batch_op.create_index("ix_contradiction_candidate", "contradiction_observations", ["candidate_key"])


def downgrade() -> None:
    with op.batch_alter_table("contradiction_observations") as batch_op:
        batch_op.drop_index("ix_contradiction_candidate")
        batch_op.drop_column("candidate_key")