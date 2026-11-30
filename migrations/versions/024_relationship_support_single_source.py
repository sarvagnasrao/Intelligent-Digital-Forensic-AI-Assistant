"""Enforce one source type per relationship support row.

Revision ID: 024
Revises: 023
Create Date: 2026-11-30

Why a new revision: 023 is already published and only adds uniqueness
constraints. This revision adds the stronger integrity rule that a support row
references exactly one source type (artifact XOR evidence), so a row can never
carry both references or neither.

Invalid rows removed by this migration (exact definitions):

* ``artifact_id IS NOT NULL AND evidence_id IS NOT NULL`` -- the row claims two
  different source records at once, so it cannot be attributed to one source.
* ``artifact_id IS NULL AND evidence_id IS NULL`` -- the row supports nothing,
  so it is meaningless provenance.

Every other row is a valid artifact-support or evidence-support reference and is
left untouched. Cleanup and the constraint change run in the same migration
transaction; the counts are written to the Alembic migration logger so the
operation is auditable.

SQLite compatibility: batch_alter_table recreates the table. The reflected
schema (including the unique constraints and indexes added by 023) is supplied
via ``copy_from`` so it is preserved across the rebuild.
"""
import logging

from alembic import op
import sqlalchemy as sa

revision = "024"
down_revision = "023"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")


def _purge_invalid(bind) -> tuple[int, int]:
    """Delete rows with both or neither source reference; return both counts.

    Both statements are plain DELETE operations on the same connection, so they
    participate in the migration's transaction and roll back with it.
    """
    both_sources = bind.execute(sa.text(
        """
        DELETE FROM relationship_supports
        WHERE artifact_id IS NOT NULL AND evidence_id IS NOT NULL
        """
    )).rowcount or 0
    no_source = bind.execute(sa.text(
        """
        DELETE FROM relationship_supports
        WHERE artifact_id IS NULL AND evidence_id IS NULL
        """
    )).rowcount or 0
    return int(both_sources), int(no_source)


def _reflected_table(bind) -> sa.Table:
    metadata = sa.MetaData()
    return sa.Table("relationship_supports", metadata, autoload_with=bind)


def upgrade() -> None:
    bind = op.get_bind()
    both_sources, no_source = _purge_invalid(bind)
    logger.info(
        "migration 024: removed %d support row(s) with both source references "
        "and %d support row(s) with no source reference",
        both_sources,
        no_source,
    )
    with op.batch_alter_table(
        "relationship_supports", copy_from=_reflected_table(bind)
    ) as batch_op:
        batch_op.create_check_constraint(
            "ck_rel_support_single_source",
            "(artifact_id IS NULL) != (evidence_id IS NULL)",
        )


def downgrade() -> None:
    bind = op.get_bind()
    with op.batch_alter_table(
        "relationship_supports", copy_from=_reflected_table(bind)
    ) as batch_op:
        batch_op.drop_constraint("ck_rel_support_single_source", type_="check")
