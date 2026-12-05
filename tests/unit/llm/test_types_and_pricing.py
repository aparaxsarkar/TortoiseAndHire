"""Requests, cache keys, prices and the cost estimate."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.llm import (
    PRICES,
    LLMRequest,
    LLMResponse,
    Outcome,
    Purpose,
    UnknownModelError,
    Usage,
    cost,
    estimate,
    route,
)
from app.llm.routes import HAIKU, SONNET


def _request(**changes: object) -> LLMRequest:
    base: dict[str, object] = {
        "purpose": Purpose.DRAFT,
        "model": SONNET,
        "system": "Instructions and the master resume.",
        "prompt": "The posting excerpt.",
        "max_tokens": 1000,
    }
    base.update(changes)
    return LLMRequest(**base)  # type: ignore[arg-type]


def test_the_same_request_has_the_same_cache_key() -> None:
    assert _request().cache_key("anthropic") == _request().cache_key("anthropic")
    schema = {"b": 1, "a": {"y": 2, "x": 3}}
    reordered = {"a": {"x": 3, "y": 2}, "b": 1}
    assert _request(json_schema=schema).cache_key("p") == _request(json_schema=reordered).cache_key(
        "p"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"model": HAIKU},
        {"purpose": Purpose.FACTCHECK},
        {"system": "Other instructions."},
        {"prompt": "Another posting."},
        {"max_tokens": 999},
        {"effort": "high"},
        {"json_schema": {"type": "object"}},
        {"prompt_version": "2"},
    ],
)
def test_anything_the_model_sees_changes_the_cache_key(change: dict[str, object]) -> None:
    assert _request(**change).cache_key("anthropic") != _request().cache_key("anthropic")
    assert _request().cache_key("anthropic") != _request().cache_key("other")


def test_routes_are_the_decided_models() -> None:
    assert (route(Purpose.JUDGE).model, route(Purpose.JUDGE).effort) == (HAIKU, "low")
    assert route(Purpose.DRAFT).model == SONNET
    assert route(Purpose.FACTCHECK).model == SONNET
    with pytest.raises(LookupError, match="tailor"):
        route(Purpose.TAILOR)


def test_cost_uses_each_token_kinds_rate() -> None:
    usage = Usage(
        input_tokens=2_000, cache_write_tokens=1_000, cache_read_tokens=4_000, output_tokens=1_500
    )
    # Sonnet 5.5: $2 in, $2.50 write, $0.10 read, $10 out per million
    expected = (
        2_000 * 2 + 1_000 * Decimal("2.5") + 4_000 * Decimal("0.1") + 1_500 * 10
    ) / 1_000_000
    assert cost(SONNET, usage, batch=False) == expected
    assert cost(SONNET, usage, batch=True) == expected / 2


def test_haiku_charges_more_over_100k_prompt_tokens() -> None:
    short = Usage(input_tokens=100_000, output_tokens=0)
    long = Usage(input_tokens=100_001, output_tokens=0)
    assert cost(HAIKU, short, batch=False) == Decimal("0.01")
    assert cost(HAIKU, long, batch=False) == Decimal(100_001) * Decimal("0.50") / 1_000_000


def test_an_unknown_model_is_an_error_not_a_guess() -> None:
    with pytest.raises(UnknownModelError):
        cost("claude-unknown", Usage(), batch=False)
    with pytest.raises(UnknownModelError):
        estimate(_request(model="claude-unknown"), batch=False)


def test_the_estimate_is_an_upper_bound() -> None:
    request = _request(system="x" * 12_000, prompt="y" * 6_000, max_tokens=2_000)
    # Even if every prompt character were its own cache write and all output were used:
    realistic = Usage(input_tokens=2_000, cache_write_tokens=4_000, output_tokens=2_000)
    assert estimate(request, batch=False) > cost(SONNET, realistic, batch=False)
    assert estimate(request, batch=True) == estimate(request, batch=False) / 2
    huge = _request(model=HAIKU, system="x" * 400_000, max_tokens=10)
    assert estimate(huge, batch=False) > Decimal(400_000 // 3) * Decimal("0.5") / 1_000_000


def test_every_routed_model_has_a_price() -> None:
    from app.llm import ROUTES

    assert all(r.model in PRICES for r in ROUTES.values())


def test_a_response_parses_its_json_and_says_if_it_is_ok() -> None:
    response = LLMResponse(Outcome.OK, '{"pick": "ml"}', SONNET, "end_turn", Usage(), Decimal(0))
    assert response.ok and response.json() == {"pick": "ml"}
    assert not LLMResponse(Outcome.REFUSED, "", SONNET, "refusal", Usage(), Decimal(0)).ok
    assert Usage(input_tokens=1, cache_write_tokens=2, cache_read_tokens=3).prompt_tokens == 6


def test_a_web_search_is_billed_on_top_of_the_tokens_and_bounds_the_estimate() -> None:
    from app.llm import LLMRequest, Purpose, Usage
    from app.llm.pricing import SEARCH_RESULT_TOKENS, WEB_SEARCH, cost, estimate

    plain = Usage(input_tokens=10_000, output_tokens=1_000)
    searched = Usage(input_tokens=10_000, output_tokens=1_000, web_searches=3)
    model = "claude-haiku-5-5"
    assert cost(model, searched, batch=False) - cost(model, plain, batch=False) == 3 * WEB_SEARCH
    tool = {"type": "web_search_20250305", "name": "web_search", "max_uses": 3}
    bare = LLMRequest(Purpose.RESEARCH, model, "s", "p", 1_000, "low")
    with_tool = LLMRequest(Purpose.RESEARCH, model, "s", "p", 1_000, "low", tools=(tool,))
    extra = estimate(with_tool, batch=False) - estimate(bare, batch=False)
    assert extra >= 3 * WEB_SEARCH  # the searches themselves, plus what they may read
    reads = Decimal(3 * SEARCH_RESULT_TOKENS) * Decimal("0.125") / Decimal(1_000_000)
    assert extra == 3 * WEB_SEARCH + reads  # + what they may read, at Haiku's write rate
    assert bare.cache_key("p") != with_tool.cache_key("p")  # a tool is part of the request
