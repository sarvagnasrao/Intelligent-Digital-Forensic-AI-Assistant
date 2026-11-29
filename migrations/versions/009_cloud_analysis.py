"""Persist cloud analysis jobs and their passage outcomes.

Revision ID: 009
Revises: 008
"""

import sqlalchemy as sa
from alembic import op

revision = "009"
down_revision = "008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cases", sa.Column("cloud_evidence_scope", sa.String(64)))
    # SQLite permits a nullable REFERENCES column without rebuilding the parent
    # table. Existing jobs and their foreign keys stay intact.
    op.execute(
        "ALTER TABLE analysis_jobs ADD COLUMN cloud_examination_job_id "
        "INTEGER REFERENCES examination_jobs(id) ON DELETE CASCADE"
    )
    op.add_column("analysis_jobs", sa.Column("cloud_retry_at", sa.DateTime(timezone=True)))
    op.add_column("analysis_jobs", sa.Column("cloud_plan_ready", sa.Boolean()))
    op.create_index(
        "uq_analysis_cloud_examination", "analysis_jobs", ["cloud_examination_job_id"], unique=True
    )
    op.create_table(
        "cloud_analysis_passages",
        sa.Column(
            "job_id", sa.Integer(), sa.ForeignKey("analysis_jobs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("passage_id", sa.String(64), primary_key=True),
        sa.Column(
            "artifact_id", sa.Integer(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("source_hash", sa.String(64)),
        sa.Column("source_path", sa.String(1024)),
        sa.Column("source_incomplete", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("result_json", sa.Text()),
        sa.Column("provider", sa.String(256)),
        sa.Column("model", sa.String(512)),
    )
    op.create_index(
        "ix_cloud_analysis_passages_artifact_id", "cloud_analysis_passages", ["artifact_id"]
    )
    op.create_index(
        "ix_cloud_passage_job_artifact", "cloud_analysis_passages",
        ["job_id", "artifact_id", "char_start"],
    )


def downgrade() -> None:
    op.drop_table("cloud_analysis_passages")
    op.execute("DELETE FROM analysis_jobs WHERE cloud_examination_job_id IS NOT NULL")
    op.drop_index("uq_analysis_cloud_examination", table_name="analysis_jobs")
    op.execute("ALTER TABLE analysis_jobs DROP COLUMN cloud_retry_at")
    op.execute("ALTER TABLE analysis_jobs DROP COLUMN cloud_plan_ready")
    op.execute("ALTER TABLE analysis_jobs DROP COLUMN cloud_examination_job_id")
    op.execute("ALTER TABLE cases DROP COLUMN cloud_evidence_scope")
