from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import ForeignKey, Index, SmallInteger, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TIMESTAMP, Uuid

from app.db.base import Base, TimestampMixin
from app.models.enums import JudgeStatus, PacketStatus, enum_check


class ApplicationPacket(Base, TimestampMixin):
    """Everything decided about a job before applying (roadmap 2.4). 1:1 with `jobs`.

    Written only by `services/prepare.py` (`PrepareService`); ingestion never
    touches it (ADR-0011's write-ownership, extended). The FK to `jobs` is
    `ON DELETE RESTRICT`. `reasons` holds what each part found and why - the
    eligibility quotes, the resume signals, the fit dimensions, the skip
    reasons - and so names skills from the private profile: this table lives
    only in the laptop's database, never the demo's (which has no profile and
    never runs `prepare`).

    `resume_key` is plain text, not a CHECK list: the resume areas will grow
    (roadmap 2.5b). The four `*_rules` columns record the rule versions that
    built the packet, so `prepare --refresh` can rebuild stale ones.

    The `judge_*` columns are the resume judge's (roadmap 2.5b, migration
    0005), written by `services/judge.py`: what it did (`judge_status`), the
    resume it chose (`judged_resume` - the one to use when set, else
    `resume_key`), its scores and one-line reasons per resume (`judge`), and
    `judge_version` - the prompt version plus a digest of the resume texts, so
    a new prompt or a changed resume gets the packet judged again. A rebuild
    clears them: the shortlist may have changed.
    """

    __tablename__ = "application_packets"
    __table_args__ = (
        UniqueConstraint("job_id", name="uq_application_packets_job_id"),
        enum_check("status", PacketStatus, name="packet_status"),
        enum_check("judge_status", JudgeStatus, name="judge_status"),
        Index("ix_application_packets_status_fit_score", "status", "fit_score"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("jobs.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    resume_key: Mapped[str] = mapped_column(Text, nullable=False)
    shortlist: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    fit_score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    fit_band: Mapped[str] = mapped_column(Text, nullable=False)
    eligibility: Mapped[str] = mapped_column(Text, nullable=False)
    reasons: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    packet_rules: Mapped[str] = mapped_column(Text, nullable=False)
    resume_rules: Mapped[str] = mapped_column(Text, nullable=False)
    fit_rules: Mapped[str] = mapped_column(Text, nullable=False)
    eligibility_rules: Mapped[str] = mapped_column(Text, nullable=False)
    prepared_at: Mapped[dt.datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
    )
    judge_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    judged_resume: Mapped[str | None] = mapped_column(Text, nullable=True)
    judge: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    judge_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    judged_at: Mapped[dt.datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
