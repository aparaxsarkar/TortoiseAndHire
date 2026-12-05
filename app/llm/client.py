"""The guarded way to call a model (roadmap 2.5): cache, then cap, then call, then ledger.

Every call goes through `LLMClient`:

1. **Cache** - the same request (same model, instructions, posting text,
   settings and prompt version) was answered successfully before -> that
   answer comes back, free, and nothing is sent.
2. **Cap** - an upper bound on the call's cost (`pricing.estimate`) plus
   what's already been spent this calendar day / month (in the configured
   timezone, pending batch reservations included) must stay within the caps,
   or `SpendCapReached` is raised and nothing is sent. Callers treat that as
   "stop drafting; send the rest to review".
3. **Call** - live, or as part of a batch (half price; results within hours).
4. **Ledger** - every call made is recorded with its tokens and exact cost,
   whatever its outcome. A failed call is recorded at zero cost and re-raised
   as `ProviderError`.
"""

from __future__ import annotations

import datetime as dt
import re
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from functools import partial
from zoneinfo import ZoneInfo

from app.llm.ports import CallLedger, CallRecord, LLMProvider, PendingCall, ProviderError
from app.llm.pricing import cost, estimate
from app.llm.types import LLMRequest, LLMResponse, Outcome, ProviderResult, Usage

ZERO = Decimal(0)
_CUSTOM_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")  # what the Batches API accepts


class SpendCapReached(Exception):
    def __init__(self, period: str, cap: Decimal, spent: Decimal, needed: Decimal) -> None:
        self.period, self.cap, self.spent, self.needed = period, cap, spent, needed
        super().__init__(
            f"{period} AI spend cap ${cap} reached: ${spent:.4f} spent, "
            f"this call could cost up to ${needed:.4f}"
        )


@dataclass(frozen=True)
class Caps:
    daily_usd: Decimal
    monthly_usd: Decimal
    timezone: str = "UTC"


@dataclass(frozen=True)
class BatchItem:
    custom_id: str  # unique within the batch: letters, digits, "_" and "-", at most 64
    request: LLMRequest
    job_id: uuid.UUID | None = None


@dataclass
class BatchSubmission:
    batch_id: str | None  # None when every item was answered from the cache
    cached: dict[str, LLMResponse] = field(default_factory=dict)
    sent: int = 0


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def period_starts(now: dt.datetime, timezone: str) -> tuple[dt.datetime, dt.datetime]:
    """Start of today and of this month, as local midnight in `timezone`."""
    local = now.astimezone(ZoneInfo(timezone))
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return day, day.replace(day=1)


def spent(ledger: CallLedger, now: dt.datetime, timezone: str) -> tuple[Decimal, Decimal]:
    """(today, this month) in USD, pending batch reservations included."""
    day, month = period_starts(now, timezone)
    return ledger.spent_since(day), ledger.spent_since(month)


def _settle(
    *,
    provider: str,
    purpose: str,
    model: str,
    cache_key: str,
    prompt_version: str,
    job_id: uuid.UUID | None,
    result: ProviderResult,
    batch: bool,
    latency_ms: int | None = None,
) -> tuple[CallRecord, LLMResponse]:
    """Price a provider result and turn it into a ledger record and a caller's response."""
    served = result.model or model
    price = cost(served, result.usage, batch=batch)
    record = CallRecord(
        purpose=purpose,
        provider=provider,
        model=model,
        cache_key=cache_key,
        prompt_version=prompt_version,
        outcome=result.outcome,
        usage=result.usage,
        cost_usd=price,
        batch=batch,
        served_model=result.model or None,
        stop_reason=result.stop_reason,
        job_id=job_id,
        request_id=result.request_id,
        error=result.error,
        response_text=result.text if result.outcome is Outcome.OK else None,
        latency_ms=latency_ms,
    )
    response = LLMResponse(
        result.outcome,
        result.text,
        served,
        result.stop_reason,
        result.usage,
        price,
        error=result.error,
        segments=result.segments,
    )
    return record, response


class LLMClient:
    def __init__(
        self,
        provider: LLMProvider,
        ledger: CallLedger,
        caps: Caps,
        *,
        now: Callable[[], dt.datetime] = _now,
    ) -> None:
        self._provider = provider
        self._ledger = ledger
        self._caps = caps
        self._now = now

    @property
    def provider(self) -> LLMProvider:
        return self._provider

    # --- spend ----------------------------------------------------------------

    def spent(self) -> tuple[Decimal, Decimal]:
        """(today, this month) in USD, pending batch reservations included."""
        return spent(self._ledger, self._now(), self._caps.timezone)

    def _check_caps(self, needed: Decimal) -> None:
        today, month = self.spent()
        if month + needed > self._caps.monthly_usd:
            raise SpendCapReached("monthly", self._caps.monthly_usd, month, needed)
        if today + needed > self._caps.daily_usd:
            raise SpendCapReached("daily", self._caps.daily_usd, today, needed)

    # --- one call ---------------------------------------------------------------

    def _from_cache(self, key: str) -> LLMResponse | None:
        hit = self._ledger.cached(key)
        if hit is None:
            return None
        return LLMResponse(
            Outcome.OK, hit.text, hit.model, hit.stop_reason, Usage(), ZERO, cached=True
        )

    def complete(
        self, request: LLMRequest, *, job_id: uuid.UUID | None = None, use_cache: bool = True
    ) -> LLMResponse:
        key = request.cache_key(self._provider.name)
        # a request with tools is answered by the web as it is now, with citations the text
        # cache doesn't keep: never from the cache
        if use_cache and not request.tools and (hit := self._from_cache(key)) is not None:
            return hit
        self._check_caps(estimate(request, batch=False))
        settle = partial(
            _settle,
            provider=self._provider.name,
            purpose=request.purpose.value,
            model=request.model,
            cache_key=key,
            prompt_version=request.prompt_version,
            job_id=job_id,
            batch=False,
        )
        started = time.monotonic()
        try:
            result = self._provider.complete(request)
        except ProviderError as exc:
            failed = ProviderResult(Outcome.ERROR, model=request.model, error=str(exc)[:2000])
            self._ledger.record(settle(result=failed)[0])
            raise
        latency = round((time.monotonic() - started) * 1000)
        record, response = settle(result=result, latency_ms=latency)
        self._ledger.record(record)
        return response

    # --- batches ------------------------------------------------------------------

    def submit_batch(
        self, items: Sequence[BatchItem], *, use_cache: bool = True
    ) -> BatchSubmission:
        ids = [item.custom_id for item in items]
        bad = [cid for cid in ids if not _CUSTOM_ID.match(cid)]
        if bad or len(set(ids)) != len(ids):
            raise ValueError(f"custom ids must be unique and match {_CUSTOM_ID.pattern}: {bad}")

        submission = BatchSubmission(batch_id=None)
        to_send: list[tuple[BatchItem, str, Decimal]] = []
        for item in items:
            key = item.request.cache_key(self._provider.name)
            if use_cache and (hit := self._from_cache(key)) is not None:
                submission.cached[item.custom_id] = hit
            else:
                to_send.append((item, key, estimate(item.request, batch=True)))
        if not to_send:
            return submission

        self._check_caps(sum((needed for *_, needed in to_send), ZERO))
        batch_id = self._provider.submit_batch(
            [(item.custom_id, item.request) for item, *_ in to_send]
        )
        self._ledger.reserve_batch(
            batch_id,
            [
                PendingCall(
                    custom_id=item.custom_id,
                    purpose=item.request.purpose.value,
                    provider=self._provider.name,
                    model=item.request.model,
                    cache_key=key,
                    prompt_version=item.request.prompt_version,
                    reserved_usd=needed,
                    job_id=item.job_id,
                )
                for item, key, needed in to_send
            ],
        )
        submission.batch_id, submission.sent = batch_id, len(to_send)
        return submission

    def collect_batch(self, batch_id: str) -> dict[str, LLMResponse] | None:
        """Results by custom_id once the batch has ended (and the ledger is settled), else None."""
        results = self._provider.batch_results(batch_id)
        if results is None:
            return None
        out: dict[str, LLMResponse] = {}
        for pending in self._ledger.pending_items(batch_id):
            result = results.get(
                pending.custom_id,
                ProviderResult(Outcome.ERROR, model=pending.model, error="missing from results"),
            )
            record, response = _settle(
                provider=pending.provider,
                purpose=pending.purpose,
                model=pending.model,
                cache_key=pending.cache_key,
                prompt_version=pending.prompt_version,
                job_id=pending.job_id,
                result=result,
                batch=True,
            )
            self._ledger.resolve(batch_id, pending.custom_id, record)
            out[pending.custom_id] = response
        return out
