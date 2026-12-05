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
from app.llm.types import Citation, LLMRequest, Outcome, ProviderResult, Segment, Usage

API_URL = "https://api.anthropic.com"
MAX_CONTINUATIONS = 3  # a long search turn may pause (`pause_turn`); at most this many resumes
FALLBACK_BETA = "server-side-fallback-2026-07-01"
SERVER_FALLBACK_MODELS = frozenset({"claude-sonnet-5-5"})


def _usage(raw: Any) -> Usage:
    if raw is None:
        return Usage()
    tools = getattr(raw, "server_tool_use", None)
    return Usage(
        input_tokens=raw.input_tokens or 0,
        cache_write_tokens=raw.cache_creation_input_tokens or 0,
        cache_read_tokens=raw.cache_read_input_tokens or 0,
        output_tokens=raw.output_tokens or 0,
        web_searches=getattr(tools, "web_search_requests", 0) or 0,
    )


def _plus(a: Usage, b: Usage) -> Usage:
    return Usage(
        a.input_tokens + b.input_tokens,
        a.cache_write_tokens + b.cache_write_tokens,
        a.cache_read_tokens + b.cache_read_tokens,
        a.output_tokens + b.output_tokens,
        a.web_searches + b.web_searches,
    )


def _segments(message: Any) -> tuple[Segment, ...]:
    """The answer's text blocks, each with the web citations that came with it."""
    out: list[Segment] = []
    for block in message.content:
        if block.type != "text":
            continue
        cites = tuple(
            Citation(str(c.url), str(getattr(c, "title", "") or ""), str(c.cited_text or ""))
            for c in (getattr(block, "citations", None) or [])
            if getattr(c, "type", "") == "web_search_result_location"
        )
        out.append(Segment(block.text, cites))
    return tuple(out)


def _result(
    message: Any, *, usage: Usage | None = None, segments: tuple[Segment, ...] | None = None
) -> ProviderResult:
    """`usage` and `segments` are given for a search turn (and cover every part of it, if it
    paused and was resumed); a plain call has neither."""
    text = "".join(block.text for block in message.content if block.type == "text")
    if segments:
        text = "".join(s.text for s in segments)
    refused = message.stop_reason == "refusal"
    return ProviderResult(
        Outcome.REFUSED if refused else Outcome.OK,
        text="" if refused else text,
        model=message.model,
        stop_reason=message.stop_reason,
        usage=usage if usage is not None else _usage(message.usage),
        request_id=getattr(message, "_request_id", None),
        error=str(getattr(message, "stop_details", None) or "refused") if refused else None,
        segments=segments or (),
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
        params: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "system": [
                {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
            ],
            "messages": [{"role": "user", "content": request.prompt}],
            "output_config": output_config,
        }
        if request.tools:
            params["tools"] = [dict(tool) for tool in request.tools]
        return params

    def _create(self, params: dict[str, Any], model: str) -> Any:
        if model in SERVER_FALLBACK_MODELS:
            return self._client.beta.messages.create(
                **params, betas=[FALLBACK_BETA], fallbacks="default"
            )
        return self._client.messages.create(**params)

    def complete(self, request: LLMRequest) -> ProviderResult:
        params = self.params(request)
        try:
            message = self._create(params, request.model)
            if not request.tools:
                return _result(message)
            # a search turn can pause: send everything so far back, unchanged, and go on
            usage, segments = _usage(message.usage), list(_segments(message))
            messages = list(params["messages"])
            for _ in range(MAX_CONTINUATIONS):
                if message.stop_reason != "pause_turn":
                    break
                messages = [*messages, {"role": "assistant", "content": message.content}]
                message = self._create({**params, "messages": messages}, request.model)
                usage = _plus(usage, _usage(message.usage))
                segments += _segments(message)
        except anthropic.AnthropicError as exc:
            raise ProviderError(f"{type(exc).__name__}: {exc}") from exc
        return _result(message, usage=usage, segments=tuple(segments))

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
