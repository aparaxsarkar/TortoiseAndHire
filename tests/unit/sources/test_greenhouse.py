from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest
import respx

from app.sources import JobSource
from app.sources.base import SourceQuery
from app.sources.errors import SourcePayloadError
from app.sources.greenhouse import GreenhouseSource
from app.sources.http import HttpClient

BOARD = "https://boards-api.greenhouse.io/v1/boards/acme"
JOBS = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"


def _source() -> GreenhouseSource:
    return GreenhouseSource(HttpClient(retry_attempts=2, retry_backoff=0.0))


async def _fetch_all(src: GreenhouseSource) -> list[Any]:
    return [raw async for raw in src.fetch(SourceQuery(targets=["acme"]))]


def test_satisfies_the_jobsource_protocol() -> None:
    assert isinstance(GreenhouseSource(), JobSource)


@respx.mock
async def test_fetch_yields_one_rawposting_per_job(load_fixture: Callable[[str], Any]) -> None:
    respx.get(BOARD).mock(
        return_value=httpx.Response(200, json=load_fixture("greenhouse/board.json"))
    )
    respx.get(JOBS).mock(
        return_value=httpx.Response(200, json=load_fixture("greenhouse/jobs.json"))
    )

    src = _source()
    try:
        raws = await _fetch_all(src)
    finally:
        await src.aclose()

    assert len(raws) == 3
    assert all(r.source_slug == "greenhouse" for r in raws)
    assert raws[0].payload["_company_name"] == "Acme Corp"


@respx.mock
async def test_parse_maps_a_full_job(load_fixture: Callable[[str], Any]) -> None:
    respx.get(BOARD).mock(
        return_value=httpx.Response(200, json=load_fixture("greenhouse/board.json"))
    )
    respx.get(JOBS).mock(
        return_value=httpx.Response(200, json=load_fixture("greenhouse/jobs.json"))
    )

    src = _source()
    try:
        raws = await _fetch_all(src)
    finally:
        await src.aclose()

    posting = src.parse(raws[0])
    assert posting.source_slug == "greenhouse"
    assert posting.source_job_id == "5001"
    assert posting.url == "https://boards.greenhouse.io/acme/jobs/5001"
    assert posting.company_name == "Acme Corp"
    assert posting.title == "Machine Learning Engineer"
    assert posting.location_raw == "Remote - US"
    assert posting.remote is True
    assert posting.department == "Machine Learning"
    assert posting.description_text is not None
    assert "0-2 yrs" in posting.description_text
    assert "<strong>" in (posting.description_html or "")
    assert posting.posted_at is not None
    assert posting.source_metadata["requisition_id"] == "REQ-42"
    assert posting.source_metadata["offices"] == ["New York"]


@respx.mock
async def test_parse_of_a_job_missing_its_id_raises(load_fixture: Callable[[str], Any]) -> None:
    respx.get(BOARD).mock(
        return_value=httpx.Response(200, json=load_fixture("greenhouse/board.json"))
    )
    respx.get(JOBS).mock(
        return_value=httpx.Response(200, json=load_fixture("greenhouse/jobs.json"))
    )

    src = _source()
    try:
        raws = await _fetch_all(src)
    finally:
        await src.aclose()

    with pytest.raises(SourcePayloadError):
        src.parse(raws[2])


@respx.mock
async def test_board_without_a_name_falls_back_to_the_token(
    load_fixture: Callable[[str], Any],
) -> None:
    respx.get(BOARD).mock(return_value=httpx.Response(200, json={}))
    respx.get(JOBS).mock(
        return_value=httpx.Response(200, json=load_fixture("greenhouse/jobs.json"))
    )

    src = _source()
    try:
        raws = await _fetch_all(src)
    finally:
        await src.aclose()

    assert src.parse(raws[0]).company_name == "acme"


# --- the application form (roadmap 2.6) ---------------------------------------------

FORM = "https://boards-api.greenhouse.io/v1/boards/acme/jobs/123"
FORM_PAYLOAD = {
    "id": 123,
    "questions": [
        {
            "label": "First Name",
            "required": True,
            "description": None,
            "fields": [{"name": "first_name", "type": "input_text", "values": []}],
        },
        {
            "label": "Cover Letter",
            "required": False,
            "description": None,
            "fields": [
                {"name": "cover_letter", "type": "input_file", "values": []},
                {"name": "cover_letter_text", "type": "textarea", "values": []},
            ],
        },
        {
            "label": "Why Acme?",
            "required": True,
            "description": "<p>A few sentences &amp; no more than 150 words.</p>",
            "fields": [{"name": "question_9", "type": "textarea", "values": []}],
        },
        {
            "label": "Are you legally authorized to work in the United States?",
            "required": True,
            "fields": [
                {
                    "name": "question_10",
                    "type": "multi_value_single_select",
                    "values": [{"label": "Yes", "value": 1}, {"label": "No", "value": 0}],
                }
            ],
        },
        {"label": "A question with no fields", "fields": []},
    ],
}


def test_a_form_is_parsed_question_by_question() -> None:
    from app.sources.greenhouse import parse_form

    questions = parse_form(FORM_PAYLOAD)
    assert [q.key for q in questions] == ["first_name", "cover_letter", "question_9", "question_10"]
    cover = questions[1]
    assert cover.field_types == ("input_file", "textarea") and not cover.required
    why = questions[2]
    assert why.required and why.description == "A few sentences & no more than 150 words."
    assert questions[3].options == ("Yes", "No")
    assert parse_form({}) == []


def test_the_demographic_section_is_part_of_the_form_whatever_it_asks() -> None:
    """One posting put "authorized to work in the US?" and "need sponsorship?" (required) in its
    demographic section; the page shows them with the question's numeric id as the input id."""
    from app.sources.greenhouse import parse_form

    payload = {
        "questions": [
            {
                "label": "Email",
                "required": True,
                "fields": [{"name": "email", "type": "input_text"}],
            }
        ],
        "demographic_questions": {
            "header": "Voluntary",
            "questions": [
                {
                    "id": 61945,
                    "label": "Are you legally authorized to work in the United States?",
                    "required": True,
                    "type": "multi_value_single_select",
                    "answer_options": [
                        {"id": 1, "label": "Yes"},
                        {"id": 2, "label": "No"},
                        {"id": 3, "label": "I don't wish to answer"},
                    ],
                },
                {"label": "no id: skipped"},
                "not a question",
            ],
        },
    }
    questions = parse_form(payload)
    assert [q.key for q in questions] == ["email", "61945"]  # after the ordinary questions
    asked = questions[1]
    assert asked.required and asked.field_types == ("multi_value_single_select",)
    assert asked.options == ("Yes", "No", "I don't wish to answer")
    assert parse_form({"demographic_questions": None}) == []
    assert parse_form({"demographic_questions": {"questions": None}}) == []


@respx.mock
async def test_fetch_form_asks_for_the_questions() -> None:
    route = respx.get(FORM).mock(return_value=httpx.Response(200, json=FORM_PAYLOAD))
    src = _source()
    try:
        questions = await src.fetch_form("acme", "123")
    finally:
        await src.aclose()
    assert route.calls.last.request.url.params["questions"] == "true"
    assert len(questions) == 4


@respx.mock
async def test_a_form_that_is_not_an_object_is_a_payload_error() -> None:
    respx.get(FORM).mock(return_value=httpx.Response(200, json=["not", "an", "object"]))
    src = _source()
    try:
        with pytest.raises(SourcePayloadError, match="not an object"):
            await src.fetch_form("acme", "123")
    finally:
        await src.aclose()
