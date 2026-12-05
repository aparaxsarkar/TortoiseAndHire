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
