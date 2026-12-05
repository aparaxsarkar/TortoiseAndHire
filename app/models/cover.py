from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Integer, Numeric, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TIMESTAMP, Uuid

from app.db.base import Base


class CompanyResearch(Base):
    """What the web said about a company, with where each thing came from (roadmap 3.9).

    One row per company, reused for every job there until it is old. `facts` are the sentences
    a search backed with a passage of a page (`app.cover.brief.Fact`): public information about
    the company, nothing about the applicant.
    """

    __tablename__ = "company_research"
    __table_args__ = (CheckConstraint("status IN ('ok', 'thin', 'failed')", name="status"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    company_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)  # thin: nothing usable was found
    facts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    searches: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default="0")
    version: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[dt.datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
    )


class CoverLetter(Base):
    """A job's cover letter: the greeting and three paragraphs the model wrote, and how the checks
    went (roadmap 3.9). The letterhead, date and sign-off are not stored: they hold the applicant's
    name and contact details and are added by code when the letter is used."""

    __tablename__ = "cover_letters"
    __table_args__ = (CheckConstraint("status IN ('ok', 'review', 'failed')", name="status"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("jobs.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    salutation: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    paragraphs: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    problems: Mapped[list[str]] = mapped_column(JSONB, nullable=False)  # what still failed
    claims: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    facts_used: Mapped[list[int]] = mapped_column(JSONB, nullable=False)
    rounds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default="0")
    resume_key: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[str] = mapped_column(Text, nullable=False)
    # words I wrote or changed myself: never overwritten by a redraft
    final_paragraphs: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
    )
