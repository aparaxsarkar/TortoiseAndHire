"""Dates as a form takes them."""

from __future__ import annotations

import pytest

from app.applying.dates import date_parts, same_date


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("2027-05-24", (2027, 5, 24)),
        ("2027-05", (2027, 5, None)),
        ("05/24/2027", (2027, 5, 24)),
        ("05/2027", (2027, 5, None)),
        ("May 2027", (2027, 5, None)),
        ("Sept. 2027", None),
        ("2027", (2027, None, None)),
        ("soon", None),
    ],
)
def test_a_date_is_read_in_every_form_the_forms_use(
    text: str, parts: tuple[int, int | None, int | None] | None
) -> None:
    assert date_parts(text) == parts


def test_a_day_the_page_filled_in_is_not_a_difference() -> None:
    assert same_date("05/2027", "05/01/2027")
    assert same_date("May 2027", "05/01/2027")
    assert not same_date("05/2027", "06/01/2027")
    assert not same_date("05/24/2027", "05/01/2027")
    assert not same_date("05/2027", "05/01/2028")
