"""Add uniqueness constraints to relationship support records.

Revision ID: 023
Revises: 022
Create Date: 2026-11-30

SQLite-compatible: rebuilds the table with batch_alter_table so unique
constraints are enforced at the database level. NULL columns are permitted
multiple times by SQLite unique indexes, which is the desired behavior.

Safety for existing databases: before the unique constraints are created the
upgrade removes exact duplicate support rows (same relationship_id + artifact_id
or same relationship_id + evidence_id). The surviving row is the one with the
earliest created_at, tie-broken by the lowest primary key, so provenance and the
original timestamp are preserved. Foreign-key integrity is left untouched: the
FKs use ON DELETE SET NULL, so a non-null reference already points at a live
row.
"""
from alembic import op
import sqlalchemy as sa

revision = "023"
down_revision = "022"
branch_labels = None
depends_on = None


def _dedupe(bind) -> None:
    """Remove exact duplicate artifact/evidence support rows, keeping the earliest."""
    bind.execute(sa.text(
        """
        DELETE FROM relationship_supports AS rs
        WHERE rs.artifact_id IS NOT NULL
          AND EXISTS (
            SELECT 1 FROM relationship_supports AS keep
            WHERE keep.relationship_id = rs.relationship_id
              AND keep.artifact_id = rs.artifact_id
              AND (
                keep.created_at < rs.created_at
                OR (keep.created_at = rs.created_at AND keep.id < rs.id)
              )
          )
        """
    ))
    bind.execute(sa.text(
        """
        DELETE FROM relationship_supports AS rs
        WHERE rs.evidence_id IS NOT NULL
          AND EXISTS (
            SELECT 1 FROM relationship_supports AS keep
            WHERE keep.relationship_id = rs.relationship_id
              AND keep.evidence_id = rs.evidence_id
              AND (
                keep.created_at < rs.created_at
                OR (keep.created_at = rs.created_at AND keep.id < rs.id)
              )
          )
        """
    ))


def upgrade() -> None:
    _dedupe(op.get_bind())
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
