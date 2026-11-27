"""application_packets: what was decided about each job before applying (roadmap 2.4)

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "application_packets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("resume_key", sa.Text(), nullable=False),
        sa.Column("shortlist", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("fit_score", sa.SmallInteger(), nullable=False),
        sa.Column("fit_band", sa.Text(), nullable=False),
        sa.Column("eligibility", sa.Text(), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("packet_rules", sa.Text(), nullable=False),
        sa.Column("resume_rules", sa.Text(), nullable=False),
        sa.Column("fit_rules", sa.Text(), nullable=False),
        sa.Column("eligibility_rules", sa.Text(), nullable=False),
        sa.Column(
            "prepared_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('ready', 'review', 'blocked', 'skipped')",
            name=op.f("ck_application_packets_packet_status"),
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_application_packets_job_id_jobs"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_application_packets")),
        sa.UniqueConstraint("job_id", name="uq_application_packets_job_id"),
    )
    op.create_index(
        "ix_application_packets_status_fit_score",
        "application_packets",
        ["status", "fit_score"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_application_packets_status_fit_score", table_name="application_packets")
    op.drop_table("application_packets")
