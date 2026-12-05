"""What a call costs, in USD (roadmap 2.5).

Prices are the provider's own list prices, per million tokens, read on
`PRICES_AS_OF` from `PRICES_SOURCE` (see docs/reference/llm-provider-roi-2026-11.md).
Prices change: update this table and the date together. An unknown model is
an error, never a guess - a call that can't be priced can't be held to the cap.

The Batch API halves every rate; it stacks with the cache multipliers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from app.llm.types import LLMRequest, Usage

PRICES_AS_OF = "2026-11-27"
PRICES_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"

MILLION = Decimal(1_000_000)
WEB_SEARCH = Decimal("0.01")  # $10 per 1,000 searches, on top of the tokens (not batch-discounted)
# What one search can add to the input: its results are read as input tokens. An upper bound,
# for the cap check; the real number is billed from the usage.
SEARCH_RESULT_TOKENS = 25_000
BATCH_DISCOUNT = Decimal("0.5")


@dataclass(frozen=True)
class Price:
    """USD per million tokens."""

    input: Decimal
    cache_write: Decimal  # 5-minute cache write
    cache_read: Decimal
    output: Decimal


@dataclass(frozen=True)
class ModelPrice:
    standard: Price
    # Claude Haiku 5.5 charges more for prompts over 100,000 tokens.
    long_prompt: Price | None = None
    long_prompt_over: int = 0


def _p(input_: str, write: str, read: str, output: str) -> Price:
    return Price(Decimal(input_), Decimal(write), Decimal(read), Decimal(output))


PRICES: dict[str, ModelPrice] = {
    "claude-haiku-5-5": ModelPrice(
        _p("0.10", "0.125", "0.01", "0.50"),
        long_prompt=_p("0.50", "0.625", "0.05", "2.50"),
        long_prompt_over=100_000,
    ),
    "claude-sonnet-5-5": ModelPrice(_p("2", "2.50", "0.10", "10")),
    # Sonnet 5.5's server-side fallback target - billed at its own rates.
    "claude-sonnet-5": ModelPrice(_p("2", "2.50", "0.20", "10")),
    "claude-opus-5-5": ModelPrice(_p("4", "5", "0.20", "20")),
}


class UnknownModelError(KeyError):
    """No price for this model - add it to `PRICES` before using it."""


def price_of(model: str) -> ModelPrice:
    try:
        return PRICES[model]
    except KeyError as exc:
        raise UnknownModelError(model) from exc


def cost(model: str, usage: Usage, *, batch: bool) -> Decimal:
    entry = price_of(model)
    price = entry.standard
    if entry.long_prompt is not None and usage.prompt_tokens > entry.long_prompt_over:
        price = entry.long_prompt
    total = (
        usage.input_tokens * price.input
        + usage.cache_write_tokens * price.cache_write
        + usage.cache_read_tokens * price.cache_read
        + usage.output_tokens * price.output
    ) / MILLION
    total = total * BATCH_DISCOUNT if batch else total
    return total + usage.web_searches * WEB_SEARCH


# Fewer characters per token than any real text gets, so the estimate is an upper bound.
_CHARS_PER_TOKEN = 3


def estimate(request: LLMRequest, *, batch: bool) -> Decimal:
    """An upper bound on what the request can cost, for the cap check before sending it.

    Every input token at the cache-*write* rate (dearer than plain input), and
    the whole `max_tokens` as output.
    """
    entry = price_of(request.model)
    prompt_tokens = math.ceil((len(request.system) + len(request.prompt)) / _CHARS_PER_TOKEN) + 50
    price = entry.standard
    if entry.long_prompt is not None and prompt_tokens > entry.long_prompt_over:
        price = entry.long_prompt
    searches = sum(int(t.get("max_uses") or 0) for t in request.tools)
    prompt_tokens += searches * SEARCH_RESULT_TOKENS  # what the searches may read
    total = (prompt_tokens * price.cache_write + request.max_tokens * price.output) / MILLION
    total = total * BATCH_DISCOUNT if batch else total
    return total + searches * WEB_SEARCH
