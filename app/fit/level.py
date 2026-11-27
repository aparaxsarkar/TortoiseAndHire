"""How entry-level a posting is, and whether it asks for a degree above the profile's.

Discovery already drops senior / staff / lead titles and postings that state
more than three years of experience, so every stored job is at most "early
career". What's left to tell apart is *how* early: an intern / new-grad /
"Engineer I" posting is a better bet than an "Engineer III" or "Engineer 4"
one, and a posting that requires a PhD is a long shot without one. None of this
filters a job out (ADR-0014: rank unlikely jobs lower, still apply).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from enum import IntEnum, StrEnum

from app.discovery.experience import parse_min_years


class Level(StrEnum):
    ENTRY = "entry"  # intern, co-op, new grad, junior, associate, "Engineer I"
    UNSTATED = "unstated"  # no level in the title
    MID = "mid"  # "Engineer II", "Mid-level", "Intermediate"
    ABOVE = "above"  # "Engineer III", "Engineer 4", "Experienced"


class Degree(IntEnum):
    BACHELOR = 1
    MASTER = 2
    PHD = 3


_ROLE = r"(?:engineer|developer|scientist|researcher|analyst|programmer|sde|swe|mts|specialist)"

_ENTRY = re.compile(
    r"\bintern(?:ship)?s?\b|\bco-?op\b|\bnew[\s-]?grad(?:uate)?s?\b|\bgraduate\b"
    r"|\bearly[\s-]career\b|\bentry[\s-]level\b|\bjunior\b|\bjr\b\.?|\bassociate\b"
    r"|\bapprentice(?:ship)?\b|\brotational\b|\bncg\b|\bpost-?bacc"
    rf"|\blevel\s*[0i1]\b|\b{_ROLE}\s*[,–-]?\s*(?:i|1|0)\b(?![\w.])",
    re.IGNORECASE,
)
_MID = re.compile(
    rf"\bmid(?:[\s-]level)?\b|\bintermediate\b|\blevel\s*(?:ii|2)\b|\b{_ROLE}\s*[,–-]?\s*(?:ii|2)\b(?![\w.])",
    re.IGNORECASE,
)
_ABOVE = re.compile(
    rf"\bexperienced\b|\blevel\s*(?:iii|iv|v|[3-9])\b|\b{_ROLE}\s*[,–-]?\s*(?:iii|iv|v|[3-9])\b(?![\w.])",
    re.IGNORECASE,
)


def title_level(title: str) -> tuple[Level, str | None]:
    """The most junior level the title offers, and the words that said so.

    "Software Engineer (Associate or Experienced)" is entry: the posting takes
    an associate.
    """
    for level, pattern in ((Level.ENTRY, _ENTRY), (Level.MID, _MID), (Level.ABOVE, _ABOVE)):
        match = pattern.search(title)
        if match:
            return level, match.group(0)
    return Level.UNSTATED, None


# --- degrees -----------------------------------------------------------------------

_PHD = r"ph\.?\s?d\b|\bdoctor(?:ate|al)\b"
# "MS" / "BS" / "BA" alone are too common ("MS Office") - only with degree context.
_DEGREE_CONTEXT = r"(?=\s*(?:in\b|degree|/|,|or\b|and\b|\)|$))"
_MASTER = (
    rf"\bmaster'?s?\b|\bm\.\s?s\.(?!\w)|(?<=/)ms\b|\bms{_DEGREE_CONTEXT}|\bmse\b|\bm\.?eng\b"
    r"|\bm\.?tech\b|\bmba\b"
)
_BACHELOR = (
    rf"\bbachelor'?s?\b|\bb\.\s?s\.(?!\w)|\b(?:bs|ba){_DEGREE_CONTEXT}|\bb\.a\.|\bbse\b"
    r"|\bb\.?tech\b|\bb\.?eng\b|\bundergrad(?:uate)?\b"
)

_PROFILE_DEGREES = (
    (Degree.PHD, re.compile(_PHD, re.IGNORECASE)),
    (Degree.MASTER, re.compile(_MASTER, re.IGNORECASE)),
    (Degree.BACHELOR, re.compile(_BACHELOR, re.IGNORECASE)),
)


def highest_degree(degrees: Iterable[str]) -> Degree | None:
    """The highest degree among the profile's `education[].degree` entries (finished or not)."""
    found = [
        level for text in degrees for level, pattern in _PROFILE_DEGREES if pattern.search(text)
    ]
    return max(found, default=None)


_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")
_REQUIRED = re.compile(
    r"\b(?:required|requires?|must|currently (?:enrolled|pursuing)|pursuing|enrolled in"
    r"|candidates?\s+(?:in|for|with)|minimum|need)\b",
    re.IGNORECASE,
)
# A lower degree, "or equivalent", or "preferred" in the same sentence: not a requirement.
_SOFTENED = re.compile(r"\b(?:preferred|a plus|bonus|or equivalent|equivalent experience)\b", re.I)
_TITLE_PHD = re.compile(rf"\(?\b(?:{_PHD})", re.IGNORECASE)
_TITLE_LOWER = re.compile(rf"(?:{_BACHELOR}|{_MASTER})", re.IGNORECASE)


def required_degree(title: str, description: str | None) -> tuple[Degree | None, str | None]:
    """The highest degree the posting *requires*, with the text that says so.

    "PhD Research Intern" requires one; "BS, MS, or PhD" and "PhD preferred"
    don't require a PhD.
    """
    if _TITLE_PHD.search(title) and not _TITLE_LOWER.search(title):
        return Degree.PHD, title.strip()
    best: tuple[Degree | None, str | None] = (None, None)
    for sentence in _SENTENCE.split(description or ""):
        if not _REQUIRED.search(sentence) or _SOFTENED.search(sentence):
            continue
        named = [level for level, pattern in _PROFILE_DEGREES if pattern.search(sentence)]
        if not named:
            continue
        # Only the lowest degree a sentence names is required ("MS or PhD" -> MS).
        lowest = min(named)
        if best[0] is None or lowest > best[0]:
            best = (lowest, re.sub(r"\s+", " ", sentence).strip()[:300])
    return best


# --- required experience ------------------------------------------------------------

# A year count only reads as the candidate's requirement in a sentence about
# experience that isn't pay, the company ("we", "over 40 years of heritage"),
# another level of the same posting ("Senior level (typically 6+ years)"),
# an alternative path ("or 5+ years in lieu of a degree") or a ceiling ("up to").
_EXPERIENCE = re.compile(r"experien|\bexp\b", re.IGNORECASE)
_NOT_THE_REQUIREMENT = re.compile(
    r"\$|\b(?:salary|pay|compensation|base\s+range|hiring\s+range|equity)\b"
    r"|\b(?:we|our|us)\b(?!.*\b(?:you|your|candidates?|applicants?)\b)"
    r"|\b(?:senior|sr|staff|lead|principal|levels?|tier|typically|usually|in\s+lieu|up\s+to"
    r"|high\s+school|ged|diploma|associate'?s|heritage|history|founded|serving)\b"
    r"|^\W*or\b|\bor\W*$",
    re.IGNORECASE,
)
MAX_PLAUSIBLE_YEARS = 15  # beyond this it's a company's history, not a requirement


def required_years(sentences: Iterable[tuple[str, bool]]) -> tuple[int | None, str | None]:
    """The most experience the posting *requires*, with the sentence that says so.

    `sentences` are (text, preferred) pairs - `fit.skills.segments` gives them.
    Preferred sentences don't count ("5+ years preferred"). Within a sentence
    the lowest figure is the requirement ("3-5 years" -> 3); across sentences
    the highest is ("4 years of software engineering" and "2 years of cloud"
    -> 4).
    """
    best: tuple[int | None, str | None] = (None, None)
    for text, preferred in sentences:
        if preferred or not _EXPERIENCE.search(text) or _NOT_THE_REQUIREMENT.search(text):
            continue
        years = parse_min_years(text)
        if years is None or years > MAX_PLAUSIBLE_YEARS:
            continue
        if best[0] is None or years > best[0]:
            best = (years, re.sub(r"\s+", " ", text).strip()[:300])
    return best
