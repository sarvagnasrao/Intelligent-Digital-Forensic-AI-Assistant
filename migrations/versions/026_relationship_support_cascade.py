"""Make relationship support FKs consistent with the single-source CHECK.

Revision ID: 026
Revises: 025
Create Date: 2026-11-30

RelationshipSupport requires exactly one of artifact_id/evidence_id to be
non-null (migration 024). The original ON DELETE SET NULL foreign keys could
produce a row with both columns NULL when its source record was deleted,
violating that CHECK. This revision rebuilds the table with ON DELETE CASCADE
on both source references: deleting a source removes its support rows, while
the reviewed relationship, its details and the audit trail remain intact.

Published migrations 022-024 are not rewritten. All rows, primary keys and
timestamps are copied; no data is deleted except through the FK behavior at
runtime. SQLite-compatible via explicit table rebuild.
"""
from alembic import op
import sqlalchemy as sa

revision = "026"
down_revision = "025"
branch_labels = None
depends_on = None

_TABLE_SQL = """
CREATE TABLE relationship_supports_rebuilt (
    id INTEGER NOT NULL,
    relationship_id INTEGER NOT NULL,
    artifact_id INTEGER,
    evidence_id INTEGER,
    created_at DATETIME NOT NULL DEFAULT (CURRENT_TIMESTAMP),
    PRIMARY KEY (id),
    CONSTRAINT fk_rs_relationship FOREIGN KEY(relationship_id)
        REFERENCES entity_relationships (id) ON DELETE CASCADE,
    CONSTRAINT fk_rs_artifact FOREIGN KEY(artifact_id)
        REFERENCES artifacts (id) ON DELETE CASCADE,
    CONSTRAINT fk_rs_evidence FOREIGN KEY(evidence_id)
        REFERENCES evidence (id) ON DELETE CASCADE,
    CONSTRAINT uq_rel_support_artifact UNIQUE (relationship_id, artifact_id),
    CONSTRAINT uq_rel_support_evidence UNIQUE (relationship_id, evidence_id),
    CONSTRAINT ck_rel_support_single_source
        CHECK ((artifact_id IS NULL) != (evidence_id IS NULL))
)
"""

_COPY_SQL = """
INSERT INTO relationship_supports_rebuilt
    (id, relationship_id, artifact_id, evidence_id, created_at)
SELECT id, relationship_id, artifact_id, evidence_id, created_at
FROM relationship_supports
"""


def _rebuild(bind, *, cascade: bool) -> None:
    artifact_action = "CASCADE" if cascade else "SET NULL"
    evidence_action = "CASCADE" if cascade else "SET NULL"
    sql = _TABLE_SQL.replace("REFERENCES artifacts (id) ON DELETE CASCADE",
                             f"REFERENCES artifacts (id) ON DELETE {artifact_action}")
    sql = sql.replace("REFERENCES evidence (id) ON DELETE CASCADE",
                      f"REFERENCES evidence (id) ON DELETE {evidence_action}")
    bind.execute(sa.text(sql))
    bind.execute(sa.text(_COPY_SQL))
    bind.execute(sa.text("DROP TABLE relationship_supports"))
    bind.execute(sa.text(
        "ALTER TABLE relationship_supports_rebuilt RENAME TO relationship_supports"
    ))
    bind.execute(sa.text(
        "CREATE INDEX ix_rel_support_rel ON relationship_supports (relationship_id)"
    ))
    bind.execute(sa.text(
        "CREATE INDEX ix_rel_support_artifact ON relationship_supports (artifact_id)"
    ))
    bind.execute(sa.text(
        "CREATE INDEX ix_rel_support_evidence ON relationship_supports (evidence_id)"
    ))


def upgrade() -> None:
    bind = op.get_bind()
    _rebuild(bind, cascade=True)


def downgrade() -> None:
    bind = op.get_bind()
    _rebuild(bind, cascade=False)
