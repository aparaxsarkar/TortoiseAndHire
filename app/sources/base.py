"""The source-adapter contract (ADR-0004).

An adapter's whole job: turn a job board's feed into `CanonicalPosting`s. It
fetches, it parses, and that is all - no database, no business rules, no
knowledge of what happens next. `import-linter` enforces the boundary.

`fetch()` and `parse()` are deliberately split so the ingestion runner can
attribute a parse failure to a single posting (record it, skip it, continue)
rather than lose a whole batch.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator, Callable
from typing import ClassVar, Protocol, Self, runtime_checkable

from pydantic import BaseModel, Field

from app.schemas.canonical import CanonicalPosting, RawPosting
from app.sources.errors import (
    SourceAuthError,
    SourceError,
    SourcePayloadError,
    SourceRateLimited,
    SourceUnavailable,
)
from app.sources.http import HttpClient

__all__ = [
    "BaseSource",
    "HttpClient",
    "JobSource",
    "SourceAuthError",
    "SourceError",
    "SourcePayloadError",
    "SourceQuery",
    "SourceRateLimited",
    "SourceUnavailable",
]


class SourceQuery(BaseModel):
    """What to pull. `targets` is Greenhouse board tokens / Lever account slugs.

    Two optional hints from the caller - they save requests, they never decide
    what is kept:

    - `wanted_title`: an adapter that pays an extra request per posting
      (Workday's detail page) may skip it when this returns False for the title.
      The posting must still be yielded.
    - `since`: only postings newer than this are needed. An adapter that pages
      newest-first (Workday) may stop paging once it is past it; adapters that
      get a whole board in one response ignore it.
    - `is_known`: whether a posting was stored by an earlier run, asked with the
      key built from the adapter's `seen_key_fields` (joined by "|"). A paging
      adapter may stop once a whole page is already known.
    """

    targets: list[str]
    wanted_title: Callable[[str], bool] | None = Field(default=None, exclude=True)
    since: dt.datetime | None = None
    is_known: Callable[[str], bool] | None = Field(default=None, exclude=True)


@runtime_checkable
class JobSource(Protocol):
    slug: ClassVar[str]

    def fetch(self, query: SourceQuery) -> AsyncIterator[RawPosting]: ...

    def parse(self, raw: RawPosting) -> CanonicalPosting: ...

    async def aclose(self) -> None:
        """Release the underlying HTTP client. The caller that constructed the
        adapter owns its lifecycle (e.g. `IngestionService`)."""
        ...


class BaseSource:
    """Shared lifecycle for HTTP-backed adapters. Subclasses set `slug`,
    override `_make_http()` for per-source rate limits / base URL, and implement
    `fetch()` + `parse()`.
    """

    slug: ClassVar[str]
    # Raw-payload fields that identify a posting to `SourceQuery.is_known`;
    # empty = the adapter never asks (it gets whole boards in one response).
    seen_key_fields: ClassVar[tuple[str, ...]] = ()

    def __init__(self, http: HttpClient | None = None) -> None:
        self._http = http if http is not None else self._make_http()

    def _make_http(self) -> HttpClient:
        return HttpClient()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()
