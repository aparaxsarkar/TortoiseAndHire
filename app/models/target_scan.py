from __future__ import annotations

import datetime as dt

from sqlalchemy import ForeignKey, Integer, SmallInteger, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TIMESTAMP

from app.db.base import Base


class TargetScan(Base):
    """Per-board scan state (roadmap 1.5c): when each target (a Greenhouse board,
    a Workday `tenant:shard:site`, ...) last fetched successfully, under which
    ruleset, and when it last had a full scan. The watermark for an incremental
    run is per *board*, so a board that failed last time is never skipped past.
    """

    __tablename__ = "target_scans"

    source_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("sources.id", ondelete="RESTRICT"), primary_key=True
    )
    target: Mapped[str] = mapped_column(Text, primary_key=True)
    last_attempt_at: Mapped[dt.datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    # Start of the last fetch that succeeded (and whose postings all processed).
    last_success_at: Mapped[dt.datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    # The ruleset in force at that success; a different one forces a full scan.
    ruleset_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_full_at: Mapped[dt.datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
