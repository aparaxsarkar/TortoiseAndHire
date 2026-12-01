from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import ForeignKey, Text, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TIMESTAMP, Uuid

from app.db.base import Base


class JudgeLabel(Base):
    """A posting in the resume judge's test set, and the resume I'd send (roadmap 2.8).

    The sample is drawn once (`make judge-eval a="--sample 60"`) from packets
    where the judge compared two or more different resumes, and kept, so later
    judging can't shift it. `options` are those distinct resumes as they were
    then; `choice` is mine - one of them, or "either" (no preference, left out
    of the agreement score) - NULL until I've labelled it on the review page.
    Written only by `services/judge_eval.py` and the review page through it.
    """

    __tablename__ = "judge_labels"

    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("jobs.id", ondelete="RESTRICT"), primary_key=True
    )
    options: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    choice: Mapped[str | None] = mapped_column(Text, nullable=True)
    sampled_at: Mapped[dt.datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
    )
    labelled_at: Mapped[dt.datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
