"""The two seams of the AI port (roadmap 2.5).

`LLMProvider` talks to a model vendor; `CallLedger` stores what each call
cost and what it returned. `LLMClient` uses both and never sees a database or
an SDK - the Anthropic adapter and the repository-backed ledger plug in from
outside, and tests plug in fakes.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from app.llm.types import LLMRequest, Outcome, ProviderResult, Usage


class ProviderError(Exception):
    """The vendor call failed (network, rate limit after retries, 5xx, bad request)."""


class MissingAPIKeyError(RuntimeError):
    """No key configured for the provider - the port never falls back to other credentials."""


class LLMProvider(Protocol):
    name: str

    def complete(self, request: LLMRequest) -> ProviderResult: ...

    def submit_batch(self, items: Sequence[tuple[str, LLMRequest]]) -> str:
        """Send `(custom_id, request)` pairs as one batch; returns the vendor's batch id."""
        ...

    def batch_results(self, batch_id: str) -> dict[str, ProviderResult] | None:
        """Results by custom_id once the batch has ended; None while it's still running."""
        ...


@dataclass(frozen=True)
class CallRecord:
    """One call, as the ledger stores it. The prompt itself is not kept - only its hash."""

    purpose: str
    provider: str
    model: str
    cache_key: str
    prompt_version: str
    outcome: Outcome
    usage: Usage
    cost_usd: Decimal
    batch: bool
    served_model: str | None = None
    stop_reason: str | None = None
    job_id: uuid.UUID | None = None
    request_id: str | None = None
    error: str | None = None
    response_text: str | None = None
    latency_ms: int | None = None


@dataclass(frozen=True)
class PendingCall:
    """A batch item sent but not yet back; its upper-bound cost is held against the cap."""

    custom_id: str
    purpose: str
    provider: str
    model: str
    cache_key: str
    prompt_version: str
    reserved_usd: Decimal
    job_id: uuid.UUID | None = None


@dataclass(frozen=True)
class CachedAnswer:
    text: str
    model: str
    stop_reason: str | None


class CallLedger(Protocol):
    def spent_since(self, since: dt.datetime) -> Decimal:
        """Cost of calls made since `since`, plus what pending batch items hold in reserve."""
        ...

    def cached(self, cache_key: str) -> CachedAnswer | None:
        """The latest successful answer to exactly this request, if any."""
        ...

    def record(self, call: CallRecord) -> None: ...

    def reserve_batch(self, batch_id: str, items: Sequence[PendingCall]) -> None: ...

    def pending_batches(self) -> list[str]: ...

    def pending_items(self, batch_id: str) -> list[PendingCall]: ...

    def resolve(self, batch_id: str, custom_id: str, call: CallRecord) -> None:
        """Replace a pending item's reservation with what it actually cost."""
        ...
