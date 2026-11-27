"""The eligibility gate: a posting's requirements vs. the profile's answers (roadmap 2.1).

`check(description, work_authorization)` returns one of:

- `blocked` - the posting has a hard legal requirement (US citizenship, US
  person status, a clearance already held) that the profile says is not met;
- `unverified` - it has such a requirement and the profile doesn't answer it
  (`___` in `profile.yml`) - a person decides;
- `ok` - nothing blocks it;
- `unchecked` - there is no description to read (SimplifyJobs-only postings).

Sponsorship never blocks (decided 2026-11-26): a posting that says it won't
sponsor is still applied to - an interview is worth having even if the offer
can't follow. It's recorded as a finding so ranking and the review queue can
show it. `export_license` (US person *or* licensable) never blocks either, nor
does a clearance to be obtained after hiring (decided 2026-11-27: apply anyway;
only a clearance that must already be held blocks).

Answers are read verbatim from `profile.yml`, never inferred (ADR-0014). A
finding names the profile field it was compared with, never the field's value,
so findings are safe to show and store.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from app.eligibility.phrases import Family, find_mentions
from app.profile.model import WorkAuthorization

# Bump when phrases or the comparison change; stored next to every result.
RULES_VERSION = "2026-11-27.a"


class Status(StrEnum):
    OK = "ok"
    UNVERIFIED = "unverified"
    BLOCKED = "blocked"
    UNCHECKED = "unchecked"


class Verdict(StrEnum):
    MET = "met"
    NOT_MET = "not_met"
    UNKNOWN = "unknown"
    NOTE = "note"  # recorded, never compared (sponsorship offered, export license)


BLOCKING: frozenset[Family] = frozenset(
    {Family.CITIZENSHIP, Family.US_PERSON, Family.CLEARANCE_ACTIVE}
)


@dataclass(frozen=True)
class Finding:
    family: Family
    verdict: Verdict
    quote: str  # the posting's sentence, verbatim
    compared_with: str  # profile field(s), e.g. "work_authorization.us_citizen" - never the value

    @property
    def blocks(self) -> bool:
        return self.family in BLOCKING and self.verdict is Verdict.NOT_MET


@dataclass(frozen=True)
class Eligibility:
    status: Status
    findings: tuple[Finding, ...] = field(default_factory=tuple)
    rules_version: str = RULES_VERSION

    def finding(self, family: Family) -> Finding | None:
        return next((f for f in self.findings if f.family is family), None)


def _yes_no(answer: bool | None) -> Verdict:
    if answer is None:
        return Verdict.UNKNOWN
    return Verdict.MET if answer else Verdict.NOT_MET


def _holds_clearance(auth: WorkAuthorization) -> bool | None:
    held = auth.hold_clearance
    if held is None or isinstance(held, bool):
        return held
    return held.strip().lower() not in {"", "no", "none", "n/a", "na"}


def _citizenship(auth: WorkAuthorization) -> tuple[Verdict, str]:
    return _yes_no(auth.us_citizen), "work_authorization.us_citizen"


def _us_person(auth: WorkAuthorization) -> tuple[Verdict, str]:
    fields = "work_authorization.us_person_itar / us_citizen_or_lpr / us_citizen"
    for answer in (auth.us_person_itar, auth.us_citizen_or_lpr):
        if answer is not None:
            return _yes_no(answer), fields
    # A citizen is a US person; a non-citizen may still be a permanent resident.
    return (Verdict.MET if auth.us_citizen else Verdict.UNKNOWN), fields


def _clearance_active(auth: WorkAuthorization) -> tuple[Verdict, str]:
    held = auth.hold_clearance
    fields = "work_authorization.hold_clearance"
    if isinstance(held, str) and _holds_clearance(auth):
        return Verdict.UNKNOWN, fields  # a level: compare it with the posting's by hand
    return _yes_no(_holds_clearance(auth)), fields


def _clearance_obtainable(auth: WorkAuthorization) -> tuple[Verdict, str]:
    """Informational - a clearance obtained after hiring never blocks."""
    fields = "work_authorization.can_obtain_clearance / hold_clearance"
    if _holds_clearance(auth):
        return Verdict.MET, fields
    return _yes_no(auth.can_obtain_clearance), fields


def _no_sponsorship(auth: WorkAuthorization) -> tuple[Verdict, str]:
    """MET when the applicant needs no sponsorship - informational either way."""
    fields = "work_authorization.require_sponsorship_*"
    answers = (
        auth.require_sponsorship_now_or_future,
        auth.require_sponsorship_now,
        auth.require_sponsorship_future,
    )
    if any(answers):
        return Verdict.NOT_MET, fields
    if auth.require_sponsorship_now_or_future is False or (
        auth.require_sponsorship_now is False and auth.require_sponsorship_future is False
    ):
        return Verdict.MET, fields
    return Verdict.UNKNOWN, fields


def _note(_: WorkAuthorization) -> tuple[Verdict, str]:
    return Verdict.NOTE, ""


_COMPARE = {
    Family.CITIZENSHIP: _citizenship,
    Family.US_PERSON: _us_person,
    Family.EXPORT_LICENSE: _note,
    Family.CLEARANCE_ACTIVE: _clearance_active,
    Family.CLEARANCE_OBTAINABLE: _clearance_obtainable,
    Family.NO_SPONSORSHIP: _no_sponsorship,
    Family.SPONSORSHIP_OFFERED: _note,
}


def check(description: str | None, auth: WorkAuthorization) -> Eligibility:
    if not description or not description.strip():
        return Eligibility(Status.UNCHECKED)
    findings = []
    for mention in find_mentions(description):
        verdict, compared_with = _COMPARE[mention.family](auth)
        findings.append(Finding(mention.family, verdict, mention.quote, compared_with))
    blocking = [f for f in findings if f.family in BLOCKING]
    if any(f.verdict is Verdict.NOT_MET for f in blocking):
        status = Status.BLOCKED
    elif any(f.verdict is Verdict.UNKNOWN for f in blocking):
        status = Status.UNVERIFIED
    else:
        status = Status.OK
    return Eligibility(status, tuple(findings))
