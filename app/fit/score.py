"""The fit score: how good a bet a posting is for this profile (roadmap 2.3).

Deterministic, 0-100, and every point is explained. Three dimensions:

- **skills** (40 %) - of the technical terms the posting names, the share the
  profile lists; terms only named as nice-to-have weigh half. Smoothed, so one
  term named and held is 75, not 100, and a posting that names nothing known
  is a neutral 50.
- **level** (40 %) - the lowest of: the title's level (entry 100, none stated
  85, "II" 60, "III" / "4" 35), the *required* years - preferred ones don't count -
  (0 -> 100 ... 3 -> 50),
  and a required degree above the profile's highest (one step short -> 40, two
  -> 25).
- **function** (20 %) - from the resume choice (2.2): the title names the area
  100, a generic title 90, the area read from the description 80, a title that
  isn't a software / ML / research role at all 40.

Nothing here filters a job out: an unlikely posting scores lower and is still
applied to (ADR-0014). `rank` orders scored jobs with fixed tie-breaks, so the
same inputs always give the same order. A later AI score can sit behind the
same `Fit` shape; this one is `method = "rules"`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from app.fit.level import (
    Degree,
    Level,
    highest_degree,
    required_degree,
    required_years,
    title_level,
)
from app.fit.skills import (
    Mention,
    Term,
    posting_mentions,
    profile_terms,
    segments,
    vocabulary_with,
)
from app.profile.model import Profile
from app.resume_choice import Basis, Choice, Where, choose

# Bump when a weight, a point table or a vocabulary term changes; stored with every score.
RULES_VERSION = "2026-11-27.b"  # .b: only *required* years count

WEIGHTS = {"skills": 40, "level": 40, "function": 20}

LEVEL_POINTS = {Level.ENTRY: 100, Level.UNSTATED: 85, Level.MID: 60, Level.ABOVE: 35}
YEARS_POINTS = {0: 100, 1: 90, 2: 70, 3: 50}
YEARS_BEYOND = 30
DEGREE_SHORT_POINTS = {1: 40, 2: 25}  # steps below the required degree -> cap
PREFERRED_WEIGHT = 0.5
NEUTRAL = 50

FUNCTION_TITLE = 100
FUNCTION_GENERIC = 90
FUNCTION_DESCRIPTION = 80
FUNCTION_OFF = 40

_OFF_FUNCTION = re.compile(
    r"\b(?:hardware|mechanical|electrical|manufacturing|process|quality|technician|analyst"
    r"|specialist|faculty|instructor|professor|teacher|consultant|annotation|recruit\w*"
    r"|sales|support|field service)\b",
    re.IGNORECASE,
)
_SOFTWARE_ROLE = re.compile(
    r"software|developer|programmer|machine learning|\bml\b|\bai\b|data scien|computer vision"
    r"|research|scientist|\bsde\b|\bswe\b|technical staff|\bmts\b|full[\s-]?stack|back[\s-]?end"
    r"|front[\s-]?end|site reliability",
    re.IGNORECASE,
)


class Band(StrEnum):
    STRONG = "strong"  # 75+
    GOOD = "good"  # 60-74
    MODERATE = "moderate"  # 45-59
    WEAK = "weak"  # 30-44
    POOR = "poor"  # < 30


def band(total: int) -> Band:
    for floor, name in ((75, Band.STRONG), (60, Band.GOOD), (45, Band.MODERATE), (30, Band.WEAK)):
        if total >= floor:
            return name
    return Band.POOR


@dataclass(frozen=True)
class FitProfile:
    """What the score reads from `profile.yml`: the skills and the highest degree."""

    skills: tuple[Term, ...]
    degree: Degree | None

    @classmethod
    def from_profile(cls, profile: Profile) -> FitProfile:
        entries = [entry for group in profile.skills.values() for entry in group]
        return cls(profile_terms(entries), highest_degree(e.degree for e in profile.education))

    @classmethod
    def of(cls, skills: Iterable[str], degrees: Iterable[str] = ()) -> FitProfile:
        return cls(profile_terms(skills), highest_degree(degrees))


@dataclass(frozen=True)
class Dimension:
    name: str  # "skills" | "level" | "function"
    points: int  # 0-100
    weight: int  # percent of the total
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class Fit:
    total: int
    band: Band
    dimensions: tuple[Dimension, ...]
    have: tuple[str, ...]  # skills the posting names that the profile lists
    missing: tuple[str, ...]  # skills the posting names that it doesn't (nice-to-haves too)
    rules_version: str = RULES_VERSION
    method: str = "rules"

    def dimension(self, name: str) -> Dimension:
        return next(d for d in self.dimensions if d.name == name)

    @property
    def reason(self) -> str:
        parts = "; ".join(f"{d.name} {d.points} ({', '.join(d.reasons)})" for d in self.dimensions)
        return f"{self.total} {self.band}: {parts}"


def _skills(
    title: str, description: str | None, profile: FitProfile
) -> tuple[Dimension, tuple[str, ...], tuple[str, ...]]:
    weight = WEIGHTS["skills"]
    if not profile.skills:
        return Dimension("skills", NEUTRAL, weight, ("the profile lists no skills",)), (), ()
    held = {t.name for t in profile.skills}
    text = f"{title}\n{description or ''}"
    mentions = posting_mentions(text, vocabulary_with(profile.skills))
    if not mentions:
        reason = "no description" if not description else "names no skills the vocabulary knows"
        return Dimension("skills", NEUTRAL, weight, (reason,)), (), ()

    have = tuple(m.term for m in mentions if m.term in held)
    missing = tuple(m.term for m in mentions if m.term not in held)
    # One requirement per group: an any-of group is met by any member, and is
    # nice-to-have only when all its members are.
    groups: dict[int, list[Mention]] = {}
    for mention in mentions:
        groups.setdefault(mention.group, []).append(mention)
    asked = got = 0.0
    unmet: list[str] = []
    for members in groups.values():
        weight_of = PREFERRED_WEIGHT if all(m.preferred for m in members) else 1.0
        asked += weight_of
        if any(m.term in held for m in members):
            got += weight_of
        else:
            label = "/".join(m.term for m in members)
            unmet.append(f"{label}(nice-to-have)" if weight_of < 1 else label)
    points = round(100 * (got + 0.5) / (asked + 1))
    met = sum(1 for members in groups.values() if any(m.term in held for m in members))
    reasons = [f"meets {met} of {len(groups)} skill requirements"]
    if have:
        reasons.append("has " + " ".join(have))
    if unmet:
        reasons.append("missing " + " ".join(unmet))
    return Dimension("skills", points, weight, tuple(reasons)), have, missing


def _level(title: str, description: str | None, profile: FitProfile) -> Dimension:
    level, quote = title_level(title)
    candidates = [(LEVEL_POINTS[level], f"title {level}" + (f' "{quote}"' if quote else ""))]

    years, _ = required_years((s.text, s.preferred) for s in segments(description or ""))
    if years is not None:
        candidates.append((YEARS_POINTS.get(years, YEARS_BEYOND), f"requires {years}+ years"))

    needed, said = required_degree(title, description)
    if needed is not None:
        if profile.degree is None:
            candidates.append(
                (100, f"requires {needed.name.lower()}; education.degree not recognised")
            )
        elif needed > profile.degree:
            short = min(needed - profile.degree, max(DEGREE_SHORT_POINTS))
            candidates.append(
                (DEGREE_SHORT_POINTS[short], f'requires {needed.name.lower()} ("{said}")')
            )
        else:
            candidates.append((100, f"requires {needed.name.lower()}, met"))

    points = min(p for p, _ in candidates)
    return Dimension("level", points, WEIGHTS["level"], tuple(r for _, r in candidates))


def _function(title: str, choice: Choice) -> Dimension:
    weight = WEIGHTS["function"]
    if _OFF_FUNCTION.search(title) and not _SOFTWARE_ROLE.search(title):
        return Dimension(
            "function", FUNCTION_OFF, weight, ("not a software / ML / research title",)
        )
    if choice.basis is Basis.TITLE:
        winner = next(s for s in choice.matched(Where.TITLE) if s.track == choice.resume)
        reason = f'title names {choice.resume}: "{winner.quote}"'
        return Dimension("function", FUNCTION_TITLE, weight, (reason,))
    if choice.basis is Basis.DESCRIPTION:
        reason = f"{choice.resume} read from the description"
        return Dimension("function", FUNCTION_DESCRIPTION, weight, (reason,))
    return Dimension("function", FUNCTION_GENERIC, weight, ("generic software title",))


def score(
    title: str, description: str | None, profile: FitProfile, choice: Choice | None = None
) -> Fit:
    """Score one posting. Pass the resume `choice` when it's already made (2.2)."""
    choice = choice or choose(title, description)
    skills, have, missing = _skills(title, description, profile)
    dimensions = (skills, _level(title, description, profile), _function(title, choice))
    total = round(sum(d.points * d.weight for d in dimensions) / sum(WEIGHTS.values()))
    return Fit(total, band(total), dimensions, have, missing)


def rank(scored: Iterable[tuple[str, Fit]]) -> list[tuple[str, Fit]]:
    """Best first. Ties: level, then skills, then function, then the key - never input order."""

    def order(item: tuple[str, Fit]) -> tuple[int, int, int, int, str]:
        key, fit = item
        return (
            -fit.total,
            -fit.dimension("level").points,
            -fit.dimension("skills").points,
            -fit.dimension("function").points,
            key,
        )

    return sorted(scored, key=order)
