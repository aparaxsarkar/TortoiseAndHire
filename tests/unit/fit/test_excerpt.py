"""The posting excerpt sent to a model: the role, not the benefits."""

from __future__ import annotations

import pytest

from app.fit.excerpt import MIN_CHARS, relevant_excerpt

ROLE = (
    "You will build data pipelines in Python and SQL, own services end to end, "
    "and work with product and design on new features every week."
)
REQUIREMENTS = "- Python and SQL\n- Experience with AWS and Docker\n- Strong communication"
PREFERRED = "- Kubernetes\n- Familiarity with Spark"

POSTING = f"""\
Acme builds tools for finance teams. {ROLE}

About Acme
Acme was founded in 2015 and has raised $200M from top investors.

What You'll Do
- {ROLE}
- Ship code to production daily and review each other's work carefully.

Basic Qualifications
{REQUIREMENTS}

Preferred Qualifications
{PREFERRED}

Compensation
The base pay range for this role is $120,000 - $150,000.

Benefits
- Medical, dental and vision insurance
- 401(k) matching

Equal Opportunity
Acme is an equal opportunity employer and does not discriminate.

ITAR Requirements
Applicants must be U.S. persons as defined by ITAR.
"""


def test_the_role_and_qualifications_are_kept_and_the_rest_dropped() -> None:
    excerpt = relevant_excerpt(POSTING)
    assert excerpt.kept == (
        "(intro)",
        "What You'll Do",
        "Basic Qualifications",
        "Preferred Qualifications",
    )
    assert excerpt.dropped == (
        "About Acme",
        "Compensation",
        "Benefits",
        "Equal Opportunity",
        "ITAR Requirements",
    )
    for needed in ("What You'll Do", "Experience with AWS", "Kubernetes", "Familiarity with Spark"):
        assert needed in excerpt.text
    for gone in ("$120,000", "401(k)", "equal opportunity", "founded in 2015", "ITAR"):
        assert gone not in excerpt.text
    assert not excerpt.fallback
    assert excerpt.original_chars == len(POSTING)
    assert 0.3 < excerpt.share < 0.9


def test_an_unrecognised_header_continues_its_section() -> None:
    posting = POSTING.replace(
        "Preferred Qualifications\n", "Preferred Qualifications\nHighlights:\n- Rust\n"
    ).replace("Benefits\n", "Benefits\nFun facts:\n- Free snacks\n")
    excerpt = relevant_excerpt(posting)
    assert "Highlights:" in excerpt.text and "Rust" in excerpt.text  # continues "preferred"
    assert "Fun facts" not in excerpt.text and "snacks" not in excerpt.text  # continues "benefits"


def test_boilerplate_sentences_inside_kept_sections_are_removed() -> None:
    posting = (
        f"What you'll do\n{ROLE} {ROLE}\n\n"
        "Requirements\n"
        "- Python and Go. Must be authorized to work in the U.S. without sponsorship.\n"
        "- Salary: $140,000 plus equity.\n- Experience with Kubernetes.\n"
    )
    excerpt = relevant_excerpt(posting)
    assert "Python and Go." in excerpt.text and "Experience with Kubernetes." in excerpt.text
    assert "authorized to work" not in excerpt.text and "Salary" not in excerpt.text
    assert excerpt.sentences_removed == 2


@pytest.mark.parametrize(
    "sentence",
    [
        "SteerBridge supports the Modern Disability Claims program with NLP.",
        "You will build applied ML for our ads sponsorship products.",
        "We build hybrid cloud infrastructure for robotics.",
    ],
)
def test_role_sentences_that_only_sound_like_boilerplate_stay(sentence: str) -> None:
    excerpt = relevant_excerpt(f"What you'll do\n{sentence} {ROLE} {ROLE}\n")
    assert sentence in excerpt.text


@pytest.mark.parametrize(
    "sentence",
    [
        "We will not sponsor visas for this role.",
        "Visa sponsorship is not available.",
        "We consider individuals with disabilities for all roles.",
        "Benefits include medical and dental coverage.",
        "Recruiting scams are on the rise; we never ask for payment.",
    ],
)
def test_boilerplate_sentences_go(sentence: str) -> None:
    excerpt = relevant_excerpt(f"What you'll do\n{ROLE} {ROLE} {ROLE}\n{sentence}\n")
    assert sentence not in excerpt.text


def test_text_before_the_first_header_is_kept() -> None:
    excerpt = relevant_excerpt(f"{ROLE}\n{ROLE}\n{ROLE}\n\nAbout Us\nWe are great.\n")
    assert excerpt.kept == ("(intro)",) and excerpt.dropped == ("About Us",)


@pytest.mark.parametrize(
    ("header", "kept"),
    [
        ("About the Role", True),
        ("About the Team", True),
        ("What You'll Bring", True),
        ("Nice to have", True),
        ("Who You Are", True),
        ("The Opportunity", True),
        ("Minimum Qualifications:", True),
        ("About OpenAI", False),
        ("What You'll Get", False),
        ("Why Join Us", False),
        ("Pay Range", False),
        ("Security Clearance", False),
        ("Visa Sponsorship", False),
        ("Location", False),
        ("Language Requirements", False),
    ],
)
def test_section_headers(header: str, kept: bool) -> None:
    body = f"{ROLE} {ROLE} {ROLE}"
    excerpt = relevant_excerpt(f"Summary\n{body}\n\n{header}\nMARKER line for this section.\n")
    assert ("MARKER" in excerpt.text) is kept


def test_a_misread_posting_falls_back_to_the_whole_text_minus_boilerplate() -> None:
    # Everything sits under a header that reads as "drop" - the cut would leave nothing.
    posting = f"About Acme\n{ROLE} {ROLE} {ROLE}\nAcme is an equal opportunity employer."
    excerpt = relevant_excerpt(posting)
    assert excerpt.fallback and excerpt.kept == ("(whole posting)",)
    assert ROLE in excerpt.text and "equal opportunity" not in excerpt.text


def test_a_short_posting_is_used_whole() -> None:
    posting = "Build Python services."
    excerpt = relevant_excerpt(posting)
    assert len(posting) < MIN_CHARS
    assert excerpt.fallback and excerpt.text == posting


def test_no_description() -> None:
    for empty in (None, "", "  \n "):
        excerpt = relevant_excerpt(empty)
        assert excerpt.text == "" and excerpt.original_chars == 0 and excerpt.share == 1.0
