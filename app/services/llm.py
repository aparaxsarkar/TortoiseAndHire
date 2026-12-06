"""Wiring for the AI port (roadmap 2.5): the database-backed ledger and the client factory.

`RepositoryLedger` is `app.llm`'s `CallLedger` over the `llm_calls` table.
Each write commits on its own (its own short session): money spent is on the
books even if the caller fails right after. `build_llm_client()` is how the
rest of the app gets an `LLMClient` - Anthropic, the caps from settings, this
ledger.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.repositories.llm_calls import CallValues, LlmCallRepository
from app.db.session import session_scope
from app.llm import (
    CachedAnswer,
    CallRecord,
    Caps,
    LLMClient,
    LLMProvider,
    MissingAPIKeyError,
    PendingCall,
)
from app.llm.client import spent
from app.models import LlmCall
from app.models.enums import LlmCallStatus

SessionFactory = Callable[[], AbstractContextManager[Session]]


def _values(
    call: CallRecord, *, batch_id: str | None = None, custom_id: str | None = None
) -> CallValues:
    return CallValues(
        purpose=call.purpose,
        provider=call.provider,
        model=call.model,
        cache_key=call.cache_key,
        prompt_version=call.prompt_version,
        status=call.outcome.value,
        batch=call.batch,
        cost_usd=call.cost_usd,
        served_model=call.served_model,
        stop_reason=call.stop_reason,
        job_id=call.job_id,
        batch_id=batch_id,
        custom_id=custom_id,
        input_tokens=call.usage.input_tokens,
        cache_write_tokens=call.usage.cache_write_tokens,
        cache_read_tokens=call.usage.cache_read_tokens,
        output_tokens=call.usage.output_tokens,
        request_id=call.request_id,
        error=call.error,
        response_text=call.response_text,
        latency_ms=call.latency_ms,
    )


def _pending(row: LlmCall) -> PendingCall:
    return PendingCall(
        custom_id=row.custom_id or "",
        purpose=row.purpose,
        provider=row.provider,
        model=row.model,
        cache_key=row.cache_key,
        prompt_version=row.prompt_version,
        reserved_usd=row.reserved_usd,
        job_id=row.job_id,
    )


class RepositoryLedger:
    def __init__(self, session_factory: SessionFactory = session_scope) -> None:
        self._session_factory = session_factory

    def spent_since(self, since: dt.datetime) -> Decimal:
        with self._session_factory() as session:
            return LlmCallRepository(session).spent_since(since)

    def cached(self, cache_key: str) -> CachedAnswer | None:
        with self._session_factory() as session:
            row = LlmCallRepository(session).latest_ok(cache_key)
            if row is None or row.response_text is None:
                return None
            return CachedAnswer(row.response_text, row.served_model or row.model, row.stop_reason)

    def record(self, call: CallRecord) -> None:
        with self._session_factory() as session:
            LlmCallRepository(session).insert([_values(call)])

    def reserve_batch(self, batch_id: str, items: Sequence[PendingCall]) -> None:
        rows = [
            CallValues(
                purpose=item.purpose,
                provider=item.provider,
                model=item.model,
                cache_key=item.cache_key,
                prompt_version=item.prompt_version,
                status=LlmCallStatus.PENDING.value,
                batch=True,
                reserved_usd=item.reserved_usd,
                job_id=item.job_id,
                batch_id=batch_id,
                custom_id=item.custom_id,
            )
            for item in items
        ]
        with self._session_factory() as session:
            LlmCallRepository(session).insert(rows)

    def pending_batches(self) -> list[str]:
        with self._session_factory() as session:
            return LlmCallRepository(session).pending_batch_ids()

    def pending_items(self, batch_id: str) -> list[PendingCall]:
        with self._session_factory() as session:
            return [_pending(row) for row in LlmCallRepository(session).pending(batch_id)]

    def resolve(self, batch_id: str, custom_id: str, call: CallRecord) -> None:
        with self._session_factory() as session:
            if not LlmCallRepository(session).settle(batch_id, custom_id, _values(call)):
                raise KeyError((batch_id, custom_id))


def caps_from(settings: Settings, now: dt.datetime | None = None) -> Caps:
    daily = Decimal(str(settings.llm_daily_cap_usd))
    moment = (now or dt.datetime.now(dt.UTC)).astimezone(ZoneInfo(settings.timezone))
    if settings.llm_daily_cap_extra_for == moment.date().isoformat():  # today's top-up only
        daily += Decimal(str(settings.llm_daily_cap_extra_usd))
    return Caps(
        daily_usd=daily,
        monthly_usd=Decimal(str(settings.llm_monthly_cap_usd)),
        timezone=settings.timezone,
    )


def build_llm_client(
    settings: Settings | None = None,
    *,
    provider: LLMProvider | None = None,
    session_factory: SessionFactory = session_scope,
) -> LLMClient:
    """The app's `LLMClient`: Anthropic by default, the settings' caps, the database ledger.

    The key is read from TORTOISEANDHIRE_ANTHROPIC_API_KEY (`.env`) each time a
    process starts, and only from there - a missing key is an error, never a
    fall back to whatever other Anthropic credentials this machine has.
    """
    settings = settings or get_settings()
    if provider is None:
        from app.llm.anthropic_provider import AnthropicProvider

        key = settings.anthropic_api_key
        if key is None or not key.get_secret_value().strip():
            raise MissingAPIKeyError(
                "TORTOISEANDHIRE_ANTHROPIC_API_KEY is not set in .env - add the key from the "
                "Claude Console account that holds the API credits"
            )
        provider = AnthropicProvider(key.get_secret_value().strip())
    return LLMClient(provider, RepositoryLedger(session_factory), caps_from(settings))


def spend(
    settings: Settings | None = None,
    *,
    session_factory: SessionFactory = session_scope,
    now: dt.datetime | None = None,
) -> tuple[Decimal, Decimal]:
    """(today, this month) spent on AI calls - read from the ledger; no key needed."""
    settings = settings or get_settings()
    return spent(
        RepositoryLedger(session_factory), now or dt.datetime.now(dt.UTC), settings.timezone
    )
