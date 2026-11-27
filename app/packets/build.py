"""Build one application packet's contents and decide what happens to it (roadmap 2.4).

Pure: given a posting's title and description and what the profile says, it
runs the eligibility gate (2.1), the resume choice (2.2) and the fit score
(2.3), and decides the packet's status:

- `blocked` - the eligibility gate blocks it (US citizens only, US persons
  only, a clearance already held - and the profile doesn't meet it);
- `skipped` - not worth the time (decided 2026-11-27): the title is above
  entry level ("Engineer II", "III", "4", "Mid-level"), or the posting
  *requires* more than `MAX_REQUIRED_YEARS` years. Preferred years don't
  count, and an entry-level title (intern, new grad, "Engineer I") is never
  skipped on years - its figure is a misread or another level's;
- `review` - eligibility is unverified (the profile doesn't answer a
  blocking question), so a person decides;
- `ready` - everything else: prepared, waiting for answers and the apply worker.

Every packet keeps the reasons behind each part, so the review queue can show
why. Nothing here filters a job out of the database: a skipped packet is a
decision on record, and re-running `prepare --refresh` under new rules can
change it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.eligibility import RULES_VERSION as ELIGIBILITY_RULES
from app.eligibility import Eligibility, check
from app.eligibility import Status as EligibilityStatus
from app.fit import RULES_VERSION as FIT_RULES
from app.fit import Fit, FitProfile, Level, required_years, score, segments, title_level
from app.profile.model import Profile, ResumeKey, WorkAuthorization
from app.resume_choice import RULES_VERSION as RESUME_RULES
from app.resume_choice import Choice, choose

# Bump when the status decision changes; stored with every packet.
RULES_VERSION = "2026-11-27.a"

MAX_REQUIRED_YEARS = 3
_TOO_SENIOR = frozenset({Level.MID, Level.ABOVE})


class Status(StrEnum):
    READY = "ready"
    REVIEW = "review"
    BLOCKED = "blocked"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class PacketProfile:
    """What preparing a packet reads from `profile.yml`."""

    fit: FitProfile
    work_authorization: WorkAuthorization

    @classmethod
    def from_profile(cls, profile: Profile) -> PacketProfile:
        return cls(FitProfile.from_profile(profile), profile.work_authorization)


@dataclass(frozen=True)
class Versions:
    packet: str = RULES_VERSION
    resume: str = RESUME_RULES
    fit: str = FIT_RULES
    eligibility: str = ELIGIBILITY_RULES


CURRENT = Versions()


@dataclass(frozen=True)
class PacketDraft:
    status: Status
    resume: ResumeKey
    shortlist: tuple[ResumeKey, ...]
    fit_score: int
    fit_band: str
    eligibility: str
    skip_reasons: tuple[str, ...]
    reasons: dict[str, Any]  # JSON: what each part found and why
    versions: Versions = CURRENT


def skip_reasons(title: str, description: str | None) -> tuple[str, ...]:
    """Why a posting isn't worth applying to; empty when it is."""
    reasons = []
    level, quote = title_level(title)
    if level in _TOO_SENIOR:
        reasons.append(f'title is {level} level: "{quote}"')
    if level is not Level.ENTRY:
        years, said = required_years((s.text, s.preferred) for s in segments(description or ""))
        if years is not None and years > MAX_REQUIRED_YEARS:
            reasons.append(f'requires {years}+ years: "{said}"')
    return tuple(reasons)


def _status(eligibility: Eligibility, skips: tuple[str, ...]) -> Status:
    if eligibility.status is EligibilityStatus.BLOCKED:
        return Status.BLOCKED
    if skips:
        return Status.SKIPPED
    if eligibility.status is EligibilityStatus.UNVERIFIED:
        return Status.REVIEW
    return Status.READY


def _reasons(
    choice: Choice, fit: Fit, eligibility: Eligibility, skips: tuple[str, ...]
) -> dict[str, Any]:
    return {
        "resume": {
            "reason": choice.reason,
            "basis": choice.basis.value,
            "signals": [
                {"track": s.track, "rule": s.name, "where": s.where.value, "quote": s.quote}
                for s in choice.signals
            ],
        },
        "fit": {
            "reason": fit.reason,
            "dimensions": [
                {"name": d.name, "points": d.points, "weight": d.weight, "reasons": list(d.reasons)}
                for d in fit.dimensions
            ],
            "have": list(fit.have),
            "missing": list(fit.missing),
        },
        "eligibility": {
            "status": eligibility.status.value,
            "findings": [
                {
                    "family": f.family.value,
                    "verdict": f.verdict.value,
                    "quote": f.quote,
                    "compared_with": f.compared_with,
                }
                for f in eligibility.findings
            ],
        },
        "skip": list(skips),
    }


def build_packet(title: str, description: str | None, profile: PacketProfile) -> PacketDraft:
    choice = choose(title, description)
    fit = score(title, description, profile.fit, choice)
    eligibility = check(description, profile.work_authorization)
    skips = skip_reasons(title, description)
    return PacketDraft(
        status=_status(eligibility, skips),
        resume=choice.resume,
        shortlist=choice.shortlist,
        fit_score=fit.total,
        fit_band=fit.band.value,
        eligibility=eligibility.status.value,
        skip_reasons=skips,
        reasons=_reasons(choice, fit, eligibility, skips),
    )
