"""A real call to Claude Haiku 5.5 - only with `-m live` and a key; costs a fraction of a cent."""

from __future__ import annotations

import os

import pytest

from app.core.config import get_settings
from app.llm import Outcome
from app.llm.anthropic_provider import AnthropicProvider
from scripts.llm_smoke import smoke_request

pytestmark = pytest.mark.live


def test_a_real_haiku_call() -> None:
    key = get_settings().anthropic_api_key
    if key is None and not os.environ.get("ANTHROPIC_API_KEY"):
        pytest.skip("no ANTHROPIC_API_KEY")
    provider = AnthropicProvider(key.get_secret_value() if key else None)
    result = provider.complete(smoke_request())
    assert result.outcome is Outcome.OK and result.text.strip()
    assert result.model.startswith("claude-haiku-5-5")
    assert result.usage.output_tokens > 0
