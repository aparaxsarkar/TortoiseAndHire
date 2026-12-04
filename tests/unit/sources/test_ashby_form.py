"""Ashby's application form, as its hosted page's own query returns it (roadmap 3.5)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.sources.ashby import AshbySource, parse_form
from app.sources.errors import SourcePayloadError


def _entry(path: str, kind: str, title: str, *, required: bool = True, **field: Any) -> dict:
    return {
        "id": f"form_{path}",
        "field": {"path": path, "title": title, "type": kind, "isDeactivated": False, **field},
        "isRequired": required,
        "descriptionHtml": None,
        "isHidden": None,
    }


def _payload(*entries: dict) -> dict:
    return {
        "data": {"jobPosting": {"applicationForm": {"sections": [{"fieldEntries": [*entries]}]}}}
    }


def test_a_form_becomes_questions_keyed_by_the_inputs_own_id() -> None:
    qs = parse_form(
        _payload(
            _entry("_systemfield_name", "String", "Legal  Name"),
            _entry("_systemfield_resume", "File", "Resume"),
            _entry("u-1", "LongText", "Why us?", required=False),
            _entry("u-2", "Boolean", "Authorized to work?"),
            _entry(
                "u-3",
                "ValueSelect",
                "Year",
                selectableValues=[{"label": "2026 ", "value": "2026"}, {"label": "2027"}],
            ),
            _entry("u-4", "MultiValueSelect", "Ack", selectableValues=[{"label": "I agree"}]),
            _entry("u-5", "Location", "Where are you?"),
        )
    )
    by_key = {q.key: q for q in qs}
    assert by_key["_systemfield_name"].label == "Legal Name"  # whitespace folded
    assert by_key["_systemfield_resume"].field_types == ("input_file",)
    assert by_key["u-1"].field_types == ("textarea",) and not by_key["u-1"].required
    assert by_key["u-2"].options == ("Yes", "No")  # a yes / no question carries both answers
    assert by_key["u-3"].options == ("2026", "2027")  # option text is trimmed
    assert by_key["u-4"].field_types == ("multi_value_multi_select",)
    assert by_key["u-5"].field_types == ("input_text", "location")  # a place has its own box


def test_hidden_and_switched_off_fields_are_left_out() -> None:
    hidden = _entry("h", "String", "Hidden")
    hidden["isHidden"] = True
    off = _entry("d", "String", "Off", isDeactivated=True)
    assert [q.key for q in parse_form(_payload(hidden, off, _entry("k", "String", "Kept")))] == [
        "k"
    ]


def test_a_posting_with_no_form_is_a_failure_not_an_empty_form() -> None:
    source = AshbySource()

    async def nothing(*a: Any, **k: Any) -> Any:
        return {"data": {"jobPosting": None}}

    source._http.post_json = nothing  # type: ignore[method-assign]
    with pytest.raises(SourcePayloadError):
        asyncio.run(source.fetch_form("acme", "j1"))
