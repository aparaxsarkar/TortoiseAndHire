"""application_forms: which version of the form reader read it (roadmap 3.7 follow-up)

A reader that learns to see more of a form (Greenhouse's demographic-questions section, where one
employer put the work-authorization question) must re-read the forms it read before. Greenhouse's
existing forms are marked '0', so they are read again, best-ranked first; the others are '1'.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "application_forms",
        sa.Column("reader_version", sa.Text(), nullable=False, server_default="1"),
    )
    op.execute("UPDATE application_forms SET reader_version = '0' WHERE ats = 'greenhouse'")


def downgrade() -> None:
    op.drop_column("application_forms", "reader_version")
