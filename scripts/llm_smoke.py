"""Prove the AI port works end to end, and show what's been spent (roadmap 2.5).

    python -m scripts.llm_smoke            # one tiny Claude Haiku 5.5 call: cache + cap + ledger
    python -m scripts.llm_smoke --spend    # today's and this month's spend vs the caps; no call

The smoke call sends a made-up sentence - nothing from the profile - and
costs a fraction of a cent. It needs TORTOISEANDHIRE_ANTHROPIC_API_KEY in
`.env` - the key of the Console account that holds the API credits - and prints
its last four characters so you can check which one it is. Run it twice: the
second answer comes from the cache and costs nothing.
"""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal

from app.core.config import get_settings
from app.llm import (
    LLMRequest,
    LLMResponse,
    MissingAPIKeyError,
    ProviderError,
    Purpose,
    SpendCapReached,
    route,
)
from app.services.llm import build_llm_client, spend

SMOKE_SYSTEM = "You are a terse assistant. Reply with one short sentence."
SMOKE_PROMPT = "In one sentence: what does a software engineer intern usually work on?"


def smoke_request() -> LLMRequest:
    chosen = route(Purpose.SMOKE)
    return LLMRequest(Purpose.SMOKE, chosen.model, SMOKE_SYSTEM, SMOKE_PROMPT, 300, chosen.effort)


def format_spend(today: Decimal, month: Decimal, *, daily_cap: float, monthly_cap: float) -> str:
    return (
        f"AI spend: today ${today:.4f} of ${daily_cap:.2f}"
        f" · this month ${month:.4f} of ${monthly_cap:.2f}"
    )


def format_call(response: LLMResponse) -> str:
    u = response.usage
    source = "cache (free)" if response.cached else f"${response.cost_usd:.6f}"
    return (
        f"{response.outcome.value} from {response.model} - {source}; tokens: "
        f"input {u.input_tokens}, cache write {u.cache_write_tokens}, "
        f"cache read {u.cache_read_tokens}, "
        f"output {u.output_tokens}\n> {response.text.strip()}"
    )


def main() -> None:  # pragma: no cover - needs the network and the personal database
    parser = argparse.ArgumentParser(description="AI port smoke test and spend report.")
    parser.add_argument("--spend", action="store_true", help="only report spend; make no call")
    args = parser.parse_args()
    settings = get_settings()  # reads .env now, in this process
    if not args.spend:
        try:
            client = build_llm_client(settings)
            hint = getattr(client.provider, "key_hint", None)
            print(f"key {hint} from TORTOISEANDHIRE_ANTHROPIC_API_KEY in .env")
            print(format_call(client.complete(smoke_request())))
        except (MissingAPIKeyError, ProviderError, SpendCapReached) as exc:
            print(f"smoke call failed: {exc}", file=sys.stderr)
            raise SystemExit(1) from exc
    today, month = spend(settings)
    print(
        format_spend(
            today,
            month,
            daily_cap=settings.llm_daily_cap_usd,
            monthly_cap=settings.llm_monthly_cap_usd,
        )
    )


if __name__ == "__main__":
    main()
