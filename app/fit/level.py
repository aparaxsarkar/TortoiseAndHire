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
    rf"|\blevel\s*[0i1]\b|\b{_ROLE}\s*,?\s*(?:i|1|0)\b(?![\w.])",
    re.IGNORECASE,
)
_MID = re.compile(
    rf"\bmid(?:[\s-]level)?\b|\bintermediate\b|\blevel\s*(?:ii|2)\b|\b{_ROLE}\s*,?\s*(?:ii|2)\b(?![\w.])",
    re.IGNORECASE,
)
_ABOVE = re.compile(
    rf"\bexperienced\b|\blevel\s*(?:iii|iv|v|[3-9])\b|\b{_ROLE}\s*,?\s*(?:iii|iv|v|[3-9])\b(?![\w.])",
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
