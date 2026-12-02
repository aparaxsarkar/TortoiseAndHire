"""Reading a Lever apply page's questions (roadmap 3.3a): a made-up page, real structure."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from app.drafting.questions import Kind, classify
from app.sources.errors import SourcePayloadError
from app.sources.http import HttpClient
from app.sources.lever import LeverSource, parse_form

PAGE = (Path(__file__).resolve().parents[2] / "fixtures" / "forms" / "lever_like.html").read_text()


def _by_key() -> dict[str, tuple[str, bool, tuple[str, ...], tuple[str, ...], Kind]]:
    return {
        q.key: (q.label, q.required, q.field_types, q.options, classify(q).kind)
        for q in parse_form(PAGE)
    }


def test_the_fixed_fields_are_read_with_plain_labels_and_what_they_are() -> None:
    q = _by_key()
    assert q["name"][:2] == ("Full name", True) and q["name"][4] is Kind.PROFILE
    assert q["email"][1] is True and q["phone"][1] is False
    assert q["location"][:2] == ("Current location", True)
    assert q["urls[LinkedIn]"][0] == "LinkedIn URL" and q["urls[GitHub]"][4] is Kind.PROFILE
    assert q["resume"][2] == ("input_file",) and q["resume"][4] is Kind.FILE
    assert q["comments"][4] is Kind.NOTE  # "Additional information": left empty


def test_plumbing_inputs_are_not_questions() -> None:
    keys = set(_by_key())
    assert not keys & {"resumeStorageId", "selectedLocation", "h-captcha-response", "origin"}


def test_self_identification_selects_keep_their_options_and_are_eligibility() -> None:
    q = _by_key()
    label, required, types, options, kind = q["eeo[veteran]"]
    assert (label, required, kind) == ("Veteran status", False, Kind.ELIGIBILITY)
    assert types == ("multi_value_single_select",)
    assert options == (
        "I am not a protected veteran",
        "I decline to self-identify for protected veteran status",
    )  # the "Select ..." placeholder is not an option
    assert q["eeo[gender]"][4] is Kind.ELIGIBILITY


def test_custom_questions_come_from_the_cards_json_in_form_order_with_a_key_per_field() -> None:
    q = _by_key()
    auth = q["cards[c1][field0]"]
    assert auth[:2] == ("Are you legally authorized to work in the United States?", True)
    assert auth[3] == ("Yes", "No") and auth[4] is Kind.ELIGIBILITY
    assert q["cards[c1][field1]"][4] is Kind.ELIGIBILITY  # sponsorship
    essay = q["cards[c2][field0]"]
    assert essay[2] == ("textarea",) and essay[1] is True and essay[4] is Kind.ESSAY
    how = q["cards[c2][field1]"]
    assert how[2] == ("multi_value_single_select",) and how[3] == ("LinkedIn", "Job board", "Other")
    assert q["cards[c2][field2]"][2] == ("multi_value_multi_select",)
    assert q["cards[c2][field3]"][4] is Kind.FOLLOW_UP  # "If so, what are the dates?"


def test_a_page_without_a_form_has_no_questions() -> None:
    assert parse_form("<html><body><h1>This job is closed</h1></body></html>") == []


@respx.mock
async def test_fetch_form_reads_the_apply_page() -> None:
    route = respx.get("https://jobs.lever.co/acme/abc-123/apply").mock(
        return_value=httpx.Response(200, text=PAGE)
    )
    src = LeverSource(HttpClient(retry_attempts=2, retry_backoff=0.0))
    try:
        questions = await src.fetch_form("acme", "abc-123")
    finally:
        await src.aclose()
    assert route.called and any(q.key == "cards[c2][field0]" for q in questions)


@respx.mock
async def test_a_page_with_no_form_is_a_payload_error() -> None:
    respx.get("https://jobs.lever.co/acme/gone/apply").mock(
        return_value=httpx.Response(200, text="<html><body>This job is closed</body></html>")
    )
    src = LeverSource(HttpClient(retry_attempts=2, retry_backoff=0.0))
    try:
        with pytest.raises(SourcePayloadError, match="no questions"):
            await src.fetch_form("acme", "gone")
    finally:
        await src.aclose()
