from __future__ import annotations

import pytest

from app.sources.boards import is_ats_hosted


@pytest.mark.parametrize(
    "url",
    [
        "https://boards.greenhouse.io/acme/jobs/1",
        "https://job-boards.eu.greenhouse.io/acme/jobs/1",
        "https://jobs.lever.co/acme/abc",
        "https://jobs.eu.lever.co/acme/abc",
        "https://jobs.ashbyhq.com/acme/abc",
        "https://acme.wd5.myworkdayjobs.com/External/job/x",
        "https://wd3.myworkdaysite.com/recruiting/acme/Jobs/job/x",
        "https://careers.acme.com/jobs/open?gh_jid=123",  # Greenhouse embedded on a company page
        "https://acme.com/careers?ashby_jid=abc",
    ],
)
def test_ats_hosted_links(url: str) -> None:
    assert is_ats_hosted(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://www.metacareers.com/jobs/123",
        "https://jobs.apple.com/en-us/details/200",
        "https://www.amazon.jobs/en/jobs/1",
        "https://jobs.smartrecruiters.com/Acme/1",
        "https://notgreenhouse.io.example.com/jobs/1",
        "https://careers.acme.com/jobs?gh_src=abc",  # tracking only, not an embed
    ],
)
def test_links_off_the_four_ats(url: str) -> None:
    assert is_ats_hosted(url) is False
