"""LLMClient with a fake provider: cache, caps, ledger, batches."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.llm import (
    BatchItem,
    Caps,
    LLMClient,
    LLMRequest,
    Outcome,
    ProviderError,
    ProviderResult,
    Purpose,
    SpendCapReached,
    Usage,
    cost,
)
from app.llm.fake import FakeProvider, InMemoryLedger
from app.llm.routes import HAIKU, SONNET

NY = "America/New_York"


class Clock:
    def __init__(self, at: dt.datetime) -> None:
        self.at = at

    def __call__(self) -> dt.datetime:
        return self.at


def _request(
    prompt: str = "A posting.", *, model: str = SONNET, max_tokens: int = 1_000
) -> LLMRequest:
    return LLMRequest(Purpose.DRAFT, model, "Instructions.", prompt, max_tokens)


def _client(
    *,
    daily: str = "5",
    monthly: str = "50",
    provider: FakeProvider | None = None,
    clock: Clock | None = None,
) -> tuple[LLMClient, FakeProvider, InMemoryLedger, Clock]:
    clock = clock or Clock(dt.datetime(2026, 11, 27, 15, 0, tzinfo=dt.UTC))
    provider = provider or FakeProvider()
    ledger = InMemoryLedger(now=clock)
    client = LLMClient(provider, ledger, Caps(Decimal(daily), Decimal(monthly), NY), now=clock)
    return client, provider, ledger, clock


def test_a_call_is_made_priced_and_recorded() -> None:
    client, provider, ledger, _ = _client()
    response = client.complete(_request(), job_id=None)
    assert response.ok and response.text == "fake answer to draft" and not response.cached
    expected = cost(
        SONNET, Usage(input_tokens=100, cache_read_tokens=1_000, output_tokens=200), batch=False
    )
    assert response.cost_usd == expected
    [record] = ledger.records
    assert (record.outcome, record.cost_usd, record.batch, record.purpose) == (
        Outcome.OK, expected, False, "draft",
    )  # fmt: skip
    assert record.response_text == "fake answer to draft"
    assert record.latency_ms is not None
    assert len(provider.sent) == 1


def test_the_same_request_is_answered_from_the_cache_for_free() -> None:
    client, provider, ledger, _ = _client()
    first = client.complete(_request())
    again = client.complete(_request())
    assert again.cached and again.text == first.text and again.cost_usd == 0
    assert len(provider.sent) == 1 and len(ledger.records) == 1
    assert not client.complete(_request(), use_cache=False).cached
    assert len(provider.sent) == 2


def test_a_different_posting_is_not_a_cache_hit() -> None:
    client, provider, _, _ = _client()
    client.complete(_request("Posting A"))
    client.complete(_request("Posting B"))
    assert len(provider.sent) == 2


def test_the_monthly_cap_stops_calls_before_anything_is_sent() -> None:
    expensive = FakeProvider(
        answer=lambda r: ProviderResult(
            Outcome.OK, "x", r.model, "end_turn", Usage(output_tokens=100_000)
        )
    )  # $1 per call on Sonnet
    client, provider, ledger, _ = _client(daily="100", monthly="3", provider=expensive)
    for i in range(2):
        client.complete(_request(f"posting {i}", max_tokens=100_000))
    with pytest.raises(SpendCapReached) as caught:  # $2 spent + up to $1.00x more > $3
        client.complete(_request("posting 3", max_tokens=100_000))
    assert caught.value.period == "monthly"
    assert caught.value.spent == Decimal(2)
    assert caught.value.needed > 1
    assert len(provider.sent) == 2 and len(ledger.records) == 2  # nothing sent, nothing recorded


def test_the_daily_cap_resets_at_local_midnight_and_the_monthly_on_the_first() -> None:
    expensive = FakeProvider(
        answer=lambda r: ProviderResult(
            Outcome.OK, "x", r.model, "end_turn", Usage(output_tokens=100_000)
        )
    )
    # 23:30 in New York on Nov 30 = 04:30 UTC on Dec 1
    clock = Clock(dt.datetime(2026, 12, 1, 4, 30, tzinfo=dt.UTC))
    client, _, _, _ = _client(daily="1.5", monthly="50", provider=expensive, clock=clock)
    client.complete(_request("a", max_tokens=100_000))
    assert client.spent() == (Decimal(1), Decimal(1))
    with pytest.raises(SpendCapReached, match="daily"):
        client.complete(_request("b", max_tokens=100_000))
    clock.at = dt.datetime(2026, 12, 1, 5, 30, tzinfo=dt.UTC)  # 00:30 on Dec 1 in New York
    assert client.spent() == (Decimal(0), Decimal(0))  # a new day, and a new month
    client.complete(_request("b", max_tokens=100_000))


def test_a_cache_hit_needs_no_budget() -> None:
    client, _, _, _ = _client(daily="0.02", monthly="50")
    client.complete(_request(max_tokens=100))
    # the next estimate alone would break the cap, but a cached answer costs nothing
    big = _request(max_tokens=100)
    assert client.complete(big).cached


def test_a_failed_call_is_recorded_at_no_cost_and_raised() -> None:
    client, _, ledger, _ = _client(provider=FakeProvider(fail_with="RateLimitError: slow down"))
    with pytest.raises(ProviderError, match="slow down"):
        client.complete(_request())
    [record] = ledger.records
    assert (record.outcome, record.cost_usd, record.response_text) == (Outcome.ERROR, 0, None)
    assert record.error == "RateLimitError: slow down"
    assert ledger.cached(record.cache_key) is None


def test_a_refusal_is_recorded_and_never_served_from_the_cache() -> None:
    refusing = FakeProvider(
        answer=lambda r: ProviderResult(
            Outcome.REFUSED, "", r.model, "refusal", Usage(input_tokens=500), error="general_harms"
        )
    )
    client, provider, ledger, _ = _client(provider=refusing)
    response = client.complete(_request())
    assert response.outcome is Outcome.REFUSED and response.error == "general_harms"
    client.complete(_request())
    assert len(provider.sent) == 2  # a refusal is not a cached answer
    assert ledger.records[0].cost_usd > 0  # input was still billed


def test_a_fallback_model_is_priced_at_its_own_rates() -> None:
    fell_back = FakeProvider(
        answer=lambda r: ProviderResult(
            Outcome.OK, "x", "claude-sonnet-5", "end_turn", Usage(cache_read_tokens=1_000_000)
        )
    )
    client, _, ledger, _ = _client(provider=fell_back)
    response = client.complete(_request())
    assert response.model == "claude-sonnet-5"
    assert response.cost_usd == Decimal("0.20")  # Sonnet 5's cache-read rate, not 5.5's $0.10
    assert ledger.records[0].served_model == "claude-sonnet-5"


# --- batches ------------------------------------------------------------------------


def _items(n: int, *, model: str = HAIKU) -> list[BatchItem]:
    return [
        BatchItem(f"judge-{i}", _request(f"posting {i}", model=model, max_tokens=500))
        for i in range(n)
    ]


def test_a_batch_reserves_its_cost_and_settles_at_half_price() -> None:
    client, provider, ledger, _ = _client()
    submission = client.submit_batch(_items(3))
    assert submission.batch_id == "batch_0" and submission.sent == 3 and not submission.cached
    reserved = ledger.spent_since(dt.datetime(2026, 11, 1, tzinfo=dt.UTC))
    assert reserved > 0 and ledger.pending_batches() == ["batch_0"]

    assert client.collect_batch("batch_0") is None  # still running
    provider.finished.add("batch_0")
    results = client.collect_batch("batch_0")
    assert results is not None and set(results) == {"judge-0", "judge-1", "judge-2"}
    usage = Usage(input_tokens=100, cache_read_tokens=1_000, output_tokens=200)
    assert results["judge-0"].cost_usd == cost(HAIKU, usage, batch=True)
    assert ledger.pending_batches() == []
    assert all(r.batch for r in ledger.records)
    assert ledger.spent_since(dt.datetime(2026, 11, 1, tzinfo=dt.UTC)) == 3 * cost(
        HAIKU, usage, batch=True
    )


def test_a_batch_takes_answers_from_the_cache_first() -> None:
    client, provider, _, _ = _client()
    client.complete(_items(1)[0].request)
    submission = client.submit_batch(_items(2))
    assert set(submission.cached) == {"judge-0"} and submission.sent == 1
    everything_cached = client.submit_batch(_items(1))
    assert everything_cached.batch_id is None and everything_cached.sent == 0


def test_a_batch_that_would_break_the_cap_is_not_sent() -> None:
    client, provider, ledger, _ = _client(daily="0.0005", monthly="50")
    with pytest.raises(SpendCapReached):
        client.submit_batch(_items(50, model=SONNET))
    assert provider.batches == {} and ledger.rows == []


def test_a_missing_or_failed_batch_item_is_settled_as_an_error() -> None:
    client, provider, ledger, _ = _client()
    client.submit_batch(_items(2))
    provider.batches["batch_0"] = provider.batches["batch_0"][:1]  # judge-1 never comes back
    provider.finished.add("batch_0")
    results = client.collect_batch("batch_0")
    assert results is not None
    assert results["judge-1"].outcome is Outcome.ERROR and results["judge-1"].cost_usd == 0
    assert results["judge-1"].error == "missing from results"
    assert ledger.pending_batches() == []


@pytest.mark.parametrize("ids", [["ok", "ok"], ["has space"], ["x" * 65], [""]])
def test_custom_ids_must_be_unique_and_valid(ids: list[str]) -> None:
    client, _, _, _ = _client()
    with pytest.raises(ValueError, match="custom ids"):
        client.submit_batch([BatchItem(cid, _request(cid)) for cid in ids])


def test_a_provider_failure_on_submit_reserves_nothing() -> None:
    client, _, ledger, _ = _client(provider=FakeProvider(fail_with="APIConnectionError"))
    with pytest.raises(ProviderError):
        client.submit_batch(_items(2))
    assert ledger.rows == []


def test_the_in_memory_ledger_refuses_to_settle_an_unknown_item() -> None:
    _, _, ledger, _ = _client()
    with pytest.raises(KeyError):
        ledger.resolve("batch_x", "nope", None)  # type: ignore[arg-type]


def test_the_default_clock_is_the_real_one() -> None:
    client = LLMClient(FakeProvider(), InMemoryLedger(), Caps(Decimal(5), Decimal(50), NY))
    assert client.complete(_request()).ok
    today, month = client.spent()
    assert today == month > 0


def test_the_client_exposes_its_provider() -> None:
    client, provider, _, _ = _client()
    assert client.provider is provider
