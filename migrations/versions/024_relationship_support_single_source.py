"""Enforce one source type per relationship support row.

Revision ID: 024
Revises: 023
Create Date: 2026-11-30

Why a new revision: 023 is already published and only adds uniqueness
constraints. This revision adds the stronger integrity rule that a support row
references exactly one source type (artifact XOR evidence), so a row can never
carry both references or neither.

SQLite compatibility: batch_alter_table recreates the table. Existing indexes
and the unique constraints from 023 are reflected and preserved by batch mode.
Rows that already violate the rule are removed first (only rows with both
columns set or neither set can exist; those are invalid by definition).
"""
from alembic import op
import sqlalchemy as sa

revision = "024"
down_revision = "023"
branch_labels = None
depends_on = None


def _purge_invalid(bind) -> None:
    """Remove rows that reference both sources or neither source."""
    bind.execute(sa.text(
        """
        DELETE FROM relationship_supports
        WHERE (artifact_id IS NULL) = (evidence_id IS NULL)
        """
    ))


def upgrade() -> None:
    _purge_invalid(op.get_bind())
    with op.batch_alter_table("relationship_supports") as batch_op:
        batch_op.create_check_constraint(
            "ck_rel_support_single_source",
            "(artifact_id IS NULL) != (evidence_id IS NULL)",
        )


def downgrade() -> None:
    with op.batch_alter_table("relationship_supports") as batch_op:
        batch_op.drop_constraint("ck_rel_support_single_source", type_="check")
