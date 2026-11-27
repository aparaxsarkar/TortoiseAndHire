"""scripts/llm_smoke: the request it sends and what it prints."""

from __future__ import annotations

from decimal import Decimal

from app.llm import Caps, LLMClient, LLMResponse, Outcome, Purpose, Usage
from app.llm.fake import FakeProvider, InMemoryLedger
from app.llm.routes import HAIKU
from scripts.llm_smoke import format_call, format_spend, smoke_request


def test_the_smoke_request_is_tiny_and_made_up() -> None:
    request = smoke_request()
    assert (request.purpose, request.model, request.effort) == (Purpose.SMOKE, HAIKU, "low")
    assert request.max_tokens <= 300 and len(request.system + request.prompt) < 300


def test_format_call_and_spend() -> None:
    paid = LLMResponse(
        Outcome.OK, " Hi. ", HAIKU, "end_turn", Usage(1, 2, 3, 4), Decimal("0.000123")
    )
    assert format_call(paid) == (
        "ok from claude-haiku-5-5 - $0.000123; tokens: input 1, cache write 2, cache read 3, "
        "output 4\n> Hi."
    )
    free = LLMResponse(Outcome.OK, "Hi.", HAIKU, "end_turn", Usage(), Decimal(0), cached=True)
    assert "cache (free)" in format_call(free)
    client = LLMClient(FakeProvider(), InMemoryLedger(), Caps(Decimal(5), Decimal(50)))
    client.complete(smoke_request())
    assert format_spend(client, daily_cap=5, monthly_cap=50).startswith("AI spend: today $0.0")
