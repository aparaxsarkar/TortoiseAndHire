from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import ForeignKey, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TIMESTAMP, Uuid

from app.db.base import Base


class ApplicationForm(Base):
    """A posting's application questions, read before the form is opened (roadmap 2.6).

    1:1 with `jobs`; only Greenhouse publishes its form ahead of time. Written only
    by `services/drafting.py`. `questions` is the list of `FormQuestion`s, each
    with the kind `app.drafting.questions` gave it (`kind`, `max_words`,
    `max_chars`) under `classifier_version`. Questions are the employer's text,
    not personal data.
    """

    __tablename__ = "application_forms"
    __table_args__ = (UniqueConstraint("job_id", name="uq_application_forms_job_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("jobs.id", ondelete="RESTRICT"), nullable=False
    )
    ats: Mapped[str] = mapped_column(Text, nullable=False)
    questions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    classifier_version: Mapped[str] = mapped_column(Text, nullable=False)
    # which version of the ATS's form reader read it; an older one is read again (3.7 follow-up)
    reader_version: Mapped[str] = mapped_column(Text, nullable=False, server_default="1")
    fetched_at: Mapped[dt.datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
    )
