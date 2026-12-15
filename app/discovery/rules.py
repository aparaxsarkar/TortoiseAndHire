"""The deterministic relevance filter (ADR-0009).

`evaluate(posting, ruleset)` runs between identity derivation and persistence.
It combines three signals - the title's function, seniority tokens *in the
title only*, and a parsed minimum-experience requirement - plus optional
internship and location gates. It is not a substring scan of the description.

Bias: a posting whose title matches a target function and trips no reject rule
is kept. If nothing corroborates "early career", the match is `weak` (kept, but
a downstream ranker should rank it lower).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.discovery.experience import parse_min_years
from app.discovery.ruleset import Ruleset
from app.schemas.canonical import CanonicalPosting

Strength = Literal["strong", "weak"]


class RelevanceVerdict(BaseModel):
    matched: bool
    strength: Strength
    reasons: list[str]
    signals: dict[str, Any] = Field(default_factory=dict)
    ruleset_version: str


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _title_has_word(title_norm: str, token: str) -> bool:
    return re.search(rf"\b{re.escape(token.lower())}\b", title_norm) is not None


def _is_internship(posting: CanonicalPosting, title_norm: str) -> bool:
    if posting.employment_type and "intern" in posting.employment_type.lower():
        return True
    return re.search(r"\bintern(ship)?\b", title_norm) is not None


_US_STATE_CODES = [
    "AL",
    "AK",
    "AZ",
    "AR",
    "CA",
    "CO",
    "CT",
    "DE",
    "DC",
    "FL",
    "GA",
    "HI",
    "ID",
    "IL",
    "IN",
    "IA",
    "KS",
    "KY",
    "LA",
    "ME",
    "MD",
    "MA",
    "MI",
    "MN",
    "MS",
    "MO",
    "MT",
    "NE",
    "NV",
    "NH",
    "NJ",
    "NM",
    "NY",
    "NC",
    "ND",
    "OH",
    "OK",
    "OR",
    "PA",
    "RI",
    "SC",
    "SD",
    "TN",
    "TX",
    "UT",
    "VT",
    "VA",
    "WA",
    "WV",
    "WI",
    "WY",
]
_US_STATE_NAMES = (
    "alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|"
    "district of columbia|florida|georgia|hawaii|idaho|illinois|indiana|iowa|kansas|"
    "kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|"
    "missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|"
    "north carolina|north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|"
    "south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|"
    "west virginia|wisconsin|wyoming"
)
# Hubs that ATS feeds often list without a state ("Hybrid - San Francisco").
# Only unambiguous names - no Cambridge, Durham, London (Ontario), etc.
_US_CITY_NAMES = (
    "san francisco|bay area|silicon valley|seattle|boston|austin|chicago|los angeles|"
    "san jose|san diego|palo alto|mountain view|sunnyvale|menlo park|redwood city|"
    "santa clara|redmond|bellevue|denver|boulder|atlanta|pittsburgh|philadelphia|"
    "nyc|brooklyn|manhattan|jersey city|princeton|salt lake city|miami|dallas|houston|"
    "raleigh|ann arbor|madison|minneapolis|detroit|phoenix|nashville"
)
# Case-sensitive on purpose: "San Francisco, CA" / "Remote - US", not "ca" or "us".
# "SF" / "LA" alone are how the SimplifyJobs lists write San Francisco / Los Angeles.
_US_CODE_RE = re.compile(
    rf",\s*(?:{'|'.join(_US_STATE_CODES)})\b|\bUS\b|\bU\.S\.(?!\w)|^(?:SF|LA)$|\b(?:SF|LA)\s*[,/|]"
)
_US_NAME_RE = re.compile(rf"\b(?:{_US_STATE_NAMES}|{_US_CITY_NAMES})\b")


def _names_a_us_place(text: str) -> bool:
    return _US_CODE_RE.search(text) is not None or _US_NAME_RE.search(text.lower()) is not None


def _location_ok(posting: CanonicalPosting, ruleset: Ruleset) -> bool:
    text = " ".join(
        part
        for part in (
            posting.location_raw,
            posting.location_city,
            posting.location_region,
            posting.location_country,
        )
        if part
    )
    if posting.remote is True and not (ruleset.match_us_states and text):
        # Remote passes - except in US-matching mode when the feed also names a
        # place: "Hybrid (UK)" flagged remote is still a UK job. Then the text decides.
        return True
    if not text:
        return True  # unknown location -> keep (bias)
    if ruleset.match_us_states and _names_a_us_place(text):
        return True
    haystack = text.lower()
    return any(loc.lower() in haystack for loc in ruleset.locations or ())


def _strip_exempt_phrases(title_norm: str, phrases: list[str]) -> str:
    for phrase in phrases:
        title_norm = title_norm.replace(_norm(phrase), " ")
    return title_norm


def _matched_function(title_norm: str, ruleset: Ruleset) -> str | None:
    return next((fn for fn in ruleset.target_functions if _norm(fn) in title_norm), None)


def _detected_seniority(title_norm: str, ruleset: Ruleset) -> str | None:
    seniority_title = _strip_exempt_phrases(title_norm, ruleset.seniority_exempt_phrases)
    return next(
        (tok for tok in ruleset.exclude_title_tokens if _title_has_word(seniority_title, tok)),
        None,
    )


def title_could_match(title: str, ruleset: Ruleset) -> bool:
    """False only when the title alone already makes `evaluate` reject the
    posting (no target function, or a seniority token). Lets an adapter skip an
    expensive per-posting detail call it would only spend on a reject - the
    posting is still evaluated, and recorded, in full."""
    title_norm = _norm(title)
    return (
        _matched_function(title_norm, ruleset) is not None
        and _detected_seniority(title_norm, ruleset) is None
    )


def evaluate(posting: CanonicalPosting, ruleset: Ruleset) -> RelevanceVerdict:
    title_norm = _norm(posting.title)
    reasons: list[str] = []
    signals: dict[str, Any] = {}

    matched_function = _matched_function(title_norm, ruleset)
    signals["matched_function"] = matched_function

    detected_seniority = _detected_seniority(title_norm, ruleset)
    signals["detected_seniority"] = detected_seniority

    min_years = parse_min_years(posting.description_text)
    signals["parsed_min_years"] = min_years

    internship = _is_internship(posting, title_norm)
    signals["internship"] = internship

    level_hit = next((lvl for lvl in ruleset.target_levels if lvl.lower() in title_norm), None)
    signals["level_hit"] = level_hit

    if matched_function is None:
        reasons.append("title_not_target")
    if detected_seniority is not None:
        reasons.append("seniority_excluded")
    if min_years is not None and min_years > ruleset.max_experience_years:
        reasons.append("experience_over_threshold")
    if internship and not ruleset.include_internships:
        reasons.append("internship_excluded")
    if ruleset.locations and not _location_ok(posting, ruleset):
        reasons.append("location_excluded")

    matched = not reasons
    corroborated = (
        level_hit is not None
        or (min_years is not None and min_years <= ruleset.max_experience_years)
        or posting.remote is True
    )
    strength: Strength = "strong" if (matched and corroborated) else "weak"

    return RelevanceVerdict(
        matched=matched,
        strength=strength,
        reasons=reasons,
        signals=signals,
        ruleset_version=ruleset.version,
    )
