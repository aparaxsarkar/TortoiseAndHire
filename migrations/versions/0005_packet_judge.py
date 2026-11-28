"""application_packets: the resume judge's verdict (roadmap 2.5b)

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "application_packets"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("judge_status", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column("judged_resume", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column("judge", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column(TABLE, sa.Column("judge_version", sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column("judged_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.create_check_constraint(
        op.f("ck_application_packets_judge_status"),
        TABLE,
        "judge_status IN ('judged', 'single', 'no_posting', 'not_sent', 'failed')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_application_packets_judge_status"), TABLE, type_="check")
    for column in ("judged_at", "judge_version", "judge", "judged_resume", "judge_status"):
        op.drop_column(TABLE, column)
