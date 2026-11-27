from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import case, func, select, update
from sqlalchemy.orm import Session

from app.models import LlmCall
from app.models.enums import LlmCallStatus


@dataclass(frozen=True, slots=True)
class CallValues:
    """A ledger row's values (the service builds it from an `app.llm` record)."""

    purpose: str
    provider: str
    model: str
    cache_key: str
    prompt_version: str
    status: str
    batch: bool
    cost_usd: Decimal = Decimal(0)
    reserved_usd: Decimal = Decimal(0)
    served_model: str | None = None
    stop_reason: str | None = None
    job_id: uuid.UUID | None = None
    batch_id: str | None = None
    custom_id: str | None = None
    input_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    request_id: str | None = None
    error: str | None = None
    response_text: str | None = None
    latency_ms: int | None = None


_SETTLED_FIELDS = (
    "status", "served_model", "stop_reason", "input_tokens", "cache_write_tokens",
    "cache_read_tokens", "output_tokens", "cost_usd", "request_id", "error", "response_text",
)  # fmt: skip


class LlmCallRepository:
    """`llm_calls`: written only by the ledger in `services/llm.py`."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def spent_since(self, since: dt.datetime) -> Decimal:
        pending = LlmCallStatus.PENDING.value
        charge = case((LlmCall.status == pending, LlmCall.reserved_usd), else_=LlmCall.cost_usd)
        total = self.session.scalar(
            select(func.coalesce(func.sum(charge), 0)).where(LlmCall.created_at >= since)
        )
        return Decimal(total or 0)

    def latest_ok(self, cache_key: str) -> LlmCall | None:
        return self.session.scalars(
            select(LlmCall)
            .where(
                LlmCall.cache_key == cache_key,
                LlmCall.status == LlmCallStatus.OK.value,
                LlmCall.response_text.is_not(None),
            )
            .order_by(LlmCall.created_at.desc())
            .limit(1)
        ).first()

    def insert(self, rows: Sequence[CallValues]) -> None:
        self.session.add_all(LlmCall(**_columns(row)) for row in rows)
        self.session.flush()

    def pending_batch_ids(self) -> list[str]:
        rows = self.session.scalars(
            select(LlmCall.batch_id)
            .where(LlmCall.status == LlmCallStatus.PENDING.value, LlmCall.batch_id.is_not(None))
            .distinct()
            .order_by(LlmCall.batch_id)
        )
        return [row for row in rows if row is not None]

    def pending(self, batch_id: str) -> list[LlmCall]:
        return list(
            self.session.scalars(
                select(LlmCall)
                .where(LlmCall.batch_id == batch_id, LlmCall.status == LlmCallStatus.PENDING.value)
                .order_by(LlmCall.custom_id)
            )
        )

    def settle(self, batch_id: str, custom_id: str, row: CallValues) -> bool:
        """Turn a pending batch item into what it actually cost; False if it isn't pending."""
        values = {name: getattr(row, name) for name in _SETTLED_FIELDS}
        result = self.session.execute(
            update(LlmCall)
            .where(
                LlmCall.batch_id == batch_id,
                LlmCall.custom_id == custom_id,
                LlmCall.status == LlmCallStatus.PENDING.value,
            )
            .values(**values, reserved_usd=0, settled_at=func.now())
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]


def _columns(row: CallValues) -> dict[str, object]:
    return {name: getattr(row, name) for name in CallValues.__dataclass_fields__}
