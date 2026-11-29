"""Add uniqueness constraints to relationship support records.

Revision ID: 023
Revises: 022
Create Date: 2026-11-30

SQLite-compatible: rebuilds the table with batch_alter_table so unique
constraints are enforced at the database level. NULL columns are permitted
multiple times by SQLite unique indexes, which is the desired behavior.
"""
from alembic import op
import sqlalchemy as sa

revision = "023"
down_revision = "022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("relationship_supports") as batch_op:
        batch_op.create_unique_constraint(
            "uq_rel_support_artifact", ["relationship_id", "artifact_id"]
        )
        batch_op.create_unique_constraint(
            "uq_rel_support_evidence", ["relationship_id", "evidence_id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("relationship_supports") as batch_op:
        batch_op.drop_constraint("uq_rel_support_evidence", type_="unique")
        batch_op.drop_constraint("uq_rel_support_artifact", type_="unique")