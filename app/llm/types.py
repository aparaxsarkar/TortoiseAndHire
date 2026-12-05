"""What goes into and comes out of a model call (roadmap 2.5).

A request is split the way the bill is: `system` is the part that is the same
for many calls (instructions, the resumes, the master resume) and is sent as a
cached prefix; `prompt` is the part that changes every call (the posting
excerpt, the questions). Keeping that split is what makes caching pay.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any


class Purpose(StrEnum):
    JUDGE = "judge"  # score the shortlisted resumes against a posting (2.5b)
    DRAFT = "draft"  # draft free-text answers (2.6)
    FACTCHECK = "factcheck"  # check a draft against its sources (2.6)
    TAILOR = "tailor"  # tailor a resume (4.2)
    REVIEW = "review"  # fresh-context review of a tailored resume (4.2)
    SMOKE = "smoke"  # a tiny call that proves the wiring works
    RESEARCH = "research"  # look a company up on the web, with citations (3.9)
    COVER = "cover"  # write a cover letter's paragraphs (3.9)


class Outcome(StrEnum):
    OK = "ok"
    REFUSED = "refused"  # stop_reason "refusal": the model declined
    ERROR = "error"  # the call failed, or a batch item errored / expired


Effort = str  # "low" | "medium" | "high" - validated by the provider


@dataclass(frozen=True)
class LLMRequest:
    purpose: Purpose
    model: str
    system: str  # the stable, cached prefix
    prompt: str  # the per-call part
    max_tokens: int
    effort: Effort = "medium"
    json_schema: Mapping[str, Any] | None = None  # structured output, when given
    # server tools (web search, 3.9). They can't be combined with `json_schema`: web search
    # always cites, and citations and structured output exclude each other.
    tools: tuple[Mapping[str, Any], ...] = ()
    # Bump when the instructions change: the cache must not serve an answer
    # written under the old ones.
    prompt_version: str = "1"

    def cache_key(self, provider: str) -> str:
        """Same request -> same key; any change to what the model sees -> a new key."""
        payload = {
            "provider": provider,
            "model": self.model,
            "purpose": self.purpose.value,
            "system": self.system,
            "prompt": self.prompt,
            "max_tokens": self.max_tokens,
            "effort": self.effort,
            "json_schema": self.json_schema,
            "tools": list(self.tools),
            "prompt_version": self.prompt_version,
        }
        blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(blob.encode()).hexdigest()


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0  # uncached input
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0  # includes thinking
    web_searches: int = 0  # billed apart: $10 per 1,000 (3.9)

    @property
    def prompt_tokens(self) -> int:
        return self.input_tokens + self.cache_write_tokens + self.cache_read_tokens


@dataclass(frozen=True)
class Citation:
    """A passage of a web page the model's sentence rests on (at most ~150 characters, the page's
    own words as the search returned them)."""

    url: str
    title: str
    cited_text: str


@dataclass(frozen=True)
class Segment:
    """One piece of a model's answer, with the citations that came with it."""

    text: str
    citations: tuple[Citation, ...] = ()


@dataclass(frozen=True)
class ProviderResult:
    """What a provider returns for one request."""

    outcome: Outcome
    text: str = ""
    model: str = ""  # the model that served it (a fallback may differ from the one asked for)
    stop_reason: str | None = None
    usage: Usage = field(default_factory=Usage)
    request_id: str | None = None
    error: str | None = None
    segments: tuple[Segment, ...] = ()  # only for requests with tools


@dataclass(frozen=True)
class LLMResponse:
    """What callers get back: the result, what it cost, and whether it came from the cache."""

    outcome: Outcome
    text: str
    model: str
    stop_reason: str | None
    usage: Usage
    cost_usd: Decimal
    cached: bool = False
    error: str | None = None
    segments: tuple[Segment, ...] = ()

    @property
    def ok(self) -> bool:
        return self.outcome is Outcome.OK

    def json(self) -> Any:
        """The text parsed as JSON - for structured-output requests."""
        return json.loads(self.text)
