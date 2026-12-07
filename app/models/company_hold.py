from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import Date, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TIMESTAMP, Uuid

from app.db.base import Base


class CompanyHold(Base):
    """A company I don't apply to *until a date* (said 2026-12-07: OpenAI allows five applications
    every 180 days, so wait until graduation is near). Every queue that works through the backlog
    - the judge, the form reader, the drafter, the apply run - leaves the company's jobs alone
    while `until` is in the future (`still_wanted`); new postings of it are held too. Deleting the
    row, or the date passing, puts them back. Not personal data: set with `scripts/hold.py`."""

    __tablename__ = "company_holds"

    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("companies.id", ondelete="RESTRICT"), primary_key=True
    )
    until: Mapped[dt.date] = mapped_column(Date, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
    )
