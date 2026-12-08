"""A posting that is gone, told from what the tab shows (2026-12-07). Made-up pages."""

from __future__ import annotations

from app.applying.challenge import PageSignals
from app.applying.posting import posting_gone

ASKED = "https://boards.greenhouse.io/acme/jobs/123?gh_jid=123"


def test_a_link_that_now_leads_to_the_company_careers_home_is_a_posting_gone() -> None:
    why = posting_gone(ASKED, PageSignals("https://www.acme.example/careers", "Careers"))
    assert why is not None and why.startswith("posting_gone") and "acme.example" in why


def test_a_move_within_the_ats_is_not() -> None:
    landed = PageSignals("https://job-boards.greenhouse.io/acme/jobs/123", "Engineer at Acme")
    assert posting_gone(ASKED, landed) is None


def test_the_ats_own_not_found_page_is_a_posting_gone() -> None:
    ashby = "https://jobs.ashbyhq.com/acme/abc/application"
    assert posting_gone(ashby, PageSignals(ashby, "Acme", "Job not found\nThe job you ..."))
    lever = "https://jobs.lever.co/acme/abc/apply"
    assert posting_gone(lever, PageSignals(lever, "Lever", "Sorry, we couldn't find anything here"))


def test_an_ordinary_form_is_not() -> None:
    page = PageSignals(ASKED, "Engineer", "Apply for this job\nFirst Name\nLast Name\nResume")
    assert posting_gone(ASKED, page) is None
