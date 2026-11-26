from __future__ import annotations

import datetime as dt
from typing import Any

import httpx
import pytest
import respx

from app.sources import JobSource
from app.sources.base import SourceQuery
from app.sources.errors import SourcePayloadError, SourceUnavailable
from app.sources.http import HttpClient
from app.sources.simplify import LISTINGS_URL, SimplifySource

NEW_GRAD = LISTINGS_URL.format(repo="New-Grad-Positions")


def _item(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "a1b2",
        "company_name": "Meta",
        "title": "Software Engineer, University Grad",
        "url": "https://www.metacareers.com/jobs/123",
        "locations": ["Menlo Park, CA", "Remote in USA"],
        "active": True,
        "is_visible": True,
        "date_posted": 1775023744,
        "sponsorship": "Offers Sponsorship",
        "category": "Software",
        "degrees": ["Bachelor's"],
        "source": "Simplify",
        "company_url": "https://simplify.jobs/c/Meta",
    }
    base.update(kw)
    return base


def _source() -> SimplifySource:
    return SimplifySource(HttpClient(retry_attempts=1, retry_backoff=0.0))


async def _fetch(src: SimplifySource, *targets: str) -> list[Any]:
    try:
        return [raw async for raw in src.fetch(SourceQuery(targets=list(targets)))]
    finally:
        await src.aclose()


def test_satisfies_the_jobsource_protocol() -> None:
    assert isinstance(SimplifySource(), JobSource)


@respx.mock
async def test_keeps_only_active_visible_postings_off_the_four_ats() -> None:
    respx.get(NEW_GRAD).mock(
        return_value=httpx.Response(
            200,
            json=[
                _item(id="keep"),
                _item(id="closed", active=False),
                _item(id="hidden", is_visible=False),
                _item(id="gh", url="https://boards.greenhouse.io/acme/jobs/1"),
                _item(id="embed", url="https://careers.acme.com/jobs?gh_jid=9"),
                _item(id="wd", url="https://acme.wd5.myworkdayjobs.com/External/job/1"),
                _item(id="nourl", url=""),
                "junk",
            ],
        )
    )
    raws = await _fetch(_source(), "New-Grad-Positions")
    assert [r.payload["id"] for r in raws] == ["keep"]
    assert raws[0].payload["_list"] == "New-Grad-Positions"
    assert raws[0].source_url == "https://www.metacareers.com/jobs/123"


@respx.mock
async def test_a_full_url_target_is_used_as_is() -> None:
    url = "https://example.com/listings.json"
    respx.get(url).mock(return_value=httpx.Response(200, json=[_item()]))
    assert len(await _fetch(_source(), url)) == 1


@respx.mock
async def test_a_non_list_payload_is_a_payload_error() -> None:
    respx.get(NEW_GRAD).mock(return_value=httpx.Response(200, json={"oops": 1}))
    with pytest.raises(SourcePayloadError):
        await _fetch(_source(), "New-Grad-Positions")


@respx.mock
async def test_http_failure_propagates_as_unavailable() -> None:
    respx.get(NEW_GRAD).mock(return_value=httpx.Response(503))
    with pytest.raises(SourceUnavailable):
        await _fetch(_source(), "New-Grad-Positions")


@respx.mock
async def test_parse_maps_a_listing() -> None:
    respx.get(NEW_GRAD).mock(return_value=httpx.Response(200, json=[_item()]))
    src = _source()
    [raw] = await _fetch(src, "New-Grad-Positions")
    posting = src.parse(raw)

    assert posting.source_slug == "simplify"
    assert posting.source_job_id == "a1b2"
    assert posting.company_name == "Meta"
    assert posting.title == "Software Engineer, University Grad"
    assert posting.location_raw == "Menlo Park, CA; Remote in USA"
    assert posting.remote is True
    assert posting.employment_type is None
    assert posting.description_text is None
    assert posting.posted_at == dt.datetime.fromtimestamp(1775023744, tz=dt.UTC)
    assert posting.source_metadata["sponsorship"] == "Offers Sponsorship"
    assert posting.source_metadata["simplify_list"] == "New-Grad-Positions"


@respx.mock
async def test_parse_marks_internships_and_handles_sparse_rows() -> None:
    respx.get(NEW_GRAD).mock(
        return_value=httpx.Response(
            200,
            json=[_item(terms=["Summer 2027"], locations=[], date_posted=None, title=None)],
        )
    )
    src = _source()
    [raw] = await _fetch(src, "New-Grad-Positions")
    posting = src.parse(raw)
    assert posting.employment_type == "Internship"
    assert posting.location_raw is None
    assert posting.remote is None
    assert posting.posted_at is None


def test_parse_without_id_raises() -> None:
    from app.schemas.canonical import RawPosting

    raw = RawPosting(
        source_slug="simplify",
        fetched_at=dt.datetime.now(tz=dt.UTC),
        source_url="https://x",
        payload={"title": "SWE", "url": "https://x"},
    )
    with pytest.raises(SourcePayloadError):
        SimplifySource().parse(raw)
