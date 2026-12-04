"""apply_attempts: when it was submitted, by whom, the confirmation shot, the verdict (roadmap 3.6)

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "apply_attempts", sa.Column("submitted_at", sa.TIMESTAMP(timezone=True), nullable=True)
    )
    op.add_column("apply_attempts", sa.Column("submitted_by", sa.Text(), nullable=True))
    op.add_column("apply_attempts", sa.Column("confirmation", sa.Text(), nullable=True))
    op.add_column("apply_attempts", sa.Column("verdict", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_apply_attempts_submitted_by"), "apply_attempts", "submitted_by IN ('me', 'auto')"
    )
    op.create_check_constraint(
        op.f("ck_apply_attempts_verdict"),
        "apply_attempts",
        "verdict IN ('clean', 'edited', 'wrong')",
    )
    op.create_index("ix_apply_attempts_submitted_at", "apply_attempts", ["submitted_at"])


def downgrade() -> None:
    op.drop_index("ix_apply_attempts_submitted_at", table_name="apply_attempts")
    op.drop_constraint(op.f("ck_apply_attempts_verdict"), "apply_attempts", type_="check")
    op.drop_constraint(op.f("ck_apply_attempts_submitted_by"), "apply_attempts", type_="check")
    for column in ("verdict", "confirmation", "submitted_by", "submitted_at"):
        op.drop_column("apply_attempts", column)
