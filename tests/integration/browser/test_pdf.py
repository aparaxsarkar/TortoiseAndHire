"""The cover letter printed to a PDF by the real Chrome for Testing (roadmap 3.9b): the longest
letter the pipeline allows still fits one page. A made-up letter."""

from __future__ import annotations

from pathlib import Path

import pytest
from pypdf import PdfReader

from app.browser.chrome import chrome_for_testing
from app.browser.pdf import print_pdf
from app.cover.letter import PARAGRAPH_WORDS, Header, Letter, render_html

pytestmark = pytest.mark.browser

WORDS = [
    *("Ada", "built", "a", "small", "service", "that"),
    *("keeps", "working", "when", "something", "upstream", "breaks"),
]


def _paragraph(n: int) -> str:
    return " ".join((WORDS * n)[:n]) + "."


def test_the_longest_letter_prints_on_one_us_letter_page(tmp_path: Path) -> None:
    if chrome_for_testing() is None:
        pytest.skip("Chrome for Testing is not installed")
    header = Header(
        "Ada Fixture",
        ("ada@mail.test", "+1 (555) 010-7777", "Springfield, NJ", "linkedin.com/in/ada-fixture",
         "github.com/ada-fixture"),
        "December 5, 2026",
        "Acme Robotics Incorporated",
        "Software Engineering Intern, Information Systems",
    )  # fmt: skip
    letter = Letter(
        "Dear Acme Robotics Incorporated Hiring Team,",
        (
            _paragraph(PARAGRAPH_WORDS[0][1]),
            _paragraph(PARAGRAPH_WORDS[1][1]),
            _paragraph(PARAGRAPH_WORDS[2][1]),
        ),
    )
    dest = tmp_path / "out" / "letter.pdf"
    print_pdf(render_html(header, letter), dest)
    reader = PdfReader(dest)
    assert len(reader.pages) == 1
    assert (float(reader.pages[0].mediabox.width), float(reader.pages[0].mediabox.height)) == (
        612.0,
        792.0,
    )
    text = reader.pages[0].extract_text()
    assert "Ada Fixture" in text and "Sincerely," in text and "Dear Acme Robotics" in text
