from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TIMESTAMP, Uuid

from app.db.base import Base, TimestampMixin
from app.models.enums import DraftStatus, enum_check


class AnswerDraft(Base, TimestampMixin):
    """A drafted answer to one open question on one posting's form (roadmap 2.6).

    One row per (job, question). Written only by `services/drafting.py`.
    `status` is the grounding test's verdict: `ok` (every claim found in the
    resume, the posting or the question), `review` (something unsupported or a
    problem - `details` says what), `failed` (no usable draft). `answer` is
    drafted from the applicant's resume, so this table lives only in the
    laptop's database. `[name]` in a cover letter is filled in at fill time.

    `final_answer` and `approved_at` are mine (roadmap 2.7, migration 0007),
    written only by `services/review.py`: the text as I edited it on the review
    page, and when I approved it. The answer to send is `final_answer` when set,
    else `answer`. Drafting never redrafts a question I edited or approved.
    """

    __tablename__ = "answer_drafts"
    __table_args__ = (
        UniqueConstraint("job_id", "question_key", name="uq_answer_drafts_job_id_question_key"),
        enum_check("status", DraftStatus, name="draft_status"),
        Index("ix_answer_drafts_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("jobs.id", ondelete="RESTRICT"), nullable=False
    )
    question_key: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    required: Mapped[bool] = mapped_column(Boolean, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    resume_key: Mapped[str] = mapped_column(Text, nullable=False)
    draft_version: Mapped[str] = mapped_column(Text, nullable=False)
    final_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_at: Mapped[dt.datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
