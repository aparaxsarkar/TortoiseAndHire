"""Review queue: my edits and approvals of drafted answers, skipped jobs (roadmap 2.7)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("now()")
_VIA_OLD = "updated_via IN ('api', 'admin_ui', 'excel_import')"
_VIA_NEW = "updated_via IN ('api', 'admin_ui', 'excel_import', 'review')"


def upgrade() -> None:
    op.add_column("answer_drafts", sa.Column("final_answer", sa.Text(), nullable=True))
    op.add_column(
        "answer_drafts", sa.Column("approved_at", sa.TIMESTAMP(timezone=True), nullable=True)
    )
    op.create_table(
        "queue_skips",
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("skipped_at", sa.TIMESTAMP(timezone=True), server_default=_NOW, nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name=op.f("fk_queue_skips_job_id_jobs"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("job_id", name=op.f("pk_queue_skips")),
    )
    op.drop_constraint(op.f("ck_applications_updated_via"), "applications", type_="check")
    op.create_check_constraint(op.f("ck_applications_updated_via"), "applications", _VIA_NEW)


def downgrade() -> None:
    op.drop_constraint(op.f("ck_applications_updated_via"), "applications", type_="check")
    op.execute("UPDATE applications SET updated_via = 'api' WHERE updated_via = 'review'")
    op.create_check_constraint(op.f("ck_applications_updated_via"), "applications", _VIA_OLD)
    op.drop_table("queue_skips")
    op.drop_column("answer_drafts", "approved_at")
    op.drop_column("answer_drafts", "final_answer")
