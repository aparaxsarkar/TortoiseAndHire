"""The Anthropic adapter against a stub SDK client: what it sends, how it reads results."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import anthropic
import pytest
from anthropic.types import ErrorResponse
from anthropic.types.messages import (
    MessageBatchErroredResult,
    MessageBatchExpiredResult,
    MessageBatchSucceededResult,
)

from app.llm import LLMRequest, MissingAPIKeyError, Outcome, ProviderError, Purpose, Usage
from app.llm.anthropic_provider import API_URL, FALLBACK_BETA, AnthropicProvider
from app.llm.routes import HAIKU, SONNET


def _message(
    *, text: str = "answer", stop: str = "end_turn", model: str = SONNET, usage: Any = None
) -> SimpleNamespace:
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=text),
        ],
        stop_reason=stop,
        model=model,
        usage=usage
        or SimpleNamespace(
            input_tokens=120,
            cache_creation_input_tokens=None,
            cache_read_input_tokens=3_000,
            output_tokens=400,
        ),
        _request_id="req_123",
        stop_details=None,
    )


class _Endpoint:
    def __init__(self, reply: Any = None, error: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.reply, self.error = reply, error

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.reply


class _Batches:
    def __init__(self, status: str = "ended", results: list[Any] | None = None) -> None:
        self.created: list[Any] = []
        self.status, self._results = status, results or []

    def create(self, *, requests: list[Any]) -> Any:
        self.created = requests
        return SimpleNamespace(id="msgbatch_1")

    def retrieve(self, batch_id: str) -> Any:
        return SimpleNamespace(processing_status=self.status)

    def results(self, batch_id: str) -> list[Any]:
        return self._results


def _stub(
    reply: Any = None, *, error: Exception | None = None, batches: _Batches | None = None
) -> Any:
    plain, beta = _Endpoint(reply, error), _Endpoint(reply, error)
    messages = SimpleNamespace(create=plain.create, batches=batches or _Batches())
    return SimpleNamespace(
        messages=messages,
        beta=SimpleNamespace(messages=SimpleNamespace(create=beta.create)),
        plain=plain,
        beta_endpoint=beta,
    )


def _request(model: str = SONNET, schema: dict[str, Any] | None = None) -> LLMRequest:
    return LLMRequest(
        Purpose.DRAFT, model, "Stable instructions.", "The posting.", 2_000, "medium", schema
    )


def test_the_stable_part_is_sent_as_a_cached_system_block() -> None:
    params = AnthropicProvider.params(_request())
    assert params["system"] == [
        {"type": "text", "text": "Stable instructions.", "cache_control": {"type": "ephemeral"}}
    ]
    assert params["messages"] == [{"role": "user", "content": "The posting."}]
    assert params["output_config"] == {"effort": "medium"}
    assert (params["model"], params["max_tokens"]) == (SONNET, 2_000)
    assert "thinking" not in params and "temperature" not in params


def test_a_json_schema_becomes_structured_output() -> None:
    schema = {"type": "object", "properties": {"pick": {"type": "string"}}}
    params = AnthropicProvider.params(_request(schema=schema))
    assert params["output_config"]["format"] == {"type": "json_schema", "schema": schema}


def test_sonnet_opts_into_server_side_fallbacks_and_haiku_does_not() -> None:
    client = _stub(_message())
    provider = AnthropicProvider(client=client)
    provider.complete(_request(SONNET))
    [beta_call] = client.beta_endpoint.calls
    assert beta_call["betas"] == [FALLBACK_BETA] and beta_call["fallbacks"] == "default"
    provider.complete(_request(HAIKU))
    [plain_call] = client.plain.calls
    assert "fallbacks" not in plain_call and "betas" not in plain_call


def test_a_result_keeps_only_text_blocks_and_reads_usage() -> None:
    result = AnthropicProvider(client=_stub(_message(text="Hello"))).complete(_request(HAIKU))
    assert (result.outcome, result.text, result.model, result.stop_reason) == (
        Outcome.OK, "Hello", SONNET, "end_turn",
    )  # fmt: skip
    assert result.usage == Usage(input_tokens=120, cache_read_tokens=3_000, output_tokens=400)
    assert result.request_id == "req_123"


def test_a_refusal_is_an_outcome_not_an_answer() -> None:
    message = _message(text="partial", stop="refusal")
    message.stop_details = SimpleNamespace(category="general_harms")
    result = AnthropicProvider(client=_stub(message)).complete(_request(HAIKU))
    assert result.outcome is Outcome.REFUSED and result.text == ""
    assert "general_harms" in (result.error or "")


def test_missing_usage_reads_as_zero() -> None:
    message = _message()
    message.usage = None
    result = AnthropicProvider(client=_stub(message)).complete(_request(HAIKU))
    assert result.usage == Usage()


def test_sdk_errors_become_provider_errors() -> None:
    provider = AnthropicProvider(client=_stub(error=anthropic.AnthropicError("overloaded")))
    with pytest.raises(ProviderError, match="AnthropicError: overloaded"):
        provider.complete(_request(HAIKU))
    with pytest.raises(ProviderError):
        provider.complete(_request(SONNET))


def test_a_batch_carries_no_fallbacks() -> None:
    batches = _Batches()
    provider = AnthropicProvider(client=_stub(batches=batches))
    assert (
        provider.submit_batch([("judge-1", _request(SONNET)), ("judge-2", _request(HAIKU))])
        == "msgbatch_1"
    )
    assert [r["custom_id"] for r in batches.created] == ["judge-1", "judge-2"]
    assert all("fallbacks" not in r["params"] for r in batches.created)
    assert batches.created[0]["params"]["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_batch_results_wait_until_the_batch_has_ended() -> None:
    provider = AnthropicProvider(client=_stub(batches=_Batches(status="in_progress")))
    assert provider.batch_results("msgbatch_1") is None


def test_batch_results_map_each_outcome() -> None:
    error = ErrorResponse.model_construct(
        type="error", error=SimpleNamespace(type="invalid_request_error")
    )
    results = [
        SimpleNamespace(
            custom_id="ok",
            result=MessageBatchSucceededResult.model_construct(
                type="succeeded", message=_message()
            ),
        ),
        SimpleNamespace(
            custom_id="bad",
            result=MessageBatchErroredResult.model_construct(type="errored", error=error),
        ),
        SimpleNamespace(
            custom_id="late", result=MessageBatchExpiredResult.model_construct(type="expired")
        ),
    ]
    provider = AnthropicProvider(client=_stub(batches=_Batches(results=results)))
    out = provider.batch_results("msgbatch_1")
    assert out is not None
    assert out["ok"].outcome is Outcome.OK and out["ok"].text == "answer"
    assert (out["bad"].outcome, out["bad"].error) == (
        Outcome.ERROR,
        "errored: invalid_request_error",
    )
    assert (out["late"].outcome, out["late"].error) == (Outcome.ERROR, "expired")


def test_batch_sdk_errors_become_provider_errors() -> None:
    class Broken(_Batches):
        def create(self, *, requests: list[Any]) -> Any:
            raise anthropic.AnthropicError("down")

        def retrieve(self, batch_id: str) -> Any:
            raise anthropic.AnthropicError("down")

    provider = AnthropicProvider(client=_stub(batches=Broken()))
    with pytest.raises(ProviderError):
        provider.submit_batch([("a", _request())])
    with pytest.raises(ProviderError):
        provider.batch_results("msgbatch_1")


def test_it_uses_only_the_key_it_is_given(monkeypatch: pytest.MonkeyPatch) -> None:
    # Credentials and an API address from the environment (another account,
    # another tool) must not leak into the pipeline's calls.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-the-other-account")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "the-other-token")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://somewhere-else.example")
    provider = AnthropicProvider(api_key="sk-ant-api03-pipeline-key-abcd")
    client = provider._client
    assert isinstance(client, anthropic.Anthropic)
    assert client.api_key == "sk-ant-api03-pipeline-key-abcd"
    assert client.auth_token is None
    assert str(client.base_url).rstrip("/") == API_URL
    assert provider.key_hint == "…abcd"


def test_without_a_key_it_refuses_to_build_a_client() -> None:
    for key in (None, ""):
        with pytest.raises(MissingAPIKeyError):
            AnthropicProvider(api_key=key)
    assert AnthropicProvider(client=_stub()).key_hint is None


# --- web search (roadmap 3.9) -----------------------------------------------------------------

SEARCH = {"type": "web_search_20250305", "name": "web_search", "max_uses": 3}


def _searching(*, stop: str = "end_turn", searches: int = 2, cited: bool = True) -> SimpleNamespace:
    """A reply that used the web: a server tool call, its results, and cited text blocks."""
    cite = SimpleNamespace(
        type="web_search_result_location",
        url="https://acme.example/about",
        title="About Acme",
        cited_text="Acme builds warehouse robots.",
    )
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="server_tool_use", name="web_search"),
            SimpleNamespace(type="web_search_tool_result", content=[]),
            SimpleNamespace(type="text", text="Acme builds warehouse robots. ", citations=[cite]),
            SimpleNamespace(type="text", text="It is small.", citations=None),
        ]
        if cited
        else [SimpleNamespace(type="text", text="Searching...", citations=None)],
        stop_reason=stop,
        model=HAIKU,
        usage=SimpleNamespace(
            input_tokens=900,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=0,
            output_tokens=300,
            server_tool_use=SimpleNamespace(web_search_requests=searches),
        ),
        _request_id="req_s",
        stop_details=None,
    )


def _research(**kw: Any) -> LLMRequest:
    return LLMRequest(Purpose.RESEARCH, HAIKU, "Look it up.", "Acme", 4_000, "low", **kw)


def test_a_search_tool_is_sent_as_given_and_never_with_structured_output() -> None:
    params = AnthropicProvider.params(_research(tools=(SEARCH,)))
    assert params["tools"] == [SEARCH]
    assert "format" not in params["output_config"]
    assert "tools" not in AnthropicProvider.params(_request())


def test_citations_and_the_search_count_come_back_with_the_text() -> None:
    client = _stub(_searching())
    result = AnthropicProvider(client=client).complete(_research(tools=(SEARCH,)))
    assert result.outcome is Outcome.OK and result.usage.web_searches == 2
    first, second = result.segments
    assert first.citations[0].url == "https://acme.example/about"
    assert first.citations[0].cited_text == "Acme builds warehouse robots."
    assert second.citations == ()  # a sentence the search did not support has none
    assert result.text == "Acme builds warehouse robots. It is small."


def test_a_paused_search_turn_is_resumed_and_everything_is_counted() -> None:
    first = _searching(stop="pause_turn", searches=1, cited=False)
    second = _searching(searches=2)
    replies = iter([first, second])
    plain = _Endpoint()
    plain.create = lambda **kw: (plain.calls.append(kw), next(replies))[1]  # type: ignore[method-assign]
    client = SimpleNamespace(
        messages=SimpleNamespace(create=plain.create, batches=_Batches()),
        beta=SimpleNamespace(messages=SimpleNamespace(create=plain.create)),
    )
    result = AnthropicProvider(client=client).complete(_research(tools=(SEARCH,)))
    assert len(plain.calls) == 2
    resumed = plain.calls[1]["messages"]
    assert resumed[-1] == {"role": "assistant", "content": first.content}  # sent back unchanged
    assert result.usage.web_searches == 3 and result.usage.output_tokens == 600
    assert result.stop_reason == "end_turn"
    assert any(s.citations for s in result.segments)


def test_a_plain_call_has_no_segments() -> None:
    result = AnthropicProvider(client=_stub(_message())).complete(_request())
    assert result.segments == () and result.usage.web_searches == 0
