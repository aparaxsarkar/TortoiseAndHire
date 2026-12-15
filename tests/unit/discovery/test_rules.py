from __future__ import annotations

from pathlib import Path

import pytest

from app.discovery.rules import evaluate, title_could_match
from app.discovery.ruleset import Ruleset, load_ruleset
from app.schemas.canonical import CanonicalPosting

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def ruleset() -> Ruleset:
    return load_ruleset(REPO_ROOT / "config" / "discovery.yml")


def posting(**kw: object) -> CanonicalPosting:
    base: dict[str, object] = {
        "source_slug": "greenhouse",
        "url": "https://x/1",
        "company_name": "Acme",
        "title": "Machine Learning Engineer",
    }
    base.update(kw)
    return CanonicalPosting(**base)  # type: ignore[arg-type]


# --- the six worked examples from the blueprint / ADR-0009 --------------------


def test_ml_engineer_early_career_is_a_strong_keep(ruleset: Ruleset) -> None:
    v = evaluate(
        posting(
            title="Machine Learning Engineer",
            description_text="Master's preferred, 0-2 yrs of experience",
        ),
        ruleset,
    )
    assert v.matched is True
    assert v.strength == "strong"
    assert v.reasons == []


def test_five_plus_years_is_rejected(ruleset: Ruleset) -> None:
    v = evaluate(
        posting(
            title="Software Engineer, AI Platform",
            description_text="5+ years of experience required",
        ),
        ruleset,
    )
    assert v.matched is False
    assert "experience_over_threshold" in v.reasons
    assert v.signals["parsed_min_years"] == 5


def test_senior_in_title_is_rejected(ruleset: Ruleset) -> None:
    v = evaluate(posting(title="Senior Software Engineer"), ruleset)
    assert v.matched is False
    assert v.reasons == ["seniority_excluded"]
    assert v.signals["detected_seniority"] == "senior"


def test_staff_in_title_is_rejected(ruleset: Ruleset) -> None:
    v = evaluate(posting(title="Staff ML Engineer"), ruleset)
    assert v.matched is False
    assert "seniority_excluded" in v.reasons


def test_non_target_function_is_rejected(ruleset: Ruleset) -> None:
    v = evaluate(posting(title="HR Business Partner"), ruleset)
    assert v.matched is False
    assert v.reasons == ["title_not_target"]
    assert v.signals["matched_function"] is None


def test_bare_function_match_is_a_weak_keep(ruleset: Ruleset) -> None:
    v = evaluate(posting(title="Software Engineer", description_text=""), ruleset)
    assert v.matched is True
    assert v.strength == "weak"


# --- edge cases -------------------------------------------------------------


def test_seniority_word_in_the_body_does_not_reject(ruleset: Ruleset) -> None:
    v = evaluate(
        posting(
            title="Software Engineer",
            description_text="You'll pair with senior engineers and staff architects.",
        ),
        ruleset,
    )
    assert v.matched is True
    assert v.signals["detected_seniority"] is None


def test_target_level_in_title_makes_it_strong(ruleset: Ruleset) -> None:
    v = evaluate(posting(title="Junior Data Engineer"), ruleset)
    assert v.matched is True
    assert v.strength == "strong"
    assert v.signals["level_hit"] == "junior"


def test_remote_corroborates_strength(ruleset: Ruleset) -> None:
    v = evaluate(posting(title="Software Engineer", remote=True), ruleset)
    assert v.matched is True
    assert v.strength == "strong"


def test_ambiguous_experience_phrasing_keeps_the_posting(ruleset: Ruleset) -> None:
    v = evaluate(
        posting(title="Data Engineer", description_text="the platform was rebuilt 5 years ago"),
        ruleset,
    )
    assert v.matched is True
    assert v.signals["parsed_min_years"] is None


def test_internship_excluded_when_ruleset_disallows() -> None:
    rs = Ruleset(
        version="t",
        target_functions=["software engineer"],
        include_internships=False,
    )
    v = evaluate(posting(title="Software Engineer Intern"), rs)
    assert v.matched is False
    assert v.reasons == ["internship_excluded"]


def test_internship_kept_when_ruleset_allows() -> None:
    rs = Ruleset(version="t", target_functions=["software engineer"], include_internships=True)
    v = evaluate(posting(title="Software Engineering Internship"), rs)
    assert v.matched is True


def test_internship_detected_via_employment_type() -> None:
    rs = Ruleset(version="t", target_functions=["software engineer"], include_internships=False)
    v = evaluate(
        posting(title="Software Engineer", employment_type="Internship"),
        rs,
    )
    assert v.reasons == ["internship_excluded"]


def test_location_excluded_when_not_in_allowed_list() -> None:
    rs = Ruleset(
        version="t",
        target_functions=["software engineer"],
        locations=["united states", "remote"],
    )
    v = evaluate(posting(title="Software Engineer", location_raw="London, UK", remote=False), rs)
    assert v.matched is False
    assert v.reasons == ["location_excluded"]


def test_remote_passes_the_location_gate() -> None:
    rs = Ruleset(version="t", target_functions=["software engineer"], locations=["united states"])
    v = evaluate(posting(title="Software Engineer", location_raw="London, UK", remote=True), rs)
    assert v.matched is True


def test_unknown_location_is_kept() -> None:
    rs = Ruleset(version="t", target_functions=["software engineer"], locations=["united states"])
    v = evaluate(posting(title="Software Engineer"), rs)  # no location fields at all
    assert v.matched is True


def test_multiple_reasons_are_all_reported(ruleset: Ruleset) -> None:
    v = evaluate(
        posting(title="Principal HR Manager", description_text="10+ years experience"),
        ruleset,
    )
    assert v.matched is False
    assert set(v.reasons) >= {"title_not_target", "seniority_excluded", "experience_over_threshold"}


def test_ruleset_version_is_carried_through(ruleset: Ruleset) -> None:
    v = evaluate(posting(title="Software Engineer"), ruleset)
    assert v.ruleset_version == ruleset.version


# --- 2026-11-26.a: gaps found by probing live boards ---------------------------


@pytest.mark.parametrize(
    "title",
    [
        "Machine Learning Infrastructure Engineer, Safeguards Research",
        "Software Development Engineer I",
        "Member of Technical Staff, Financial Data",
        "Research Scientist, Interpretability",
        "Computer Vision Engineer",
        "Perception Engineer, Autonomy",
        "Deep Learning Engineer",
        "Performance Engineer, Inference Systems",
        "Forward Deployed Engineer",
        "Front End Engineer, Marketing",
        "Full Stack Engineer",
        "Product Engineer",
    ],
)
def test_newly_targeted_titles_are_kept(ruleset: Ruleset, title: str) -> None:
    v = evaluate(posting(title=title, location_raw="San Francisco, CA"), ruleset)
    assert v.matched is True, v.reasons


def test_member_of_technical_staff_is_not_a_seniority_level(ruleset: Ruleset) -> None:
    v = evaluate(posting(title="Member of Technical Staff"), ruleset)
    assert v.signals["detected_seniority"] is None
    assert v.matched is True


def test_staff_is_still_excluded_outside_the_exempt_phrase(ruleset: Ruleset) -> None:
    v = evaluate(posting(title="Staff Software Engineer"), ruleset)
    assert v.reasons == ["seniority_excluded"]
    v = evaluate(posting(title="Senior Member of Technical Staff"), ruleset)
    assert v.reasons == ["seniority_excluded"]


@pytest.mark.parametrize(
    "title",
    [
        "Junior Java Backend Developer",
        "Junior Omniverse Developer",
        "Back-End Developer",
        "Python Developer",
        "Front-end Web Developer",
        "iOS Developer",
    ],
)
def test_software_developer_titles_are_kept(ruleset: Ruleset, title: str) -> None:
    v = evaluate(posting(title=title, location_raw="San Francisco, CA"), ruleset)
    assert v.matched is True, v.reasons


def test_a_bare_developer_is_still_not_software(ruleset: Ruleset) -> None:
    for title in ("ServiceNow Developer", "Business Developer", "Developer Relations"):
        assert evaluate(posting(title=title), ruleset).reasons == ["title_not_target"]


def test_non_engineering_titles_stay_rejected(ruleset: Ruleset) -> None:
    for title in ("Customer Support Engineer", "IT Systems Engineer", "Security Engineer, Cloud"):
        assert evaluate(posting(title=title), ruleset).reasons == ["title_not_target"]


@pytest.mark.parametrize(
    "location",
    [
        "San Francisco, CA",
        "San Francisco, CA | New York City, NY | Seattle, WA",
        "New York City, NY; San Francisco, CA",
        "Austin, Texas",
        "Remote - US",
        "Washington, D.C.",
        "Boston, MA, United States",
        "SF",  # (how the Simplify lists write San Francisco)
        "LA",
        "SF, Remote",
    ],
)
def test_us_locations_without_the_country_name_pass(ruleset: Ruleset, location: str) -> None:
    v = evaluate(posting(location_raw=location, remote=False), ruleset)
    assert "location_excluded" not in v.reasons


@pytest.mark.parametrize(
    "location", ["London, UK", "Zürich, CH", "Toronto, ON", "Bengaluru, India"]
)
def test_non_us_locations_are_still_excluded(ruleset: Ruleset, location: str) -> None:
    v = evaluate(posting(location_raw=location, remote=False), ruleset)
    assert v.reasons == ["location_excluded"]


def test_us_state_matching_is_off_unless_the_ruleset_asks() -> None:
    rs = Ruleset(version="t", target_functions=["software engineer"], locations=["united states"])
    v = evaluate(posting(title="Software Engineer", location_raw="San Francisco, CA"), rs)
    assert v.reasons == ["location_excluded"]


def test_us_hub_city_without_a_state_passes(ruleset: Ruleset) -> None:
    v = evaluate(posting(location_raw="Hybrid - San Francisco", remote=False), ruleset)
    assert "location_excluded" not in v.reasons


def test_remote_flag_does_not_rescue_a_non_us_location_in_us_mode(ruleset: Ruleset) -> None:
    v = evaluate(posting(location_raw="Hybrid (UK)", remote=True), ruleset)
    assert v.reasons == ["location_excluded"]


def test_remote_flag_with_a_us_or_blank_location_passes_in_us_mode(ruleset: Ruleset) -> None:
    assert evaluate(posting(location_raw="Remote (US)", remote=True), ruleset).matched
    assert evaluate(posting(location_raw="Remote", remote=True), ruleset).matched
    assert evaluate(posting(remote=True), ruleset).matched  # no location text at all


def test_platform_keyword_no_longer_pulls_in_it_roles(ruleset: Ruleset) -> None:
    v = evaluate(posting(title="IT Systems Engineer, Client Platform Engineer, ChromeOS"), ruleset)
    assert v.reasons == ["title_not_target"]


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Software Engineer", True),
        ("Member of Technical Staff", True),
        ("Senior Software Engineer", False),  # seniority token
        ("Staff Software Engineer", False),
        ("Account Executive", False),  # no target function
        # location / experience / internship need the full posting - never a reason here
        ("Software Engineer Intern", True),
    ],
)
def test_title_could_match_rejects_only_on_title_rules(
    title: str, expected: bool, ruleset: Ruleset
) -> None:
    assert title_could_match(title, ruleset) is expected


def test_title_could_match_agrees_with_evaluate_on_title_rejects(ruleset: Ruleset) -> None:
    for title in ("Senior ML Engineer", "Recruiter", "Software Engineer, New Grad"):
        verdict = evaluate(posting(title=title), ruleset)
        title_reject = {"title_not_target", "seniority_excluded"} & set(verdict.reasons)
        assert title_could_match(title, ruleset) is (not title_reject)


@pytest.mark.parametrize(
    "title",
    [
        "Research Intern - Reinforcement Learning, Self-Driving",
        "Research Internship",
        "Data Science Intern",
        "AI/ML Research Intern",
        "AI/ML Scientist Intern - AIMS AI Foundations",
        "Robotics Software Intern",
        "Software Development Intern",
        "Cloud Applications Development Intern",
        "Artificial Intelligence Engineer",
    ],
)
def test_2026_11_26_b_titles_are_kept(title: str, ruleset: Ruleset) -> None:
    assert evaluate(posting(title=title), ruleset).matched


@pytest.mark.parametrize(
    "title",
    [
        "AI/ML Data Contributor",  # gig annotation work
        "Professor of Data Science",
        "Quantitative Researcher",
        "Design Researcher 2",
        "Systems Engineer III",
        "Graduate Research Assistant (SOE)",
    ],
)
def test_2026_11_26_b_near_misses_stay_out(title: str, ruleset: Ruleset) -> None:
    assert "title_not_target" in evaluate(posting(title=title), ruleset).reasons
