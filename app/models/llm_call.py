from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import Boolean, ForeignKey, Index, Integer, Numeric, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TIMESTAMP, Uuid

from app.db.base import Base
from app.models.enums import LlmCallStatus, enum_check


class LlmCall(Base):
    """One call to an AI model - the cost ledger and the response cache (roadmap 2.5).

    Written only by `services/llm.py` (`RepositoryLedger`). The prompt itself
    is never stored - only `cache_key`, a hash of everything the model saw -
    so the profile's and resume's text isn't kept a second time.
    `response_text` is (drafted answers can quote the resume): this table
    lives only in the laptop's database. A batch item is inserted `pending`
    with `reserved_usd` (its upper-bound cost, counted against the cap) and
    settled to its real `cost_usd` when the batch ends. `job_id` is
    `ON DELETE SET NULL`: what was spent stays on the books.
    """

    __tablename__ = "llm_calls"
    __table_args__ = (
        enum_check("status", LlmCallStatus, name="llm_call_status"),
        Index("ix_llm_calls_created_at", "created_at"),
        Index("ix_llm_calls_cache_key", "cache_key"),
        Index(
            "uq_llm_calls_batch_id_custom_id",
            "batch_id",
            "custom_id",
            unique=True,
            postgresql_where=text("batch_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[dt.datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False
    )
    settled_at: Mapped[dt.datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    served_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    cache_key: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_version: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    stop_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    batch: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    batch_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    custom_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default="0")
    reserved_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, server_default="0"
    )
    request_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    response_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
