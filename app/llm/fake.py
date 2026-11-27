"""Stand-ins for tests and dry runs: a scripted provider and an in-memory ledger.

`FakeProvider` answers every request with a fixed (or computed) result and
records what it was sent; nothing leaves the process. `InMemoryLedger`
behaves like the database-backed ledger.
"""

from __future__ import annotations

import datetime as dt
import itertools
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal

from app.llm.ports import CachedAnswer, CallRecord, PendingCall, ProviderError
from app.llm.types import LLMRequest, Outcome, ProviderResult, Usage


def _default_answer(request: LLMRequest) -> ProviderResult:
    return ProviderResult(
        Outcome.OK,
        text=f"fake answer to {request.purpose.value}",
        model=request.model,
        stop_reason="end_turn",
        usage=Usage(input_tokens=100, cache_read_tokens=1_000, output_tokens=200),
        request_id="req_fake",
    )


@dataclass
class FakeProvider:
    answer: Callable[[LLMRequest], ProviderResult] = _default_answer
    fail_with: str | None = None  # every call raises ProviderError with this message
    name: str = "fake"
    sent: list[LLMRequest] = field(default_factory=list)
    batches: dict[str, list[tuple[str, LLMRequest]]] = field(default_factory=dict)
    finished: set[str] = field(default_factory=set)  # batch ids whose results are ready
    _ids: itertools.count[int] = field(default_factory=itertools.count)

    def complete(self, request: LLMRequest) -> ProviderResult:
        if self.fail_with is not None:
            raise ProviderError(self.fail_with)
        self.sent.append(request)
        return self.answer(request)

    def submit_batch(self, items: Sequence[tuple[str, LLMRequest]]) -> str:
        if self.fail_with is not None:
            raise ProviderError(self.fail_with)
        batch_id = f"batch_{next(self._ids)}"
        self.batches[batch_id] = list(items)
        self.sent.extend(request for _, request in items)
        return batch_id

    def batch_results(self, batch_id: str) -> dict[str, ProviderResult] | None:
        if batch_id not in self.finished:
            return None
        return {custom_id: self.answer(request) for custom_id, request in self.batches[batch_id]}


@dataclass
class _Row:
    at: dt.datetime
    record: CallRecord | None = None
    pending: PendingCall | None = None
    batch_id: str | None = None


@dataclass
class InMemoryLedger:
    now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC)
    rows: list[_Row] = field(default_factory=list)

    @property
    def records(self) -> list[CallRecord]:
        return [row.record for row in self.rows if row.record is not None]

    def spent_since(self, since: dt.datetime) -> Decimal:
        total = Decimal(0)
        for row in self.rows:
            if row.at < since:
                continue
            if row.record is not None:
                total += row.record.cost_usd
            elif row.pending is not None:
                total += row.pending.reserved_usd
        return total

    def cached(self, cache_key: str) -> CachedAnswer | None:
        for row in reversed(self.rows):
            rec = row.record
            if (
                rec
                and rec.cache_key == cache_key
                and rec.outcome is Outcome.OK
                and rec.response_text is not None
            ):
                return CachedAnswer(
                    rec.response_text, rec.served_model or rec.model, rec.stop_reason
                )
        return None

    def record(self, call: CallRecord) -> None:
        self.rows.append(_Row(self.now(), record=call))

    def reserve_batch(self, batch_id: str, items: Sequence[PendingCall]) -> None:
        self.rows.extend(_Row(self.now(), pending=item, batch_id=batch_id) for item in items)

    def pending_batches(self) -> list[str]:
        return sorted({row.batch_id for row in self.rows if row.pending and row.batch_id})

    def pending_items(self, batch_id: str) -> list[PendingCall]:
        return [row.pending for row in self.rows if row.pending and row.batch_id == batch_id]

    def resolve(self, batch_id: str, custom_id: str, call: CallRecord) -> None:
        for i, row in enumerate(self.rows):
            if row.batch_id == batch_id and row.pending and row.pending.custom_id == custom_id:
                self.rows[i] = replace(row, record=call, pending=None)
                return
        raise KeyError((batch_id, custom_id))
