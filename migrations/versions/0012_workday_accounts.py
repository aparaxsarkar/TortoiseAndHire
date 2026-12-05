"""workday_accounts: which employer sites the worker has an account at (roadmap 3.8)

Status only - the password is in the macOS Keychain, the email is the profile's.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workday_accounts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("account_key", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("account_key", name=op.f("uq_workday_accounts_account_key")),
        sa.CheckConstraint(
            "status IN ('pending', 'verified', 'failed')",
            name=op.f("ck_workday_accounts_status"),
        ),
    )


def downgrade() -> None:
    op.drop_table("workday_accounts")
