from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TIMESTAMP, Uuid

from app.db.base import Base


class QueueSkip(Base):
    """A job I chose not to apply to, from the review page (roadmap 2.7).

    Its own table rather than a packet column: `prepare --refresh` rebuilds
    packets, and my decision must outlive that. Written only by
    `services/review.py`; deleting the row puts the job back in the queue.
    """

    __tablename__ = "queue_skips"

    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("jobs.id", ondelete="RESTRICT"), primary_key=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    skipped_at: Mapped[dt.datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
    )
