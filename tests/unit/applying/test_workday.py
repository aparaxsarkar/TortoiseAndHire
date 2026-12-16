"""Workday's pure parts (roadmap 3.8): which employer a link belongs to, and the passwords."""

from __future__ import annotations

import random
import re
import string

import pytest

from app.applying.workday import PASSWORD_LENGTH, SPECIALS, account_key, generate_password


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("https://acme.wd5.myworkdayjobs.com/en-US/External/job/NY/Engineer_R1", "acme/external"),
        ("https://acme.wd1.myworkdayjobs.com/SEL/job/Idaho---Boise/Intern_2026-1", "acme/sel"),
        ("https://Acme.wd3.myworkdayjobs.com/en_GB/Careers/job/x/y_R2/apply", "acme/careers"),
        (
            "https://wd5.myworkdaysite.com/recruiting/acme/ExternalSite/job/NY/z_R3",
            "acme/externalsite",
        ),
        ("https://wd5.myworkdaysite.com/en-US/recruiting/acme/Ext/job/NY/z_R3", "acme/ext"),
    ],
)
def test_an_apply_link_belongs_to_one_employer_site(url: str, key: str) -> None:
    assert account_key(url) == key


@pytest.mark.parametrize(
    "url",
    [
        "https://boards.greenhouse.io/acme/jobs/1",
        "https://acme.wd5.myworkdayjobs.com/",  # no site
        "https://acme.wd5.myworkdayjobs.com/en-US/job/NY/x",  # "job" is not a site
        "https://wd5.myworkdaysite.com/other/acme/Ext",  # not under /recruiting
        "not a url",
    ],
)
def test_anything_else_has_no_account_key(url: str) -> None:
    assert account_key(url) is None


def test_passwords_have_every_character_class_and_nothing_that_needs_quoting() -> None:
    for seed in range(200):
        pw = generate_password(random.Random(seed))
        assert len(pw) == PASSWORD_LENGTH
        for chars in (string.ascii_uppercase, string.ascii_lowercase, string.digits, SPECIALS):
            assert sum(c in chars for c in pw) >= 2
        assert not re.search(r"[\"'\\\s$`&;<>|(){}\[\]]", pw)


def test_passwords_are_random_and_differ_every_time() -> None:
    assert len({generate_password() for _ in range(50)}) == 50


def test_only_a_clear_activation_link_for_this_employer_is_chosen() -> None:
    from app.applying.workday import verification_link

    key = "acme/external"
    good = "https://acme.wd5.myworkdayjobs.com/External/activate/abc"
    links = [
        "https://www.workday.com/privacy",  # Workday, but not this employer, not an activation
        "https://other.wd5.myworkdayjobs.com/External/activate/xyz",  # another employer
        "https://acme.wd5.myworkdayjobs.com/External/unsubscribe",  # this one, not an activation
        "http://acme.wd5.myworkdayjobs.com/External/activate/abc",  # not https
        "https://evil.example/acme/activate/abc",  # not a Workday domain
        "https://acme.wd5.myworkdayjobs.com.evil.example/activate/abc",  # lookalike host
        good,
    ]
    assert verification_link(links, key) == good
    assert verification_link(links[:-1], key) is None
    assert verification_link([], key) is None
    site_style = "https://wd5.myworkday.com/acme/activate?token=1"  # employer in the path
    assert verification_link([site_style], key) == site_style


def test_workdays_own_maintenance_page_is_recognised() -> None:
    from app.applying.workday import is_maintenance

    assert is_maintenance("https://static.community.workday.com/maintenance-page.html")
    assert is_maintenance(
        "https://acme.wd5.myworkdayjobs.com/x", "Workday is currently unavailable."
    )
    assert not is_maintenance("https://acme.wd5.myworkdayjobs.com/External/job/x", "Engineer")
    assert not is_maintenance("https://www.acme.edu/", "Home - Acme University")  # a closed job


@pytest.mark.parametrize(
    ("status", "location", "body", "expected"),
    [
        (200, None, {"jobPostingInfo": {"id": "R1", "canApply": True}}, "live"),
        (200, None, {"jobPostingInfo": {"id": "R1"}}, "live"),  # no flag: it's there
        (200, None, {"jobPostingInfo": {"id": "R1", "canApply": False}}, "closed"),
        (200, None, {"hiringOrganization": {}}, "unknown"),  # not a posting
        (200, None, None, "unknown"),
        (404, None, None, "closed"),
        (410, None, None, "closed"),
        (303, "https://static.community.workday.com/maintenance-page.html", None, "unavailable"),
        (303, "https://community.workday.com/maintenance-page", None, "unavailable"),
        (303, "https://community.workday.com/other", None, "unknown"),
        (303, "https://www.acme.edu/", None, "unknown"),  # a redirect elsewhere: not proof
        (429, None, None, "unknown"),
        (500, None, None, "unknown"),
        (None, None, None, "unknown"),
    ],
)
def test_a_posting_is_closed_only_on_a_clear_answer(
    status: int | None, location: str | None, body: object, expected: str
) -> None:
    from app.applying.workday import classify_posting

    assert classify_posting(status, location, body) == expected


def test_only_a_clear_reset_link_for_this_employer_is_followed() -> None:
    from app.applying.workday import reset_link

    key = "acme/external"
    good = "https://acme.wd5.myworkdayjobs.com/External/reset-password/abc"
    links = [
        "https://other.wd5.myworkdayjobs.com/External/reset-password/zzz",  # another employer
        "https://acme.wd5.myworkdayjobs.com/External/activate/abc",  # a verification, not a reset
        "http://acme.wd5.myworkdayjobs.com/External/reset-password/abc",  # not https
        good,
    ]
    assert reset_link(links, key) == good
    assert reset_link(links[:-1], key) is None


def test_a_last_resort_source_is_a_place_and_never_a_claim_about_me() -> None:
    from app.applying.workday import source_rank

    assert source_rank("Acme Careers") == 0
    assert source_rank("Acme Website") == 1 and source_rank("Workday.com") == 1
    assert source_rank("Job Boards") == 2 and source_rank("Social Media") == 4
    for claim in ("Hire A Veteran", "Employee Referral", "Career Fair", "Recruiter",
                  "Campus Event", "Internship Program", "Women in Tech job board"):  # fmt: skip
        assert source_rank(claim, in_place=True) is None, claim
    assert source_rank("Glassdoor") is not None
    assert source_rank("Newspaper") is None and source_rank("Dice", in_place=True) is not None
