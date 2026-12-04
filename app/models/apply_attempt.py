from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TIMESTAMP, Uuid

from app.db.base import Base, TimestampMixin
from app.models.enums import AttemptStatus, enum_check


class ApplyAttempt(Base, TimestampMixin):
    """One try at filling (and later submitting) one job's application form (roadmap 3.1).

    Written only by `services/apply.py`. `fields` is the per-field audit - each
    field's name, kind, where its value came from (a profile key, an answer id,
    the resume) and whether it was written and read back - and never a value;
    `screenshots` are file names under the private folder (a screenshot shows
    my details, so it stays on this laptop, outside the repo). The FK to `jobs`
    is `ON DELETE RESTRICT`. A job is marked applied only through
    `write_application(via="autoapply")` when an attempt reaches `submitted`
    (ADR-0011 addendum, 2026-12-02).
    """

    __tablename__ = "apply_attempts"
    __table_args__ = (
        enum_check("status", AttemptStatus, name="attempt_status"),
        CheckConstraint("submitted_by IN ('me', 'auto')", name="submitted_by"),
        CheckConstraint("verdict IN ('clean', 'edited', 'wrong')", name="verdict"),
        Index("ix_apply_attempts_job_id", "job_id"),
        Index("ix_apply_attempts_submitted_at", "submitted_at"),
        Index("ix_apply_attempts_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("jobs.id", ondelete="RESTRICT"), nullable=False
    )
    ats: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    resume_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    screenshots: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[dt.datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[dt.datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    # submission (roadmap 3.6): when the confirmation page was captured, who pressed Submit
    # ("me" in fill-and-stop, "auto"), its screenshot, and how the run counts toward the 20
    # clean ones: "clean" (a filled form submitted as it was), "edited" (I had to change
    # something), "wrong" (a field was wrong although it verified - I said so)
    submitted_at: Mapped[dt.datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    submitted_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmation: Mapped[str | None] = mapped_column(Text, nullable=True)
    verdict: Mapped[str | None] = mapped_column(Text, nullable=True)
