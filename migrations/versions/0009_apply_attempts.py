"""apply_attempts and the autoapply writer (roadmap 3.1)

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("now()")
_STATUSES = "'queued', 'filled', 'needs_review', 'submitted', 'failed', 'skipped'"
_VIA_OLD = "updated_via IN ('api', 'admin_ui', 'excel_import', 'review')"
_VIA_NEW = "updated_via IN ('api', 'admin_ui', 'excel_import', 'review', 'autoapply')"


def upgrade() -> None:
    op.create_table(
        "apply_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("ats", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("resume_key", sa.Text(), nullable=True),
        sa.Column("fields", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("screenshots", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=_NOW, nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=_NOW, nullable=False),
        sa.CheckConstraint(
            f"status IN ({_STATUSES})", name=op.f("ck_apply_attempts_attempt_status")
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_apply_attempts_job_id_jobs"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_apply_attempts")),
    )
    op.create_index("ix_apply_attempts_job_id", "apply_attempts", ["job_id"])
    op.create_index("ix_apply_attempts_status", "apply_attempts", ["status"])
    op.drop_constraint(op.f("ck_applications_updated_via"), "applications", type_="check")
    op.create_check_constraint(op.f("ck_applications_updated_via"), "applications", _VIA_NEW)


def downgrade() -> None:
    op.drop_constraint(op.f("ck_applications_updated_via"), "applications", type_="check")
    op.execute("UPDATE applications SET updated_via = 'api' WHERE updated_via = 'autoapply'")
    op.create_check_constraint(op.f("ck_applications_updated_via"), "applications", _VIA_OLD)
    op.drop_index("ix_apply_attempts_status", table_name="apply_attempts")
    op.drop_index("ix_apply_attempts_job_id", table_name="apply_attempts")
    op.drop_table("apply_attempts")
