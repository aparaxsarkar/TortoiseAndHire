"""The Anthropic adapter for the AI port (roadmap 2.5).

- `system` goes out as one text block marked for prompt caching, so the
  stable part of the prompt (instructions, resumes) is billed at the cache
  rate after the first call; `prompt` is the per-call user message.
- `effort` and, when a JSON schema is given, structured output ride in
  `output_config`; thinking stays at each model's default (adaptive).
- Live Claude Sonnet 5.5 calls opt into server-side refusal fallbacks
  (`fallbacks: "default"`): a declined request is re-run on the model
  Anthropic recommends for that refusal category, inside the same call.
  Claude Haiku 5.5 has no server-side fallback, and batch requests can't
  carry one - a decline there comes back as `Outcome.REFUSED`.
- Every SDK error becomes `ProviderError`; the SDK has already retried the
  retryable ones (429, 5xx, connection) by then.
- Credentials are only the key it's given. Passing it explicitly stops the
  SDK from reading `ANTHROPIC_API_KEY` / `ANTHROPIC_AUTH_TOKEN` or a saved
  `ant` profile, and the API address is pinned so `ANTHROPIC_BASE_URL` can't
  redirect calls: this machine also runs Claude Code under another account.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import anthropic
from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
from anthropic.types.messages import MessageBatchErroredResult, MessageBatchSucceededResult
from anthropic.types.messages.batch_create_params import Request

from app.llm.ports import MissingAPIKeyError, ProviderError
from app.llm.types import LLMRequest, Outcome, ProviderResult, Usage

API_URL = "https://api.anthropic.com"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
SERVER_FALLBACK_MODELS = frozenset({"claude-sonnet-5-5"})


def _usage(raw: Any) -> Usage:
    if raw is None:
        return Usage()
    return Usage(
        input_tokens=raw.input_tokens or 0,
        cache_write_tokens=raw.cache_creation_input_tokens or 0,
        cache_read_tokens=raw.cache_read_input_tokens or 0,
        output_tokens=raw.output_tokens or 0,
    )


def _result(message: Any) -> ProviderResult:
    text = "".join(block.text for block in message.content if block.type == "text")
    refused = message.stop_reason == "refusal"
    return ProviderResult(
        Outcome.REFUSED if refused else Outcome.OK,
        text="" if refused else text,
        model=message.model,
        stop_reason=message.stop_reason,
        usage=_usage(message.usage),
        request_id=getattr(message, "_request_id", None),
        error=str(getattr(message, "stop_details", None) or "refused") if refused else None,
    )


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        client: Any = None,
        timeout: float = 300.0,
        max_retries: int = 3,
    ) -> None:
        self.key_hint = f"…{api_key[-4:]}" if api_key and len(api_key) > 8 else None
        if client is None:
            if not api_key:
                raise MissingAPIKeyError("no Anthropic API key given")
            client = anthropic.Anthropic(
                api_key=api_key, base_url=API_URL, timeout=timeout, max_retries=max_retries
            )
        self._client = client

    @staticmethod
    def params(request: LLMRequest) -> dict[str, Any]:
        output_config: dict[str, Any] = {"effort": request.effort}
        if request.json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": dict(request.json_schema)}
        return {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "system": [
                {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
            ],
            "messages": [{"role": "user", "content": request.prompt}],
            "output_config": output_config,
        }

    def complete(self, request: LLMRequest) -> ProviderResult:
        params = self.params(request)
        try:
            if request.model in SERVER_FALLBACK_MODELS:
                message = self._client.beta.messages.create(
                    **params, betas=[FALLBACK_BETA], fallbacks="default"
                )
            else:
                message = self._client.messages.create(**params)
        except anthropic.AnthropicError as exc:
            raise ProviderError(f"{type(exc).__name__}: {exc}") from exc
        return _result(message)

    def submit_batch(self, items: Sequence[tuple[str, LLMRequest]]) -> str:
        requests = [
            Request(
                custom_id=custom_id,
                params=MessageCreateParamsNonStreaming(**self.params(request)),  # type: ignore[typeddict-item]
            )
            for custom_id, request in items
        ]
        try:
            batch = self._client.messages.batches.create(requests=requests)
        except anthropic.AnthropicError as exc:
            raise ProviderError(f"{type(exc).__name__}: {exc}") from exc
        return str(batch.id)

    def batch_results(self, batch_id: str) -> dict[str, ProviderResult] | None:
        try:
            batch = self._client.messages.batches.retrieve(batch_id)
            if batch.processing_status != "ended":
                return None
            results: dict[str, ProviderResult] = {}
            for item in self._client.messages.batches.results(batch_id):
                outcome = item.result
                if isinstance(outcome, MessageBatchSucceededResult):
                    results[item.custom_id] = _result(outcome.message)
                elif isinstance(outcome, MessageBatchErroredResult):
                    detail = f"errored: {outcome.error.error.type}"
                    results[item.custom_id] = ProviderResult(Outcome.ERROR, error=detail)
                else:  # canceled / expired
                    results[item.custom_id] = ProviderResult(Outcome.ERROR, error=outcome.type)
        except anthropic.AnthropicError as exc:
            raise ProviderError(f"{type(exc).__name__}: {exc}") from exc
        return results
