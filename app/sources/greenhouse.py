"""Greenhouse job-board adapter.

Public, no auth: `boards-api.greenhouse.io/v1/boards/{token}` for the company
name, `.../jobs?content=true` for the postings (HTML-entity-encoded `content`).
`token` is the board slug in `SourceQuery.targets`.

`fetch_form(token, job_id)` reads one posting's application questions
(`.../jobs/{id}?questions=true`, roadmap 2.6) - Greenhouse is the one ATS that
publishes them before the form is opened.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from html import unescape
from typing import Any, ClassVar

from app.core.rate_limit import TokenBucket
from app.schemas.canonical import CanonicalPosting, RawPosting
from app.schemas.forms import FormQuestion
from app.sources._html import html_to_text
from app.sources.base import BaseSource, SourceQuery
from app.sources.errors import SourcePayloadError
from app.sources.http import HttpClient

_BASE = "https://boards-api.greenhouse.io/v1/boards"


def _is_remote(location: str | None) -> bool | None:
    if location and "remote" in location.lower():
        return True
    return None


def _parse_dt(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


FORM_READER_VERSION = "2026-12-05.a"  # bump when the reader learns to see more of a form


def _survey_questions(payload: dict[str, Any]) -> list[FormQuestion]:
    """The form's **demographic questions** section: despite its name an employer can put any
    question there - one posting asked "legally authorized to work in the United States?" and
    "will you require sponsorship?" (required) in it - and the page shows them, so the form is
    not read until they are. Their id on the page is the question's numeric id."""
    section = payload.get("demographic_questions")
    out: list[FormQuestion] = []
    for question in (section.get("questions") if isinstance(section, dict) else None) or []:
        if not isinstance(question, dict) or question.get("id") is None:
            continue
        options = tuple(
            str(o["label"])
            for o in question.get("answer_options") or []
            if isinstance(o, dict) and o.get("label") is not None
        )
        out.append(
            FormQuestion(
                key=str(question["id"]),
                label=(question.get("label") or "").strip(),
                required=bool(question.get("required")),
                field_types=(str(question.get("type") or ""),),
                description=None,
                options=options,
            )
        )
    return out


def parse_form(payload: dict[str, Any]) -> list[FormQuestion]:
    """The questions of a `?questions=true` job payload, in form order: the `questions`, then
    the demographic section's.

    Each question has one or more fields (a cover letter: a file or pasted text);
    the first field's name is the question's key.
    """
    out: list[FormQuestion] = []
    for question in payload.get("questions") or []:
        fields = [f for f in question.get("fields") or [] if f.get("name")]
        if not fields:
            continue
        options = tuple(
            str(v.get("label"))
            for f in fields
            for v in f.get("values") or []
            if isinstance(v, dict) and v.get("label") is not None
        )
        out.append(
            FormQuestion(
                key=str(fields[0]["name"]),
                label=(question.get("label") or "").strip(),
                required=bool(question.get("required")),
                field_types=tuple(str(f.get("type") or "") for f in fields),
                description=html_to_text(unescape(question.get("description") or "")) or None,
                options=options,
            )
        )
    return [*out, *_survey_questions(payload)]


class GreenhouseSource(BaseSource):
    slug: ClassVar[str] = "greenhouse"

    def _make_http(self) -> HttpClient:
        return HttpClient(rate_limit=TokenBucket(rate=5.0, capacity=10.0))

    async def fetch(self, query: SourceQuery) -> AsyncIterator[RawPosting]:
        for token in query.targets:
            board = await self._http.get_json(f"{_BASE}/{token}")
            company_name = board.get("name") or token
            jobs = await self._http.get_json(f"{_BASE}/{token}/jobs", params={"content": "true"})
            for job in jobs.get("jobs", []):
                yield RawPosting(
                    source_slug=self.slug,
                    fetched_at=dt.datetime.now(tz=dt.UTC),
                    source_url=job.get("absolute_url") or "",
                    payload={**job, "_board_token": token, "_company_name": company_name},
                )

    async def fetch_form(self, token: str, job_id: str) -> list[FormQuestion]:
        payload = await self._http.get_json(
            f"{_BASE}/{token}/jobs/{job_id}", params={"questions": "true"}
        )
        if not isinstance(payload, dict):
            raise SourcePayloadError(f"greenhouse form {token}/{job_id}: not an object")
        return parse_form(payload)

    def parse(self, raw: RawPosting) -> CanonicalPosting:
        p = raw.payload
        job_id = p.get("id")
        url = p.get("absolute_url")
        if job_id is None or not url:
            raise SourcePayloadError(f"greenhouse job missing id/url: {p.get('title')!r}")

        location = (p.get("location") or {}).get("name")
        departments = p.get("departments") or []
        content = p.get("content")

        return CanonicalPosting(
            source_slug=self.slug,
            source_job_id=str(job_id),
            url=url,
            company_name=p.get("_company_name") or p.get("_board_token") or "",
            title=p.get("title") or "",
            location_raw=location,
            remote=_is_remote(location),
            department=departments[0]["name"] if departments else None,
            description_html=unescape(content) if content else None,
            description_text=html_to_text(content),
            posted_at=_parse_dt(p.get("updated_at")),
            source_metadata={
                "greenhouse_internal_job_id": p.get("internal_job_id"),
                "requisition_id": p.get("requisition_id"),
                "offices": [o.get("name") for o in (p.get("offices") or [])],
            },
        )
